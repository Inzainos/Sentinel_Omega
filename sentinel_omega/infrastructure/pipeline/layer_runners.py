"""
Layer Runner — orchestrates fetch → ingest → analyze → consensus.
Agents: Alfa-1, Alfa-2, Beta-1, Beta-2, Delta, Omega, Loki, Padre.
(H-JUPITER 2026-11-13: Júpiter retirado el 2026-10-18 — ya no hay
agente Júpiter; su fetch de atención sigue como
`fetch_space_weather_attention()` en data_pipeline.py.)

Hierarchical validation:
  1. All agents fetch and analyze independently
  2. #2 agents report to #1 agents for validation
  3. Padre cross-validates across families (+ Omega confidence ceiling)
  4. Beta-1/Beta-2 corroborate as schumann_cymatics family (no direct gate on SR)
  5. Loki confirms only solar-rotation resonance (Kp≥5, 26–29 days later)
"""

import json
import logging
import math
import signal
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional

import pandas as pd

from sentinel_omega.core.shared.agent_base import (
    AgentSignal, ConsensusResult, SignalType, valor_medido,
)
from sentinel_omega.core.precursor.risk_calculator import (
    PrecursorRisk,
    compute_fantasma,
    format_risk_report,
)
from sentinel_omega.core.precursor.assertivity import AssertivityTracker
from sentinel_omega.core.precursor.scanner import PrecursorScanner, PrecursorDetection
from sentinel_omega.core.precursor.muro_cinco_eventos import MuroCincoEventos, MuroResult

from sentinel_omega.layers.geodynamic.alfa1.agent import Alfa1Agent
from sentinel_omega.layers.geodynamic.alfa2.agent import Alfa2Agent
from sentinel_omega.layers.geodynamic.beta1.agent import Beta1Agent
from sentinel_omega.layers.geodynamic.beta2.agent import Beta2Agent
from sentinel_omega.layers.geodynamic.delta.agent import DeltaAgent
from sentinel_omega.layers.geodynamic.padre.agent import GeodynamicPadre
from sentinel_omega.layers.geodynamic.omega.agent import OmegaAgent
from sentinel_omega.layers.geodynamic.loki.agent import LokiAgent

from sentinel_omega.infrastructure.pipeline.data_pipeline import GeodynamicPipeline

logger = logging.getLogger(__name__)

# ─── Etapas del ciclo con timeout (corrección 2026-12-19) ─────────────
# El 2026-12-18 un fetch colgado bloqueó el ciclo entero: la guarda
# CYCLE_TIMEOUT_S (420 s) mató el proceso y cada instancia nueva se
# colgó igual en su primer fetch — 93 reinicios entre 10:32 y 21:21 CST,
# 10 h de filas perdidas. Cada etapa de red/DB corre ahora en un hilo
# daemon con timeout propio (el patrón que alfa2 ya usaba): si se
# cuelga, se corta, queda registrada por nombre y el ciclo sigue con el
# default fail-soft de siempre. La duración de cada etapa se registra
# en el log y en el resumen de tiempos del ciclo.
def _etapa(nombre, fn, timeout_s, default, tiempos):
    """Ejecuta fn() en hilo daemon con timeout; nunca bloquea el ciclo.

    Devuelve el resultado de fn() o `default` si revienta o se cuelga.
    Registra tiempos[nombre] = duración en s, o None si hubo timeout.
    """
    caja = {}

    def _correr():
        try:
            caja["valor"] = fn()
        except Exception as exc:  # noqa: BLE001 — fail-soft por etapa
            caja["error"] = exc

    hilo = threading.Thread(target=_correr, daemon=True, name=f"etapa-{nombre}")
    inicio = time.monotonic()
    hilo.start()
    hilo.join(timeout=timeout_s)
    dur = time.monotonic() - inicio
    if hilo.is_alive():
        tiempos[nombre] = None
        logger.warning(
            "ETAPA %s TIMEOUT (>%ss) — se continúa sin ella; "
            "el hilo colgado queda daemon y no bloquea el ciclo",
            nombre, timeout_s,
        )
        return default
    tiempos[nombre] = round(dur, 2)
    if "error" in caja:
        logger.warning("ETAPA %s falló en %.2fs (non-blocking): %s",
                       nombre, dur, caja["error"])
        return default
    logger.info("ETAPA %s %.2fs", nombre, dur)
    return caja.get("valor", default)



# ─── Modelos callados por FUGA de presencia ──────────────────────────────────
#
# Medido el 2026-09-27 (diagnóstico omega_diag): desde las 13:59 CST alfa1,
# loki y omega dijeron WATCH en 44 de 44 ciclos, con la regla en neutral. La
# causa no es el vector sino lo que el modelo aprendió de `kp_mean`:
#
#   * en las FIRMAS (etiquetas de evento) `kp_mean` vale 0 en el 100 % ---
#     nunca se midió ahí, así que el 0 es «ausente»;
#   * en el feedback del Juez, cuando SÍ viene (> 0,2), está etiquetado
#     NEUTRAL en el 100 % (594/594 filas de omega).
#
# El bosque aprendió «kp_mean ≈ 0 ⇒ firma de evento ⇒ WATCH»: la PRESENCIA del
# dato funciona como etiqueta. Y el ciclo vivo calcula `kp_mean` como la media
# del Kp entero de 1 minuto, que en calma baja de 0,31 --- a las 13:59 cruzó
# ese umbral y los tres bots saltaron a la vez. Con `kp_mean` en cualquier
# valor de 0,33 a 2,0 el mismo modelo da NO_SIGNAL/NEUTRAL.
#
# Mientras no se reentrene con máscara de presencia, el modelo de estos bots
# NO habla: manda la regla, y el registro dice por qué calló.
RASGOS_CON_FUGA: Dict[str, List[str]] = {
    # VACÍO desde el 2026-09-27 23:25, y el mecanismo se conserva a propósito.
    #
    # Era el tapón de Agente-C mientras la fuga de etiqueta por procedencia
    # estaba viva: alfa1, loki y omega leían `kp_mean`=0 como «firma de evento»
    # (P(alarma|kp=0) = 96,7-100 %), así que al modelo ni se le preguntaba. Su
    # condición de retirada --- «hasta que P(alarma|rasgo=0) colapse» --- se
    # cumplió con el rebuild y el reentreno, y está medida:
    #
    #     bot     con kp≈0                          con kp real 336 h
    #     alfa1   NO_SIGNAL 0,2932 (era WATCH 0,68)   NO_SIGNAL 0,2755
    #     omega   NEUTRAL   0,4034 (era WATCH 0,61)   NEUTRAL   0,6623
    #     loki    NEUTRAL   0,3555 (era WATCH 0,82)   NEUTRAL   0,3577
    #
    # Se deja la tabla, no el nombre muerto: si aparece otra fuga, aquí se
    # apunta con su medición y el modelo se calla sin tocar más código.
}

# Rasgos cuyo CERO no puede ser una medición. Si uno falta --- ausente, no
# finito, o cero --- al modelo no se le pregunta y manda la regla.
#
# Es la «bandera de rasgo presente» que llevaba días propuesta, puesta en la
# puerta de la inferencia en vez de dentro del vector. Razón: `vector_para` pone
# 0,0 en lo que falta, y para un modelo 0,0 es un valor medido (regla dura 7).
#
# `beta2` con la marea, medido el 2026-09-27 tras el reentreno:
#
#     con marea real (lo que da el ciclo)   NO_SIGNAL 0,3500
#     sin marea                            WATCH     0,7126   <-- fantasma
#
# Y no es fuga de procedencia: tras el rebuild la marea está en el 100 % de las
# DOS mitades, así que el modelo nunca vio un cero y extrapola cualquier cosa.
# Es una región de entrada **nunca medida**, que es un defecto distinto y se
# tapa distinto. `marea_total` sirve de canario: las ocho se calculan juntas por
# efemérides, así que si falta una faltan todas --- y solo pueden faltar si
# `ephem` no está instalado. Cero es imposible por física: la Luna siempre tira.
RASGOS_REQUERIDOS: Dict[str, List[str]] = {
    "beta2": ["marea_total"],
}


def _rasgo_requerido_ausente(bot: str, rasgos) -> Optional[str]:
    """El primer rasgo requerido que falta, o None si están todos."""
    for clave in RASGOS_REQUERIDOS.get(bot, ()):
        v = rasgos.get(clave) if hasattr(rasgos, "get") else None
        if v is None:
            return clave
        try:
            f = float(v)
        except (TypeError, ValueError):
            return clave
        if not math.isfinite(f) or f == 0.0:
            return clave
    return None


