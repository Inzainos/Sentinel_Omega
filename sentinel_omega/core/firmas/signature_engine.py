"""
Signature Engine — extracts, stores, promotes, and matches firmas.

Protocol (from sentinel_omega.docx):
  - A firma captures the pre-event window (default 14 days at 1H resolution)
    of all measured variables, plus a near sub-window (72h) for short-lead
    precursors.
  - New firmas are catalogued WITHOUT punishment. Promotion by recurrence:
      1 sighting  -> nueva
      2 sightings -> observada
      3-4         -> recurrente
      >= 5        -> consolidada  (enforceable knowledge)
  - In operation, bots compare the live state against consolidated firmas;
    a high-similarity match means "this looks like what preceded event X".
  - ZERO synthetic data: features are computed only from non-NULL backcast
    rows; missing variables simply stay absent from the vector.

Reconstrucción de TBL_FIRMAS (nota P2, 2026-11-10, medida en vivo con
sqlite3 mode=ro sobre SENTINEL_OMEGA_PRO.db):
  - consolidada 2,645 · nueva 1,361 · observada 668 · recurrente 872
    (total 5,546). La auditoría cita 23,274 consolidadas al 2026-10-18:
    ese era el conteo ANTES de la poda/discriminación que dejó 2,645.
  - Exigibles (verificación parte 2, 2026-11-10): 1,049 con flag /
    1,137 con lift>=2.0 — NO 1,277 (ese número no se reproduce).
  - Existe TBL_FIRMAS_pre_discriminacion_20261008_050214 (respaldo de la
    poda, no tocar — decisión D7). La reconstrucción exacta (qué filtro
    dejó 23,274 -> 2,645) sigue SIN verificar: no se reconstruyó aquí.
"""

import json
import logging
import sqlite3
import time
from functools import lru_cache
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from sentinel_omega.core.errores_sql import falta_esquema
from sentinel_omega.core.firmas import bandas as _bandas
from sentinel_omega.core.sismicidad import MAG_GRANDE, rasgos_por_tamano

logger = logging.getLogger(__name__)

# Fixed feature order — every firma vector uses these keys.
FEATURE_KEYS = [
    "bz_mean", "bz_min", "bz_deriv_std",
    "viento_avg", "viento_max",
    "kp_mean", "kp_max",
    # `proton_max` es el FLUJO >10 MeV, y está muerto en los dos lados: OMNI2
    # publica sus columnas 42-47 todas en centinela y NOAA solo sirve 6 h, así
    # que la tabla lo tiene en 178 de 286.932 horas (0,062 %). Se conserva
    # porque el ciclo vivo SÍ lo mide y la historia se acumula desde el
    # 2026-09-24; no está en el vector de ningún modelo.
    "proton_max",
    # DENSIDAD de protones — otra magnitud, y ésta sí tiene treinta años.
    # OMNI2 col 23: 97,7 % de cobertura, mediana 5,70 n/cc, cero negativos
    # (medido contra omni2_2024.dat el 2026-10-02). En vivo la baja
    # `fetch_solar_wind()` y llega hasta `omni_dataframe`; lo único que faltaba
    # era leerla. Ocupa las dos posiciones que el flujo repetía como relleno en
    # el vector de alfa1, así que entra sin cambiar dimensiones.
    "densidad_prot_mean", "densidad_prot_max",
    "schumann_mean", "schumann_std",
    "sismo_count_win", "sismo_max_mag_win",
    # Agregados de la ventana previa. No son el sismo que se predice.
    # Ausente = NULL. Un 0 medido se queda 0. El vector ONNX no las lleva.
    "sismo_depth_mean_win",
    "sismo_corteza_win", "sismo_profundo_win",
    "sismo_mag_mw_win", "sismo_mag_otro_win",
    "sismo_eq_win", "sismo_otro_tipo_win",
    "sismo_tsunami_win", "sismo_alert_max_win",
    "sismo_mmi_max_win", "sismo_cdi_max_win",
    "sismo_felt_sum_win", "sismo_sig_max_win",
    "fase_lunar", "es_sicigia", "lod", "vix",
    "btc_volatilidad", "btc_vol_max", "btc_ret_win", "btc_vol_72h",
    "so2_kt_win", "erupciones_win", "so2_kt_90d", "erupciones_90d",
    # near sub-window (last 72h before the event)
    "bz_mean_72h", "kp_max_72h", "sismo_count_72h",
    # alfa2: cobertura satelital ESA Sentinel (live-only, acumulado desde ciclos)
    "satellite_coverage_score", "satellite_thermal_anomalies", "satellite_clear_passes",
    # La CUARTA señal de alfa2 (2026-10-02, decisión del operador: «vota y
    # avisa»). Con tres rasgos nunca llegaba a `MIN_DIMENSIONES_COMPARABLES`
    # (4), así que no formaba firmas, no recibía peso y el tablero lo rotulaba
    # notificador. Todo colgaba de ese 3 < 4.
    #
    # Se eligió `revisit_days` MIDIENDO, no por conveniencia. Sobre las 3.231
    # filas de `tbl_cobertura_satelital_historico` (70 días reales):
    #
    #   revisit_days      153 valores distintos, 100 % de cobertura
    #                     p10 0,32 · p50 0,51 · p75 0,72 · p90 0,86 · max 1,68 d
    #   coverage_score    136 distintos
    #   total_passes       54 distintos
    #   clear_passes       31 distintos
    #
    # Y no es redundante con el puntaje aunque el puntaje lo use: su término es
    # `max(0, 1 - revisita/12) * 0,3`, con un tope de 12 DÍAS mientras la
    # realidad vive entre 0 y 1,7. Medido: el término solo se mueve de 0,2580 a
    # 0,3000 en todo el rango real --- el puntaje aplana el 98,6 % de esta
    # información. Darla cruda expone varianza que el agregado tira.
    "satellite_revisita_dias",
    # delta_enriched: acoplamiento geofísico-financiero (live-only, desde tbl_delta_cross)
    "delta_cross_coupling", "delta_geo_coupling", "delta_schumann_coupling",
    # rayos X GOES (alfa2 desde 2026-10-18) + tendencias (delta desde
    # 2026-10-18) — eran de jupiter. Antes se bajaban cada ciclo y se
    # descartaban sin tabla ni escritor, así que no había de dónde formar su
    # vector. Ahora se persisten en tbl_xray_vivo / tbl_trends_vivo y se
    # acumulan desde el ciclo operativo.
    "xray_mean", "xray_max", "trends_mean",
    # beta2: marea terrestre por efemérides (2026-09-27).
    #
    # Entran aquí porque faltar de esta lista las hacía IMPOSIBLES de aprender:
    # el vector ONNX de beta2 las pide desde el 2026-09-26, pero el filtro
    # `{k: v for ... if k in FEATURE_KEYS}` las descartaba en silencio, así que
    # valían 0 en las 806 firmas de beta2 y un valor real en la mitad viva.
    # `P(alarma | marea=0)` medida: 99,8 %. El modelo no aprendía la marea:
    # aprendía de qué tabla venía la fila (`tests/test_fuga_de_procedencia.py`).
    #
    # El lado vivo las calcula en `models/rasgos_juez._marea` con
    # `marea_ventana(momento, horas=24)`; la firma usa la MISMA llamada con el
    # ts de su ventana, así que las dos mitades hablan de lo mismo.
    "marea_total", "marea_luna", "marea_sol", "marea_sicigia",
    "marea_dist_luna", "marea_rango_24h", "marea_max_24h", "marea_deriv",
]

# Dimensiones compartidas mínimas para que dos firmas puedan compararse.
# Por DEBAJO de esto, similitud() devuelve 0.0 --- un vector no se reconoce
# ni a sí mismo. Es el suelo REAL de todo el sistema de firmas: un bot que
# registre con menos features crea firmas singleton que jamás emparejarán,
# acumulando memoria que el Juez no puede usar.
#
# `MIN_FEATURES_POR_BOT` (entrenamiento.py) debe respetarlo. Durante meses no
# lo hizo: permitía registrar con 2 o 3, y Júpiter llegó a 44.830 firmas
# TODAS vistas una sola vez, recurrencia máxima 1.
MIN_DIMENSIONES_COMPARABLES = 4

VENTANA_HORAS = 336  # 14 days
SUBVENTANA_HORAS = 72

SIMILARITY_MATCH = 0.85     # same firma family
# Umbral operativo de «se parece». **0,75 desde el 2026-10-09**, calibrado
# (regla dura 8) --- el 0,80 anterior nunca se midió y estaba PASADO el óptimo.
#
# `similitud` es `1 - media|Δz|/2`, un PROMEDIO, así que al crecer las
# dimensiones se concentra y un corte fijo captura una cola que se desvanece.
# Barrido sobre 250 ventanas de evento y 250 de calma, eligiendo por LIFT
# (`deploy/calibrar_umbral_similitud.py`):
#
#     bot     dims   0,80 (antes)        0,75 (ahora)
#     padre     47   pe 0,0049  1,52x    pe 0,0424  2,61x
#     beta1     23   pe 0,0454  3,82x    pe 0,1248  5,01x
#     alfa1     11   pe 0,1660  1,02x    pe 0,3859  1,02x
#
# A 0,85 y 0,90 el lift se derrumba para todos: 0,80 ya estaba en la cola mala.
# Y no es un número ajustado a mano --- 0,75 cae justo por ENCIMA del p95 de la
# distribución de calma de los bots que tienen señal (padre 0,710, beta1 0,691)
# y por DEBAJO del de alfa1 (0,840), que es precisamente por qué alfa1 no
# discrimina a ningún umbral.
#
# Mover este número toca NUEVE consumidores: la discriminación (`exigible`), el
# sesgo de aprendizaje, el lag (`_lag_detectado`), las fases de entrenamiento y
# `match_estado_actual`, que es el aviso en vivo. Volver a medir antes de
# tocarlo.
SIMILARITY_ALERT = 0.75

# ─── Bandas de similitud por bot (A.13, 2026-12-05) ───────────────────────
#
# Calibración `deploy/calibrar_umbral_similitud.py` contra la tabla
# reconstruida el 2026-12-05 (46,657 firmas; 250 ventanas de evento + 250
# de calma, SEMILLA=23; 120 firmas consolidadas por bot, orden determinista
# por hash). Criterio: umbral de la rejilla (0.55-0.90) con mayor lift y
# pe >= 1%. Resultados en `deploy/umbrales_por_bot.json`.
#
#     bot      dims  umbral  lift    pe      pc
#     padre     48    0.75   2.38x  0.037   0.013
#     beta1     21    0.70   3.73x  0.230   0.059
#     beta2     12    0.70   1.14x  0.177   0.155  (curva plana)
#     omega      9    0.80   1.03x  0.136   0.132  (curva plana)
#     alfa1     11    0.75   1.01x  0.343   0.339  (curva plana)
#     loki       8    0.65   1.09x  0.420   0.384  (curva casi plana)
#     delta      7    0.60   1.29x  0.212   0.163  (el argmax 0.85/1.30x
#                                                descansa en pe=1.2%,
#                                                ~3 ventanas: se toma
#                                                0.60, mismo lift con
#                                                17x más emparejamientos)
#     alfa2      6     —      —      <0.01   <0.01  (sin banda medible:
#                                                pe < 1% en toda la
#                                                rejilla; cae al global)
#
# `SIMILARITY_ALERT` (0.75) queda como fallback para bots sin banda medida
# y para las llamadas sin bot (el aviso en vivo, `launcher.py:1489`).
SIMILARITY_ALERT_POR_BOT: Dict[str, float] = {
    "padre": 0.75,
    # 0.70 -> 0.75 el 2026-12-15. A.13 juzgó cada firma por separado, pero el bot
    # reconoce si empareja CUALQUIERA de sus ~2.700 exigibles: con 0.70 alguna
    # emparejaba en el 70 % de la calma. En ventanas ajenas a la selección: 0.70
    # -> evento 0.925 / calma 0.695; 0.75 -> 0.822 / 0.217.
    "beta1": 0.75,
    "beta2": 0.70,
    "omega": 0.80,
    "alfa1": 0.75,
    "loki": 0.65,
    "delta": 0.60,
}


def umbral_para(bot: Optional[str]) -> float:
    """La banda de similitud de un bot, o el global si no tiene banda medida."""
    if bot is None:
        return SIMILARITY_ALERT
    return SIMILARITY_ALERT_POR_BOT.get(bot, SIMILARITY_ALERT)

# ─── Pesos de discriminación por rasgo (2026-10-07) ──────────────────────────
#
# Las tres funciones de similitud promediaban la penalización sobre TODAS las
# dimensiones comparables, con el mismo peso. Medido ese día, eso era el techo
# de todo el sistema:
#
#     similitud en EVENTO (mediana)   0,896-0,941
#     similitud en CALMA  (mediana)   0,877-0,965
#
# Idénticas. En `beta1` la calma puntuaba MÁS alto (0,965) que los eventos
# (0,927) teniendo declaradas 16 columnas sísmicas de nodo. La razón es la
# media: los rasgos que discriminan quedan diluidos entre los que son casi
# iguales en todo el planeta a cualquier hora (Kp, Schumann, fase lunar). Y
# como `diff` es relativa, dos valores del mismo orden de magnitud dan
# penalización ~0 y EMPUJAN la similitud hacia arriba. Así el umbral vigente de
# 0,80 quedaba por debajo del percentil 5 de la calma (0,903): disparaba
# siempre, y `recon_causal` salía 99,75 % sin aprender nada.
#
# Añadir columnas a una media no la hace discriminar. Lo que cambia la media es
# PONDERAR: cada rasgo pesa lo que separa evento de calma, medido ---
# `mantenimiento.medir_discriminacion_rasgos` lo calcula y lo guarda en
# `tbl_discriminacion_rasgos`. Un rasgo sin poder separador deja de poder subir
# la similitud.
#
# Mientras no haya pesos medidos se promedia como siempre: un peso inventado
# sería peor que la media honesta, y un checkout limpio no tiene la tabla.
_PESOS_DISCRIMINACION: Optional[np.ndarray] = None
TABLA_DISCRIMINACION = "tbl_discriminacion_rasgos"


def fijar_pesos_discriminacion(mapa: Optional[Dict[str, float]]) -> int:
    """Fija los pesos por NOMBRE de rasgo. `None` vuelve a la media uniforme.

    Devuelve cuántos rasgos quedaron con peso > 0. Alinea con `FEATURE_KEYS`,
    que es el orden de `_vector`: un rasgo que no esté en la lista se ignora, y
    uno de la lista que no venga en el mapa pesa 0 --- no se le inventa un peso.
    """
    global _PESOS_DISCRIMINACION
    if not mapa:
        _PESOS_DISCRIMINACION = None
        return 0
    w = np.array([float(mapa.get(k, 0.0) or 0.0) for k in FEATURE_KEYS],
                 dtype=float)
    w[~np.isfinite(w)] = 0.0
    w[w < 0.0] = 0.0
    if float(w.sum()) <= 1e-9:
        logger.warning(
            "pesos de discriminación todos en cero: se vuelve a la media "
            "uniforme en vez de dejar la similitud indefinida")
        _PESOS_DISCRIMINACION = None
        return 0
    _PESOS_DISCRIMINACION = w
    return int((w > 0.0).sum())


def cargar_pesos_discriminacion(conn) -> int:
    """Carga los pesos de `tbl_discriminacion_rasgos`, si la tabla existe.

    Sin tabla o sin filas no es un fallo --- es una base que todavía no los ha
    medido --- pero se dice, porque la alternativa (promediar en silencio) es
    justo lo que escondió el defecto durante meses.
    """
    try:
        filas = conn.execute(
            f"SELECT rasgo, poder FROM {TABLA_DISCRIMINACION}").fetchall()
    except Exception as exc:  # noqa: BLE001 — tabla ausente en base nueva
        logger.info("sin pesos de discriminación (%s): similitud por media "
                    "uniforme", exc)
        fijar_pesos_discriminacion(None)
        return 0
    n = fijar_pesos_discriminacion({r[0]: r[1] for r in filas})
    logger.info("pesos de discriminación cargados: %d rasgos con poder > 0 "
                "de %d en la tabla", n, len(filas))
    return n

# Cuántos avistamientos concretos se guardan por firma. Una firma que se
# repite 24,719 veces son 24,719 eventos CASI IDÉNTICOS (por eso matchean la
# misma firma) — guardarlos todos es puro bulto. Nos quedamos con una MUESTRA
# (los primeros N, que en entrenamiento cronológico son los más viejos → el
# min(ts) real se preserva) y el CONTEO fiel vive en `recurrencia`. Los tres
# lectores solo necesitan: min(ts) [orden=1], primeros 3 [lags], y una muestra
# para re-presentar [backtest] — todos cubiertos con N pequeño.
CAP_EVENTOS_MUESTRA = 10

ESTADO_POR_RECURRENCIA = [
    (5, "consolidada"),
    (3, "recurrente"),
    (2, "observada"),
    (1, "nueva"),
]


def _estado(recurrencia: int) -> str:
    for minimo, estado in ESTADO_POR_RECURRENCIA:
        if recurrencia >= minimo:
            return estado
    return "nueva"


def _stats(values: List[float]) -> Optional[Tuple[float, float, float, float]]:
    arr = np.array([v for v in values if v is not None], dtype=float)
    arr = arr[~np.isnan(arr)]
    if len(arr) == 0:
        return None
    return float(arr.mean()), float(arr.min()), float(arr.max()), float(arr.std())


class _CatalogoVacio(Exception):
    """El catálogo de desgasificación existe pero no tiene filas."""


def _tiene_columna(conn, tabla: str, columna: str) -> bool:
    """¿Existe la columna? Los esquemas antiguos pueden no tenerla."""
    return any(r[1] == columna for r in conn.execute(f"PRAGMA table_info({tabla})"))



_MAG_MOMENTO = ("mw", "mww", "mwc", "mwr", "mwb", "mwp")
_ALERTA_NIVEL = {"green": 1.0, "yellow": 2.0, "orange": 3.0, "red": 4.0}
_COLS_SISMOS_VENTANA = (
    "depth_km", "segmento", "mag_type", "event_type",
    "tsunami", "alert", "mmi", "cdi", "felt", "sig",
)