ETIQUETA_FUGA: Dict[str, str] = {"beta2": "marea"}


def _es_finito_o_no_numerico(v) -> bool:
    """Descarta NaN/inf numéricos; lo no numérico pasa tal cual."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return True
    return math.isfinite(float(v))


def estado_resonancia(execute) -> Optional[Dict]:
    """¿Resuena el ciclo mayor? Tormenta Kp>=5 hace 26-29 días.

    Función de módulo (2026-10-12) porque la consulta la usan DOS
    consumidores: el runner (para Loki) y la API del tablero (para la
    pestaña). Una sola fuente de verdad para la misma regla.

    La regla MEDIDA (deploy/medir_loki_teoria.py, 11.688 días 1994-2025):
    P(tormenta) 0,94 % base → 3,19 % con antecedente en la ventana de la
    rotación de Carrington (27,275 d) — ganancia 3,4×; control sin
    antecedente 0,88 %. Dispara el 3,2 % de los días (regla 8 ✓).

    `execute` recibe SQL y devuelve algo con .fetchone(). Sin dato → None:
    la ausencia de antecedente medido no es «no hay» (regla 7).
    """
    try:
        # ¿Hubo ALGUNA hora con Kp>=5 en la ventana 26-29 días atrás?
        # (acceso posicional: la conexión no garantiza sqlite3.Row)
        fila = execute(
            "SELECT MAX(substr(timestamp_blk,1,10)), MAX(kp_max) "
            "FROM tbl_clima_espacial_raw "
            "WHERE timestamp_blk >= date('now','-29 days') "
            "AND timestamp_blk <  date('now','-26 days') "
            "AND kp_max >= 5.0"
        ).fetchone()
        # Última tormenta en general (contexto para el reasoning)
        fila_ult = execute(
            "SELECT MAX(substr(timestamp_blk,1,10)) "
            "FROM tbl_clima_espacial_raw WHERE kp_max >= 5.0"
        ).fetchone()
    except Exception as e:
        logger.warning(f"resonancia_rotacion: consulta falló ({e}); sin estado")
        return None
    import datetime as _dt
    # Mismo reloj que la query: `date('now')` de SQLite es UTC, y la
    # tabla horaria es UTC. `date.today()` es local (UTC-6 aquí) y
    # desfasa un día la cuenta --- medido en el test.
    hoy = _dt.datetime.now(_dt.timezone.utc).date()
    res: Dict[str, Any] = {
        "activa": False, "dias_desde": None,
        "ultima_tormenta_dias": None,
    }
    if fila_ult is not None and fila_ult[0]:
        try:
            res["ultima_tormenta_dias"] = (hoy - _dt.date.fromisoformat(fila_ult[0])).days
        except ValueError:
            pass
    if fila is not None and fila[0]:
        try:
            res["dias_desde"] = (hoy - _dt.date.fromisoformat(fila[0])).days
            res["activa"] = True
        except ValueError:
            res["activa"] = False
    return res


def cargar_patrones_cimatica(conn, limite: int = 10000) -> List[Dict]:
    """Lee el catalogo de patrones cimaticos (item 23, solo lectura).

    Devuelve los patrones con frecuencia>=3 de
    ``tbl_cimatica_patrones``, primero los del mínimo de los bots para arriba
    (los `*_obs` solo llenan lo que sobre del límite) y luego por frecuencia
    DESC: 6.662
    filas en vivo (2026-11-13), 7,13 MB de telemetria, ~0,1 s por
    ciclo con la DB caliente (medido en copia: frio 3,94 s, tibio
    3,58/1,78 s, caliente 0,08 s). El umbral frecuencia>=3 es el
    mismo de ``FRECUENCIA_CONSISTENTE`` (cimatica.py): por debajo de
    3 el patron es anecdota, no catalogo.

    Cada fila: ``{patron_id, event_class, frecuencia, telemetria}``
    donde ``telemetria`` es el dict de ``telemetria_json`` en el
    espacio FEATURE_KEYS. Filas con JSON roto se saltan (se cuentan
    en el warning) — nunca se inventa un patron. Sin conexion o con
    fallo de consulta devuelve [] (fail-soft: el ciclo sigue, beta2
    registra no-match honesto).
    """
    if conn is None:
        return []
    try:
        cur = conn.execute(
            "SELECT patron_id, event_class, frecuencia, telemetria_json "
            "FROM tbl_cimatica_patrones WHERE frecuencia >= 3 "
            "ORDER BY (COALESCE(event_class, '') LIKE '%\\_obs' ESCAPE '\\'), "
            "frecuencia DESC LIMIT ?",
            (int(limite),),
        )
        filas = cur.fetchall()
    except Exception as exc:  # noqa: BLE001 — fail-soft por diseño
        logger.warning("cargar_patrones_cimatica: consulta falló (%s)", exc)
        return []
    patrones: List[Dict] = []
    rotas = 0
    for fila in filas:
        try:
            telemetria = json.loads(fila[3]) if fila[3] else {}
        except (TypeError, ValueError):
            rotas += 1
            continue
        if not isinstance(telemetria, dict):
            rotas += 1
            continue
        patrones.append({
            "patron_id": fila[0],
            "event_class": fila[1],
            "frecuencia": fila[2],
            "telemetria": telemetria,
        })
    if rotas:
        logger.warning(
            "cargar_patrones_cimatica: %d filas con telemetria_json roto, saltadas", rotas
        )
    return patrones


class GeodynamicLayerRunner:

    def __init__(self, enable_satellite: bool = True, repo=None):
        self.pipeline = GeodynamicPipeline()
        # Repo para persistir el catálogo sísmico vivo en la operativa que lee
        # el Juez. Lazy: si no se inyecta, se crea contra la DB canónica.
        self._repo = repo
        self.alfa1 = Alfa1Agent()
        self.alfa2 = Alfa2Agent() if enable_satellite else None
        self.beta1 = Beta1Agent()
        self.beta2 = Beta2Agent()
        self.delta = DeltaAgent()
        self.omega = OmegaAgent()
        self.loki = LokiAgent()  # Act 3 - Unified Field
        self.padre = GeodynamicPadre()
        self._enable_satellite = enable_satellite
        self.assertivity = AssertivityTracker(radius_degrees=5.0, window_days=30)
        self.scanner = PrecursorScanner()
        # Ruta de la DB para releer el umbral en cada ciclo.
        # cargar_umbral_vivo vive dentro de evaluate; aqui solo se pasa la ruta.
        _db = None
        try:
            from sentinel_omega.config.sentinel_config import load_config
            _cfg = load_config()
            _db = str(
                Path(__file__).resolve().parents[2]
                / _cfg.databases.geodynamic_db
            )
        except Exception:
            _db = None
        self.muro = MuroCincoEventos(
            min_walls_for_breach=3,
            db_path=_db,
            clase_vivo="SISMO_M6",
        )
        logger.info(
            "Muro vivo: releera SISMO_M6 cada ciclo (fallback=3, db=%s)",
            _db,
        )
        self.last_risk: Optional[PrecursorRisk] = None
        self.last_detections: List[PrecursorDetection] = []
        self.last_muro: Optional[MuroResult] = None

    def _get_repo(self):
        """Repo lazy contra la DB canónica (per-thread connection)."""
        if self._repo is None:
            from sentinel_omega.infrastructure.database.repository import (
                SentinelRepository,
            )
            self._repo = SentinelRepository()
        return self._repo

    def _bind_locf(self) -> None:
        """Enlaza el repo al pipeline para que el LOCF persista en la DB.

        El patch (data_pipeline_locf_patch) instala bind_repository, pero
        nadie lo llamaba: el pipeline se construye sin `repository`, así que
        `self._repo` quedaba None y _locf_set nunca escribía en
        tbl_locf_cache (el fallo se tragaba en su try/except). Idempotente.
        """
        if getattr(self, "_locf_bound", False):
            return
        bind = getattr(self.pipeline, "bind_repository", None)
        if bind is None:
            return  # patch LOCF no activo
        try:
            bind(self._get_repo())
            self._locf_bound = True
            logger.info("LOCF enlazado al repositorio — persistencia activa")
        except Exception as exc:  # noqa: BLE001 — fail-soft
            logger.warning("No se pudo enlazar LOCF al repo: %s", exc)

    def _preparar_beta2(self, beta1_signal, beta2_data: Dict) -> Dict:
        """Cablea la figura beta1 y el catalogo de patrones a beta2.

        Item 23 (decisiones 17+23 de Elan): el cable estaba muerto en
        el extremo del runner — beta2 leia ``data.get("beta1_figure")``
        pero nada se lo pasaba. Aqui se inyecta la figura que genera
        ``Beta1Agent._generate_cymatic_figure()`` (Hann+detrend,
        ventana 56, item 18) y los patrones de tbl_cimatica_patrones
        (frecuencia>=3) para que ``Beta2Agent._compare_figures`` los
        compare como EVIDENCIA peso 0.

        Devuelve una COPIA de beta2_data (nunca muta el dict del
        fetch). Fail-soft: sin figura, o si la carga de patrones
        falla, beta2 recibe lo que haya y registra no-match honesto;
        el ciclo nunca se bloquea por esto.
        """
        datos = dict(beta2_data) if isinstance(beta2_data, dict) else {}
        figura = None
        try:
            figura = beta1_signal.data.get("cymatic_figure") if beta1_signal is not None else None
        except Exception:  # noqa: BLE001 — fail-soft
            figura = None
        if isinstance(figura, dict):
            datos["beta1_figure"] = figura
        try:
            datos["cimatica_patterns"] = cargar_patrones_cimatica(
                self._get_repo()._conn
            )
        except Exception as exc:  # noqa: BLE001 — fail-soft por diseño
            logger.warning("Patrones cimaticos no cargados (beta2 sin catalogo): %s", exc)
            datos["cimatica_patterns"] = []
        return datos

    def _persist_sismos(self, beta1_data: Dict) -> None:
        """Persiste el catálogo sísmico vivo en TBL_HISTORICO_SISMICO (Juez).

        Fail-soft: nunca bloquea el ciclo. INSERT OR IGNORE dedup por event_id.
        """
        eventos = beta1_data.get("seismic_events") if isinstance(beta1_data, dict) else None
        if not eventos:
            return
        try:
            n = self._get_repo().bulk_insert_sismos(eventos)
            logger.info(
                "Sismos → operativa (Juez): +%d nuevos de %d vivos", n, len(eventos)
            )
        except Exception as exc:  # noqa: BLE001 — fail-soft por diseño
            logger.warning("Persistencia sísmica falló (no bloqueante): %s", exc)

    def _persist_xray_trends(self, atencion_data: Dict) -> None:
        """Persiste rayos X GOES e interés de búsqueda (2026-10-18: jupiter
        retirado; los datos SIGUEN — alimentan la memoria de alfa2 (xray_*)
        y delta (trends_mean) vía tbl_xray_vivo / tbl_trends_vivo).

        Hasta ahora `fetch_space_weather_attention()` bajaba `xray_df` y `trends_df` cada
        ciclo, se los pasaba al agente y los tiraba: no había escritor ni
        tabla. Por eso no había histórico que entrenar --- el mismo patrón
        del catálogo sísmico, no un problema de nombres de features.

        Dos tablas propias, INSERT OR IGNORE por marca temporal. Fail-soft:
        que falle el guardado no debe tumbar el ciclo.
        """
        if not isinstance(atencion_data, dict):
            return
        try:
            repo = self._get_repo()
            repo._execute(
                "CREATE TABLE IF NOT EXISTS tbl_xray_vivo ("
                " timestamp_blk TEXT PRIMARY KEY,"
                " flux_max REAL, flux_avg REAL, banda TEXT)"
            )
            repo._execute(
                "CREATE TABLE IF NOT EXISTS tbl_trends_vivo ("
                " fecha TEXT PRIMARY KEY, solar_interest REAL)"
            )
            # Forward-only (2026-10-19): la fuente se marca para que la
            # columna no mezcle escalas en silencio — Trends es 0-100,
            # Wikipedia pageviews crudos (cientos+). try/except porque la
            # tabla ya existe en producción y ADD COLUMN falla si repite.
            try:
                repo._execute(
                    "ALTER TABLE tbl_trends_vivo ADD COLUMN fuente TEXT"
                )
            except Exception:  # noqa: BLE001 — columna ya presente
                pass
            # Los días históricos (pre-2026-10-19) son todos de Trends.
            repo._execute(
                "UPDATE tbl_trends_vivo SET fuente='trends' "
                "WHERE fuente IS NULL"
            )

            # Forward-only (2026-12-14): minutos que respaldan cada hora.
            # Con INSERT OR IGNORE la hora EN CURSO se guardaba con los
            # minutos que llevaba al primer ciclo y nunca se completaba:
            # contra GOES científico (NCEI, 278 h en común) el vivo decía B
            # donde hubo C en 37 h y perdió 2 llamaradas M. Ahora la hora se
            # reescribe solo si la lectura nueva trae MÁS minutos; las filas
            # viejas quedan con n_min NULL (no se sabe cuántos tenían).
            try:
                repo._execute("ALTER TABLE tbl_xray_vivo ADD COLUMN n_min INTEGER")
            except Exception:  # noqa: BLE001 — columna ya presente
                pass
            fuente = atencion_data.get("trends_fuente") or "trends"
            xray = atencion_data.get("xray_df")
            if xray is not None and len(xray) and "time_tag" in xray.columns:
                x = xray.copy()
                x["blk"] = x["time_tag"].dt.strftime("%Y-%m-%d %H:00")
                agg = (x.dropna(subset=["flux"]).groupby("blk")["flux"]
                       .agg(["max", "mean", "count"]).reset_index())
                banda = str(x["energy"].iloc[0]) if "energy" in x.columns else ""
                repo._executemany(
                    "INSERT INTO tbl_xray_vivo "
                    "(timestamp_blk, flux_max, flux_avg, banda, n_min) "
                    "VALUES (?,?,?,?,?) "
                    "ON CONFLICT(timestamp_blk) DO UPDATE SET "
                    " flux_max=excluded.flux_max, flux_avg=excluded.flux_avg,"
                    " banda=excluded.banda, n_min=excluded.n_min "
                    "WHERE excluded.banda = tbl_xray_vivo.banda "
                    "  AND excluded.n_min > COALESCE(tbl_xray_vivo.n_min, 0)",
                    [(r["blk"], float(r["max"]), float(r["mean"]), banda,
                      int(r["count"]))
                     for _, r in agg.iterrows()
                     if pd.notna(r["max"]) and pd.notna(r["mean"])],
                )

            trends = atencion_data.get("trends_df")
            if (trends is not None and len(trends)
                    and {"date", "solar_interest"}.issubset(trends.columns)):
                repo._executemany(
                    "INSERT OR IGNORE INTO tbl_trends_vivo "
                    "(fecha, solar_interest, fuente) VALUES (?,?,?)",
                    [(pd.Timestamp(r["date"]).strftime("%Y-%m-%d"),
                      float(r["solar_interest"]),
                      fuente)
                     for _, r in trends.iterrows()
                     if pd.notna(r["solar_interest"])],
                )
            # Sin esto, con GOES/Trends vacíos solo corrían `_execute`
            # (CREATE/ALTER/UPDATE) y la transacción de escritura quedaba
            # ABIERTA: otra conexión esperaba el candado ESPERA_CANDADO_S
            # (120 s medidos en test_runner_risk_with_empty_data, 2026-12-14).
            # `_commit` respeta defer_commit: dentro del ciclo no adelanta nada.
            repo._commit()
        except Exception as e:  # noqa: BLE001
            logger.warning("No se pudo persistir la telemetría GOES/Trends: %s", e)

    def _persist_clima(self, alfa1_data: Dict) -> None:
        """Persiste la telemetría horaria en tbl_clima_espacial_raw.

        Antes solo la llenaban el backcast y un gapfill manual, así que la
        tabla llevaba parada desde 2026-09-11 aunque el ciclo bajara estos
        datos de NOAA cada vuelta. De ella comen el entrenamiento (features
        bz/viento/kp/protones) y el fallback de delta_enriched.

        UPSERT por timestamp_blk que RELLENA huecos sin pisar dato medido.
        Fail-soft.
        """
        filas = alfa1_data.get("clima_horas") if isinstance(alfa1_data, dict) else None
        if not filas:
            return
        _HUECOS = ("SELECT COUNT(*) FROM tbl_clima_espacial_raw WHERE "
                   "kp_promedio IS NULL OR kp_max IS NULL "
                   "OR proton_flux_10mev IS NULL")
        try:
            repo = self._get_repo()
            antes = repo._execute(
                "SELECT COUNT(*) FROM tbl_clima_espacial_raw"
            ).fetchone()[0]
            huecos_antes = repo._execute(_HUECOS).fetchone()[0]
            # UPSERT que RELLENA HUECOS, no `INSERT OR IGNORE` (2026-10-01).
            #
            # El Kp de NOAA cubre ~6 h (endpoint de 1 min) mientras el omni
            # window llega mucho más atrás, así que las horas viejas del lote se
            # escribían con `kp_promedio`/`kp_max` en NULL --- correcto, cero
            # sintético --- y el OR IGNORE las dejaba así PARA SIEMPRE: el ciclo
            # siguiente traía el Kp de esas horas y se descartaba por tener ya
            # la clave. Medido ese día: 23 horas con Bz real y Kp nulo, el 6,6 %
            # del periodo vivo, y 170 de 347 horas sin flujo de protones.
            #
            # `COALESCE(col, excluded.col)` solo escribe donde había NULL: un
            # valor ya medido nunca se pisa, y un NULL que llega después nunca
            # borra un dato bueno. Así la tabla se cura de cualquier fallo
            # transitorio de fuente, no solo del Kp.
            cols = ("bz_promedio", "bz_derivada", "bz_min", "bz_max",
                    "viento_solar_avg", "viento_solar_max", "kp_max",
                    "kp_promedio", "proton_flux_10mev", "densidad_protones")
            repo._executemany(
                "INSERT INTO tbl_clima_espacial_raw "
                "(timestamp_blk, " + ", ".join(cols) + ") "
                "VALUES (" + ",".join("?" * (len(cols) + 1)) + ") "
                "ON CONFLICT(timestamp_blk) DO UPDATE SET "
                + ", ".join(f"{c} = COALESCE({c}, excluded.{c})" for c in cols),
                filas,
            )
            despues = repo._execute(
                "SELECT COUNT(*) FROM tbl_clima_espacial_raw"
            ).fetchone()[0]
            huecos_despues = repo._execute(_HUECOS).fetchone()[0]
            nuevas = despues - antes
            # Las reparaciones se cuentan aparte: sin esto, un ciclo que no trae
            # horas nuevas pero rellena diez huecos no dejaba rastro, y el
            # arreglo sería indistinguible de no hacer nada (regla dura 10).
            reparadas = huecos_antes - huecos_despues
            if nuevas or reparadas:
                logger.info(
                    "Clima espacial → DB: +%d horas nuevas, %d huecos "
                    "rellenados, de %d filas del lote",
                    nuevas, reparadas, len(filas),
                )
        except Exception as exc:  # noqa: BLE001 — fail-soft por diseño
            logger.warning("Persistencia de clima falló (no bloqueante): %s", exc)

    def _compute_precursor_risk(
        self,
        alfa1_data: Dict,
        beta1_data: Dict,
        beta2_data: Dict,
    ) -> PrecursorRisk:
        """Compute TITAN V32 fantasma from raw pipeline data."""
        import numpy as np

        bz = None  # sin magnetómetro (columna ausente o toda NaN): NULL, no 0
        viento = None  # sin plasma (columna ausente o toda NaN): NULL, no 0
        # Extremos e instantáneo de la ventana (2026-10-12): la tormenta del
        # 10-oct (Bz_min −28,9 nT durante 2 h, Kp 7) fue INVISIBLE para toda
        # la cadena solar porque las compuertas leían la MEDIA de 24 h, que
        # diluye el pico a ~−3. TORMENTA_SOLAR: 0 detecciones en toda la
        # historia viva; la media ≤ −10 sólo ocurre en las tormentas del
        # siglo (187 h en 30 años). El fantasma SIGUE con la media — el
        # índice es comparable con sus 3.261 ciclos y con el backcast —
        # pero quien decide "hay grieta/tormenta AHORA" lee el extremo.
        bz_min = None
        bz_max = None
        bz_inst = None
        viento_max = None
        viento_inst = None
        omni_df = alfa1_data.get("omni_dataframe")
        if omni_df is not None:
            if "bz_gsm" in omni_df.columns:
                serie_bz = np.asarray(omni_df["bz_gsm"], dtype=float)
                serie_bz = serie_bz[np.isfinite(serie_bz)]
                if serie_bz.size:
                    bz = float(serie_bz.mean())
                    bz_min = float(serie_bz.min())
                    bz_max = float(serie_bz.max())
                    bz_inst = float(serie_bz[-1])
            if "plasma_speed" in omni_df.columns:
                serie_v = np.asarray(omni_df["plasma_speed"], dtype=float)
                serie_v = serie_v[np.isfinite(serie_v)]
                if serie_v.size:
                    viento = float(serie_v.mean())
                    viento_max = float(serie_v.max())
                    viento_inst = float(serie_v[-1])

        # Sin lectura viva de Schumann (la API falló o dio el placeholder):
        # None → NULL en PREC y «sin dato» en el reporte, no un 0 sintético.
        # Beta-1 y el vector ONNX siguen con su propio 0 = «no lo sé».
        _sch_act = beta1_data.get("schumann_activity")
        try:
            _sch_act = float(_sch_act) if _sch_act is not None else None
        except (TypeError, ValueError):
            _sch_act = None
        sch_wpc = _sch_act / 100.0 if _sch_act is not None and np.isfinite(_sch_act) else None

        kp_series = beta1_data.get("kp_series")
        # Sin serie de Kp → None (regla 7/8): el modificador se salta, igual
        # que con 0.0, pero components['kp'] lleva el NULL honesto.
        # Ítem 22 (2026-11-12): la serie ya es GFZ a 3 h (56 muestras = 7 d),
        # no el entero NOAA de 1 min (~6 h). El Fantasma calibra su
        # modificador de tormenta (Kp >= 5) sobre el Kp RECIENTE: los
        # últimos 2 bloques = 6 h, la misma ventana que cubría la serie
        # vieja. La media o el máximo sobre los 7 días diluirían la
        # tormenta, y el máximo de 7 días reeditaría el bug del 2026-10-08
        # de omega (un máximo de ventana larga contra un umbral instantáneo).
        kp = None
        kp_max = None
        if kp_series is not None and len(kp_series) > 0:
            _ks = np.asarray(kp_series, dtype=float)
            _ks = _ks[np.isfinite(_ks)]
            if _ks.size:
                _reciente = _ks[-2:]
                kp = float(_reciente.mean())
                kp_max = float(_reciente.max())

        lod_series = beta1_data.get("lod_ms")
        lod_ms = float(np.nanmean(lod_series)) if lod_series is not None and len(lod_series) > 0 else None
        if lod_ms is not None and not np.isfinite(lod_ms):
            lod_ms = None  # sin dato del IERS: NULL, no un 0 sintético

        # Presión: sin gradiente o sin presiones válidas → None. El default
        # 1013.0 de aquí alimentaba el término de presión del Fantasma con
        # calma falsa cuando OWM fallaba (regla 7/8, hallado 2026-10-19).
        pressure_hpa: Optional[float] = None
        pg = beta2_data.get("pressure_gradient")
        if pg:
            pressure_hpa = pg.get("mean_pressure")

        risk = compute_fantasma(
            bz=bz, viento=viento, sch_wpc=sch_wpc,
            pressure_hpa=pressure_hpa, kp=kp, lod_ms=lod_ms,
        )
        # Adición forward-only (2026-10-12): extremos e instantáneos de la
        # ventana, para quien decide "hay tormenta/grieta AHORA" (scanner,
        # GRIETA). `bz_nT`/`wind_kms` siguen siendo la MEDIA — el fantasma
        # y el histórico de PREC conservan su comparabilidad. Sin dato en
        # la serie: la clave queda ausente, no 0 (regla 7).
        if bz_min is not None:
            risk.components["bz_min"] = bz_min
        if bz_max is not None:
            risk.components["bz_max"] = bz_max
        if bz_inst is not None:
            risk.components["bz_inst"] = bz_inst
        if viento_max is not None:
            risk.components["viento_max"] = viento_max
        if viento_inst is not None:
            risk.components["viento_inst"] = viento_inst
        if kp_max is not None:
            risk.components["kp_max"] = kp_max
        self.last_risk = risk
        logger.info(f"Precursor risk: fantasma={risk.fantasma:.2f} level={risk.risk_level}")
        return risk

    def _rayos_glm(self) -> Optional[Dict]:
        """Rayos GOES GLM: muestra de 20 s por satélite, persistida y calibrada.

        Fuente nueva del 2026-12-14 (decisión del Capitán: un archivo por
        ciclo por satélite). Fail-soft: sin GLM el escáner no evalúa las
        condiciones TLE, y lo dice el log. `SENTINEL_GLM_ENABLED=0` lo apaga
        (la suite de tests lo hace: un test unitario no sale a la red).
        """
        import os

        if os.environ.get("SENTINEL_GLM_ENABLED", "1") == "0":
            logger.info("GLM deshabilitado (SENTINEL_GLM_ENABLED=0): sin condiciones TLE")
            return None
        try:
            from sentinel_omega.core.shared.geometria_uvg import MATRIZ_UVG_125
            from sentinel_omega.infrastructure.api.goes_glm import fetch_glm
            from sentinel_omega.infrastructure.pipeline import rayos_glm

            repo = self._get_repo()
            conn = repo._conn
            resultados = fetch_glm()
            nuevos = rayos_glm.persistir(conn, resultados)
            repo._commit()  # respeta defer_commit; fuera del ciclo no deja candado
            cal = rayos_glm.umbrales(conn)
            coords = {int(n["id"]): (n["lat"], n["lon"]) for n in MATRIZ_UVG_125}
            nodos = rayos_glm.densidad_reciente(conn)
            for nodo, d in nodos.items():
                d["lat"], d["lon"] = coords.get(int(nodo), (None, None))
            logger.info(
                "GLM: %d archivo(s) nuevo(s), %d rayos en la muestra, %d nodos con dato; %s",
                nuevos, sum(r["n_flashes"] for r in resultados), len(nodos),
                (f"umbral P99 densidad={cal['umbral_densidad']} energía={cal['umbral_energia']}"
                 if cal.get("calibrado") else f"sin calibrar ({cal.get('motivo')})"),
            )
            return {**cal, "nodos": nodos}
        except Exception as e:  # noqa: BLE001 — fail-soft, el ciclo sigue
            logger.warning("GLM falló (non-blocking): %s", e)
            return None

    def _fetch_hurricane_data(self) -> Dict:
        try:
            from sentinel_omega.infrastructure.api.noaa_hazards import (
                fetch_active_hurricanes,
                compute_hurricane_proximity,
            )
            cyclones = fetch_active_hurricanes()
            if cyclones is None:
                return {"status": "unavailable"}
            if not cyclones:
                return {"status": "no_active_storms", "active_cyclones": []}
            nearby = compute_hurricane_proximity(cyclones, 19.0, -99.0, max_distance_deg=15.0)
            return {
                "status": "measured",
                "active_cyclones": [
                    {
                        "name": c.name, "category": c.category,
                        "lat": c.lat, "lon": c.lon,
                        "max_wind_kt": c.max_wind_kt,
                        "pressure_mb": c.pressure_mb,
                        "distance_deg": n["distance_deg"],
                    }
                    for c, n in zip(cyclones, nearby)
                ] if nearby else [],
            }
        except Exception as e:
            logger.warning(f"Hurricane data fetch failed (non-blocking): {e}")
            return {"status": "unavailable"}

    def _aplicar_modelos(self, signals) -> None:
        """Pasa los rasgos del ciclo por el modelo de cada bot.

        El veredicto del modelo se ANOTA siempre en la señal (`onnx_*`), para
        que el Juez pueda comparar después quién acertaba, y sustituye a la
        rama de reglas solo cuando el modelo dice algo --- si devuelve None
        (sin modelo, vector vacío o «nada que reportar»), manda la regla.

        El techo de cada bot se respeta: delta nunca vota ALERT, porque el
        estrés financiero es contexto, no evidencia sísmica.
        """
        from sentinel_omega.core.onnx_mixin import senal_desde_rasgos
        from sentinel_omega.core.shared.agent_base import SignalType

        try:
            rasgos = self._rasgos_del_ciclo()
        except Exception as e:  # noqa: BLE001 — el ciclo sigue con las reglas
            logger.warning("No se pudieron armar los rasgos del ciclo: %s", e)
            return
        if not rasgos:
            return
        # Para el meta-modelo del Padre en sombra (`_sombra_padre`): los
        # rasgos del ciclo y los hijos callados por una guarda del vector.
        self._sombra_rasgos = rasgos
        self._sombra_callados = set()

        SIN_ALERTA = {"delta"}     # su techo es WATCH, por diseño
        for sig in signals:
            bot = str(getattr(sig, "agent_name", "") or "").lower()
            if not bot:
                continue
            fuga = RASGOS_CON_FUGA.get(bot)
            falta = _rasgo_requerido_ausente(bot, rasgos)
            if fuga or falta:
                # Modelo callado (ver RASGOS_CON_FUGA): ni se le pregunta. La
                # regla conserva señal, confianza y texto; no hay empate que
                # resolver, así que tampoco se escribe `gano`.
                datos = getattr(sig, "data", None)
                if isinstance(datos, dict):
                    datos["onnx"] = False
                    datos["onnx_callado"] = (
                        "fuga:" + ETIQUETA_FUGA.get(bot, fuga[0]) if fuga
                        else "falta:" + falta)
                logger.debug("%s: modelo callado (fuga=%s, falta=%s)", bot, fuga, falta)
                self._sombra_callados.add(bot)
                continue
            # ── Sombra (GO del Capitán 2026-12-14): el modelo SIEMPRE opina ──
            # Su opinión se anota en la fila del Juez para que la califique;
            # vota solo con el peso que le da su ganancia medida en vivo
            # (core/sombra.py: 1 − 1/G con G > 1 significativa; si no, 0).
            sombra, peso_s = None, 0.0
            try:
                from sentinel_omega.core.sombra import peso_sombra, senal_sombra
                sombra = senal_sombra(bot, rasgos,
                                      permitir_alerta=bot not in SIN_ALERTA)
                if sombra is not None:
                    try:
                        conn_s = self._get_repo()._conn
                    except Exception:  # noqa: BLE001 — sin base, peso 0
                        conn_s = None
                    peso_s, _ = peso_sombra(conn_s, bot)
                    datos_s = getattr(sig, "data", None)
                    if isinstance(datos_s, dict):
                        datos_s.update({
                            "sombra_senal": sombra[2],
                            "sombra_conf": round(float(sombra[1]), 4),
                            "sombra_peso": peso_s,
                        })
            except Exception as e:  # noqa: BLE001 — la sombra no tumba el ciclo
                logger.debug("%s: sombra no utilizable (%s)", bot, e)
                sombra, peso_s = None, 0.0
            try:
                salida = senal_desde_rasgos(
                    bot, rasgos, permitir_alerta=bot not in SIN_ALERTA)
            except Exception as e:  # noqa: BLE001
                logger.debug("%s: modelo no utilizable (%s)", bot, e)
                continue
            datos = getattr(sig, "data", None)
            if not isinstance(datos, dict):
                continue
            if salida is None and sombra is not None and peso_s > 0:
                # Producción calla y la sombra se ganó voto en vivo: compite
                # con la regla con su confianza escalada por el peso medido.
                salida = (sombra[0], float(sombra[1]) * peso_s, sombra[2])
                datos["onnx_origen"] = "sombra"
            if salida is None:
                datos["onnx"] = False
                continue
            tipo, conf, nombre = salida
            regla_senal = sig.signal_type.value
            regla_conf = float(sig.confidence or 0.0)
            regla_texto = sig.reasoning or "(la regla no dejó texto)"
            datos.update({
                "onnx": True,
                "onnx_senal": nombre,
                "onnx_conf": round(float(conf), 4),
                "regla_senal": regla_senal,
                "regla_conf": round(regla_conf, 4),
            })
            # ── Quién gana el empate: EL DE MÁS CONFIANZA ──────────────────
            #
            # Hasta el 2026-09-27 el modelo ganaba SIEMPRE que hablara: estas dos
            # asignaciones eran incondicionales y la comparación de arriba solo
            # decidía si se escribía una línea de log. Así que un modelo con 0,35
            # apagaba una alarma de regla con 0,60.
            #
            # Se vio en cuanto el registro dejó de mentir --- sobre cinco horas de
            # operación real, con los campos `onnx_*` recién persistidos:
            #
            #     beta1   modelo=WATCH    regla=neutral    22 veces
            #     beta2   modelo=NEUTRAL  regla=watch       8 veces
            #
            # Las 8 de beta2 son alarmas de la regla que el modelo apagó. Decisión
            # del operador, consultada: **gana el de más confianza**, simétrico ---
            # ni se privilegia alarmar ni callar, y las dos ramas se tratan como
            # iguales. Si el modelo trae menos confianza que la regla, manda la
            # regla y su texto queda intacto.
            #
            # `>=` y no `>`: en un empate exacto manda el modelo, que es lo que
            # aprendió de 19.578 firmas frente a un umbral escrito a mano.
            gana_el_modelo = float(conf) >= regla_conf
            if not gana_el_modelo:
                logger.info(
                    "%s: manda la REGLA %s (%.2f) sobre el modelo %s (%.2f)",
                    bot, regla_senal, regla_conf, nombre, conf,
                )
                datos["gano"] = "regla"
                continue
            if tipo != sig.signal_type:
                logger.info(
                    "%s: modelo %s (%.2f) sobre regla %s (%.2f)",
                    bot, nombre, conf, regla_senal, regla_conf,
                )
            datos["gano"] = "modelo"
            sig.signal_type = tipo
            sig.confidence = float(conf)
            # El `reasoning` también, o el registro miente. Hasta el 2026-09-27
            # aquí se sustituían la señal y la confianza y se dejaba el texto de
            # la REGLA, así que el Juez guardaba filas como
            #
            #     beta1  watch 0.735  "Normal spectral distribution"
            #
            # --- el texto describe lo que concluyó la regla y el veredicto es
            # del modelo. Quien audita esa fila lee una contradicción y no sabe
            # cuál mandó. Es primo de la regla dura 10 de AGENTS.md: una
            # sustitución silenciosa esconde lo que de verdad pasó.
            #
            # Se conservan LOS DOS. El texto de la regla no se tira: es la
            # segunda opinión, y cuando el modelo se equivoque va a ser lo
            # primero que haya que leer.
            sig.reasoning = (
                f"modelo ONNX: {nombre} ({conf:.0%}) "
                f"[regla: {regla_senal} ({regla_conf:.0%}) — {regla_texto}]"
            )

    def _sombra_padre(self, consensus) -> None:
        """Meta-modelo del Padre en sombra: opina, se registra y vota con lo ganado.

        El Padre ES el Árbitro / Meta-Core (doc. de diseño «8 pasos», paso 8, y
        «sentinel Omega 2»: «Padre produce el consenso final y encuentra
        patrones dentro de patrones»): recibe la salida de los hijos y emite el
        veredicto. Mismo trato que los hijos (GO del Capitán 2026-12-14, «no
        discriminar los modelos»): su voto pesa 1 − 1/G con G su ganancia
        medida en vivo por el Juez (`core/sombra.peso_sombra(conn, "padre")`),
        0 mientras no sea significativa. Con peso > 0 compite con el consenso de
        reglas por confianza (conf × peso), simétrico como en
        `_aplicar_modelos`. Un veto del Padre («exigir mayor evidencia») no se
        pisa. Todo queda en `consensus.metadata["sombra_padre"]` y en la fila
        del Juez del Padre (`juez_cycle_register`).
        """
        rasgos = getattr(self, "_sombra_rasgos", None)
        if not rasgos:
            return
        try:
            from sentinel_omega.core.sombra import senal_padre_meta
            try:
                conn_s = self._get_repo()._conn
            except Exception:  # noqa: BLE001 — sin base, peso 0
                conn_s = None
            opinion = senal_padre_meta(
                rasgos, getattr(self, "_sombra_callados", set()), conn_s)
        except Exception as e:  # noqa: BLE001 — la sombra no tumba el ciclo
            logger.debug("padre_meta: sombra no utilizable (%s)", e)
            return
        finally:
            self._sombra_rasgos = None
        if opinion is None:
            return
        if not isinstance(getattr(consensus, "metadata", None), dict):
            consensus.metadata = {}
        peso = float(opinion.get("sombra_peso") or 0.0)
        if peso > 0:
            conf_meta = float(opinion["sombra_conf"]) * peso
            if getattr(consensus, "veto_active", False):
                opinion["sombra_gano"] = "veto"
            elif conf_meta >= float(consensus.confidence or 0.0):
                opinion["consenso_senal"] = consensus.final_signal.value
                opinion["consenso_conf"] = round(float(consensus.confidence or 0.0), 4)
                consensus.final_signal = SignalType(str(opinion["sombra_senal"]).lower())
                consensus.confidence = round(conf_meta, 4)
                opinion["sombra_gano"] = "meta"
                logger.info("padre_meta: MANDA el meta %s (%.2f × peso %.3f) sobre "
                            "el consenso %s (%.2f)", opinion["sombra_senal"],
                            opinion["sombra_conf"], peso, opinion["consenso_senal"],
                            opinion["consenso_conf"])
            else:
                opinion["sombra_gano"] = "consenso"
        consensus.metadata["sombra_padre"] = opinion
        logger.info("padre_meta (sombra): %s %.2f con hijos %s",
                    opinion["sombra_senal"], opinion["sombra_conf"],
                    ",".join(opinion["sombra_hijos"]))

    def _rasgos_del_ciclo(self) -> Dict[str, float]:
        """Los rasgos con los nombres canónicos, desde la misma función que
        alimenta al Juez: si el modelo se entrena con esos nombres, tiene que
        inferir con esos nombres."""
        from sentinel_omega.launcher import _build_live_features
        # La conexión es para los rasgos que viven en tablas (rayos X,
        # tendencias). Se abre en SOLO LECTURA: el ciclo no escribe desde aquí.
        conn = None
        try:
            import sqlite3
            from sentinel_omega.config.sentinel_config import load_config
            cfg = load_config()
            ruta = (Path(__file__).resolve().parents[2]
                    / cfg.databases.geodynamic_db)
            conn = sqlite3.connect(f"file:{ruta}?mode=ro", uri=True, timeout=5)
        except Exception as e:  # noqa: BLE001 — sin conexión, esos rasgos faltan
            logger.debug("rasgos de tabla no disponibles: %s", e)
        try:
            rasgos = _build_live_features(self, conn) or {}
        finally:
            if conn is not None:
                conn.close()
        # Un NaN no es un rasgo medido. `_build_live_features` deja pasar los
        # acoplamientos de delta como NaN (`delta_cross_coupling`,
        # `delta_schumann_coupling`: 44/44 ciclos el 2026-09-27); aquí se
        # quitan para que ningún consumidor del runner los lea como dato.
        return {k: v for k, v in rasgos.items() if _es_finito_o_no_numerico(v)}

    def _datos_omega(self, alfa1_data: Optional[Dict],
                     beta1_data: Optional[Dict]) -> Dict:
        """Lo que ve omega: la telemetría cruda de alfa1 MÁS los rasgos
        canónicos del ciclo (`bz_mean`, `kp_max`, `viento_avg`, `fase_lunar`,
        `es_sicigia`, `schumann_*`…), los mismos que usa `_aplicar_modelos` y
        que guarda el Juez.

        Hasta el 2026-09-27 omega recibía solo `alfa1_data` --- un DataFrame y
        ningún escalar --- y escribía «Bz=sin dato; Kp=sin dato» con el ciclo
        trayendo Bz −0,93 y Kp 1. Tampoco se piden ya `schumann_mean` ni
        `schumann_std` a beta1: beta1 nunca los produce (esos dos vienen, si
        hay lectura, en los rasgos del ciclo).
        """
        omega_data = dict(alfa1_data or {})
        try:
            omega_data.update(self._rasgos_del_ciclo())
        except Exception as e:  # noqa: BLE001 — omega sigue con lo crudo
            logger.debug("omega sin rasgos del ciclo: %s", e)
        omega_data["schumann_hz"] = valor_medido(
            beta1_data or {}, "schumann_frequency", "schumann_hz")

        # ── El Kp RECIENTE, para el umbral de tormenta de su regla ──────────
        #
        # Medido el 2026-10-08: la regla de omega decía `WATCH` en 27 de 27
        # ciclos con confianza 0,4900 EXACTA --- o sea `stress = 0.35`, que solo
        # sale de una condición. Era `kp >= 6`, y el Kp que leía venía de
        # `CLAVES_KP_REGLA = ("kp_max", ...)`: **el máximo de la ventana de
        # 336 h**, que valía 6.0 porque hubo una tormenta en las dos semanas
        # anteriores. El Kp real de esas horas era 0,2-2,0.
        #
        # O sea: un umbral de tormenta instantánea aplicado al máximo de
        # catorce días dice «hay tormenta» mientras la hubo alguna vez en la
        # quincena. Y no se quedaba en omega --- en el `FAMILY_MAP` del Padre
        # omega es su PROPIA familia, así que ese watch permanente mantenía una
        # familia activa sola y dejaba al consenso a un solo watch de su rama
        # de alarma (`active_families >= 2 and (alertas >= 1 or watches >= 2)`).
        #
        # La ironía: el arreglo del 2026-09-27 ---que omega dejara de escribir
        # «Kp=sin dato» teniendo el ciclo Kp 1--- fue el que le metió los
        # agregados de ventana, porque añadió los rasgos canónicos enteros.
        #
        # Se le pasa el Kp reciente con nombre PROPIO e inequívoco, y es la
        # MISMA cantidad con la que se calcula el Fantasma (media de los
        # últimos 2 bloques GFZ = 6 h; antes, media de la serie viva de Kp
        # NOAA ~6 h a 1 min), para que las dos ramas no midan cosas
        # distintas. Sin serie va None: la regla nombra la ausencia
        # en vez de caer al máximo de la ventana, que es lo que la rompió.
        kp_reciente = None
        serie_kp = (beta1_data or {}).get("kp_series")
        if serie_kp is not None and len(serie_kp) > 0:
            import numpy as _np
            v = _np.asarray(serie_kp, dtype=float)
            v = v[_np.isfinite(v)]
            if v.size:
                kp_reciente = float(v[-2:].mean())
        omega_data["kp_reciente"] = kp_reciente
        return omega_data

    @staticmethod
    def _datos_loki(alfa1_data: Optional[Dict], beta1_data: Optional[Dict],
                    delta_data: Optional[Dict]) -> Dict:
        """Entradas de Loki con los nombres que Loki lee, y None donde no hay
        lectura.

        Antes: Bz 0.0 si faltaba, viento 400, Schumann 7,83 (de una clave
        `schumann_mean` que beta1 nunca produce, así que era SIEMPRE 7,83), VIX
        20 y LOD 0.0. Valores inventados que la regla trataba como medidos.
        """
        import numpy as np

        def _ultimo_real(df, col):
            if df is None or col not in getattr(df, "columns", []):
                return None
            serie = pd.to_numeric(df[col], errors="coerce").to_numpy(dtype=float)
            serie = serie[np.isfinite(serie)]
            return float(serie[-1]) if serie.size else None

        omni = (alfa1_data or {}).get("omni_dataframe")
        lod_ms = None
        serie_lod = (beta1_data or {}).get("lod_ms")
        if serie_lod is not None and len(serie_lod) > 0:
            v = np.asarray(serie_lod, dtype=float)
            v = v[np.isfinite(v)]
            lod_ms = float(v[-1]) if v.size else None
        return {
            "bz_gsm": _ultimo_real(omni, "bz_gsm"),
            "solar_wind": _ultimo_real(omni, "plasma_speed"),
            # La potencia de Schumann (% de actividad), solo si hubo lectura.
            "schumann_activity": valor_medido(beta1_data or {}, "schumann_activity"),
            "vix": valor_medido(delta_data or {}, "vix"),
            "lod_ms": lod_ms,
        }

    def _estado_resonancia(self) -> Optional[Dict]:
        """Delegado del runner a la función de módulo (misma regla, un
        solo sitio; la API del tablero la comparte)."""
        try:
            repo = self._get_repo()
        except Exception as e:
            logger.warning(f"resonancia_rotacion: sin repo ({e}); Loki sin estado")
            return None
        return estado_resonancia(repo._execute)

    def _persistir_operativa(
        self, alfa1_data: Dict, beta1_data: Dict, atencion_data: Optional[Dict]
    ) -> Dict[str, str]:
        """Frontera ÚNICA de persistencia del ciclo (ítem 1, 2026-10-20 —
        Cosmic Python, Unit of Work adaptado a SQLite de escritor único).

        El bug del 10-19: el NameError de `_persist_xray_trends` vivió dos
        días escondido en un `except` "non-blocking" de cuatro silencios
        independientes. La frontera NO vuelve transaccional lo que no puede
        serlo (SQLite con un solo escritor y ciclos de 5 min: una tx larga
        pelearía el candado) — lo que hace es IMPOSIBLE el silencio:

        - UNA línea estructurada por ciclo con el destino de cada ítem
          (ok / <error corto>), siempre al mismo nivel de log.
        - Un ítem caído degrada el ciclo, no lo tumba (fail-soft se
          conserva: el sistema sigue midiendo lo demás).
        - TODOS caídos = ERROR + CONSENSO_PERSIST_TOTAL_FAIL (señal apta
          para el vigilante, no un warning que nadie relee).
        """
        tareas = (
            ("sismos", lambda: self._persist_sismos(beta1_data)),
            ("clima", lambda: self._persist_clima(alfa1_data)),
            ("goes_trends", lambda: self._persist_xray_trends(atencion_data)),
        )
        resultados: Dict[str, str] = {}
        for nombre, fn in tareas:
            try:
                fn()
                resultados[nombre] = "ok"
            except Exception as exc:  # noqa: BLE001 — la frontera es el punto
                # de captura DELIBERADO; lo que importa es que se VEA.
                resultados[nombre] = f"{type(exc).__name__}: {str(exc)[:120]}"
        caidos = [n for n, r in resultados.items() if r != "ok"]
        if caidos:
            if len(caidos) == len(tareas):
                logger.error(
                    "CONSENSO_PERSIST_TOTAL_FAIL ciclo completo: %s", resultados
                )
            else:
                logger.warning(
                    "Ciclo persistido PARCIAL: %s", resultados
                )
        else:
            logger.info("Ciclo persistido OK: %s", resultados)
        return resultados

    def run(self, financial_data: Optional[Dict] = None) -> ConsensusResult:
        logger.info("=== Sentinel Omega Cycle ===")
        # Corrección 2026-12-19: tiempos por etapa del ciclo. Cada etapa
        # de red/DB va en hilo con timeout (_etapa); el resumen se
        # registra al cerrar el ciclo para identificar la etapa lenta
        # sin adivinar (bucle CYCLE TIMEOUT del 2026-12-18).
        tiempos: Dict[str, Optional[float]] = {}
        self._tiempos_ciclo = tiempos

        self._bind_locf()

        # T-4 (2026-11-10): fail-soft simetrico — un fetch que revienta
        # no aborta el ciclo entero. Corrección 2026-12-19: tampoco uno
        # que se cuelga; cada fetch tiene timeout propio de 45 s.
        alfa1_data = _etapa("fetch_alfa1", self.pipeline.fetch_alfa1_data,
                            45, {}, tiempos)
        beta1_data = _etapa("fetch_beta1", self.pipeline.fetch_beta1_data,
                            45, {}, tiempos)
        beta2_data = _etapa("fetch_beta2", self.pipeline.fetch_beta2_data,
                            45, {}, tiempos)
        delta_data = _etapa("fetch_delta", self.pipeline.fetch_delta_data,
                            45, {}, tiempos)

        # GOES X-ray + Google Trends (2026-10-18: el bot Júpiter está
        # RETIRADO; el fetch — ahora `fetch_space_weather_attention()` —
        # y la persistencia SIGUEN porque alimentan la memoria de alfa2
        # (xray_*) y delta (trends_mean) vía tbl_xray_vivo / tbl_trends_vivo).
        atencion_data: Optional[Dict] = _etapa(
            "fetch_atencion", self.pipeline.fetch_space_weather_attention,
            45, None, tiempos)

        # Frontera única de persistencia (antes: cuatro try/except dispersos,
        # cada uno con su propio formato de silencio).
        _etapa("persistir_operativa",
               lambda: self._persistir_operativa(alfa1_data, beta1_data,
                                                 atencion_data),
               45, None, tiempos)

        _t0 = time.monotonic()
        risk = self._compute_precursor_risk(alfa1_data, beta1_data, beta2_data)
        tiempos["riesgo"] = round(time.monotonic() - _t0, 2)
        logger.info("ETAPA riesgo %.2fs", tiempos["riesgo"])

        hurricane_data = _etapa("huracanes", self._fetch_hurricane_data,
                                30, {"status": "unavailable"}, tiempos)
        rayos_data = _etapa("rayos_glm", self._rayos_glm,
                            30, None, tiempos)
        # D-01 (bloque B): fail-soft — el scanner es el único paso del
        # ciclo sin try/except (todos los fetch de arriba lo tienen). Si
        # scan revienta (p. ej. el TypeError del clon: detect_silent_trigger
        # sin sample_hours), el ciclo entero moría y ni los agentes ni el
        # muro corrían. En vivo el detector SÍ acepta sample_hours
        # (core/precursor/precursor_types.py:233) y el journal lleva 0
        # TypeError — el endurecimiento es preventivo, no un fix de un
        # error vivo. Sin detecciones el muro evalúa 0 paredes activas.
        detections = _etapa(
            "scanner",
            lambda: self.scanner.scan(
                alfa1_data, beta1_data, beta2_data,
                hurricane_data=hurricane_data,
                financial_data=delta_data,
                risk=risk,
                rayos_data=rayos_data,
            ),
            45, [], tiempos)
        self.last_detections = detections

        muro_default = self.last_muro or MuroResult(
            timestamp=time.time(), walls_active=0, total_walls=4,
            correlation_score=0.0, muro_breach=False)
        muro_result = _etapa("muro", lambda: self.muro.evaluate(detections),
                             30, muro_default, tiempos)
        self.last_muro = muro_result

        self.alfa1.ingest(alfa1_data)
        self.beta1.ingest(beta1_data)
        # Cable figura beta1 -> beta2 (item 23): beta1 se analiza
        # PRIMERO y su figura + el catalogo de patrones entran a beta2
        # antes de su ingest. El orden de `signals` no cambia.
        beta1_signal = self.beta1.analyze()
        beta2_data = self._preparar_beta2(beta1_signal, beta2_data)
        self.beta2.ingest(beta2_data)
        self.delta.ingest(delta_data)

        signals: List[AgentSignal] = [
            self.alfa1.analyze(),
            beta1_signal,
            self.beta2.analyze(),
            self.delta.analyze(),
        ]

        # GOES X-ray: ya se trajo al ARRIBA (fetch + persistencia en la
        # frontera `_persistir_operativa`, ítem 1). Aquí solo se entrega a
        # alfa2 — el bot satelital decide con la señal solar (decisión del
        # operador, 2026-10-18).
        if self._enable_satellite and self.alfa2:
            try:
                # Cobertura GLOBAL por rotación (2026-10-02). Antes se pedían
                # tres cajas mexicanas fijas mientras el Juez calificaba a
                # alfa2 contra el catálogo mundial. Pedir los 50 nodos de la
                # malla cada ciclo es imposible --- medido, ~20 s por zona:
                # 1.000 s para un ciclo de 190 ---, así que cada vuelta mide
                # las tres MÁS ANTIGUAS y los rasgos se agregan sobre la última
                # lectura de todas. Barrido completo en ~17 ciclos, menos de
                # una hora, al mismo coste por ciclo que antes.
                from sentinel_omega.core.alfa2_zonas import (
                    guardar_cobertura, zonas_a_medir,
                )
                try:
                    conn_z = self._get_repo()._conn
                except Exception:  # noqa: BLE001 — sin base, zonas por defecto
                    conn_z = None
                zonas = zonas_a_medir(conn_z)
                logger.info("Alfa-2: midiendo %d zonas de la rotación: %s",
                            len(zonas), ", ".join(zonas))
                # EODAG/ESA Sentinel puede colgarse sin timeout; acotar a 180s
                # (múltiples búsquedas S1/S2/FRP por zona × 3 zonas = 6-9 llamadas API secuenciales,
                # cada una 15-20s → total típico 90-180s). Usar thread-based timeout
                # para evitar conflicto SIGALRM con launcher.
                import threading
                alfa2_exception = []
                alfa2_result = {}

                def _alfa2_fetch():
                    try:
                        alfa2_result['data'] = self.pipeline.fetch_alfa2_data(zones=zonas)
                    except Exception as e:
                        alfa2_exception.append(e)

                alfa2_thread = threading.Thread(target=_alfa2_fetch, daemon=True)
                alfa2_thread.start()
                alfa2_thread.join(timeout=180)

                if alfa2_thread.is_alive():
                    logger.warning("Alfa-2 timeout (180s) — eodag colgado, continuando sin datos satelitales")
                    alfa2_data = {}
                elif alfa2_exception:
                    raise alfa2_exception[0]
                else:
                    alfa2_data = alfa2_result.get('data', {})
                # El X-ray de GOES viaja con alfa2 (decisión del operador,
                # 2026-10-18): el bot satelital decide con la señal satelital.
                if isinstance(alfa2_data, dict) and atencion_data:
                    alfa2_data["xray_df"] = atencion_data.get("xray_df")
                if conn_z is not None:
                    from sentinel_omega.infrastructure.api.esa_sentinel import (
                        get_seismic_zone_bboxes,
                    )
                    cajas = get_seismic_zone_bboxes()
                    for zona, cov in (alfa2_data.get("zone_coverages") or {}).items():
                        b = cajas.get(zona)
                        guardar_cobertura(
                            conn_z, zona, cov,
                            lat=(b[1] + b[3]) / 2 if b else None,
                            lon=(b[0] + b[2]) / 2 if b else None)
                self.alfa2.ingest(alfa2_data)
                signals.append(self.alfa2.analyze())
                self._last_alfa2_data = alfa2_data
            except Exception as e:
                logger.warning(f"Satellite layer failed (non-blocking): {e}")
                self._last_alfa2_data = None
        else:
            self._last_alfa2_data = None

        # Omega: telemetría espacial + pregunta a Beta-1
        try:
            beta1_sig = next(
                (s for s in signals if getattr(s, "agent_name", "") == "beta1"),
                None,
            )
            omega_data = self._datos_omega(alfa1_data, beta1_data)
            self.omega.ingest(omega_data)
            self.omega.set_beta_context(beta1_sig)
            signals.append(self.omega.analyze())
        except Exception as e:
            logger.warning(f"Omega layer failed (non-blocking): {e}")

        # Loki (Act 3): Resonancia del Ciclo Mayor (rediseñado 2026-10-12)
        try:
            # Sin valores por defecto: lo que falta llega como None y Loki
            # emite NO_SIGNAL si le faltan sus entradas clave.
            loki_data = self._datos_loki(alfa1_data, beta1_data, delta_data)
            # La resonancia del ciclo mayor (tormenta Kp>=5 hace 26-29 d,
            # rotación de Carrington) se mide contra la tabla horaria: el
            # antecedente ES histórico, no live. Sin dato → None y Loki no
            # decide sobre ella (regla 7).
            loki_data["resonancia_rotacion"] = self._estado_resonancia()
            self.loki.ingest(loki_data)
            signals.append(self.loki.analyze())
            logger.info(f"Loki signal: {signals[-1].signal_type.value} (conf={signals[-1].confidence:.2f})")
        except Exception as e:
            logger.warning(f"Loki layer failed (non-blocking): {e}")

        # ── Cada experto opina con SU modelo ──────────────────────────
        # Hasta el 2026-09-26 solo alfa1 y omega inferían con ONNX: se
        # entrenaban OCHO modelos y seis no se usaban. Y eso deformaba la
        # disciplina --- lo vio el operador: el que no alarma no puede ser
        # castigado por alarmar, así que el Juez hundía al que participa
        # (alfa1: 669 alarmas, peso 0.300) y dejaba en el techo a los que
        # callan (loki, delta, alfa2: 0 alarmas, 0 castigos, peso 1.000, y los
        # 37 eventos del periodo perdidos).
        #
        # La arquitectura es de expertos: cada bot en su dominio, con su modelo
        # y su memoria, y el Padre buscando patrones entre patrones. Un experto
        # que no opina no aporta, y tampoco se puede corregir.
        self._aplicar_modelos(signals)

        try:
            consensus = self.padre.evaluate_consensus(signals)
        except Exception as e:
            # T-4 (2026-11-10): el consenso no puede tumbar el ciclo — el
            # Padre ya devuelve este mismo NO_SIGNAL cuando no hay senales.
            logger.warning(f"Padre consensus failed (non-blocking): {e}")
            consensus = ConsensusResult(
                consensus_reached=False,
                final_signal=SignalType.NO_SIGNAL,
                confidence=0.0,
                agent_signals=signals,
                veto_active=True,
                veto_reason=f"evaluate_consensus failed: {type(e).__name__}",
            )
        consensus.precursor_risk = risk
        consensus.precursor_detections = detections
        # Exponer señales por bot para registrar_prediccion en launcher
        consensus.agent_signals = signals
        self._sombra_padre(consensus)

        logger.info(
            f"Consensus: {consensus.final_signal.value} "
            f"(reached={consensus.consensus_reached}, conf={consensus.confidence:.2f}, "
            f"fantasma={risk.fantasma:.2f}, precursors={len(detections)}, "
            f"muro={muro_result.walls_active}/{muro_result.total_walls})"
        )
        logger.info("TIEMPOS CICLO %s", tiempos)
        return consensus