def _sismos_de_ventana(conn, ts_evento: str, id_nodo: int) -> Dict[str, float]:
    """Agregados de los sismos grandes (M≥4.5) de la ventana, anteriores al evento.

    El sismo que se predice no entra: el corte es time_utc < ts_evento, el
    mismo de sismo_count_win. Lo que no es earthquake no entra a depth,
    segmento, mag_type, tsunami, alert, mmi, cdi, felt ni sig. event_type
    sí se cuenta, para dejar fuera del resto lo que no sea earthquake.
    Los chicos tienen sus propios rasgos (`sismicidad.rasgos_por_tamano`).

    Si falta la medición, la clave no se escribe (NULL). Un 0 medido se
    queda 0. Estas claves no alargan el vector ONNX.
    """
    if not all(_tiene_columna(conn, "tbl_eventos_sismicos_fuente", c)
               for c in _COLS_SISMOS_VENTANA):
        return {}
    # Los que no son sismo se cuentan aparte, así que aquí solo se quitan los
    # repetidos: `filtro_validos` quitaría también los otros tipos.
    sin_repetidos = (
        "AND duplicado_de IS NULL "
        if _tiene_columna(conn, "tbl_eventos_sismicos_fuente", "duplicado_de")
        else "")
    filas = conn.execute(
        "SELECT depth_km, segmento, mag_type, event_type, tsunami, "
        "alert, mmi, cdi, felt, sig "
        "FROM tbl_eventos_sismicos_fuente "
        "WHERE id_nodo = ? AND time_utc < ? " + sin_repetidos +
        "AND mag >= ? "
        "AND time_utc >= datetime(?, ?)",
        (id_nodo, ts_evento, MAG_GRANDE, ts_evento, "-%d hours" % VENTANA_HORAS),
    ).fetchall()
    if not filas:
        return {}
    out: Dict[str, float] = {}
    tipos = [r[3] for r in filas if r[3]]
    if tipos:
        out["sismo_eq_win"] = float(sum(t == "earthquake" for t in tipos))
        out["sismo_otro_tipo_win"] = float(sum(t != "earthquake" for t in tipos))
    eq = [r for r in filas if r[3] == "earthquake"]
    if not eq:
        return out
    depths = [r[0] for r in eq if r[0] is not None]
    if depths:
        out["sismo_depth_mean_win"] = float(sum(depths) / len(depths))
    segs = [r[1] for r in eq if r[1] in ("corteza", "profundo")]
    if segs:
        out["sismo_corteza_win"] = float(sum(s == "corteza" for s in segs))
        out["sismo_profundo_win"] = float(sum(s == "profundo" for s in segs))
    mags = [str(r[2]).strip().lower() for r in eq if r[2] and str(r[2]).strip()]
    if mags:
        out["sismo_mag_mw_win"] = float(sum(m in _MAG_MOMENTO for m in mags))
        out["sismo_mag_otro_win"] = float(sum(m not in _MAG_MOMENTO for m in mags))
    tsun = [r[4] for r in eq if r[4] is not None]
    if tsun:
        out["sismo_tsunami_win"] = float(sum(tsun))
    niveles = []
    for r in eq:
        if not r[5]:
            continue
        nivel = _ALERTA_NIVEL.get(str(r[5]).strip().lower())
        if nivel is not None:
            niveles.append(nivel)
    if niveles:
        out["sismo_alert_max_win"] = float(max(niveles))
    for clave, idx, como in (
        ("sismo_mmi_max_win", 6, "max"),
        ("sismo_cdi_max_win", 7, "max"),
        ("sismo_felt_sum_win", 8, "sum"),
        ("sismo_sig_max_win", 9, "max"),
    ):
        vals = [r[idx] for r in eq if r[idx] is not None]
        if not vals:
            continue
        out[clave] = float(max(vals) if como == "max" else sum(vals))
    return out


def _rasgos_xray(conn: sqlite3.Connection, ts_evento: str) -> Dict[str, float]:
    """xray_mean / xray_max de la ventana (banda larga 0,1–0,8 nm).

    Hora por hora: el histórico CIENTÍFICO de NCEI (`tbl_xray_historico`,
    1995→) manda donde existe; el vivo solo cubre las horas que aquél aún no
    tiene. Así la firma deja de ir en NULL antes de 2026-09 y no hereda las
    horas subestimadas del vivo (bug de hora parcial, corregido 2026-12-14).
    Sin ninguna hora → dict vacío (rasgo ausente, nunca 0).
    """
    params = (ts_evento, ts_evento, f"-{VENTANA_HORAS} hours")
    filas: List[Tuple[Any, Any]] = []
    try:
        filas = conn.execute(
            "SELECT flux_max, flux_avg FROM tbl_xray_historico "
            "WHERE banda='0.1-0.8nm' "
            "AND timestamp_blk < ? AND timestamp_blk >= datetime(?, ?) "
            "UNION ALL "
            "SELECT v.flux_max, v.flux_avg FROM tbl_xray_vivo v "
            "WHERE v.banda='0.1-0.8nm' "
            "AND v.timestamp_blk < ? AND v.timestamp_blk >= datetime(?, ?) "
            "AND NOT EXISTS (SELECT 1 FROM tbl_xray_historico h "
            "                WHERE h.timestamp_blk = v.timestamp_blk)",
            params + params,
        ).fetchall()
    except sqlite3.OperationalError as e:
        if not falta_esquema(e):
            raise
        # Sin tabla histórica todavía: solo el vivo (comportamiento previo).
        try:
            filas = conn.execute(
                "SELECT flux_max, flux_avg FROM tbl_xray_vivo "
                "WHERE banda='0.1-0.8nm' "
                "AND timestamp_blk < ? AND timestamp_blk >= datetime(?, ?)",
                params,
            ).fetchall()
        except sqlite3.OperationalError as e:
            if not falta_esquema(e):
                raise
            return {}
    out: Dict[str, float] = {}
    picos = [r[0] for r in filas if r[0] is not None]
    medias = [r[1] for r in filas if r[1] is not None]
    if medias:
        out["xray_mean"] = float(np.mean(medias))
    if picos:
        out["xray_max"] = float(max(picos))
    return out


def extraer_features_ventana(
    conn: sqlite3.Connection,
    ts_evento: str,
    id_nodo: int,
) -> Optional[Dict[str, float]]:
    """Build the feature vector for the pre-event window ending at ts_evento.

    Reads the backcast tables (1H blocks). Returns None when the window has
    no space-weather coverage at all (nothing real to learn from).
    """
    # `densidad_protones` se añadió el 2026-10-02 y puede faltar en un esquema
    # viejo: se pide solo si existe, igual que el resto de las lecturas
    # defensivas de este módulo.
    hay_densidad = _tiene_columna(conn, "tbl_clima_espacial_raw",
                                  "densidad_protones")
    q_win = (
        "SELECT bz_promedio, bz_min, bz_derivada, viento_solar_avg, "
        "viento_solar_max, kp_promedio, kp_max, proton_flux_10mev"
        + (", densidad_protones " if hay_densidad else " ")
        + "FROM tbl_clima_espacial_raw "
        "WHERE timestamp_blk < ? AND timestamp_blk >= datetime(?, ?) "
        "ORDER BY timestamp_blk"
    )
    rows = conn.execute(
        q_win, (ts_evento, ts_evento, f"-{VENTANA_HORAS} hours")
    ).fetchall()
    if not rows:
        return None

    cols = list(zip(*rows))
    features: Dict[str, float] = {}

    bz = _stats(list(cols[0]))
    if bz:
        features["bz_mean"], features["bz_min"] = bz[0], bz[1]
    bz_deriv = _stats(list(cols[2]))
    if bz_deriv:
        features["bz_deriv_std"] = bz_deriv[3]
    viento = _stats(list(cols[3]))
    if viento:
        features["viento_avg"] = viento[0]
    viento_max = _stats(list(cols[4]))
    if viento_max:
        features["viento_max"] = viento_max[2]
    kp = _stats(list(cols[5]))
    if kp:
        features["kp_mean"] = kp[0]
    kp_max = _stats(list(cols[6]))
    if kp_max:
        features["kp_max"] = kp_max[2]
    protones = _stats(list(cols[7]))
    if protones:
        features["proton_max"] = protones[2]
    if hay_densidad and len(cols) > 8:
        # Media Y máximo: el nivel de densidad y su pico dicen cosas distintas
        # --- una corriente rápida comprime el plasma antes de llegar ---, y son
        # las dos posiciones que el flujo repetido ocupaba sin dato.
        densidad = _stats(list(cols[8]))
        if densidad:
            features["densidad_prot_mean"] = densidad[0]
            features["densidad_prot_max"] = densidad[2]

    if not features:
        return None

    # Schumann per-window (node 0 = observation node feed)
    sch_rows = conn.execute(
        "SELECT schumann_hz FROM tbl_enjambre_telemetria "
        "WHERE timestamp_blk < ? AND timestamp_blk >= datetime(?, ?)"
        # en_vivo=0 = valor congelado/arrastrado (Tomsk caído): no es medición.
        + (" AND COALESCE(en_vivo,1)=1"
           if _tiene_columna(conn, "tbl_enjambre_telemetria", "en_vivo") else ""),
        (ts_evento, ts_evento, f"-{VENTANA_HORAS} hours"),
    ).fetchall()
    sch = _stats([r[0] for r in sch_rows])
    if sch:
        features["schumann_mean"], features["schumann_std"] = sch[0], sch[3]

    # Seismic context at the same node: foreshocks / quiescence / swarm
    sis = conn.execute(
        "SELECT COALESCE(SUM(sismo_count),0), "
        "COALESCE(MAX(CASE WHEN sismo_max_mag >= ? THEN sismo_max_mag END),0) "
        "FROM tbl_historico_sismico_raw "
        "WHERE id_nodo = ? AND timestamp_blk < ? "
        "AND timestamp_blk >= datetime(?, ?)",
        (MAG_GRANDE, id_nodo, ts_evento, ts_evento, f"-{VENTANA_HORAS} hours"),
    ).fetchone()
    features["sismo_count_win"] = float(sis[0])
    features["sismo_max_mag_win"] = float(sis[1])
    features.update(_sismos_de_ventana(conn, ts_evento, id_nodo))

    features.update(rasgos_por_tamano(conn, ts_evento, id_nodo))

    # Lunar state at event time (tidal trigger context)
    luna = conn.execute(
        "SELECT fase_lunar_pct, es_sicigia, lod_ms FROM tbl_astronomia_cinematica "
        "WHERE timestamp_blk <= ? ORDER BY timestamp_blk DESC LIMIT 1",
        (ts_evento,),
    ).fetchone() if _tiene_columna(conn, "tbl_astronomia_cinematica", "lod_ms") else conn.execute(
        "SELECT fase_lunar_pct, es_sicigia, NULL FROM tbl_astronomia_cinematica "
        "WHERE timestamp_blk <= ? ORDER BY timestamp_blk DESC LIMIT 1",
        (ts_evento,),
    ).fetchone()
    if luna and luna[0] is not None:
        features["fase_lunar"] = float(luna[0])
        features["es_sicigia"] = float(luna[1] or 0)
    # LOD (exceso de duración del día, IERS) — feature de Loki. Rellenado
    # desde finals2000A.all; antes la columna era 0.0 en las 280.352 filas.
    if luna and luna[2] is not None:
        features["lod"] = float(luna[2])

    # Financial psyche (2014+) — Delta's domain: volatility pattern + net move
    btc = conn.execute(
        "SELECT volatilidad_24h, btc_precio_usd FROM tbl_psique_financiera "
        "WHERE timestamp_blk < ? AND timestamp_blk >= datetime(?, ?) "
        "AND volatilidad_24h IS NOT NULL "
        "ORDER BY timestamp_blk",
        (ts_evento, ts_evento, f"-{VENTANA_HORAS} hours"),
    ).fetchall()
    btc_stats = _stats([r[0] for r in btc])
    if btc_stats:
        features["btc_volatilidad"] = btc_stats[0]
        features["btc_vol_max"] = btc_stats[2]
        precios = [r[1] for r in btc if r[1] is not None]
        if len(precios) >= 2 and precios[0]:
            features["btc_ret_win"] = (precios[-1] - precios[0]) / precios[0] * 100
        btc72 = conn.execute(
            "SELECT AVG(volatilidad_24h) FROM tbl_psique_financiera "
            "WHERE timestamp_blk < ? AND timestamp_blk >= datetime(?, ?) "
            "AND volatilidad_24h IS NOT NULL",
            (ts_evento, ts_evento, f"-{SUBVENTANA_HORAS} hours"),
        ).fetchone()
        if btc72 and btc72[0] is not None:
            features["btc_vol_72h"] = float(btc72[0])

    # VIX medio de la ventana — feature de Loki. La columna estaba 100% NULL
    # hasta el backfill desde ^VIX (Yahoo, 1993+). Los días sin cotización
    # (fin de semana) no cuentan: se promedia solo lo medido.
    try:
        vix_win = conn.execute(
            "SELECT AVG(vix) FROM tbl_psique_financiera "
            "WHERE timestamp_blk < ? AND timestamp_blk >= datetime(?, ?) "
            "AND vix IS NOT NULL",
            (ts_evento, ts_evento, f"-{VENTANA_HORAS} hours"),
        ).fetchone()
        if vix_win and vix_win[0] is not None:
            features["vix"] = float(vix_win[0])
    except sqlite3.OperationalError as e:
        if not falta_esquema(e):
            raise
        # esquema sin la columna: la feature simplemente no se añade

    # H11 (2026-12-09): cobertura psique de la ventana, en días distintos
    # con datos — la métrica del marcado del hueco (2026-01-02 → 2026-11-14).
    # La tabla era diaria 2014–2025 y horaria desde el 14 nov 2026; una
    # ventana sana tiene 13–15 días en ambas épocas, en el hueco 0.
    # Clave de metadatos: NO está en FEATURE_KEYS, así que no entra al
    # vector (`_vector`) ni a las `sub` de los bots. Umbral calibrado en
    # `entrenamiento.py` (UMBRAL_DIAS_PSIQUE_H11 = 7, mitad de ventana).
    dias_psique = conn.execute(
        "SELECT COUNT(DISTINCT DATE(timestamp_blk)) "
        "FROM tbl_psique_financiera "
        "WHERE timestamp_blk < ? AND timestamp_blk >= datetime(?, ?)",
        (ts_evento, ts_evento, f"-{VENTANA_HORAS} hours"),
    ).fetchone()
    features["psique_dias_ventana"] = (
        int(dias_psique[0]) if dias_psique and dias_psique[0] is not None else 0
    )

    # Volcanic degassing (Beta-2's domain) — global planetary SO2 state.
    # 14-day window + 90-day charge context. Zero eruptions in the window is
    # a real signal ONLY when the catalog is actually loaded — an empty table
    # would otherwise mint garbage all-zero signatures.
    try:
        catalogo = conn.execute(
            "SELECT COUNT(*) FROM tbl_desgasificacion_raw"
        ).fetchone()
        if not catalogo or catalogo[0] == 0:
            raise _CatalogoVacio
        des = conn.execute(
            "SELECT COALESCE(SUM(so2_kt),0), COUNT(*) "
            "FROM tbl_desgasificacion_raw "
            "WHERE timestamp_blk < ? AND timestamp_blk >= datetime(?, ?)",
            (ts_evento, ts_evento, f"-{VENTANA_HORAS} hours"),
        ).fetchone()
        des90 = conn.execute(
            "SELECT COALESCE(SUM(so2_kt),0), COUNT(*) "
            "FROM tbl_desgasificacion_raw "
            "WHERE timestamp_blk < ? AND timestamp_blk >= datetime(?, '-90 days')",
            (ts_evento, ts_evento),
        ).fetchone()
        features["so2_kt_win"] = float(des[0])
        features["erupciones_win"] = float(des[1])
        features["so2_kt_90d"] = float(des90[0])
        features["erupciones_90d"] = float(des90[1])
    except _CatalogoVacio:
        pass
    except sqlite3.OperationalError as e:
        if not falta_esquema(e):
            raise  # table not present in this database → rasgo ausente

    # Near sub-window (last 72h)
    near = conn.execute(
        "SELECT AVG(bz_promedio), MAX(kp_max) FROM tbl_clima_espacial_raw "
        "WHERE timestamp_blk < ? AND timestamp_blk >= datetime(?, ?)",
        (ts_evento, ts_evento, f"-{SUBVENTANA_HORAS} hours"),
    ).fetchone()
    if near and near[0] is not None:
        features["bz_mean_72h"] = float(near[0])
    if near and near[1] is not None:
        features["kp_max_72h"] = float(near[1])
    sis72 = conn.execute(
        "SELECT COALESCE(SUM(sismo_count),0) FROM tbl_historico_sismico_raw "
        "WHERE id_nodo = ? AND timestamp_blk < ? "
        "AND timestamp_blk >= datetime(?, ?)",
        (id_nodo, ts_evento, ts_evento, f"-{SUBVENTANA_HORAS} hours"),
    ).fetchone()
    features["sismo_count_72h"] = float(sis72[0])

    # Cobertura satelital alfa2. Se mira la tabla viva Y la histórica: el
    # volcado de 24h mueve las filas de una a otra, así que consultar solo la
    # viva dejaba a alfa2 sin features para cualquier evento pasado — por eso
    # estaba en BOTS_LIVE_ONLY y nunca acumulaba memoria.
    try:
        sat = conn.execute(
            "SELECT coverage_score, thermal_anomalies, clear_passes, revisit_days "
            "FROM tbl_cobertura_satelital "
            "WHERE timestamp_blk < ? AND timestamp_blk >= datetime(?, ?) "
            "UNION ALL "
            "SELECT coverage_score, thermal_anomalies, clear_passes, revisit_days "
            "FROM tbl_cobertura_satelital_historico "
            "WHERE timestamp_blk < ? AND timestamp_blk >= datetime(?, ?)",
            (ts_evento, ts_evento, f"-{VENTANA_HORAS} hours",
             ts_evento, ts_evento, f"-{VENTANA_HORAS} hours"),
        ).fetchall()
        if sat:
            cov_scores = [r[0] for r in sat if r[0] is not None]
            thermal = [r[1] for r in sat if r[1] is not None]
            clear_p = [r[2] for r in sat if r[2] is not None]
            if cov_scores:
                features["satellite_coverage_score"] = float(
                    np.mean(cov_scores)
                )
            if thermal:
                features["satellite_thermal_anomalies"] = float(sum(thermal))
            if clear_p:
                features["satellite_clear_passes"] = float(sum(clear_p))
            # La cuarta: MEDIA de la revisita en la ventana. Media y no suma,
            # porque es un periodo (días entre pasadas), no un conteo --- su
            # suma no significa nada.
            revisitas = [r[3] for r in sat if r[3] is not None]
            if revisitas:
                features["satellite_revisita_dias"] = float(np.mean(revisitas))
    except sqlite3.OperationalError as e:
        if not falta_esquema(e):
            raise
        # tabla no existe aún → features de alfa2 ausentes (NaN en vector)

    # ── rayos X GOES (alfa2) + tendencias (delta) ───────────────────────────
    features.update(_rasgos_xray(conn, ts_evento))

    try:
        cols_trends = {
            r[1] for r in conn.execute("PRAGMA table_info(tbl_trends_vivo)")
        }
        filtro_trends = "AND fuente='trends'" if "fuente" in cols_trends else ""
        tr = conn.execute(
            "SELECT solar_interest FROM tbl_trends_vivo "
            "WHERE fecha < date(?) AND fecha >= date(?, ?) "
            f"{filtro_trends}",
            (ts_evento, ts_evento, f"-{VENTANA_HORAS // 24} days"),
        ).fetchall()
        vals = [r[0] for r in tr if r[0] is not None]
        if vals:
            features["trends_mean"] = float(np.mean(vals))
    except sqlite3.OperationalError as e:
        if not falta_esquema(e):
            raise

    # Delta cross-correlation coupling (tbl_delta_cross).
    # Populated in live operation by the delta_enriched pipeline.
    # During backcast training these values are absent (NaN in vector) —
    # the system learns them incrementally from live cycles.
    try:
        dc = conn.execute(
            "SELECT AVG(cross_coupling), AVG(geomagnetic_coupling), "
            "AVG(schumann_coupling) "
            "FROM tbl_delta_cross "
            "WHERE timestamp_blk < ? AND timestamp_blk >= datetime(?, ?)",
            (ts_evento, ts_evento, f"-{VENTANA_HORAS} hours"),
        ).fetchone()
        if dc and dc[0] is not None:
            features["delta_cross_coupling"] = float(dc[0])
        if dc and dc[1] is not None:
            features["delta_geo_coupling"] = float(dc[1])
        if dc and dc[2] is not None:
            features["delta_schumann_coupling"] = float(dc[2])
    except sqlite3.OperationalError as e:
        if not falta_esquema(e):
            raise
        # tabla no existe aún → features delta_cross ausentes (NaN en vector)

    # ── beta2: marea terrestre en la ventana de la firma ─────────────────────
    # No se consulta ninguna tabla: se CALCULA por efemérides, así que cubre el
    # 100 % de las ventanas, incluidas las de 1994. Es la razón por la que este
    # rasgo puede cerrar la fuga sin depender de recuperar ninguna fuente.
    features.update(_marea_de_ventana(str(ts_evento)))

    return features


@lru_cache(maxsize=8192)
def _marea_de_ventana(ts_evento: str) -> Tuple[Tuple[str, float], ...]:
    """La marea al cierre de la ventana, memorizada por instante.

    Depende SOLO del instante --- no del nodo --- y un mismo evento se extrae
    una vez por cada nodo de su ventana, así que la caché evita repetir las 25
    efemérides. Medido: 0,651 ms por ventana sin caché.

    Devuelve una tupla (inmutable, para poder memorizarla); vacía si `ephem` no
    está o el instante no es interpretable. Ausente, nunca cero: un 0,0 en
    `marea_total` sería «la Luna no tira», que no existe.
    """
    try:
        from sentinel_omega.core.mareas import marea_ventana
        vals = marea_ventana(ts_evento, horas=24)
    except Exception as e:  # noqa: BLE001 — la firma se forma sin marea
        logger.warning("marea no disponible para %s: %s", ts_evento, e)
        return ()
    return tuple(
        (k, float(v)) for k, v in sorted(vals.items())
        if v is not None and np.isfinite(float(v))
    )


def _vector(features: Dict[str, float]) -> np.ndarray:
    """Fixed-order vector; missing keys become NaN (excluded from similarity)."""
    return np.array(
        [features.get(k, np.nan) for k in FEATURE_KEYS], dtype=float
    )


def similitud_vec(va: np.ndarray, vb: np.ndarray) -> float:
    """Igual que `similitud`, pero con los vectores YA construidos.

    Existe por una medición del 2026-09-26: `similitud` rehacía el vector de
    los DOS lados en cada llamada, y `registrar` compara un evento contra todas
    las firmas de su clase. Resultado: 806.546 llamadas a `_vector` en 60
    eventos --- 8 de los 22 segundos --- reconstruyendo una y otra vez los
    mismos vectores. Construirlos una vez y compararlos es el mismo cálculo sin
    el desperdicio.
    """
    mask = ~(np.isnan(va) | np.isnan(vb))
    if mask.sum() < MIN_DIMENSIONES_COMPARABLES:
        return 0.0
    vam, vbm = va[mask], vb[mask]
    scale = np.maximum(np.abs(vam) + np.abs(vbm), 1e-9) / 2.0
    pen = np.minimum(np.abs(vam - vbm) / scale, 2.0)
    return _desde_penalizacion(pen, mask)


def _desde_penalizacion(pen: np.ndarray, mask: np.ndarray) -> float:
    """La similitud a partir de la penalizacion por dimension.

    Una sola fuente para las tres funciones: ponderada por discriminacion
    cuando hay pesos medidos, media uniforme cuando no. Si las tres no calculan
    lo mismo, entrenar y servir se separan.
    """
    w = _PESOS_DISCRIMINACION
    if w is not None:
        wm = w[mask]
        if float(wm.sum()) > 1e-9:
            return float(max(0.0, 1.0 - float(np.average(pen, weights=wm)) / 2.0))
    return float(max(0.0, 1.0 - float(np.mean(pen)) / 2.0))


def similitudes_contra(va: np.ndarray, matriz: np.ndarray) -> np.ndarray:
    """Las similitudes de UN vector contra MUCHOS, de una sola vez.

    Exactamente el mismo cálculo que `similitud_vec`, fila a fila, pero en una
    operación de matriz. Medido el 2026-09-26: comparar de una en una gastaba
    549.549 llamadas de Python en 80 eventos --- 8 de los 12 segundos ---
    porque cada evento se compara contra todas las firmas de su clase.

    `matriz` es (n_firmas × n_rasgos). Devuelve un vector de n_firmas.
    """
    if matriz.size == 0:
        return np.zeros(0, dtype=float)
    mask = ~(np.isnan(va)[None, :] | np.isnan(matriz))
    cuenta = mask.sum(axis=1)
    with np.errstate(invalid="ignore"):
        escala = np.maximum(np.abs(va)[None, :] + np.abs(matriz), 1e-9) / 2.0
        diff = np.abs(va[None, :] - matriz) / escala
    # Solo las dimensiones comparables entran en la media.
    pen = np.where(mask, np.minimum(diff, 2.0), 0.0)
    sim = np.zeros(matriz.shape[0], dtype=float)
    ok = cuenta >= MIN_DIMENSIONES_COMPARABLES
    # Mismos pesos que las otras dos: si entrenar y servir no usan la MISMA
    # cuenta, el modelo responde a una magnitud que no es la que aprendio ---
    # el defecto que costo 792 falsas alarmas con el Kp.
    w = _PESOS_DISCRIMINACION
    if w is not None:
        wm = np.where(mask, w[None, :], 0.0)
        suma = wm.sum(axis=1)
        pond = ok & (suma > 1e-9)
        if pond.any():
            sim[pond] = np.maximum(
                0.0, 1.0 - ((pen[pond] * wm[pond]).sum(axis=1) / suma[pond]) / 2.0)
        # Las filas sin peso comparable caen a la media uniforme, no a cero.
        resto = ok & ~pond
        if resto.any():
            sim[resto] = np.maximum(
                0.0, 1.0 - (pen[resto].sum(axis=1) / cuenta[resto]) / 2.0)
        return sim
    sim[ok] = np.maximum(0.0, 1.0 - (pen[ok].sum(axis=1) / cuenta[ok]) / 2.0)
    return sim


def similitud(a: Dict[str, float], b: Dict[str, float]) -> float:
    """Similarity in [0,1] over the features BOTH vectors actually have.

    Normalized inverse mean absolute z-difference. Missing (NaN) dimensions
    are excluded — never imputed (zero-synthetic rule).
    """
    return similitud_vec(_vector(a), _vector(b))


# ─── Bandas (2026-12-14): un solo punto de decisión para todos ──────────────
#
# Todo consumidor que compara un avistamiento contra una FIRMA pasa por aquí,
# para que entrenar y servir usen la misma vara (la lección del Kp). Con
# BANDAS_ACTIVAS y una firma con banda utilizable (≥ MIN_DIMENSIONES_COMPARABLES
# rasgos con dominio medido) decide el QUÓRUM contra su umbral de aviso; si no,
# la similitud relativa de siempre contra su umbral de siempre. Cada criterio
# se compara con SU umbral: las dos escalas no se mezclan.

def asegurar_columna_bandas(conn: sqlite3.Connection) -> bool:
    """Migración forward-only: `TBL_FIRMAS.bandas_json` (TEXT, NULL = sin banda)."""
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(TBL_FIRMAS)")}
    except sqlite3.Error as exc:
        logger.warning("no se pudo leer el esquema de TBL_FIRMAS: %s", exc)
        return False
    if not cols:
        return False
    if "bandas_json" not in cols:
        conn.execute("ALTER TABLE TBL_FIRMAS ADD COLUMN bandas_json TEXT")
        conn.commit()
        logger.info("TBL_FIRMAS: columna bandas_json añadida")
    return True


def _tiene_columna_bandas(conn: sqlite3.Connection) -> bool:
    return "bandas_json" in {r[1] for r in conn.execute("PRAGMA table_info(TBL_FIRMAS)")}


def evaluar_firma(
    features: Dict[str, float],
    firma_features: Dict[str, float],
    banda: Optional[Dict[str, List[float]]] = None,
    bot: Optional[str] = None,
    umbral_relativo: Optional[float] = None,
) -> Tuple[float, float]:
    """(similitud, umbral que le corresponde). Reconoce si similitud ≥ umbral."""
    if umbral_relativo is None:
        umbral_relativo = umbral_para(bot)
    if _bandas.BANDAS_ACTIVAS and banda and bot is not None:
        r = _bandas.evaluar_banda(features, banda, bot, _PESOS_DISCRIMINACION,
                                  MIN_DIMENSIONES_COMPARABLES)
        if r is not None:
            q, cuenta = r
            return q, _bandas.umbral_aviso(bot, cuenta)
    return similitud(features, firma_features), umbral_relativo


def _umbrales_quorum(cuenta: np.ndarray, bots: Optional[List[str]] = None,
                     bot: Optional[str] = None, aviso: bool = True) -> np.ndarray:
    """Umbral de quórum por fila: el calibrado del bot (aviso) o, sin él, el
    binomial de emparejamiento para los rasgos comparables de esa fila."""
    base = np.array([_bandas.minimo_emparejamiento(int(c)) for c in cuenta], dtype=float)
    if not aviso:
        return base
    if bots is None:
        if bot is not None and bot in _bandas.UMBRAL_QUORUM:
            return np.full(cuenta.shape, _bandas.UMBRAL_QUORUM[bot])
        return base
    cal = np.array([_bandas.UMBRAL_QUORUM.get(b, np.nan) for b in bots], dtype=float)
    return np.where(np.isfinite(cal), cal, base)


def reconocimientos_contra(
    v: np.ndarray,
    matriz: np.ndarray,
    umbrales_relativos: np.ndarray,
    bots: Optional[List[str]] = None,
    bandas_arr: Optional[Tuple[np.ndarray, np.ndarray, np.ndarray]] = None,
) -> np.ndarray:
    """Versión de matriz de `evaluar_firma`: ¿reconoce cada firma a `v`?

    `bandas_arr` = (N, centro, M2) alineados con las filas de `matriz`, y
    `bots` el bot de cada fila (su dominio). Sin bandas activas es
    exactamente `similitudes_contra(v, matriz) >= umbrales_relativos`.
    """
    rel = similitudes_contra(v, matriz) >= umbrales_relativos
    if not (_bandas.BANDAS_ACTIVAS and bandas_arr is not None and bots is not None):
        return rel
    N, Mb, M2b = bandas_arr
    vt = _bandas.transformar(v)
    q, cuenta, _ = _bandas.similitudes_bandas_detalle(
        vt, Mb, N, M2b, _bandas.sigma2_de(bots), _PESOS_DISCRIMINACION,
        MIN_DIMENSIONES_COMPARABLES)
    con_banda = cuenta >= MIN_DIMENSIONES_COMPARABLES
    return np.where(con_banda, q >= _umbrales_quorum(cuenta, bots=bots), rel)


# A5 (2026-12-14): la Fase 1 presenta los eventos en bloques mezclados, así que
# el avistamiento que llega NO es necesariamente el más reciente. Las vistas se
# guardan como mínimo y máximo, no como «el último que llegó».
_VISTAS_SQL = (
    "ultima_vista = CASE WHEN ultima_vista IS NULL OR ultima_vista < ? "
    "THEN ? ELSE ultima_vista END, "
    "primera_vista = CASE WHEN primera_vista IS NULL OR primera_vista > ? "
    "THEN ? ELSE primera_vista END")


class _ClaseEnMemoria:
    """Las firmas de un (bot, clase) como matriz viva, no rearmada cada vez.

    Guarda las mismas cuatro columnas que leía el SELECT de `registrar` ---
    `firma_id`, `features_json`, `recurrencia`, `eventos_json` --- y su vector,
    en un buffer que se dobla al llenarse en vez de crecer fila a fila. `matriz()`
    devuelve una VISTA de las filas en uso: no copia.

    El orden es el de `ORDER BY firma_id`, y las firmas nuevas llegan siempre al
    final porque el id es AUTOINCREMENT. Así `argmax` rompe los empates igual
    que antes.
    """

    __slots__ = ("ids", "jsons", "recurrencias", "eventos", "_buf", "n", "_dim",
                 "con_bandas", "bandas", "_bn", "_bm", "_bm2")

    def __init__(self, con_bandas: bool = False) -> None:
        self.ids: List[int] = []
        self.jsons: List[str] = []
        self.recurrencias: List[int] = []
        self.eventos: List[Optional[str]] = []
        self._buf: Optional[np.ndarray] = None
        self.n = 0
        self._dim = 0
        # Bandas (2026-12-14): (n, centro, M2) por rasgo en escala natural,
        # en buffers paralelos a `_buf`. Solo existen con BANDAS_ACTIVAS: con
        # la bandera apagada la clase es la de siempre.
        self.con_bandas = con_bandas
        self.bandas: List[Optional[Dict[str, List[float]]]] = []
        self._bn: Optional[np.ndarray] = None
        self._bm: Optional[np.ndarray] = None
        self._bm2: Optional[np.ndarray] = None

    def _crecer(self, buf: np.ndarray, relleno: float) -> np.ndarray:
        mayor = np.full((buf.shape[0] * 2, buf.shape[1]), relleno, dtype=buf.dtype)
        mayor[: self.n] = buf[: self.n]
        return mayor

    def _poner_banda(self, i: int, banda: Optional[Dict[str, List[float]]]) -> None:
        n, m, m2 = _bandas.arrays_de_banda(banda)
        self._bn[i], self._bm[i], self._bm2[i] = n, m, m2

    def agregar(
        self,
        firma_id: int,
        features_json: str,
        recurrencia: int,
        eventos_json: Optional[str],
        vector: Optional[np.ndarray],
        banda: Optional[Dict[str, List[float]]] = None,
    ) -> None:
        if vector is None:
            raise ValueError("una firma sin vector no puede entrar en la matriz")
        if self._buf is None:
            self._dim = int(vector.shape[0])
            self._buf = np.empty((max(8, 16), self._dim), dtype=vector.dtype)
            if self.con_bandas:
                self._bn = np.zeros_like(self._buf)
                self._bm = np.full_like(self._buf, np.nan)
                self._bm2 = np.zeros_like(self._buf)
        if self.n == self._buf.shape[0]:
            mayor = np.empty((self._buf.shape[0] * 2, self._dim),
                             dtype=self._buf.dtype)
            mayor[: self.n] = self._buf[: self.n]
            self._buf = mayor
            if self.con_bandas:
                self._bn = self._crecer(self._bn, 0.0)
                self._bm = self._crecer(self._bm, np.nan)
                self._bm2 = self._crecer(self._bm2, 0.0)
        self._buf[self.n] = vector
        if self.con_bandas:
            self._poner_banda(self.n, banda)
            self.bandas.append(banda)
        self.ids.append(firma_id)
        self.jsons.append(features_json)
        self.recurrencias.append(recurrencia)
        self.eventos.append(eventos_json)
        self.n += 1

    def actualizar(
        self,
        i: int,
        features_json: str,
        recurrencia: int,
        vector: np.ndarray,
        banda: Optional[Dict[str, List[float]]] = None,
    ) -> None:
        self.jsons[i] = features_json
        self.recurrencias[i] = recurrencia
        self._buf[i] = vector
        if self.con_bandas:
            self.bandas[i] = banda
            self._poner_banda(i, banda)

    def arrays_banda(self) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
        """(N, centro, M2) de las filas en uso — vistas, no copias."""
        return self._bn[: self.n], self._bm[: self.n], self._bm2[: self.n]

    def fila(self, i: int) -> Tuple[int, str, int, Optional[str]]:
        """La tupla que `registrar` esperaba del SELECT, en el mismo orden."""
        return (self.ids[i], self.jsons[i], self.recurrencias[i], self.eventos[i])

    def matriz(self) -> np.ndarray:
        if self._buf is None or self.n == 0:
            return np.zeros((0, 0), dtype=float)
        return self._buf[: self.n]


# ─── «Exigible» = consolidada Y que discrimina (2026-10-07) ──────────────────
#
# Mismo idioma que `_filtro_juez_en_vivo` para la bandera `en_vivo`: una base
# que todavía no tiene la columna se lee entera, con aviso, en vez de reventar
# o de filtrar en silencio.
COLUMNAS_DISCRIMINACION = (
    ("discrimina_pe", "REAL"),      # fracción de ventanas de EVENTO que empareja
    ("discrimina_pc", "REAL"),      # fracción de ventanas de CALMA que empareja
    ("discriminacion", "REAL"),     # pe - pc (histórico; ya NO decide)
    ("discrimina_lift", "REAL"),    # pe/pc suavizado --- ESTO es lo que decide
    ("exigible", "INTEGER"),        # 1/0; NULL = sin medir todavía
    ("discrimina_at", "TEXT"),
)

# Medido el 2026-10-07 firma a firma contra 300 ventanas de evento y 300 de
# calma. Cuántas sobreviven de 4.164 según el umbral de `pe - pc`:
#
#     >0,02  659 (15,8 %) · >0,05  189 (4,5 %) · >0,10  57 (1,4 %) · >0,20  0
#
# **JUBILADO el 2026-10-08 como criterio de decisión.** Una diferencia ABSOLUTA
# mide a todos los bots con la misma vara viviendo en escalas distintas, y mató
# al notificador: el padre tenía 29.148 firmas, un lift de 2,67x ---casi el de
# beta1, el único bot con señal--- y CERO exigibles, porque con un `pe` de
# 0,0040 su diferencia máxima posible era 0,0040 y el umbral pedía 0,05. Nunca
# podía pasarlo. Al revés premiaba a alfa1 (131 exigibles con un lift de 1,09x)
# por disparar mucho, no por distinguir. Lo sustituye
# `mantenimiento.DISC_LIFT_MINIMO`, que tiene ahí la calibración entera.
# Esta constante se conserva porque `discriminacion` (pe - pc) se sigue
# guardando para poder comparar los dos criterios, pero ya no decide nada.
#
# Se eligió 0,05: dejaba una población utilizable (~1.800 de las 40.684 firmas)
# excluyendo al 95 % que no distingue. Mover este número exige volver a medir
# --- es un umbral calibrado, no una preferencia (regla dura 8).
UMBRAL_DISCRIMINACION = 0.05


def asegurar_columnas_discriminacion(conn: sqlite3.Connection) -> int:
    """Migración forward-only (regla 5) de las columnas de discriminación."""
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(TBL_FIRMAS)")}
    except sqlite3.Error as exc:
        logger.warning("no se pudo leer el esquema de TBL_FIRMAS: %s", exc)
        return 0
    if not cols:
        return 0
    nuevas = 0
    for nombre, tipo in COLUMNAS_DISCRIMINACION:
        if nombre not in cols:
            conn.execute(f"ALTER TABLE TBL_FIRMAS ADD COLUMN {nombre} {tipo}")
            nuevas += 1
    if nuevas:
        conn.commit()
        logger.info("TBL_FIRMAS: %d columnas de discriminación añadidas", nuevas)
    return nuevas


def _filtro_exigible(conn: sqlite3.Connection) -> str:
    """``" AND COALESCE(exigible,1)=1"`` si la columna existe.

    NULL cuenta como exigible: una firma que nadie ha medido todavía no se
    demota en silencio. Lo que se excluye es lo MEDIDO y reprobado.
    """
    # Sin `try`: en una tabla ausente el PRAGMA devuelve cero filas, así que un
    # error aquí es un fallo real, y callarlo leería TODAS las consolidadas.
    cols = {r[1] for r in conn.execute("PRAGMA table_info(TBL_FIRMAS)")}
    if "exigible" in cols:
        return " AND COALESCE(exigible, 1) = 1"
    logger.debug("TBL_FIRMAS sin columna `exigible`: se leen todas las "
                 "consolidadas (base anterior a la medición de discriminación)")
    return ""


def resumen_nulo_lag(conn: sqlite3.Connection) -> Optional[Dict[str, Any]]:
    """El reparto del nulo del lag, o ``None`` si esta base no lo tiene medido.

    Existe como función compartida porque el mismo número lo pintan cuatro
    superficies --- `/api/lag`, `deploy/generar_reporte.py`,
    `deploy/reporte_ejecutivo.py` y `reporte_sentinel.py` --- y el 2026-10-08
    el significado de `tbl_lag_anticipacion` cambió sin que ninguna lo dijera:
    antes promediaba TODAS las firmas con lag, ahora solo las específicas.
    Cuatro copias de la consulta serían cuatro sitios donde volver a
    desincronizarse.

    El universo es el que CONSUME el número: el aviso solo empareja firmas
    exigibles (`match_estado_actual` itera `consolidadas()`), así que el
    porcentaje se saca sobre esas. Medirlo sobre todas las filas con un valor
    de lag daba 13 % en vez de 32 %, porque arrastraba 1.442 firmas no
    exigibles con lag rancio de una corrida anterior.
    """
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(TBL_FIRMAS)")}
    except sqlite3.Error:
        return None
    if not {"lag_calma_n", "lag_medido_at"} <= cols:
        return None
    donde = "estado = 'consolidada'" + _filtro_exigible(conn)
    try:
        fila = conn.execute(
            "SELECT COUNT(*),"
            " SUM(lag_promedio_h IS NOT NULL),"
            " SUM(lag_promedio_h IS NOT NULL AND lag_calma_n = 0),"
            " SUM(lag_promedio_h IS NOT NULL AND lag_calma_n > 0),"
            " SUM(lag_promedio_h IS NOT NULL AND lag_calma_n IS NULL),"
            " SUM(lag_medido_at IS NOT NULL AND lag_promedio_h IS NULL)"
            f" FROM TBL_FIRMAS WHERE {donde}").fetchone()
        fuera = conn.execute(
            "SELECT SUM(lag_promedio_h IS NOT NULL) FROM TBL_FIRMAS "
            f"WHERE NOT ({donde})").fetchone()
    except sqlite3.Error as exc:
        logger.warning("no se pudo resumir el nulo del lag: %s", exc)
        return None
    if fila is None:
        return None
    exigibles, con_lag, especificas, persisten, sin_nulo, medidas_sin_lag = (
        int(v or 0) for v in fila)
    return {
        "exigibles": exigibles,
        "con_lag": con_lag,
        "especificas": especificas,
        "persisten": persisten,
        "sin_nulo": sin_nulo,
        "medidas_sin_lag": medidas_sin_lag,
        "con_lag_fuera_del_universo": int((fuera[0] if fuera else 0) or 0),
        "pct_especificas": (round(100.0 * especificas / con_lag, 1)
                            if con_lag else None),
        "universo": "firmas exigibles (las que el aviso empareja)",
    }


class FirmaMemoria:
    """CRUD + promotion over TBL_FIRMAS. One instance per database."""

    def __init__(self, conn: sqlite3.Connection):
        self._conn = conn
        # Vector de cada firma, cacheado por (firma_id, su json). El json
        # forma parte de la clave a propósito: cuando una firma se actualiza
        # (media corrida), su json cambia y la entrada vieja deja de usarse
        # sola. Sin esto se reconstruía el mismo vector en cada comparación.
        self._cache_vectores: Dict[Tuple[int, str], np.ndarray] = {}
        # La MATRIZ de comparación de cada (bot, clase), viva entre eventos.
        #
        # Medido el 2026-09-26, después del rebuild: el padre se lleva el 60-66 %
        # de la Fase 1, y no porque calcule más, sino porque tiene 14.286 firmas
        # contra las 1.632 de alfa1 --- y `registrar` leía LAS 14.286 FILAS de
        # SQLite con su `features_json` completo y rearmaba la matriz con
        # `vstack` **en cada evento**. Son 186.820 eventos: 2.700 millones de
        # lecturas de fila y 186.820 matrices reconstruidas para comparar contra
        # algo que entre un evento y el siguiente cambia en UNA fila.
        #
        # Aquí se mantiene viva y se actualiza esa fila. El cálculo es el mismo;
        # lo que desaparece es el desperdicio. Es seguro porque dentro del bucle
        # de entrenamiento `registrar` es el ÚNICO que escribe las columnas que
        # entran en la comparación: los otros escritores de TBL_FIRMAS tocan
        # `lag_promedio_h`/`lag_n`, que no van en el vector, o corren fuera.
        self._clases: Dict[Tuple[str, str], _ClaseEnMemoria] = {}
        # Bandas: se fija al crear la instancia (entrenar y servir no se
        # separan a mitad de una corrida).
        self._con_bandas = bool(_bandas.BANDAS_ACTIVAS)
        if self._con_bandas:
            asegurar_columna_bandas(conn)
            _bandas.cargar_si_hace_falta(conn)

    def olvidar_matrices(self) -> None:
        """Tirar las matrices cacheadas. Necesario si alguien de fuera escribe
        en TBL_FIRMAS mientras esta instancia sigue viva."""
        self._clases.clear()

    def _clase(self, bot_name: str, event_class: str) -> "_ClaseEnMemoria":
        clave = (bot_name, event_class)
        c = self._clases.get(clave)
        if c is None:
            filas = self._conn.execute(
                "SELECT firma_id, features_json, recurrencia, eventos_json"
                + (", bandas_json" if self._con_bandas else "") +
                " FROM TBL_FIRMAS WHERE bot_name = ? AND event_class = ? "
                # El orden es explícito para que `argmax` rompa los empates
                # igual siempre. `firma_id` es INTEGER PRIMARY KEY, así que es
                # el mismo orden que devolvía el barrido sin ORDER BY.
                "ORDER BY firma_id",
                (bot_name, event_class),
            ).fetchall()
            c = _ClaseEnMemoria(con_bandas=self._con_bandas)
            for f in filas:
                c.agregar(f[0], f[1], f[2], f[3],
                          self._vector_de_firma(f[0], f[1]),
                          _bandas.banda_desde_json(f[4]) if self._con_bandas else None)
            self._clases[clave] = c
        return c

    def _vector_de_firma(self, firma_id: int, features_json: str) -> np.ndarray:
        clave = (firma_id, features_json)
        v = self._cache_vectores.get(clave)
        if v is None:
            v = _vector(json.loads(features_json))
            if len(self._cache_vectores) > 50000:
                self._cache_vectores.clear()   # techo: no crecer sin límite
            self._cache_vectores[clave] = v
        return v

    def registrar(
        self,
        bot_name: str,
        event_class: str,
        id_nodo: Optional[int],
        features: Dict[str, float],
        evento_ref: str,
        ts_evento: str,
    ) -> Tuple[int, str, bool]:
        """Register a signature sighting.

        If it matches an existing firma of the same class (>= SIMILARITY_MATCH)
        the firma's recurrence rises, its features update as a running mean,
        and its state may promote. Otherwise a new firma is created.

        Returns (firma_id, estado, es_nueva).
        """
        clase = self._clase(bot_name, event_class)

        # El vector del evento UNA vez, y todas las firmas de la clase en una
        # sola operación de matriz --- que ya está armada y viva.
        v_evento = _vector(features)
        best_id, best_sim, best_row = None, 0.0, None
        best_i = -1
        vt = _bandas.transformar(v_evento) if self._con_bandas else None
        if clase.n and self._con_bandas:
            best_i = self._mejor_con_bandas(clase, v_evento, vt, bot_name)
            if best_i >= 0:
                best_id, best_row = clase.ids[best_i], clase.fila(best_i)
                best_sim = 1.0      # ya pasó SU criterio; se fusiona abajo
        elif clase.n:
            sims = similitudes_contra(v_evento, clase.matriz())
            i = int(np.argmax(sims))
            if sims[i] > 0.0:
                best_i = i
                best_id, best_sim = clase.ids[i], float(sims[i])
                best_row = clase.fila(i)

        if best_id is not None and best_sim >= SIMILARITY_MATCH:
            old_features = json.loads(best_row[1])
            recurrencia = best_row[2] + 1
            # Running mean over shared keys; keep keys only one side has.
            merged = dict(old_features)
            for k, v in features.items():
                if k in merged:
                    merged[k] = merged[k] + (v - merged[k]) / recurrencia
                else:
                    merged[k] = v
            estado = _estado(recurrencia)
            nuevo_json = json.dumps(merged)
            if self._con_bandas:
                # Welford de la banda; la recurrencia aporta su varianza
                # dentro de firma al dominio del bot. Una firma anterior a las
                # bandas empieza la suya con este avistamiento (no se inventa
                # la varianza de lo que no se guardó).
                banda = _bandas.actualizar_banda(clase.bandas[best_i], vt, bot_name,
                                                 ts_evento)
                self._conn.execute(
                    "UPDATE TBL_FIRMAS SET features_json = ?, recurrencia = ?, "
                    "estado = ?, " + _VISTAS_SQL + ", bandas_json = ? WHERE firma_id = ?",
                    (nuevo_json, recurrencia, estado, ts_evento, ts_evento,
                     ts_evento, ts_evento, _bandas.banda_json(banda), best_id),
                )
            else:
                banda = None
                self._conn.execute(
                    "UPDATE TBL_FIRMAS SET features_json = ?, recurrencia = ?, "
                    "estado = ?, " + _VISTAS_SQL + " WHERE firma_id = ?",
                    (nuevo_json, recurrencia, estado, ts_evento, ts_evento,
                     ts_evento, ts_evento, best_id),
                )
            # La media corrida cambió el vector de ESA firma: se actualiza su
            # fila, no la matriz entera.
            clase.actualizar(best_i, nuevo_json, recurrencia,
                             self._vector_de_firma(best_id, nuevo_json), banda)
            # 1NF + muestreo: el evento es una FILA (append O(1)), y solo
            # guardamos los primeros CAP_EVENTOS_MUESTRA — el conteo fiel es
            # `recurrencia`. No escribimos la serie entera (era O(n²) y bulto).
            if recurrencia <= CAP_EVENTOS_MUESTRA:
                self._conn.execute(
                    "INSERT OR IGNORE INTO tbl_firma_eventos "
                    "(firma_id, evento_ref, ts_evento, orden) VALUES (?, ?, ?, ?)",
                    (best_id, evento_ref, ts_evento, recurrencia),
                )
            self._conn.commit()
            return best_id, estado, False

        banda = _bandas.banda_nueva(vt, ts_evento) if self._con_bandas else None
        if banda is not None:
            cur = self._conn.execute(
                "INSERT INTO TBL_FIRMAS "
                "(bot_name, event_class, id_nodo, features_json, ventana_horas, "
                " recurrencia, estado, primera_vista, ultima_vista, bandas_json) "
                "VALUES (?, ?, ?, ?, ?, 1, 'nueva', ?, ?, ?)",
                (bot_name, event_class, id_nodo, json.dumps(features),
                 VENTANA_HORAS, ts_evento, ts_evento, _bandas.banda_json(banda)),
            )
        else:
            cur = self._conn.execute(
                "INSERT INTO TBL_FIRMAS "
                "(bot_name, event_class, id_nodo, features_json, ventana_horas, "
                " recurrencia, estado, primera_vista, ultima_vista) "
                "VALUES (?, ?, ?, ?, ?, 1, 'nueva', ?, ?)",
                (bot_name, event_class, id_nodo, json.dumps(features),
                 VENTANA_HORAS, ts_evento, ts_evento),
            )
        firma_id = cur.lastrowid
        self._conn.execute(
            "INSERT OR IGNORE INTO tbl_firma_eventos "
            "(firma_id, evento_ref, ts_evento, orden) VALUES (?, ?, ?, 1)",
            (firma_id, evento_ref, ts_evento),
        )
        self._conn.commit()
        # Se añade al final, que es donde la devolvería `ORDER BY firma_id`:
        # el id es AUTOINCREMENT, así que la nueva siempre es la mayor.
        nuevo_json = json.dumps(features)
        clase.agregar(firma_id, nuevo_json, 1, None,
                      self._vector_de_firma(firma_id, nuevo_json), banda)
        return firma_id, "nueva", True

    def _mejor_con_bandas(self, clase: "_ClaseEnMemoria", v_evento: np.ndarray,
                          vt: np.ndarray, bot_name: str) -> int:
        """Índice de la firma con la que se fusiona el avistamiento, o -1.

        Firma con banda utilizable: pasa si su quórum alcanza el de
        EMPAREJAMIENTO (binomial de Z para sus rasgos comparables). Firma sin
        banda utilizable (arranque del preentrenamiento, dominio aún sin
        g.l.): el criterio relativo de siempre contra SIMILARITY_MATCH. Entre
        las que pasan gana el mayor quórum/similitud; empata la más cercana a
        su centro (|z| medio), y luego la más antigua (orden de firma_id).
        """
        N, Mb, M2b = clase.arrays_banda()
        q, cuenta, zmed = _bandas.similitudes_bandas_detalle(
            vt, Mb, N, M2b, _bandas.dominio(bot_name).sigma2(),
            _PESOS_DISCRIMINACION, MIN_DIMENSIONES_COMPARABLES)
        con_banda = cuenta >= MIN_DIMENSIONES_COMPARABLES
        puntaje = np.where(con_banda, q, 0.0)
        pasa = con_banda & (q >= _umbrales_quorum(cuenta, aviso=False))
        sin = ~con_banda
        if sin.any():
            rel = similitudes_contra(v_evento, clase.matriz()[sin])
            puntaje[sin] = rel
            pasa[sin] = rel >= SIMILARITY_MATCH
        if not pasa.any():
            return -1
        idx = np.flatnonzero(pasa)
        orden = np.lexsort((idx, np.where(con_banda[idx], zmed[idx], np.inf),
                            -puntaje[idx]))
        return int(idx[orden[0]])

    def consolidadas(self, bot_name: Optional[str] = None) -> List[Dict[str, Any]]:
        """Las firmas EXIGIBLES: consolidadas por recurrencia y que discriminan.

        Hasta el 2026-10-07 «consolidada» y «exigible» eran lo mismo, y la
        promoción `nueva → observada → recurrente → consolidada` va solo por
        RECURRENCIA (`ESTADO_POR_RECURRENCIA`). Un patrón que reaparece en
        calma se consolidaba igual que uno que precede eventos.

        Medido ese día, firma a firma, contra 300 ventanas de evento y 300 de
        calma --- cuántas emparejan eventos MÁS que calma (`pe - pc`):

            umbral   sobreviven de 4.164
             >0,02        659  (15,8 %)
             >0,05        189  ( 4,5 %)
             >0,10         57  ( 1,4 %)
             >0,20          0

        O sea que el «conocimiento exigible» del sistema ---15.322 firmas---
        era en su enorme mayoría memoria que no distingue. Eso está aguas
        arriba del AUC 0,5 de los modelos, del `recon_causal` del 99,75 % y de
        los 159 falsos positivos.

        El arreglo separa los dos conceptos: `estado` sigue siendo el hecho de
        recurrencia, y `exigible` es el hecho de DISCRIMINACIÓN, medido por
        `mantenimiento.medir_discriminacion_firmas`. Una firma sin medir
        (`exigible IS NULL`) cuenta como exigible --- no se demota a nadie en
        silencio por no haberla mirado todavía.
        """
        con_b = self._con_bandas and _tiene_columna_bandas(self._conn)
        q = ("SELECT firma_id, bot_name, event_class, id_nodo, features_json, "
             "recurrencia, estado" + (", bandas_json" if con_b else ", NULL") +
             " FROM TBL_FIRMAS WHERE estado = 'consolidada'"
             + _filtro_exigible(self._conn))
        params: tuple = ()
        if bot_name:
            q += " AND bot_name = ?"
            params = (bot_name,)
        return [
            {
                "firma_id": r[0], "bot_name": r[1], "event_class": r[2],
                "id_nodo": r[3], "features": json.loads(r[4]),
                "recurrencia": r[5], "estado": r[6],
                "banda": _bandas.banda_desde_json(r[7]),
            }
            for r in self._conn.execute(q, params).fetchall()
        ]

    def match_estado_actual(
        self,
        features: Dict[str, float],
        umbral: Optional[float] = None,
        bot: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Compare the live state against consolidated firmas.

        Returns matches sorted by similarity — "the current state looks
        similar (0.87) to the signature that preceded SISMO_M7 at node 45".

        `bot` limita la comparación a las firmas DE ESE BOT. Añadido el
        2026-09-27: cada bot ya tiene sus propias firmas en `TBL_FIRMAS`
        --- alfa1 1.632, beta1 993, loki 858, padre 14.289 (el conjunto, con
        `BOT_FEATURES["padre"] = None`) --- y su propio modelo ONNX, pero esta
        comparación recorría las 12.872 consolidadas de los nueve contra un
        único diccionario global. Sin el filtro, un bot no puede preguntarle
        nada a su propia memoria.

        `bot_name` viaja en el resultado, que es lo que faltaba para que un
        emparejamiento sea ATRIBUIBLE. Sin él:

          * el `firma_matches` que guarda el Juez no dice de quién era la
            firma, así que el doble de `SEVERIDAD_FALLO_FIRMA_CONOCIDA` solo
            puede aplicarse al padre --- en el entrenamiento sí llega a cada
            bot, vía `firma_conocida=es_exigible`;
          * y un fallo no se puede asignar a su responsable.

        Medido ese día sobre los 35 FALLO que registran emparejamientos: los
        35 tenían firmas, el primero con **similitud 1,0** en una consolidada
        de recurrencia 71 y clase SISMO_M5. El estado se reconoció perfecto y
        el veredicto fue `neutral`.

        El defecto vecino NO se toca aquí, y conviene saberlo: esta función se
        llama desde `_auditar_ciclo`, o sea DESPUÉS de que el consenso decidió.
        Con `bot` y `bot_name` ya se puede medir cuántos ciclos traen
        emparejamiento propio por bot; dejar que influya en la decisión es otro
        cambio, y ese sí mueve veredictos.
        """
        if umbral is None:
            umbral = umbral_para(bot)
        matches = []
        for firma in self.consolidadas(bot_name=bot):
            sim, umbral_f = evaluar_firma(features, firma["features"],
                                          firma["banda"], firma["bot_name"], umbral)
            if sim >= umbral_f:
                matches.append({
                    "firma_id": firma["firma_id"],
                    "bot_name": firma["bot_name"],
                    "event_class": firma["event_class"],
                    "id_nodo": firma["id_nodo"],
                    "similitud": round(sim, 3),
                    "recurrencia": firma["recurrencia"],
                })
        return sorted(matches, key=lambda m: -m["similitud"])

    def stats(self) -> Dict[str, int]:
        rows = self._conn.execute(
            "SELECT estado, COUNT(*) FROM TBL_FIRMAS GROUP BY estado"
        ).fetchall()
        out = {estado: n for estado, n in rows}
        out["total"] = sum(out.values())
        return out
