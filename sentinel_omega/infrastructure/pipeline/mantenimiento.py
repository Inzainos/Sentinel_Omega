"""
Mantenimiento — barrido diario del historial operativo.

Los ciclos escriben todo el día en las tablas operativas (cada ~2h). Una vez
al día, el barrido se queda con lo SIGNIFICANTE y bota el bulto:

  - Resumen del día  -> tbl_resumen_diario (una fila por día: fantasma máx/
    media, breaches, alertas, señal dominante).
  - Ciclos: se conservan los significativos (HIGH/CRITICAL o con breach); los
    ciclos de calma anteriores a la ventana de retención se botan (su esencia
    ya quedó en el resumen).
  - Detecciones: se colapsan a una por (día, tipo, muro) con la confianza más
    alta — las mismas detecciones repetidas cada ciclo dejan de acumularse.

Mismo principio que las referencias legacy: aprender/registrar la esencia,
soltar el crudo. Se corre 1×/día (lo dispara el vigilante).
"""

import logging
import sqlite3
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Dict, List

# Espera por el candado de SQLite en los trabajos por LOTES.
#
# El defecto de SQLite son 5 s, y no alcanzan: un lote comparte la base con el
# launcher vivo, que cicla cada ~5 min y escribe bastante en cada ciclo.
# `sentinel-omega-mantenimiento.service` falló el 2026-09-27 a las 00:00:36 con
# el launcher corriendo, y las MISMAS funciones corren sin un error contra una
# copia sin contención --- así que el código está bien y el fallo fue del
# entorno. Que fuera el candado es lo más probable pero **no está probado**: el
# journal de systemd no es legible por el usuario del repo.
#
# Se arregla de todas formas porque es un defecto por sí solo: 5 s de
# presupuesto para un lote nocturno que compite con un escritor vivo es
# insuficiente en cualquier caso. Un lote puede esperar; fallar no le sirve a
# nadie.
ESPERA_CANDADO_S = 120

# Las conexiones de lote salen de aqui: ademas del `busy_timeout`, ponen
# `synchronous=NORMAL`. El commit con fsync era el 73 % de la Fase 2 (medido
# el 2026-10-02: 13.571 commits = 207,6 s de 286,1 s). Ver el docstring de
# `conexion_de_lote` para la medicion completa y lo que se canjea.
from sentinel_omega.infrastructure.database.schema import conexion_de_lote
from sentinel_omega.core.errores_sql import falta_esquema
from sentinel_omega.infrastructure.api._redact import sin_credenciales

logger = logging.getLogger(__name__)

DIAS_RETENCION_FULL = 7  # días recientes que se conservan a resolución de ciclo


def _dia_utc(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")


def barrido_diario(db_path: str, dias_full: int = DIAS_RETENCION_FULL,
                   dry_run: bool = False) -> Dict:
    """Compacta historia y recalcula las tablas derivadas del día.

    Con dry_run=True calcula y reporta lo que HARÍA (días a resumir, ciclos a
    botar, detecciones a colapsar) pero no escribe nada: ni resúmenes, ni
    borrados, ni correlaciones/sesgo/orden/secuencia, ni poda cimática, ni
    vaciado de WAL, ni competencia, ni aprendizaje incremental. Lo omitido se
    lista en stats["saltados"] — un dry-run nunca descarta en silencio.
    """
    conn = conexion_de_lote(db_path)
    if not dry_run:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS tbl_resumen_diario ("
            "dia TEXT PRIMARY KEY, n_ciclos INTEGER, fantasma_max REAL, "
            "fantasma_media REAL, nivel_max TEXT, breaches INTEGER, alertas INTEGER, "
            "senal_dominante TEXT, creada_at TEXT DEFAULT (datetime('now')))"
        )
        from sentinel_omega.infrastructure.etl import resumen as _resumen
        _resumen.asegurar(conn)   # su vista de salida (capa ETL, 2026-12-22)

    hoy = datetime.now(timezone.utc).date()
    corte = hoy - timedelta(days=dias_full)
    corte_ts = datetime(
        corte.year, corte.month, corte.day, tzinfo=timezone.utc
    ).timestamp()
    hoy_ts = datetime(hoy.year, hoy.month, hoy.day, tzinfo=timezone.utc).timestamp()

    NIVEL_ORD = {"LOW": 0, "MODERATE": 1, "HIGH": 2, "CRITICAL": 3}
    stats = {"dias_resumidos": 0, "ciclos_botados": 0, "precusores_botados": 0,
             "detecciones_colapsadas": 0}
    if dry_run:
        stats["dry_run"] = True
        stats["saltados"] = []

    # ── 1) Resumen de días anteriores al corte, aún no resumidos ──
    ya: set = set()
    if conn.execute(
        "SELECT EXISTS(SELECT 1 FROM sqlite_master WHERE type='table' "
        "AND name='tbl_resumen_diario')"
    ).fetchone()[0]:
        ya = {r[0] for r in conn.execute("SELECT dia FROM tbl_resumen_diario")}
    por_dia: Dict[str, list] = {}
    for row in conn.execute(
        "SELECT timestamp, fantasma, nivel_riesgo, muro_breach, geo_signal "
        "FROM TBL_CICLOS WHERE timestamp < ?", (corte_ts,)
    ):
        d = _dia_utc(row[0])
        if d not in ya:
            por_dia.setdefault(d, []).append(row)

    for dia, filas in por_dia.items():
        fant = [f[1] for f in filas if f[1] is not None]
        niveles = [f[2] for f in filas if f[2]]
        senales = [f[4] for f in filas if f[4]]
        if not dry_run:
            conn.execute(
                "INSERT OR REPLACE INTO tbl_resumen_diario "
                "(dia, n_ciclos, fantasma_max, fantasma_media, nivel_max, breaches, "
                " alertas, senal_dominante) VALUES (?,?,?,?,?,?,?,?)",
                (dia, len(filas), round(max(fant), 2) if fant else None,
                 round(sum(fant) / len(fant), 2) if fant else None,
                 max(niveles, key=lambda n: NIVEL_ORD.get(n, 0)) if niveles else None,
                 sum(1 for f in filas if f[3]),
                 sum(1 for s in senales if s == "alert"),
                 Counter(senales).most_common(1)[0][0] if senales else None),
            )
        stats["dias_resumidos"] += 1

    # ── 2) Botar ciclos de calma anteriores al corte ──
    # D1 2026-11-12: la purga `fantasma < 15` de TBL_PRECURSORES_COSMICOS
    # (abajo, dry-run y DELETE) SE DEJA como regla de RETENCIÓN y NO se
    # sube al HIGH del motor (28.6): cambiarla borraría casi todo el
    # historial que hoy sobrevive (la purga es lo que mantiene vivos
    # solo los ciclos con fantasma ≥15) y NO fue ordenado. El 15 aquí
    # ya no es un umbral de riesgo: es el corte de retención heredado
    # de V32, documentado como tal. (Los ciclos, en cambio, se purgan
    # por nivel_riesgo HIGH/CRITICAL, que sí es escala del motor.)
    if dry_run:
        # En seco se cuenta lo que SE BOTARÍA con el mismo WHERE del DELETE.
        stats["ciclos_botados"] = conn.execute(
            "SELECT COUNT(*) FROM TBL_CICLOS WHERE timestamp < ? "
            "AND muro_breach = 0 AND nivel_riesgo NOT IN ('HIGH','CRITICAL')",
            (corte_ts,),
        ).fetchone()[0]
        stats["precusores_botados"] = conn.execute(
            "SELECT COUNT(*) FROM TBL_PRECURSORES_COSMICOS "
            "WHERE timestamp < ? AND fantasma < 15",
            (corte_ts,),
        ).fetchone()[0]
    else:
        stats["ciclos_botados"] = conn.execute(
            "DELETE FROM TBL_CICLOS WHERE timestamp < ? "
            "AND muro_breach = 0 AND nivel_riesgo NOT IN ('HIGH','CRITICAL')",
            (corte_ts,),
        ).rowcount
        stats["precusores_botados"] = conn.execute(
            "DELETE FROM TBL_PRECURSORES_COSMICOS WHERE timestamp < ? AND fantasma < 15",
            (corte_ts,),
        ).rowcount

    # ── 3) Colapsar detecciones repetidas de días ya cerrados ──
    dets = conn.execute(
        "SELECT id, timestamp, tipo, wall_name, confidence "
        "FROM TBL_DETECCIONES WHERE timestamp < ?", (hoy_ts,)
    ).fetchall()
    mejor: Dict[tuple, tuple] = {}
    for did, ts, tipo, muro, conf in dets:
        clave = (_dia_utc(ts), tipo, muro)
        if clave not in mejor or (conf or 0) > (mejor[clave][1] or 0):
            mejor[clave] = (did, conf)
    conservar = {v[0] for v in mejor.values()}
    a_botar = [d[0] for d in dets if d[0] not in conservar]
    if a_botar:
        stats["detecciones_colapsadas"] = len(a_botar)
        if not dry_run:
            conn.executemany(
                "DELETE FROM TBL_DETECCIONES WHERE id = ?", [(i,) for i in a_botar]
            )

    if not dry_run:
        conn.commit()
    conn.close()

    if dry_run:
        # Todo lo de abajo recalcula y PERSISTE tablas derivadas: en seco se
        # omite y se declara, no se salta en silencio.
        stats["saltados"] += [
            "correlaciones_padre", "correlaciones_omega", "sesgo_aprendizaje",
            "orden_precursores", "secuencia_nodos", "poda_cimatica",
        ]
        logger.info(
            "[DRY_RUN] Barrido: se omite recálculo de correlaciones/sesgo/"
            "orden/secuencia y poda cimática — nada se escribe"
        )
    else:
        # Correlaciones del Padre y Omega, sesgo de todos los bots
        stats["correlaciones_padre"] = construir_correlaciones_padre(db_path)
        stats["correlaciones_omega"] = construir_correlaciones_omega(db_path)
        stats["sesgo_aprendizaje"] = evaluar_sesgo_aprendizaje(db_path)

        # El Padre también ve el ORDEN en que se presentaron los precursores y
        # discierne si la secuencia importa o es indiferente (contando).
        stats["orden_precursores"] = analizar_orden_precursores(db_path)

        # Y la SECUENCIA DE NODOS: la ruta espacial por la que se propaga la
        # energía. Rutas globales (que preceden a distintos tipos) = cimática
        # organizada; locales = causas específicas.
        stats["secuencia_nodos"] = analizar_secuencia_nodos(db_path)

        # Poda cimática: la línea base es TODA la telemetría, pero el patrón
        # que tras su gracia nunca se asoció a un evento es ruido → se elimina.
        try:
            from sentinel_omega.core.firmas.cimatica import poda_cimatica
            conn_poda = conexion_de_lote(db_path)
            stats["cimatica_podados"] = poda_cimatica(conn_poda)
            conn_poda.close()
        except Exception as e:
            logger.warning(f"Poda cimática falló (non-blocking): {sin_credenciales(e)}")

    logger.info(f"Barrido diario: {stats}")

    # Volcado 24h: telemetría viva → histórico + cascada
    try:
        if dry_run:
            stats["saltados"] += ["wal_vaciado", "competencia",
                                  "aprendizaje_incremental"]
        else:
            # Antes del volcado: pasar los sismos vivos a la memoria. Si esto no
            # corre, el sistema sigue observando pero deja de aprender --- la última
            # firma nueva era del 23-sep y ningún sismo posterior al 3-sep había
            # entrado (medido el 2026-09-25).
            # Vaciado de medianoche: el barrido corre a las 00:00, así que el WAL
            # empieza el día en cero aunque el disparador por tamaño no se haya
            # disparado nunca. Va PRIMERO: el resto del barrido escribe bastante, y
            # vaciar antes deja ese trabajo sobre un registro limpio.
            try:
                from sentinel_omega.config.sentinel_config import load_config
                from sentinel_omega.infrastructure.database.wal import volcar_wal
                if bool(getattr(getattr(load_config(), "wal", None), "vaciado_diario", True)):
                    stats["wal"] = volcar_wal(db_path, modo="TRUNCATE")
                    logger.info("Vaciado de medianoche del WAL: %s", stats["wal"])
                else:
                    logger.info("Vaciado diario del WAL desactivado por configuración")
            except Exception as e:  # noqa: BLE001 — el barrido sigue sin esto
                logger.warning("Vaciado del WAL falló (non-blocking): %s", sin_credenciales(e))

            # La foto del perfil de competencia, una por barrido. Sin historia, el
            # Padre solo puede reaccionar al ultimo numero y un bot que empeora
            # despacio no se nota.
            try:
                from sentinel_omega.core.juez.pesos import guardar_competencia
                _c = conexion_de_lote(db_path)
                stats["competencia_guardada"] = guardar_competencia(_c)
                _c.close()
            except Exception as e:  # noqa: BLE001 — el barrido sigue sin esto
                logger.warning("No se pudo guardar la competencia: %s", sin_credenciales(e))

            # Castigo contra el azar, EN SOMBRA: se anota cada noche junto al
            # peso real para compararlos. No cambia ningún voto (2026-12-15).
            try:
                from sentinel_omega.core.juez.castigo_azar import guardar_sombra
                _c = conexion_de_lote(db_path)
                try:
                    stats["castigo_sombra"] = guardar_sombra(_c)
                finally:
                    _c.close()
            except Exception as e:  # noqa: BLE001 — el barrido sigue sin esto
                logger.warning("Castigo en sombra falló: %s", sin_credenciales(e))

        # El catálogo volcánico NASA (MSVOLSO2L4, versión nueva cada pocas
        # semanas) solo se bajaba en el backcast manual: erupciones nuevas
        # nunca llegaban a la Fase 1b (hallazgo 2026-12-14). Idempotente.
        if not dry_run:
            try:
                from sentinel_omega.infrastructure.pipeline.backcast import (
                    extraer_desgasificacion_volcanica,
                    ingerir_desgasificacion,
                )
                _c = conexion_de_lote(db_path)
                try:
                    stats["desgasificacion"] = ingerir_desgasificacion(
                        _c, extraer_desgasificacion_volcanica()
                    )
                finally:
                    _c.close()
            except Exception as e:  # noqa: BLE001 — el barrido sigue sin esto
                logger.warning("Ingesta volcánica NASA falló (non-blocking): %s", sin_credenciales(e))
                stats["desgasificacion"] = {"error": f"{type(e).__name__}: {e}"}

        # La tabla astronómica la sembraba solo el backcast (hasta 2025) y
        # nadie la extendía: los eventos de 2026 quedaron sin rasgos
        # astronómicos (hallazgo 2026-12-14). Se extiende antes de aprender.
        try:
            from sentinel_omega.core.astronomia_extension import extender_astronomia
            stats["astronomia"] = extender_astronomia(db_path, dry_run=dry_run)
        except Exception as e:  # noqa: BLE001 — el barrido sigue sin esto
            logger.warning("Extensión astronómica falló (non-blocking): %s", sin_credenciales(e))
            stats["astronomia"] = {"error": f"{type(e).__name__}: {e}"}

        # A2 (2026-12-14): ficha UVG de cada nodo — ideal RTC-62, relieve
        # ETOPO1 (solo si falta), clase, estado por actividad propia,
        # intensidad 30 d (reemplaza la saturación congelada desde 2026-08-16)
        # y enlaces hermano a 48 h. Tablas derivadas; no toca firmas.
        if not dry_run:
            try:
                from sentinel_omega.infrastructure.pipeline.red_uvg import actualizar_red
                _c = conexion_de_lote(db_path)
                try:
                    stats["red_uvg"] = actualizar_red(_c)
                finally:
                    _c.close()
            except Exception as e:  # noqa: BLE001 — el barrido sigue sin esto
                logger.warning("Red UVG falló (non-blocking): %s", sin_credenciales(e))
                stats["red_uvg"] = {"error": f"{type(e).__name__}: {e}"}

        # A3 (2026-12-14): deformación volcánica InSAR real (COMET-LiCSAR,
        # Sentinel-1), pares de ~1 año por volcán con erupción desde 2014-10.
        # Cadencia semanal interna (`insar_licsar.CADENCIA_DIAS`): LiCSAR
        # publica con meses de rezago. Estado lento por volcán; no entra al
        # vector de ningún bot hasta medir su habilidad (`habilidad` en stats).
        if not dry_run:
            try:
                from sentinel_omega.infrastructure.pipeline.insar_licsar import actualizar_insar
                _c = conexion_de_lote(db_path)
                try:
                    stats["insar"] = actualizar_insar(_c)
                finally:
                    _c.close()
            except Exception as e:  # noqa: BLE001 — el barrido sigue sin esto
                logger.warning("InSAR falló (non-blocking): %s", sin_credenciales(e))
                stats["insar"] = {"error": f"{type(e).__name__}: {e}"}

        # A4 (2026-12-15): focos térmicos MODIS (NASA FIRMS) en cada cumbre. Solo
        # los días que falten; la historia 2001→ se carga una vez a mano
        # (`firms_volcanes --historia`). Tampoco entra al vector de ningún bot.
        if not dry_run:
            try:
                from sentinel_omega.infrastructure.pipeline.firms_volcanes import actualizar_firms
                _c = conexion_de_lote(db_path)
                try:
                    stats["firms"] = actualizar_firms(_c)
                finally:
                    _c.close()
            except Exception as e:  # noqa: BLE001 — el barrido sigue sin esto
                logger.warning("FIRMS falló (non-blocking): %s", sin_credenciales(e))
                stats["firms"] = {"error": f"{type(e).__name__}: {sin_credenciales(e)}"}

        # Promover en seco cuenta lo que entraría (promover_eventos_vivos ya
        # respeta dry_run y no escribe).
        stats["eventos_promovidos"] = promover_eventos_vivos(
            db_path, dry_run=dry_run
        )
        # Y acto seguido, aprenderlos. Promover sin aprender deja los datos en
        # la memoria sin convertirlos en firmas, que es lo que el sistema usa
        # para reconocer. Medido el 2026-10-29: la corrida COMPLETA tarda
        # 3.35 h (186.806 eventos; 12,064 s de entrenamiento, 205 min en
        # total, en SERIE — estado/REPORTE_REBUILD.md) y por eso nunca se
        # programó; la incremental tardó 190 s con 22 días acumulados y
        # dejó 89 firmas nuevas.
        if not dry_run:
            try:
                from sentinel_omega.infrastructure.pipeline.entrenamiento import (
                    entrenar_incremental,
                )
                stats["aprendizaje"] = entrenar_incremental(db_path)
            except Exception as e:  # noqa: BLE001 — el barrido sigue sin esto
                logger.warning("Aprendizaje incremental falló (non-blocking): %s", sin_credenciales(e))
                stats["aprendizaje"] = {"error": f"{type(e).__name__}: {e}"}
            # Erupciones y tormentas (Fase 1b): solo corrían en el rebuild
            # completo y el catálogo se congeló el 2026-10-04 (hallazgo
            # 2026-12-14).
            try:
                from sentinel_omega.infrastructure.pipeline.entrenamiento import (
                    entrenar_incremental_no_sismico,
                )
                stats["aprendizaje_no_sismico"] = entrenar_incremental_no_sismico(db_path)
            except Exception as e:  # noqa: BLE001 — el barrido sigue sin esto
                logger.warning("Aprendizaje no sísmico falló (non-blocking): %s", sin_credenciales(e))
                stats["aprendizaje_no_sismico"] = {"error": f"{type(e).__name__}: {e}"}
        stats["volcado_vivo"] = volcar_telemetria_viva(
            db_path, run_cascada=True, dry_run=dry_run
        )
    except Exception as e:
        logger.warning(f"Volcado telemetría viva falló (no bloquea barrido): {sin_credenciales(e)}")
        stats["volcado_vivo"] = {"error": str(e)}

    return stats


# ── Tabla de correlaciones del Padre ─────────────────────────────────────────

CORRELACION_MIN_N = 50


def _patron_padre(f: dict) -> str:
    """Discretiza el vector cruzado del Padre en qué DOMINIOS estaban activos."""
    flags = []
    kp = max(f.get("kp_max", 0) or 0, f.get("kp_max_72h", 0) or 0)
    bz = f.get("bz_min", 0) or 0
    prot = f.get("proton_max", 0) or 0
    if kp >= 4 or bz <= -8 or prot >= 100:
        flags.append("SOLAR")
    elif kp < 2 and abs(bz) < 3:
        flags.append("CALMA")
    if (f.get("sismo_count_win", 0) or 0) >= 3 or \
       (f.get("sismo_max_mag_win", 0) or 0) >= 4.5:
        flags.append("SISMICO")
    if (f.get("so2_kt_win", 0) or 0) > 0 or (f.get("erupciones_win", 0) or 0) > 0:
        flags.append("DESGAS")
    if (f.get("btc_volatilidad", 0) or 0) >= 5 or \
       (f.get("btc_vol_max", 0) or 0) >= 15:
        flags.append("FINANCIERO")
    return "+".join(flags) if flags else "DIFUSO"


def construir_correlaciones_padre(db_path: str, min_n: int = CORRELACION_MIN_N) -> Dict:
    """Colapsa las firmas del Padre en correlaciones patrón×clase con conteos.
    Solo se conservan correlaciones significativas (n >= min_n).
    """
    import json as _json

    conn = conexion_de_lote(db_path)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS tbl_correlaciones_padre ("
        "patron TEXT, event_class TEXT, n INTEGER, fuerza REAL, "
        "actualizada_at TEXT DEFAULT (datetime('now')), "
        "PRIMARY KEY (patron, event_class))"
    )

    conteo: Dict[tuple, int] = {}
    for feats_json, clase, rec in conn.execute(
        "SELECT features_json, event_class, recurrencia "
        "FROM view_firmas WHERE bot_name = 'padre'"
    ):
        try:
            patron = _patron_padre(_json.loads(feats_json))
        except Exception:
            continue
        conteo[(patron, clase)] = conteo.get((patron, clase), 0) + (rec or 1)

    total = sum(conteo.values()) or 1
    conn.execute("DELETE FROM tbl_correlaciones_padre")
    filas = [
        (p, c, n, round(n / total, 4))
        for (p, c), n in conteo.items() if n >= min_n
    ]
    conn.executemany(
        "INSERT INTO tbl_correlaciones_padre (patron, event_class, n, fuerza) "
        "VALUES (?,?,?,?)", filas,
    )
    conn.commit()
    conn.close()
    stats = {"patrones_totales": len(conteo), "significativos": len(filas),
             "descartados": len(conteo) - len(filas)}
    logger.info(f"Correlaciones del Padre: {stats}")
    return stats


# ── Tabla de correlaciones de Omega ──────────────────────────────────────────
# Omega tiene su propia tabla de correlaciones, completamente independiente
# del Padre y de los otros bots. Esto permite evaluar su autonomía real.

CORRELACION_OMEGA_MIN_N = 30  # umbral más bajo: Omega es nuevo, necesita menos evidencia


def _patron_omega(f: dict) -> str:
    """
    Discretiza el vector de Omega en dominios activos.
    Omega observa el vector completo, igual que el Padre,
    pero su tabla de correlaciones es independiente.
    """
    flags = []
    kp = max(f.get("kp_max", 0) or 0, f.get("kp_max_72h", 0) or 0)
    bz = f.get("bz_min", 0) or 0
    prot = f.get("proton_max", 0) or 0
    # D4 H1 (2026-11-12): None es "sin dato", no 0. El viejo
    # `f.get("schumann_mean", 0) or 0` convertía la ausencia en una
    # medición de 0. La guarda de abajo conserva el comportamiento
    # (None nunca dispara SCHUMANN, igual que 0.0) sin borrar la
    # distinción: el único consumidor es construir_correlaciones_omega,
    # que solo usa la presencia del flag en el patrón, no el valor.
    sch = f.get("schumann_mean")
    if kp >= 4 or bz <= -8 or prot >= 100:
        flags.append("SOLAR")
    elif kp < 2 and abs(bz) < 3:
        flags.append("CALMA")
    if sch is not None and sch > 8.5:
        flags.append("SCHUMANN")  # resonancia Schumann elevada
    if (f.get("sismo_count_win", 0) or 0) >= 3 or \
       (f.get("sismo_max_mag_win", 0) or 0) >= 4.5:
        flags.append("SISMICO")
    if (f.get("so2_kt_win", 0) or 0) > 0 or (f.get("erupciones_win", 0) or 0) > 0:
        flags.append("DESGAS")
    if (f.get("btc_volatilidad", 0) or 0) >= 5:
        flags.append("FINANCIERO")
    fase = f.get("fase_lunar", -1) or -1
    if 0 <= fase <= 0.1 or fase >= 0.9:  # luna nueva
        flags.append("LUNA_NUEVA")
    elif 0.45 <= fase <= 0.55:           # luna llena
        flags.append("LUNA_LLENA")
    return "+".join(flags) if flags else "DIFUSO"


def construir_correlaciones_omega(db_path: str, min_n: int = CORRELACION_OMEGA_MIN_N) -> Dict:
    """
    Colapsa las firmas de Omega en su propia tabla de correlaciones.
    Es el equivalente de construir_correlaciones_padre pero SOLO para Omega.
    Se distingue por:
      - Umbral más bajo (min_n=30 vs 50 del Padre: Omega es nuevo).
      - Patrón incluye fase lunar y resonancia Schumann.
      - Tabla separada: tbl_correlaciones_omega.
    """
    import json as _json

    conn = conexion_de_lote(db_path)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS tbl_correlaciones_omega ("
        "patron TEXT, event_class TEXT, n INTEGER, fuerza REAL, "
        "actualizada_at TEXT DEFAULT (datetime('now')), "
        "PRIMARY KEY (patron, event_class))"
    )

    conteo: Dict[tuple, int] = {}
    for feats_json, clase, rec in conn.execute(
        "SELECT features_json, event_class, recurrencia "
        "FROM view_firmas WHERE bot_name = 'omega'"
    ):
        try:
            patron = _patron_omega(_json.loads(feats_json))
        except Exception:
            continue
        conteo[(patron, clase)] = conteo.get((patron, clase), 0) + (rec or 1)

    total = sum(conteo.values()) or 1
    conn.execute("DELETE FROM tbl_correlaciones_omega")
    filas = [
        (p, c, n, round(n / total, 4))
        for (p, c), n in conteo.items() if n >= min_n
    ]
    conn.executemany(
        "INSERT INTO tbl_correlaciones_omega (patron, event_class, n, fuerza) "
        "VALUES (?,?,?,?)", filas,
    )
    conn.commit()
    conn.close()
    stats = {"patrones_totales": len(conteo), "significativos": len(filas),
             "descartados": len(conteo) - len(filas)}
    logger.info(f"Correlaciones de Omega: {stats}")
    return stats


# ── Sesgo de aprendizaje ──────────────────────────────────────────────────────

SESGO_MUESTRA = 400
SESGO_MAX_CASTIGOS_PADRE = 3
SESGO_MAX_CASTIGOS_OMEGA = 3  # mismo límite; Omega también se castiga si no aprende causal

# ─── La mitad que faltaba: la CALMA (2026-10-07) ─────────────────────────────
#
# Esta medición existe para detectar el sesgo alarmista, y lo estaba
# premiando. La muestra eran 400 EVENTOS y nada más ---
# `WHERE sismo_max_mag >= 4.5` --- así que `recon_causal` es RECALL sin
# precisión: un bot cuyas firmas emparejen con todo saca 1,0 y queda como el
# mejor.
#
# Medido ese día con las mismas firmas consolidadas y el mismo
# `SIMILARITY_ALERT`, pero sobre 400 ventanas de CALMA:
#
#     bot      recon_causal (eventos)   empareja en CALMA
#     alfa1                   99,75 %             100,0 %
#     beta1                   99,75 %             100,0 %
#     beta2                   51,62 %              99,8 %
#     omega                   99,75 %             100,0 %
#     loki                    44,89 %              99,2 %
#     padre                   99,00 %              98,8 %
#     delta                   88,61 %              33,0 %
#
# `loki` empareja el 99,2 % de la calma y solo el 44,9 % de los eventos: su
# memoria responde MÁS a la calma. Y las distribuciones de similitud eran
# idénticas --- en eventos la mediana iba de 0,896 a 0,941 y en calma de 0,877 a
# 0,965 ---, así que se concluyó que **no había umbral que separe**.
#
# ⚠ ESA CONCLUSIÓN YA NO ES CIERTA, y hay que decirlo donde se escribió porque
# se lee como un hecho vigente. Las cifras de arriba son de ANTES del rebuild
# del 2026-10-08 y con la fuga de procedencia abierta. Vueltas a medir el
# 2026-10-09, con las mismas firmas consolidadas y la misma función:
#
#     bot      med EVENTO   med CALMA   p5 calma   p95 calma
#     alfa1        0,733       0,733      0,617      0,840
#     beta1        0,618       0,510      0,349      0,691
#     omega        0,689       0,683      0,468      0,851
#     loki         0,631       0,623      0,453      0,790
#     padre        0,644       0,603      0,501      0,710
#
# Las distribuciones bajaron 0,25-0,35 y **beta1 y el padre SÍ separan** ahora
# (0,618 contra 0,510 y 0,644 contra 0,603). Lo que no separa a ningún umbral
# es alfa1, con las dos medianas en 0,733 --- coherente con su AUC de 0,490.
#
# Por eso `SIMILARITY_ALERT` pasó de 0,80 a **0,75**: con las distribuciones
# donde están hoy, 0,80 cae en la cola y 0,75 justo por encima del p95 de la
# calma de los bots con señal. La calibración entera está en la constante.
#
# La lección de proceso: una medición con fecha sigue siendo verdad SOBRE SUS
# DATOS, y deja de serlo cuando los datos cambian. El rebuild movió los datos.
#
# La causa está en `similitud`: es una media sobre todas las dimensiones, y los
# rasgos que discriminan quedan diluidos entre los que son casi iguales en todo
# el planeta a cualquier hora (Kp, Schumann, fase lunar). Por eso `beta1`, con
# 16 columnas sísmicas de nodo, empareja la calma MÁS que los eventos: añadir
# columnas a una media no la hace discriminar.
#
# Desde hoy la medición trae las dos mitades y una GANANCIA. Un reconocimiento
# del 99,75 % con falsa alarma del 100 % es ganancia 0, y así se lee.
SESGO_MUESTRA_CALMA = 400
SESGO_HORIZONTE_CALMA_H = 190   # el lag aprendido de SISMO_M6


def evaluar_sesgo_aprendizaje(
    db_path: str,
    muestra: int = SESGO_MUESTRA,
    aplicar_castigo: bool = True,
) -> Dict:
    """aplicar_castigo=False para mediciones de LÍNEA BASE (p. ej. el 'pre'
    del entrenamiento): mide realidad vs fantasía sin disciplinar al Padre."""
    import json as _json
    from sentinel_omega.core.firmas.signature_engine import (
        SIMILARITY_ALERT, _filtro_exigible, extraer_features_ventana, similitud,
        umbral_para, evaluar_firma, _tiene_columna_bandas,
    )
    from sentinel_omega.core.firmas import bandas as _bandas
    from sentinel_omega.infrastructure.pipeline.entrenamiento import BOT_FEATURES
    from sentinel_omega.core.juez.pesos import castigar

    conn = conexion_de_lote(db_path)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS tbl_sesgo_aprendizaje ("
        "bot TEXT PRIMARY KEY, n INTEGER, recon_insample REAL, recon_causal REAL, "
        "sesgo REAL, castigos INTEGER, evaluada_at TEXT DEFAULT (datetime('now')))"
    )
    # Migración forward-only (regla 5): las tres columnas de la mitad que
    # faltaba. Una base vieja se lee igual; estas salen NULL hasta la siguiente
    # evaluación.
    _cols = {r[1] for r in conn.execute("PRAGMA table_info(tbl_sesgo_aprendizaje)")}
    for _c, _t in (("n_calma", "INTEGER"), ("falsa_alarma", "REAL"),
                   ("ganancia", "REAL"),
                   # `n=0` significaba DOS cosas y la tabla no las separaba:
                   # «este bot no tiene memoria» y «tiene memoria y ninguna
                   # discrimina». El log sí lo decía desde el 2026-10-08, pero
                   # el log no es lo que leen los reportes ni `/api/sesgo`.
                   # Con esto, `n=0` junto a `consolidadas_sin_exigir=14958`
                   # se lee como lo que es: el peor estado, no el neutro.
                   ("consolidadas_sin_exigir", "INTEGER")):
        if _c not in _cols:
            conn.execute(f"ALTER TABLE tbl_sesgo_aprendizaje ADD COLUMN {_c} {_t}")
    from sentinel_omega.infrastructure.database import por_modelo as _pm
    _pm.asegurar(conn)   # vistas por modelo (2026-12-22)

    # Incluye 'omega' en el dominio de evaluación aunque no esté en BOT_FEATURES
    # (Omega usa None como keys → vector completo)
    bots_evaluar = dict(BOT_FEATURES)
    if "omega" not in bots_evaluar:
        bots_evaluar["omega"] = None  # None → vector completo (igual que el Padre)
    # Loki: evaluar con vector completo (None keys = vector completo)
    if "loki" not in bots_evaluar:
        bots_evaluar["loki"] = None

    # Firmas consolidadas por bot + timestamp más temprano de su memoria.
    # El t0 (primer avistamiento) sale de MIN(ts_evento) en la tabla hija —
    # antes se parseaba el array eventos_json entero solo para el mínimo.
    firmas: Dict[str, list] = {}
    # Bandas (2026-12-14): misma vara que el aviso. Sin bandas activas la
    # banda viaja como None y `evaluar_firma` es la similitud relativa contra
    # `umbral_para(bot)`, exactamente lo de antes.
    con_b = _bandas.BANDAS_ACTIVAS and _tiene_columna_bandas(conn)
    if con_b:
        _bandas.cargar_si_hace_falta(conn)
    for firma_id, bot, feats, banda_s in conn.execute(
        "SELECT firma_id, bot_name, features_json, "
        + ("bandas_json" if con_b else "NULL") + " FROM view_firmas "
        # EXIGIBLES, no solo consolidadas (2026-10-08). Si esta medición usara
        # un conjunto distinto del que el sistema consulta por
        # `consolidadas()`, estaría midiendo ---y castigando por--- una memoria
        # que ya no se usa. Es la misma regla que gobierna todo este archivo:
        # medir lo que de verdad decide.
        "WHERE estado = 'consolidada'"
        + _filtro_exigible(conn)
    ):
        try:
            f = _json.loads(feats)
            row = conn.execute(
                "SELECT MIN(ts_evento) FROM view_firma_eventos WHERE firma_id = ?",
                (firma_id,),
            ).fetchone()
            t0 = row[0] if row else None
        except Exception:
            continue
        firmas.setdefault(bot, []).append((f, t0, _bandas.banda_desde_json(banda_s)))

    # Muestra de eventos repartida por toda la línea de tiempo
    todos = conn.execute(
        "SELECT timestamp_blk, id_nodo FROM mat_sismicidad_hora_nodo "
        "WHERE sismo_max_mag >= 4.5 ORDER BY timestamp_blk"
    ).fetchall()
    if not todos:
        conn.close()
        return {"eventos": 0}
    paso = max(1, len(todos) // muestra)
    eventos = todos[::paso]

    # ── La otra mitad: ventanas de CALMA, para que el reconocimiento se pueda
    # leer contra algo. Sin esto la medición premia al que empareja con todo.
    import bisect as _bisect
    import datetime as _dtm
    import random as _rnd

    por_nodo_ev: Dict[int, list] = {}
    for _ts, _nd in todos:
        por_nodo_ev.setdefault(int(_nd), []).append(str(_ts))
    horas = [r[0] for r in conn.execute(
        "SELECT timestamp_blk FROM view_clima_espacial ORDER BY timestamp_blk")]
    from sentinel_omega.core.shared.geometria_uvg import MATRIZ_UVG_125
    nodos_reales = [int(nd["id"]) for nd in MATRIZ_UVG_125 if nd["tipo"] == "real"]
    _rng = _rnd.Random(SESGO_MUESTRA)

    def _es_calma(ts: str, nodo: int) -> bool:
        lista = por_nodo_ev.get(int(nodo))
        if not lista:
            return True
        i = _bisect.bisect_right(lista, ts)
        if i >= len(lista):
            return True
        try:
            t0 = _dtm.datetime.strptime(ts[:16], "%Y-%m-%d %H:%M")
        except ValueError:
            return False
        tope = (t0 + _dtm.timedelta(hours=SESGO_HORIZONTE_CALMA_H)
                ).strftime("%Y-%m-%d %H:%M")
        return lista[i] > tope

    calmas: list = []
    intentos = 0
    while horas and nodos_reales and len(calmas) < SESGO_MUESTRA_CALMA and intentos < 15 * SESGO_MUESTRA_CALMA:
        intentos += 1
        ts = horas[_rng.randrange(len(horas))]
        nodo = nodos_reales[_rng.randrange(len(nodos_reales))]
        if not _es_calma(ts, nodo):
            continue
        calmas.append((ts, nodo))
    if len(calmas) < SESGO_MUESTRA_CALMA:
        logger.warning(
            "sesgo: solo %d ventanas de calma de %d pedidas tras %d intentos "
            "--- la falsa alarma sale con menos resolución",
            len(calmas), SESGO_MUESTRA_CALMA, intentos)

    conteo = {b: {"n": 0, "insample": 0, "causal": 0,
                  "n_calma": 0, "falsa": 0} for b in bots_evaluar}
    for ts, nodo in eventos:
        feats = extraer_features_ventana(conn, ts, nodo)
        if not feats:
            continue
        for bot, keys in bots_evaluar.items():
            fs = firmas.get(bot)
            if not fs:
                continue
            sub = feats if keys is None else {k: feats[k] for k in keys if k in feats}
            if not sub:
                continue
            u_bot = umbral_para(bot)

            def _rec(f, banda):
                s_, u_ = evaluar_firma(sub, f, banda, bot, u_bot)
                return s_ >= u_

            c = conteo[bot]
            c["n"] += 1
            if any(_rec(f, b) for f, _, b in fs):
                c["insample"] += 1
            if any(_rec(f, b) for f, t0, b in fs if t0 and t0 < ts):
                c["causal"] += 1

    # La misma pregunta, sobre ventanas que NO fueron seguidas de nada. Se usa
    # `best_causal` igual que arriba, para comparar peras con peras.
    for ts, nodo in calmas:
        feats = extraer_features_ventana(conn, ts, nodo)
        if not feats:
            continue
        for bot, keys in bots_evaluar.items():
            fs = firmas.get(bot)
            if not fs:
                continue
            sub = feats if keys is None else {k: feats[k] for k in keys if k in feats}
            if not sub:
                continue
            c = conteo[bot]
            c["n_calma"] += 1
            u_bot = umbral_para(bot)
            if any(s_ >= u_ for s_, u_ in (
                    evaluar_firma(sub, f, b, bot, u_bot)
                    for f, t0, b in fs if t0 and t0 < ts)):
                c["falsa"] += 1

    resultado = {}
    for bot, c in conteo.items():
        if c["n"] == 0:
            # Bots sin firmas consolidadas todavía (p.ej. alfa2/jupiter/loki,
            # que no tienen backcast histórico y solo acumulan en vivo): no
            # hay nada que medir de verdad, pero se persiste una fila con
            # n=0 / valores NULL en vez de omitirlos en silencio — antes
            # quedaban invisibles en tbl_sesgo_aprendizaje y en /api/sesgo
            # aunque el resto del pipeline (Fase 2/auditoria) ya los evalúa.
            # Distinguir «todavía no tiene memoria» de «tiene memoria y NINGUNA
            # es exigible», que son dos cosas muy distintas y aquí salían
            # iguales. El segundo caso es el peor estado posible y además deja
            # al bot INMUNE al castigo por no tener nada que medir --- el mismo
            # patrón de «el que no opina no puede ser castigado» que deformó la
            # disciplina en 2026-09-26. No se castiga desde aquí (sería un
            # castigo sobre un dato que no se tomó), pero que se vea.
            #
            # El conteo se calcula ANTES del INSERT y VIAJA EN LA FILA: hasta el
            # 2026-10-09 salía solo por el log, y el log no es lo que leen los
            # reportes ni `/api/sesgo`.
            cons = conn.execute(
                "SELECT COUNT(*) FROM view_firmas WHERE bot_name=? AND "
                "estado='consolidada'", (bot,)).fetchone()[0]
            conn.execute(
                "INSERT OR REPLACE INTO tbl_sesgo_aprendizaje "
                "(bot, n, recon_insample, recon_causal, sesgo, castigos, "
                " n_calma, falsa_alarma, ganancia, consolidadas_sin_exigir) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                (bot, 0, None, None, None, 0, 0, None, None, int(cons)),
            )
            resultado[bot] = {"insample": None, "causal": None, "sesgo": None,
                               "castigos": 0, "n": 0,
                               "consolidadas_sin_exigir": int(cons)}
            if cons:
                logger.error(
                    "%s: tiene %d firmas consolidadas y NINGUNA exigible --- "
                    "su memoria recurre pero no discrimina, así que no hay nada "
                    "que medir y queda INMUNE al castigo. Es el peor estado, no "
                    "el neutro.", bot, cons)
            continue
        insample = c["insample"] / c["n"]
        causal = c["causal"] / c["n"]
        sesgo = insample - causal
        # La ganancia es lo que hay que leer: reconocer el 99,75 % de los
        # eventos emparejando el 100 % de la calma es ganancia CERO.
        falsa = (c["falsa"] / c["n_calma"]) if c["n_calma"] else None
        ganancia = None if falsa is None else causal - falsa
        castigos = 0
        # Padre y Omega se castigan si su reconocimiento causal es bajo
        # (solo en evaluaciones disciplinarias, no en líneas base 'pre')
        #
        # El castigo va sobre la GANANCIA, no sobre el recall (2026-10-07, por
        # orden del operador).
        #
        # La fórmula anterior era `round((1 - causal) * 3)` y estaba MUERTA: con
        # el causal de padre en 0,99 daba `round(0,03) = 0`, y con el de omega
        # en 0,9975, 0. Los nueve bots tenían `castigos = 0` en la tabla.
        #
        # Y no era un ajuste de constante: solo podía castigar al que NO
        # reconoce, nunca al que alarma de más. Como la memoria empareja el
        # 100 % de la calma, el reconocimiento es alto POR alarmismo, así que la
        # disciplina estaba cableada contra el fallo opuesto al que hay.
        #
        # `ganancia = causal - falsa_alarma` sí paga el alarmismo: reconocer el
        # 99,75 % de los eventos emparejando el 100 % de la calma es ganancia 0
        # y se lleva el castigo entero. Con la calma sin medir se cae a la
        # fórmula vieja, diciéndolo --- es mejor el castigo inalcanzable que uno
        # inventado sobre un dato que no se tomó.
        if aplicar_castigo and bot in ("padre", "omega"):
            max_cast = SESGO_MAX_CASTIGOS_PADRE if bot == "padre" else SESGO_MAX_CASTIGOS_OMEGA
            if ganancia is None:
                logger.warning(
                    "%s: sin ventanas de calma medidas, el castigo cae a la "
                    "fórmula vieja sobre el recall --- que con causal %.3f es "
                    "practicamente inalcanzable", bot, causal)
                base_castigo = causal
            else:
                base_castigo = max(0.0, ganancia)
            castigos = min(max_cast, round((1.0 - base_castigo) * max_cast))
            for _ in range(castigos):
                castigar(conn, bot, es_padre=(bot == "padre"), gravedad=1.0)
        conn.execute(
            "INSERT OR REPLACE INTO tbl_sesgo_aprendizaje "
            "(bot, n, recon_insample, recon_causal, sesgo, castigos, "
            " n_calma, falsa_alarma, ganancia) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (bot, c["n"], round(insample, 4), round(causal, 4), round(sesgo, 4),
             castigos, c["n_calma"],
             None if falsa is None else round(falsa, 4),
             None if ganancia is None else round(ganancia, 4)),
        )
        resultado[bot] = {"insample": round(insample, 3), "causal": round(causal, 3),
                          "sesgo": round(sesgo, 3), "castigos": castigos,
                          "falsa_alarma": None if falsa is None else round(falsa, 3),
                          "ganancia": None if ganancia is None else round(ganancia, 3)}
        if ganancia is not None and ganancia <= 0.0:
            logger.error(
                "%s: reconocimiento causal %.1f %% con falsa alarma %.1f %% --- "
                "ganancia %+.3f. Su memoria NO discrimina: empareja la calma "
                "igual o más que los eventos, así que el reconocimiento alto no "
                "es aprendizaje, es alarmismo.",
                bot, 100 * causal, 100 * falsa, ganancia)
    conn.commit()
    conn.close()
    logger.info(f"Sesgo de aprendizaje (realidad vs fantasía): {resultado}")
    return {"eventos": len(eventos), "por_bot": resultado}


# ── Discriminación por firma: ¿esta memoria distingue, o solo recurre? ───────
#
# La promoción `nueva → observada → recurrente → consolidada` va por
# RECURRENCIA (`ESTADO_POR_RECURRENCIA`), y nada más. Un patrón que reaparece
# en calma se consolida igual que uno que precede eventos, y el sistema llama
# «conocimiento exigible» a las consolidadas.
#
# Medido el 2026-10-07, firma a firma, contra 300 ventanas de evento y 300 de
# calma --- cuántas emparejan eventos MÁS que calma (`pe - pc`):
#
#     umbral   sobreviven de 4.164 muestreadas
#      >0,02        659  (15,8 %)
#      >0,05        189  ( 4,5 %)
#      >0,10         57  ( 1,4 %)
#      >0,20          0
#
# Por bot, a >0,05: beta1 105 de 400 (las de `sismo_*`), alfa1 25, delta 13,
# omega 11, beta2 7, padre 0 de 400, loki 0. O sea que de las 15.322 firmas
# consolidadas, la enorme mayoría es memoria que no distingue.
#
# Eso está AGUAS ARRIBA de todo lo demás que se midió ese día: del AUC 0,5 de
# los ocho modelos, del `recon_causal` del 99,75 % con falsa alarma del 100 %,
# y de los 159 falsos positivos. Ningún modelo ni ninguna métrica de similitud
# lo arregla mientras el criterio de promoción no mire la calma.
#
# Esta medición no reescribe `estado` --- la recurrencia sigue siendo un hecho
# --- sino la bandera `exigible`, que es el hecho de discriminación. Las dos
# cosas separadas y las dos medidas.
# La muestra sube a 1.200 el 2026-10-08, y no por gusto: el criterio pasó a ser
# RELATIVO (abajo) y un cociente estimado sobre 5 aciertos de 300 es ruido. Con
# 1.200 ventanas, la misma tasa mínima (1,7 %) descansa en 20 observaciones en
# vez de 5. Coste medido: 42 s con 300+300 sobre 30.372 firmas, ~170 s con
# 1.200+1.200. El barrido del lag ya tarda 240 s, así que cabe.
DISC_MUESTRA_EVENTO = 1200
DISC_MUESTRA_CALMA = 1200

# ─── El criterio es RELATIVO, no una diferencia absoluta (2026-10-08) ────────
#
# Lo pidió el operador tras una pregunta que el criterio viejo no aguantaba:
# **«estás matando al notificador»**. El padre es quien ve y quien avisa, y
# tenía 29.148 firmas ---el 72 % de toda la memoria del sistema--- con CERO
# exigibles. No porque no discriminara: porque no PODÍA pasar el umbral.
#
# `pe - pc >= 0,05` es una diferencia ABSOLUTA, y mide a todos los bots con la
# misma vara cuando viven en escalas distintas:
#
#     bot      pe (empareja eventos)   pc (calma)   pe/pc    exigibles (viejo)
#     padre          0,0040              0,0015     2,67x          0
#     beta1          0,0391              0,0138     2,83x        816
#     alfa1          0,1610              0,1477     1,09x        131
#     beta2          0,0305              0,0303     1,01x          0
#
# El padre discrimina 2,67x --- casi como beta1, el único bot con señal real ---
# y su diferencia máxima POSIBLE es 0,0040, porque ése es todo su `pe`. Nunca
# podía llegar a 0,05 ni siendo perfecto; su mejor firma de 21.079 se quedó en
# 0,0467. Y al revés: alfa1 cobraba 131 exigibles con un 1,09x, premiado por
# disparar mucho, no por distinguir.
#
# El cociente normaliza la escala de cada bot, que es lo que el operador pidió
# con «relativo dependiendo de cada bot». Calibrado sobre las 30.372 firmas
# medidas (regla dura 8), con >=5 aciertos de 300 y el lift suavizado:
#
#     bot      lift>=1,5   lift>=2,0   lift>=3,0      (hoy, absoluto)
#     padre       1.246       1.119         953             0
#     beta1       1.989       1.935       1.831           816
#     beta2         213          61          20             0
#     alfa1          48           7           1           131
#     omega          74          15           2            22
#     loki          131          47          14             8
#     delta         133          76          24             5
#
# Se elige **2,0**: «empareja eventos al menos el doble que calma», que es
# interpretable y es donde beta2 se derrumba (213 -> 61, los ciegos caen) sin
# que beta1 se mueva (1.989 -> 1.935). Y la validación que lo sostiene: el
# criterio relativo DEGRADA a alfa1 de 131 a 7, y la compuerta de habilidad
# ---medición independiente--- le dio AUC 0,490 contra 0,800 de beta1. Las dos
# mediciones concuerdan ahora; con el criterio absoluto se contradecían.
DISC_LIFT_MINIMO = 2.0

# Aciertos de evento mínimos para que el cociente signifique algo. Un lift
# calculado sobre 1 acierto de 1.200 contra 0 es infinito y es ruido. Con 20
# sobre 1.200 la tasa mínima queda en 1,7 % --- la misma del criterio viejo con
# 5 de 300 --- pero con cuatro veces la evidencia detrás.
DISC_MIN_ACIERTOS = 20


def _ventanas_evento_calma(conn, n_evento: int, n_calma: int, horizonte_h: int):
    """Las ventanas de EVENTO (M ≥ 4,5, repartidas por la línea de tiempo) y de
    CALMA (ninguna seguida de evento en `horizonte_h`) como vectores
    `_vector`. Extraída tal cual de `medir_discriminacion_firmas` (2026-12-14)
    para que la calibración del quórum mida con la MISMA muestra.
    Devuelve (vent_ev, vent_ca, motivo); motivo ≠ None = no hay con qué medir."""
    import bisect as _bisect
    import datetime as _dtm
    import random as _rnd

    from sentinel_omega.core.firmas.signature_engine import (
        _vector, extraer_features_ventana,
    )
    from sentinel_omega.core.shared.geometria_uvg import MATRIZ_UVG_125

    eventos_nodo = conn.execute(
        "SELECT timestamp_blk, id_nodo FROM mat_sismicidad_hora_nodo "
        "WHERE sismo_max_mag >= 4.5 ORDER BY timestamp_blk").fetchall()
    if not eventos_nodo:
        return [], [], "sin catálogo sísmico"
    por_nodo: Dict[int, list] = {}
    for _ts, _nd in eventos_nodo:
        por_nodo.setdefault(int(_nd), []).append(str(_ts))
    horas = [r[0] for r in conn.execute(
        "SELECT timestamp_blk FROM view_clima_espacial "
        "ORDER BY timestamp_blk")]
    reales = [int(nd["id"]) for nd in MATRIZ_UVG_125 if nd["tipo"] == "real"]
    if not horas or not reales:
        return [], [], "sin horas de clima o sin nodos"

    # Ventanas de EVENTO, repartidas por toda la línea de tiempo.
    paso = max(1, len(eventos_nodo) // n_evento)
    vent_ev = []
    for ts, nodo in eventos_nodo[::paso][:n_evento]:
        f = extraer_features_ventana(conn, ts, int(nodo))
        if f:
            vent_ev.append(_vector(f))

    # Ventanas de CALMA: ninguna seguida de evento en el horizonte.
    _rng = _rnd.Random(DISC_MUESTRA_CALMA)
    vent_ca = []
    intentos = 0
    while len(vent_ca) < n_calma and intentos < 15 * n_calma:
        intentos += 1
        ts = horas[_rng.randrange(len(horas))]
        nodo = reales[_rng.randrange(len(reales))]
        lista = por_nodo.get(nodo)
        if lista:
            i = _bisect.bisect_right(lista, ts)
            if i < len(lista):
                try:
                    t0 = _dtm.datetime.strptime(ts[:16], "%Y-%m-%d %H:%M")
                except ValueError:
                    continue
                tope = (t0 + _dtm.timedelta(hours=horizonte_h)
                        ).strftime("%Y-%m-%d %H:%M")
                if lista[i] <= tope:
                    continue
        f = extraer_features_ventana(conn, ts, nodo)
        if f:
            vent_ca.append(_vector(f))
    return vent_ev, vent_ca, None


def medir_discriminacion_firmas(
    db_path: str,
    n_evento: int = DISC_MUESTRA_EVENTO,
    n_calma: int = DISC_MUESTRA_CALMA,
    horizonte_h: int = SESGO_HORIZONTE_CALMA_H,
    min_recurrencia: int = 3,
    aplicar: bool = False,
) -> Dict:
    """Mide `pe`, `pc` y `pe - pc` por firma y marca `exigible`.

    `aplicar=False` (por defecto) MIDE y devuelve el reparto sin escribir nada:
    cambiar qué es exigible mueve lo que el Juez puede exigir, así que se ve
    antes de aplicarse. Con `aplicar=True` persiste las cuatro columnas.
    """
    import bisect as _bisect
    import datetime as _dtm
    import json as _json
    import random as _rnd

    import numpy as _np

    from sentinel_omega.core.firmas.signature_engine import (
        UMBRAL_DISCRIMINACION, _vector, umbral_para,
        asegurar_columnas_discriminacion, extraer_features_ventana,
        similitudes_contra, reconocimientos_contra, _tiene_columna_bandas,
    )
    from sentinel_omega.core.firmas import bandas as _bandas
    from sentinel_omega.core.shared.geometria_uvg import MATRIZ_UVG_125

    conn = conexion_de_lote(db_path)
    try:
        if aplicar:
            asegurar_columnas_discriminacion(conn)

        vent_ev, vent_ca, motivo = _ventanas_evento_calma(
            conn, n_evento, n_calma, horizonte_h)
        if motivo:
            return {"firmas": 0, "motivo": motivo}
        if len(vent_ev) < 30 or len(vent_ca) < 30:
            return {"firmas": 0,
                    "motivo": f"muestra insuficiente: {len(vent_ev)} eventos, "
                              f"{len(vent_ca)} calmas"}

        con_b = _bandas.BANDAS_ACTIVAS and _tiene_columna_bandas(conn)
        if con_b:
            _bandas.cargar_si_hace_falta(conn)
        filas = conn.execute(
            "SELECT firma_id, bot_name, features_json, "
            + ("bandas_json" if con_b else "NULL") + " FROM view_firmas "
            "WHERE recurrencia >= ?", (min_recurrencia,)).fetchall()
        if not filas:
            return {"firmas": 0, "motivo": "sin firmas con esa recurrencia"}
        ids = [r[0] for r in filas]
        bots = [r[1] for r in filas]
        M = _np.vstack([_vector(_json.loads(r[2])) for r in filas])
        # Bandas: (N, centro, M2) por firma, alineadas con M. Sin bandas
        # activas `reconocimientos_contra` es `similitudes_contra >= umbrales`.
        bandas_arr = None
        if con_b:
            _tr = [_bandas.arrays_de_banda(_bandas.banda_desde_json(r[3])) for r in filas]
            bandas_arr = tuple(_np.vstack([t[j] for t in _tr]) for j in range(3))
        # Umbrales por bot, alineados con las filas de M: la discriminación
        # mide cada firma con la banda de SU bot (A.13, 2026-12-05).
        umbrales = _np.array([umbral_para(b) for b in bots])

        # Por VENTANA contra todas las firmas: 600 pasadas sobre una matriz,
        # en vez de 40.000 pasadas sobre 600 filas.
        cuenta_ev = _np.zeros(len(ids), dtype=float)
        cuenta_ca = _np.zeros(len(ids), dtype=float)
        for v in vent_ev:
            cuenta_ev += reconocimientos_contra(v, M, umbrales, bots, bandas_arr)
        for v in vent_ca:
            cuenta_ca += reconocimientos_contra(v, M, umbrales, bots, bandas_arr)
        pe = cuenta_ev / len(vent_ev)
        pc = cuenta_ca / len(vent_ca)
        disc = pe - pc

        # El LIFT, suavizado con una pseudo-cuenta a cada lado: sin ella, una
        # firma con 1 acierto de evento y 0 de calma daría un cociente infinito
        # sobre una sola observación.
        lift = ((pe + 1.0 / len(vent_ev)) / (pc + 1.0 / len(vent_ca)))

        # Dos condiciones, y las dos hacen falta: que distinga (lift) y que haya
        # con qué medirlo (aciertos). La diferencia absoluta `disc` se sigue
        # guardando para poder comparar con el criterio viejo, pero ya NO decide.
        exig = (lift >= DISC_LIFT_MINIMO) & (cuenta_ev >= DISC_MIN_ACIERTOS)

        por_bot: Dict[str, Dict[str, int]] = {}
        for b, e, l, ce in zip(bots, exig, lift, cuenta_ev):
            d = por_bot.setdefault(
                b, {"n": 0, "exigibles": 0, "sin_aciertos": 0, "sin_lift": 0})
            d["n"] += 1
            d["exigibles"] += int(bool(e))
            # Por qué NO pasó, que es lo que permite distinguir «no discrimina»
            # de «no hay con qué medirlo» (regla dura 10).
            if not e:
                if ce < DISC_MIN_ACIERTOS:
                    d["sin_aciertos"] += 1
                else:
                    d["sin_lift"] += 1

        if aplicar:
            ahora = _dtm.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            conn.executemany(
                "UPDATE TBL_FIRMAS SET discrimina_pe=?, discrimina_pc=?, "
                "discriminacion=?, discrimina_lift=?, exigible=?, "
                "discrimina_at=? WHERE firma_id=?",
                [(round(float(a), 4), round(float(b2), 4), round(float(c2), 4),
                  round(float(lf), 3), int(bool(e)), ahora, i)
                 for a, b2, c2, lf, e, i in zip(pe, pc, disc, lift, exig, ids)],
            )
            conn.commit()

        stats = {
            "firmas": len(ids),
            "ventanas_evento": len(vent_ev),
            "ventanas_calma": len(vent_ca),
            # El criterio que DECIDE es el lift relativo, no la diferencia
            # absoluta de `UMBRAL_DISCRIMINACION` (que ya no decide nada desde
            # el 2026-10-08 y aquí solo confundía: el log del rebuild decía
            # «umbral 0,05» cuando el que corría era lift>=2,0).
            "criterio": (f"lift>={DISC_LIFT_MINIMO} y aciertos>={DISC_MIN_ACIERTOS} "
                         f"de {len(vent_ev)} ventanas de evento"),
            "umbral_absoluto_retirado": UMBRAL_DISCRIMINACION,
            "exigibles": int(exig.sum()),
            "no_exigibles": int((~exig).sum()),
            "por_bot": por_bot,
            "aplicado": bool(aplicar),
        }
        logger.info(
            "Discriminación por firma: %d medidas, %d exigibles (%.1f %%) con "
            "criterio %s%s", stats["firmas"], stats["exigibles"],
            100.0 * stats["exigibles"] / max(stats["firmas"], 1),
            stats["criterio"],
            "" if aplicar else " --- SOLO MEDIDO, no se escribió nada")
        return stats
    finally:
        conn.close()


# ── Umbral de AVISO en la escala de quórum (bandas, 2026-12-14) ─────────────
#
# El mismo criterio que A.13 (`deploy/calibrar_umbral_similitud.py`), aplicado
# al quórum: pares (firma consolidada × ventana), 120 firmas por bot en el
# mismo orden determinista por hash, ventanas de evento y de calma de la
# muestra compartida (`_ventanas_evento_calma`), y por bot el umbral de la
# rejilla con MAYOR lift suavizado con pe ≥ 1 %. Solo cuentan los pares donde
# la firma tiene banda utilizable: lo que no la tiene se juzga con la vara
# relativa y su umbral calibrado de siempre. Un bot sin umbral medible no
# guarda fila y avisa con el quórum de emparejamiento (binomial de Z).
CAL_QUORUM_VENTANAS = 250
CAL_QUORUM_FIRMAS = 120
CAL_QUORUM_REJILLA = (0.50, 0.55, 0.60, 0.65, 0.70, 0.75, 0.80, 0.85, 0.90, 0.95, 1.00)


def calibrar_umbral_quorum(db_path: str, n_ventanas: int = CAL_QUORUM_VENTANAS,
                           aplicar: bool = True) -> Dict:
    import json as _json

    import numpy as _np

    from sentinel_omega.core.firmas import bandas as _bandas
    from sentinel_omega.core.firmas.signature_engine import (
        MIN_DIMENSIONES_COMPARABLES, _tiene_columna_bandas,
    )
    from sentinel_omega.core.firmas import signature_engine as _se

    conn = conexion_de_lote(db_path)
    try:
        if not _tiene_columna_bandas(conn):
            return {"motivo": "TBL_FIRMAS sin bandas_json"}
        _bandas.cargar_si_hace_falta(conn)
        vent_ev, vent_ca, motivo = _ventanas_evento_calma(
            conn, n_ventanas, n_ventanas, SESGO_HORIZONTE_CALMA_H)
        if motivo:
            return {"motivo": motivo}
        bots = [r[0] for r in conn.execute(
            "SELECT DISTINCT bot_name FROM view_firmas WHERE estado='consolidada' "
            "AND bandas_json IS NOT NULL ORDER BY bot_name")]
        resultado: Dict[str, Dict] = {}
        for bot in bots:
            def _olvidar_umbral(bot=bot):
                # Sin umbral medible: fuera el calibrado viejo (de otra
                # memoria); avisa con el quórum de emparejamiento.
                _bandas.UMBRAL_QUORUM.pop(bot, None)
                if conn.execute("SELECT name FROM sqlite_master WHERE name=?",
                                (_bandas.TABLA_UMBRAL,)).fetchone():
                    conn.execute(f"DELETE FROM {_bandas.TABLA_UMBRAL} WHERE bot=?", (bot,))
                    conn.commit()

            filas = conn.execute(
                "SELECT bandas_json FROM view_firmas WHERE bot_name=? AND "
                "estado='consolidada' AND bandas_json IS NOT NULL "
                "ORDER BY (firma_id * 2654435761) % 1000003 LIMIT ?",
                (bot, CAL_QUORUM_FIRMAS)).fetchall()
            arr = [_bandas.arrays_de_banda(_bandas.banda_desde_json(r[0])) for r in filas]
            N = _np.vstack([a[0] for a in arr]); Mb = _np.vstack([a[1] for a in arr])
            M2 = _np.vstack([a[2] for a in arr])
            s2 = _bandas.dominio(bot).sigma2()
            q_ev: List[float] = []
            q_ca: List[float] = []
            for vs, acc in ((vent_ev, q_ev), (vent_ca, q_ca)):
                for v in vs:
                    q, cuenta, _ = _bandas.similitudes_bandas_detalle(
                        _bandas.transformar(v), Mb, N, M2, s2,
                        _se._PESOS_DISCRIMINACION, MIN_DIMENSIONES_COMPARABLES)
                    acc.extend(q[cuenta >= MIN_DIMENSIONES_COMPARABLES].tolist())
            if not q_ev or not q_ca:
                resultado[bot] = {"umbral": None, "motivo": "sin pares con banda",
                                  "n_firmas": len(filas)}
                if aplicar:
                    _olvidar_umbral()
                continue
            a_ev, a_ca = _np.array(q_ev), _np.array(q_ca)
            mejor = None
            curva = {}
            for u in CAL_QUORUM_REJILLA:
                pe = float((a_ev >= u - 1e-12).mean())
                pc = float((a_ca >= u - 1e-12).mean())
                lift = (pe + 1 / len(vent_ev)) / (pc + 1 / len(vent_ca))
                curva[f"{u:.2f}"] = {"pe": round(pe, 4), "pc": round(pc, 4),
                                     "lift": round(lift, 3)}
                if pe >= 0.01 and (mejor is None or lift > mejor[1]):
                    mejor = (u, lift, pe, pc)
            resultado[bot] = {"umbral": mejor[0] if mejor else None,
                              "lift": round(mejor[1], 3) if mejor else None,
                              "pares_evento": len(q_ev), "pares_calma": len(q_ca),
                              "n_firmas": len(filas), "curva": curva}
            logger.info("Quórum %s: umbral %s · lift %s · pares %d/%d",
                        bot, resultado[bot]["umbral"], resultado[bot]["lift"],
                        len(q_ev), len(q_ca))
            if aplicar and mejor:
                _bandas.guardar_umbral_quorum(conn, bot, mejor[0], mejor[1], mejor[2],
                                              mejor[3], len(vent_ev), len(vent_ca))
            elif aplicar:
                _olvidar_umbral()
        return {"ventanas_evento": len(vent_ev), "ventanas_calma": len(vent_ca),
                "por_bot": resultado, "aplicado": aplicar}
    finally:
        conn.close()


# ── Orden de los precursores — ¿la secuencia importa? ────────────────────────
# El Padre ahora también ve el ORDEN en que se presentaron los dominios en la
# víspera de cada evento (p. ej. SOLAR→SISMICO→DESGAS vs DESGAS→SISMICO) y
# discierne, contando, si el orden hace diferencia o es indiferente: si para
# un mismo conjunto de dominios una secuencia domina claramente, el orden
# IMPORTA; si las permutaciones se reparten parejo, es INDIFERENTE.
ORDEN_MUESTRA = 300
ORDEN_MIN_N = 30          # conjunto con menos casos no alcanza veredicto
ORDEN_FRAC_DOMINANTE = 0.6  # una secuencia con ≥60% del conjunto = dominante
ORDEN_SEGMENTOS = 4       # la ventana de 14 días se parte en 4 tramos de 3.5d


def _orden_evento(conn, ts_evento: str, id_nodo: int) -> str:
    """Orden de activación de dominios (bots) en los 4 tramos de la víspera.

    Cruza TODOS los bots con histórico disponible — no solo el sísmico:
      SOLAR (alfa1) · SISMICO (nodos) · DESGAS (beta2) · FINANCIERO (delta,
      la psique humana que las tormentas solares agitan) · COSMICO (omega:
      sicigias/fase lunar extrema). Beta1/Schumann no tiene backcast (tabla
      vacía) — entra en el cruce EN VIVO vía el consenso del Padre y las
      correlaciones de Omega (delta_schumann_coupling), no aquí.

    Devuelve 'SOLAR→SISMICO' (activación secuencial), 'SOLAR+SISMICO'
    (mismo tramo) o '' si ningún dominio se activó.
    """
    horas_tramo = 336 // ORDEN_SEGMENTOS
    activacion = {}
    for seg in range(ORDEN_SEGMENTOS):
        ini = f"-{336 - seg * horas_tramo} hours"
        fin = f"-{336 - (seg + 1) * horas_tramo} hours"
        # SOLAR: tormenta geomagnética en el tramo
        kp = conn.execute(
            "SELECT MAX(kp_max) FROM view_clima_espacial "
            "WHERE timestamp_blk >= datetime(?, ?) AND timestamp_blk < datetime(?, ?)",
            (ts_evento, ini, ts_evento, fin)).fetchone()[0]
        if kp is not None and kp >= 4 and "SOLAR" not in activacion:
            activacion["SOLAR"] = seg
        # SISMICO: actividad en el nodo del evento (solo grandes M>=4.5, comparables con histórico)
        sis = conn.execute(
            "SELECT COUNT(*) FROM mat_sismicidad_hora_nodo WHERE id_nodo = ? "
            "AND sismo_max_mag >= 4.5 "
            "AND timestamp_blk >= datetime(?, ?) AND timestamp_blk < datetime(?, ?)",
            (id_nodo, ts_evento, ini, ts_evento, fin)).fetchone()[0]
        if sis and "SISMICO" not in activacion:
            activacion["SISMICO"] = seg
        # DESGAS: erupción/SO2 global en el tramo
        des = conn.execute(
            "SELECT COUNT(*) FROM tbl_desgasificacion_raw "
            "WHERE timestamp_blk >= datetime(?, ?) AND timestamp_blk < datetime(?, ?)",
            (ts_evento, ini, ts_evento, fin)).fetchone()[0]
        if des and "DESGAS" not in activacion:
            activacion["DESGAS"] = seg
        # FINANCIERO: volatilidad BTC elevada en el tramo
        vol = conn.execute(
            "SELECT MAX(volatilidad_24h) FROM view_psique_financiera "
            "WHERE timestamp_blk >= datetime(?, ?) AND timestamp_blk < datetime(?, ?)",
            (ts_evento, ini, ts_evento, fin)).fetchone()[0]
        if vol is not None and vol >= 5 and "FINANCIERO" not in activacion:
            activacion["FINANCIERO"] = seg
        # SCHUMANN (beta1): excitación medida (WPC) en la serie viva acumulada.
        # No hay backcast, así que solo dispara para eventos recientes con
        # datos — la serie crece en cada corrida de 2 h y con el tiempo cubre
        # más. El latido de la Tierra entra al cruce en cuanto hay medición.
        try:
            sch = conn.execute(
                "SELECT MAX(schumann_activity) FROM tbl_schumann_vivo "
                "WHERE timestamp_blk >= datetime(?, ?) "
                "AND timestamp_blk < datetime(?, ?)"
                + _filtro_sch_vivo(conn),
                (ts_evento, ini, ts_evento, fin)).fetchone()[0]
            if sch is not None and sch >= 30 and "SCHUMANN" not in activacion:
                activacion["SCHUMANN"] = seg
        except sqlite3.OperationalError as e:
            if not falta_esquema(e):
                raise  # si falta, la serie viva aún no existe
        # COSMICO (omega): sicigia (luna nueva/llena alineada) o fase lunar
        # extrema en el tramo — el ritmo cósmico como precursor de marea.
        cos = conn.execute(
            "SELECT MAX(es_sicigia), MIN(fase_lunar_pct), MAX(fase_lunar_pct) "
            "FROM view_astronomia_cinematica "
            "WHERE timestamp_blk >= datetime(?, ?) AND timestamp_blk < datetime(?, ?)",
            (ts_evento, ini, ts_evento, fin)).fetchone()
        if cos and cos[0] and "COSMICO" not in activacion:
            activacion["COSMICO"] = seg
        elif (cos and cos[1] is not None
              and (cos[1] <= 0.05 or cos[2] >= 0.95)
              and "COSMICO" not in activacion):
            activacion["COSMICO"] = seg
    if not activacion:
        return ""
    por_seg: Dict[int, list] = {}
    for dom, seg in activacion.items():
        por_seg.setdefault(seg, []).append(dom)
    return "→".join(
        "+".join(sorted(por_seg[s])) for s in sorted(por_seg)
    )


def analizar_orden_precursores(db_path: str, muestra: int = ORDEN_MUESTRA) -> Dict:
    """Cuenta secuencias de activación y emite veredictos por conjunto.

    tbl_orden_precursores: (orden, event_class) -> n  (contar, no anotar)
    tbl_orden_veredictos:  conjunto -> ¿el orden importa o es indiferente?
    """
    conn = conexion_de_lote(db_path)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS tbl_orden_precursores ("
        "orden TEXT, event_class TEXT, n INTEGER, "
        "PRIMARY KEY (orden, event_class))")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS tbl_orden_veredictos ("
        "conjunto TEXT PRIMARY KEY, n_total INTEGER, orden_dominante TEXT, "
        "frac_dominante REAL, veredicto TEXT, "
        "actualizada_at TEXT DEFAULT (datetime('now')))")

    # TODOS los eventos naturales (no solo sismos): cada uno es una liberación
    # de energía cuya coreografía de precursores queremos leer.
    eventos = _catalogo_eventos_energia(conn)
    if not eventos:
        conn.close()
        return {"eventos": 0}
    paso = max(1, len(eventos) // muestra)
    eventos = eventos[::paso]

    conteo: Dict[tuple, int] = {}
    for ts, nodo, clase in eventos:
        orden = _orden_evento(conn, ts, nodo)
        if not orden:
            continue
        conteo[(orden, clase)] = conteo.get((orden, clase), 0) + 1

    conn.execute("DELETE FROM tbl_orden_precursores")
    conn.executemany(
        "INSERT INTO tbl_orden_precursores (orden, event_class, n) VALUES (?,?,?)",
        [(o, c, n) for (o, c), n in conteo.items()])

    # Veredicto por CONJUNTO de dominios: ¿domina una secuencia?
    por_conjunto: Dict[str, Dict[str, int]] = {}
    for (orden, _), n in conteo.items():
        doms = frozenset(orden.replace("→", "+").split("+"))
        clave = "+".join(sorted(doms))
        por_conjunto.setdefault(clave, {})
        por_conjunto[clave][orden] = por_conjunto[clave].get(orden, 0) + n

    conn.execute("DELETE FROM tbl_orden_veredictos")
    veredictos = {}
    for conjunto, ordenes in por_conjunto.items():
        total = sum(ordenes.values())
        dominante, n_dom = max(ordenes.items(), key=lambda kv: kv[1])
        frac = n_dom / total
        if total < ORDEN_MIN_N:
            ver = "SIN VEREDICTO (pocos casos)"
        elif len(ordenes) == 1:
            ver = "ORDEN UNICO OBSERVADO"
        elif frac >= ORDEN_FRAC_DOMINANTE:
            ver = "EL ORDEN IMPORTA"
        else:
            ver = "INDIFERENTE"
        conn.execute(
            "INSERT INTO tbl_orden_veredictos "
            "(conjunto, n_total, orden_dominante, frac_dominante, veredicto) "
            "VALUES (?,?,?,?,?)",
            (conjunto, total, dominante, round(frac, 3), ver))
        veredictos[conjunto] = {"n": total, "dominante": dominante,
                                "frac": round(frac, 3), "veredicto": ver}
    conn.commit()
    conn.close()
    logger.info(f"Orden de precursores: {len(conteo)} secuencias, "
                f"veredictos: { {k: v['veredicto'] for k, v in veredictos.items()} }")
    return {"eventos": len(eventos), "secuencias": len(conteo),
            "veredictos": veredictos}


# ── Secuencia de NODOS — la ruta por la que se mueve la energía ──────────────
# No basta con QUÉ nodos se activan: importa EN QUÉ ORDEN espacial. Para cada
# evento reconstruimos la secuencia de nodos que se activaron en la víspera (qué
# nodo emitió primero, luego cuál…) — la forma en que la energía se propaga por
# la malla. Contamos (+1) las secuencias recurrentes y las clasificamos:
#   GLOBAL  — la misma ruta precede a distintos TIPOS de evento → cimática
#             organizada: un sistema liberando energía con precursores/gatillos
#             identificables (nodos emisores + camino de propagación).
#   LOCAL   — la ruta es recurrente pero ligada a un solo tipo → causa específica
#             (eventos distintos con detonantes distintos).
# Calibrado empíricamente sobre 6.017 eventos M4.5+ del backcast
# (2026-09-21). Con 125 nodos, una ruta ORDENADA de 5 tiene ~28.000 millones
# de combinaciones: ninguna se repetía jamás (300 rutas, todas con
# frecuencia 1) y el filtro de recurrencia las descartaba todas, así que
# tbl_secuencia_veredictos quedaba SIEMPRE vacía. Medición por longitud:
#   largo 5 → 0.0% recurrente   (imposible por construcción)
#   largo 4 → 0.0%
#   largo 3 → 3.9%  (66 rutas con >=3)   ← selectivo y produce veredictos
#   largo 2 → 64.6%                       (trivial: casi todo "recurre")
SEC_NODOS_MUESTRA = 20000    # 300 era el 0.16% del catálogo; el cálculo es rápido
SEC_NODOS_VENTANA_H = 72     # víspera donde se observa la propagación
SEC_NODOS_MAX_LEN = 3        # ruta acotada (primeros nodos en activarse)
SEC_NODOS_MIN_FREC = 3       # una ruta con menos apariciones no es recurrente


def _catalogo_eventos_energia(conn) -> list:
    """TODO evento natural es una liberación de energía: sismos + volcanes +
    tormentas solares (y cualquier no-sísmico catalogado — blue jets/sprites
    entran cuando el escáner los persista históricamente). Devuelve
    [(timestamp_blk, id_nodo, event_class), ...] ordenado en el tiempo.

    Analizar la cimática de TODOS los tipos —y no solo sismos— es lo que deja
    ver rutas de propagación que cruzan dominios (una ruta que precede a un
    sismo Y a una erupción es una cimática global, no una coincidencia local).
    """
    eventos: list = []
    for ts, nodo, mag in conn.execute(
        "SELECT timestamp_blk, id_nodo, sismo_max_mag "
        "FROM mat_sismicidad_hora_nodo WHERE sismo_max_mag >= 4.5"
    ):
        clase = ("SISMO_M7" if mag >= 7 else "SISMO_M6" if mag >= 6
                 else "SISMO_M5" if mag >= 5 else "SISMO_M4")
        eventos.append((ts, nodo, clase))
    try:
        for ts, nodo, clase in conn.execute(
            "SELECT timestamp_blk, id_nodo, event_class "
            "FROM tbl_eventos_no_sismicos"
        ):
            eventos.append((ts, nodo, clase))
    except sqlite3.OperationalError as e:
        if not falta_esquema(e):
            raise  # si falta, el catálogo no-sísmico aún no se deriva
    eventos.sort(key=lambda e: e[0])
    return eventos


def _secuencia_nodos_evento(conn, ts_evento: str, id_nodo_evento: int) -> str:
    """Ruta de nodos que se activaron en la víspera, en orden temporal.

    Devuelve 'nodo12>nodo45>nodoX' (X = nodo del evento, la culminación) o ''
    si no hubo una propagación de al menos 2 nodos.
    """
    ini = f"-{SEC_NODOS_VENTANA_H} hours"
    filas = conn.execute(
        "SELECT id_nodo FROM mat_sismicidad_hora_nodo "
        "WHERE timestamp_blk >= datetime(?, ?) AND timestamp_blk < ? "
        "AND sismo_count > 0 ORDER BY timestamp_blk",
        (ts_evento, ini, ts_evento)).fetchall()
    seq: list = []
    for (nodo,) in filas:
        if nodo not in seq:          # primera aparición = orden de activación
            seq.append(nodo)
        if len(seq) >= SEC_NODOS_MAX_LEN:
            break
    if id_nodo_evento not in seq:
        seq.append(id_nodo_evento)   # el evento culmina la ruta
    if len(seq) < 2:
        return ""
    return ">".join(f"nodo{n}" for n in seq[:SEC_NODOS_MAX_LEN])


def analizar_secuencia_nodos(db_path: str, muestra: int = SEC_NODOS_MUESTRA) -> Dict:
    """Cuenta rutas de propagación de energía por la malla y las clasifica
    como GLOBAL (cimática organizada) o LOCAL (causa específica).

    tbl_secuencia_nodos:    (secuencia, event_class) -> frecuencia  (contar)
    tbl_secuencia_veredictos: secuencia -> alcance + interpretación
    """
    conn = conexion_de_lote(db_path)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS tbl_secuencia_nodos ("
        "secuencia TEXT, event_class TEXT, frecuencia INTEGER, "
        "PRIMARY KEY (secuencia, event_class))")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS tbl_secuencia_veredictos ("
        "secuencia TEXT PRIMARY KEY, frecuencia_total INTEGER, "
        "n_clases INTEGER, n_nodos INTEGER, alcance TEXT, interpretacion TEXT, "
        "actualizada_at TEXT DEFAULT (datetime('now')))")

    # TODOS los eventos naturales (sismo, volcán, tormenta solar…), no solo sismos
    eventos = _catalogo_eventos_energia(conn)
    if not eventos:
        conn.close()
        return {"eventos": 0}
    paso = max(1, len(eventos) // muestra)
    eventos = eventos[::paso]

    conteo: Dict[tuple, int] = {}
    for ts, nodo, clase in eventos:
        seq = _secuencia_nodos_evento(conn, ts, nodo)
        if not seq:
            continue
        conteo[(seq, clase)] = conteo.get((seq, clase), 0) + 1

    conn.execute("DELETE FROM tbl_secuencia_nodos")
    conn.executemany(
        "INSERT INTO tbl_secuencia_nodos (secuencia, event_class, frecuencia) "
        "VALUES (?,?,?)", [(s, c, n) for (s, c), n in conteo.items()])

    # Veredicto por RUTA: ¿es global (varios tipos de evento) o local?
    por_ruta: Dict[str, Dict[str, int]] = {}
    for (seq, clase), n in conteo.items():
        por_ruta.setdefault(seq, {})
        por_ruta[seq][clase] = por_ruta[seq].get(clase, 0) + n

    conn.execute("DELETE FROM tbl_secuencia_veredictos")
    veredictos = {}
    for seq, clases in por_ruta.items():
        total = sum(clases.values())
        if total < SEC_NODOS_MIN_FREC:
            continue   # no recurrente — no concluimos nada
        n_nodos = seq.count(">") + 1
        if len(clases) >= 2:
            alcance = "GLOBAL"
            interp = ("cimática organizada: la misma ruta de propagación "
                      "precede a distintos tipos de evento — sistema liberando "
                      "energía con precursores/gatillos identificables")
        else:
            alcance = "LOCAL"
            interp = ("ruta recurrente pero ligada a un solo tipo de evento — "
                      "causa específica de ese nodo/región")
        conn.execute(
            "INSERT INTO tbl_secuencia_veredictos "
            "(secuencia, frecuencia_total, n_clases, n_nodos, alcance, "
            " interpretacion) VALUES (?,?,?,?,?,?)",
            (seq, total, len(clases), n_nodos, alcance, interp))
        veredictos[seq] = {"frecuencia": total, "clases": len(clases),
                           "alcance": alcance}
    conn.commit()
    conn.close()

    n_global = sum(1 for v in veredictos.values() if v["alcance"] == "GLOBAL")
    logger.info(
        f"Secuencia de nodos: {len(conteo)} rutas, {len(veredictos)} recurrentes "
        f"({n_global} GLOBALES — cimática organizada)")
    return {"eventos": len(eventos), "rutas": len(conteo),
            "recurrentes": len(veredictos), "globales": n_global,
            "veredictos": veredictos}


# ─── Volcado 24h: telemetría viva → histórico + cascada ───────────────────
# Cada ~24h:
#   1) Schumann vivo (más viejo que retención) → tbl_enjambre_telemetria
#   2) delta_cross viejo → tbl_delta_cross_historico
#   3) cobertura satelital vieja → tbl_cobertura_satelital_historico
#   4) Vacía esas filas de las tablas vivas (deja las últimas N horas)
#   5) Topología en cascada --solo-recalcular (propaga id_nodo / raw)

HORAS_RETENCION_VIVO = 24
# Columnas de tbl_delta_cross (H06-3) que también se archivan.
DELTA_HIST_EXTRA_COLS = ("trends_stress", "spy_close")


def _ensure_hist_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS tbl_delta_cross_historico (
            timestamp_blk            TEXT PRIMARY KEY,
            cross_coupling           REAL,
            geomagnetic_coupling     REAL,
            schumann_coupling        REAL,
            sentiment_coupling       REAL,
            composite_score          REAL,
            regime_label             TEXT,
            confidence               REAL,
            data_completeness        REAL,
            geo_kp_max_3d            REAL,
            geo_storm_active         INTEGER,
            geo_schumann_deviation   REAL,
            archivada_at             TEXT DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS tbl_cobertura_satelital_historico (
            timestamp_blk        TEXT NOT NULL,
            zona                 TEXT NOT NULL,
            coverage_score       REAL,
            thermal_anomalies    INTEGER,
            clear_passes         INTEGER,
            total_passes         INTEGER,
            revisit_days         REAL,
            archivada_at         TEXT DEFAULT (datetime('now')),
            PRIMARY KEY (timestamp_blk, zona)
        );
        CREATE TABLE IF NOT EXISTS tbl_volcado_vivo_log (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            ejecutado_at    TEXT DEFAULT (datetime('now')),
            corte_blk       TEXT,
            schumann_movidos INTEGER DEFAULT 0,
            delta_movidos    INTEGER DEFAULT 0,
            cobertura_movidos INTEGER DEFAULT 0,
            cascada_ok       INTEGER DEFAULT 0,
            detalle_json     TEXT DEFAULT '{}'
        );
        """
    )
    # Blindaje (fix 2026-08-20): si tbl_volcado_vivo_log ya existía con el
    # schema viejo de migrate_v11.py (id, ran_at, stats_json, cascada_ok —
    # 4 columnas), CREATE TABLE IF NOT EXISTS de arriba no la actualiza —
    # SQLite deja la tabla vieja tal cual. Sin este blindaje, el INSERT de
    # volcar_telemetria_viva() fallaría con "no column named corte_blk".
    # Se agregan las columnas que falten, sin tocar filas existentes.
    cols_actuales = {row[1] for row in conn.execute(
        "PRAGMA table_info(tbl_volcado_vivo_log)"
    ).fetchall()}
    columnas_esperadas = {
        "corte_blk": "TEXT",
        "schumann_movidos": "INTEGER DEFAULT 0",
        "delta_movidos": "INTEGER DEFAULT 0",
        "cobertura_movidos": "INTEGER DEFAULT 0",
        "cascada_ok": "INTEGER DEFAULT 0",
        "detalle_json": "TEXT DEFAULT '{}'",
    }
    for col, tipo in columnas_esperadas.items():
        if col not in cols_actuales:
            conn.execute(
                f"ALTER TABLE tbl_volcado_vivo_log ADD COLUMN {col} {tipo}"
            )
    # H06-3 hermano (2026-12-14): tbl_delta_cross ganó trends_stress y
    # spy_close (H06-3), pero el histórico no, y el volcado de abajo los
    # perdía a las 24 h — justo lo que H06-3 quería medir (p95 diario).
    # Migración forward-only; las filas ya archivadas quedan NULL (honesto).
    cols_hist = {r[1] for r in conn.execute(
        "PRAGMA table_info(tbl_delta_cross_historico)").fetchall()}
    for col in DELTA_HIST_EXTRA_COLS:
        if col not in cols_hist:
            conn.execute(
                f"ALTER TABLE tbl_delta_cross_historico ADD COLUMN {col} REAL")
    conn.commit()



# ─── El puente que faltaba: del evento vivo a la memoria ─────────────────────
#
# Medido el 2026-09-25, revisando la tubería entera. El sistema seguía
# observando pero había dejado de RECORDAR:
#
#   TBL_HISTORICO_SISMICO        (vivo, USGS)          último: hoy      ✅
#   tbl_eventos_sismicos_fuente  (fuente de topología) último: 15-sep
#   mat_sismicidad_hora_nodo    (bloques por hora)    último:  3-sep
#   tbl_firma_eventos            (de donde salen las firmas) último: 3-sep
#
# Dos cortes: la tabla fuente solo se llenaba con `topologia_cascada --refetch`
# (que nadie programó) y los bloques solo se reconstruían cuando CAMBIABA la
# topología --- «Ningún nodo cambió: no se reconstruye nada». Resultado: la
# última firma nueva es del 23-sep y ningún sismo posterior al 3-sep entró en la
# memoria. Para un sistema cuya premisa es reconocer lo que precedió a eventos
# pasados, dejar de aprender de los nuevos lo vacía por dentro.
#
# Esto cierra el puente SIN red: el evento vivo ya trae todo lo que la tabla
# fuente necesita (id, hora, lat, lon, magnitud); el nodo se calcula con la
# misma geometría que usa la cascada. Es incremental y hacia delante: solo
# INSERT OR IGNORE y recálculo de los bloques tocados. Nunca borra.
# El refresco es incremental (solo bloques tocados) porque un DELETE general
# borraría la historia de bloques que ya no tienen eventos en la fuente pero
# SÍ la tienen en el histórico (p.ej. sismos previos a 1994 que el backcast
# no trae). Recuperarlos costaría rehacer el backcast completo.

def _cargar_guardados(conn) -> Dict:
    """Carga eventos ya guardados en tbl_eventos_sismicos_fuente para comparar en memoria."""
    cols_fuente_guardados = {r[1] for r in conn.execute("PRAGMA table_info(tbl_eventos_sismicos_fuente)")}
    select_guardados = ["usgs_id", "time_utc", "lat", "lon", "mag", "id_nodo"]
    for c in ["depth_km", "mag_type", "event_type", "place", "duplicado_de"]:
        if c in cols_fuente_guardados:
            select_guardados.append(c)
        else:
            select_guardados.append(f"NULL as {c}")
    guardados = {}
    for row in conn.execute(f"SELECT {', '.join(select_guardados)} FROM tbl_eventos_sismicos_fuente"):
        guardados[row[0]] = {
            "time_utc": row[1],
            "lat": row[2],
            "lon": row[3],
            "mag": row[4],
            "id_nodo": row[5],
            "depth_km": row[6],
            "mag_type": row[7],
            "event_type": row[8],
            "place": row[9],
            "duplicado_de": row[10],
        }
    return guardados


def _tiene_cambio_significativo(
    g: Dict, mag: Optional[float], time_utc: str, lat: float, lon: float, id_nodo_nuevo: int
) -> Tuple[bool, float, Optional[str]]:
    """Detecta si hay cambios significativos entre el guardado y el vivo.

    Returns:
        (hay_cambio, dmag, blk_viejo)
    """
    mag_guardada = g["mag"]
    time_guardada = g["time_utc"]
    lat_guardada = g["lat"]
    lon_guardada = g["lon"]
    id_nodo_guardado = g["id_nodo"]

    # Parsear time_utc guardado para comparar
    try:
        t_guardado = datetime.strptime(time_guardada[:26], "%Y-%m-%d %H:%M:%S.%f")
        t_guardado = t_guardado.replace(tzinfo=timezone.utc)
        t_nuevo = datetime.strptime(time_utc[:26], "%Y-%m-%d %H:%M:%S.%f")
        t_nuevo = t_nuevo.replace(tzinfo=timezone.utc)
        dt_seg = abs(t_nuevo.timestamp() - t_guardado.timestamp())
        blk_viejo = t_guardado.strftime("%Y-%m-%d %H:00")
    except Exception as e:
        logger.warning("Error parseando time_utc guardado para %s: %s", g.get("usgs_id", "?"), e)
        dt_seg = 9999
        blk_viejo = None

    # Magnitud viva NULL = sin cambio de magnitud (no es dato, no pisa)
    # Si la guardada es NULL y la viva no, SÍ es cambio
    if mag is None:
        dmag = 0.0  # viva NULL = sin cambio
    elif mag_guardada is None:
        dmag = 999.0  # guardada NULL pero viva tiene valor = cambio
    else:
        dmag = abs(float(mag) - float(mag_guardada))

    dlat = abs(float(lat) - (lat_guardada or 0.0)) if lat_guardada is not None else 999
    dlon = abs(float(lon) - (lon_guardada or 0.0)) if lon_guardada is not None else 999

    hay_cambio = (
        dmag >= 0.05
        or dt_seg >= 1.0
        or dlat >= 0.01
        or dlon >= 0.01
    )

    return hay_cambio, dmag, blk_viejo


def _rellenar_metadatos_existente(
    conn, event_id: str, g: Dict,
    depth_vivo: Optional[float], mag_type_vivo: Optional[str], region_vivo: Optional[str],
    tiene_depth: bool, tiene_mag_type: bool, tiene_region: bool
) -> None:
    """Rellena metadatos (depth_km, mag_type, place) en la fuente donde falten."""
    updates_extra = []
    params_extra = []
    if tiene_depth:
        depth_fuente = g.get("depth_km")
        if depth_fuente is None or depth_fuente == 0:
            dv = depth_vivo
            if dv is not None and dv != 0:
                updates_extra.append("depth_km=?")
                params_extra.append(float(dv))
    if tiene_mag_type:
        mt_fuente = g.get("mag_type")
        if not mt_fuente or mt_fuente == "":
            mtv = mag_type_vivo
            if mtv is not None and str(mtv).strip() != "":
                updates_extra.append("mag_type=?")
                params_extra.append(str(mtv))
    if tiene_region:
        place_fuente = g.get("place")
        if not place_fuente or place_fuente == "":
            rv = region_vivo
            if rv is not None and str(rv).strip() != "":
                updates_extra.append("place=?")
                params_extra.append(str(rv))
    if updates_extra:
        params_extra.append(event_id)
        conn.execute(
            f"UPDATE tbl_eventos_sismicos_fuente SET {', '.join(updates_extra)} WHERE usgs_id=?",
            params_extra,
        )


def _actualizar_evento_existente(
    conn, event_id: str, time_utc: str, lat: float, lon: float, mag: Optional[float],
    id_nodo_nuevo: int, version: str, g: Dict,
    depth_vivo: Optional[float], mag_type_vivo: Optional[str], region_vivo: Optional[str],
    tiene_depth: bool, tiene_mag_type: bool, tiene_region: bool
) -> None:
    """Actualiza un evento existente (mag/lat/lon/time/id_nodo) y rellena metadatos donde falten."""
    # Magnitud viva NULL nunca pisa una guardada
    nueva_mag = float(mag) if mag is not None else g["mag"]
    conn.execute(
        "UPDATE tbl_eventos_sismicos_fuente SET "
        "time_utc=?, lat=?, lon=?, mag=?, id_nodo=?, topologia_version=?, updated_at=datetime('now') "
        "WHERE usgs_id=?",
        (time_utc, float(lat), float(lon), nueva_mag, id_nodo_nuevo, version, event_id),
    )
    # Rellenar metadatos donde la fuente esté NULL
    _rellenar_metadatos_existente(
        conn, event_id, g,
        depth_vivo, mag_type_vivo, region_vivo,
        tiene_depth, tiene_mag_type, tiene_region
    )


def _insertar_evento_nuevo(
    conn, event_id: str, time_utc: str, lat: float, lon: float, mag: Optional[float],
    id_nodo_nuevo: int, version: str,
    depth_vivo: Optional[float], mag_type_vivo: Optional[str], region_vivo: Optional[str],
    tiene_depth: bool, tiene_mag_type: bool, tiene_region: bool
) -> int:
    """Inserta un evento nuevo con metadatos si existen (vacío y depth 0 → NULL)."""
    cur = conn.execute(
        "INSERT OR IGNORE INTO tbl_eventos_sismicos_fuente "
        "(usgs_id, time_utc, lat, lon, mag, id_nodo, topologia_version, updated_at) "
        "VALUES (?,?,?,?,?,?,?,datetime('now'))",
        (event_id, time_utc, float(lat), float(lon),
         float(mag) if mag is not None else None, id_nodo_nuevo, version),
    )
    if not cur.rowcount:
        return 0

    # Rellenar metadatos del nuevo evento (ya insertado)
    updates_extra = []
    params_extra = []
    if tiene_depth and depth_vivo is not None and depth_vivo != 0:
        updates_extra.append("depth_km=?")
        params_extra.append(float(depth_vivo))
    if tiene_mag_type and mag_type_vivo is not None and str(mag_type_vivo).strip() != "":
        updates_extra.append("mag_type=?")
        params_extra.append(str(mag_type_vivo))
    if tiene_region and region_vivo is not None and str(region_vivo).strip() != "":
        updates_extra.append("place=?")
        params_extra.append(str(region_vivo))
    if updates_extra:
        params_extra.append(event_id)
        conn.execute(
            f"UPDATE tbl_eventos_sismicos_fuente SET {', '.join(updates_extra)} WHERE usgs_id=?",
            params_extra,
        )
    return 1


def promover_eventos_vivos(db_path: str, dry_run: bool = False) -> Dict:
    """Pasa los sismos vivos a la tabla fuente y refresca sus bloques.

    Devuelve stats con: eventos_nuevos, actualizados, repetidos, bloques_refrescados, omitidos.
    - Evento nuevo → INSERT + marcar_repetidos + refresca su bloque y los de los marcados.
    - Evento ya presente con cambios (|Δmag|>=0.05, |Δt|>=1s, |Δlat/lon|>=0.01) → UPDATE
      mag,lat,lon,time_utc,id_nodo,updated_at + refresca bloque viejo y nuevo.
    - Evento ya presente y marcado como duplicado_de → se deja como está.
    - Metadatos (depth_km, mag_type, region) de TBL_HISTORICO_SISMICO rellenan
      tbl_eventos_sismicos_fuente SIEMPRE que falten (cadena vacía = NULL,
      depth_km=0 = NULL). Solo si las columnas existen en ambas tablas.
      El evento nuevo se inserta YA con sus metadatos.
    - dry_run=True no escribe nada.
    """
    from sentinel_omega.core.shared.geometria_uvg import nodo_mas_cercano
    from sentinel_omega.core.sismicidad import (
        asegurar_columnas,
        refrescar_bloque,
        REDES_PRELIMINARES,
        filtro_validos,
        marcar_repetidos,
        red_de,
    )

    stats = {
        "eventos_nuevos": 0,
        "actualizados": 0,
        "repetidos": 0,
        "bloques_refrescados": 0,
        "omitidos": 0,
    }
    conn = conexion_de_lote(db_path)
    try:
        # Las dos fuentes. La materializada (`mat_sismicidad_hora_nodo`) la
        # crea `asegurar_columnas` desde el catálogo si falta (2026-12-22).
        for tabla in ("TBL_HISTORICO_SISMICO", "tbl_eventos_sismicos_fuente"):
            existe = conn.execute(
                "SELECT EXISTS(SELECT 1 FROM sqlite_master WHERE type='table' "
                "AND name=?)", (tabla,)).fetchone()[0]
            if not existe:
                logger.info("promover_eventos_vivos: falta %s — se omite", tabla)
                return stats

        if not dry_run:
            asegurar_columnas(conn)

        version = ""
        try:
            from sentinel_omega.infrastructure.pipeline.topologia_cascada import (
                calcular_version_topologia,
            )
            version = calcular_version_topologia()
        except Exception:  # noqa: BLE001 — la versión es informativa
            pass

        # Cargar eventos ya guardados en un dict para comparar en memoria
        # (evita el corte por MAX(time_utc) que hacía perder sismos viejos)
        guardados = _cargar_guardados(conn)

        # Verificar qué columnas extra existen en ambas tablas
        cols_fuente = {r[1] for r in conn.execute("PRAGMA table_info(tbl_eventos_sismicos_fuente)")}
        cols_vivo = {r[1] for r in conn.execute("PRAGMA table_info(TBL_HISTORICO_SISMICO)")}
        tiene_depth = "depth_km" in cols_fuente and "depth_km" in cols_vivo
        tiene_mag_type = "mag_type" in cols_fuente and "mag_type" in cols_vivo
        tiene_region = "place" in cols_fuente and "region" in cols_vivo

        # Construir SELECT dinámico para TBL_HISTORICO_SISMICO
        select_cols = ["event_id", "timestamp", "lat", "lon", "magnitude"]
        if tiene_depth:
            select_cols.append("depth_km")
        else:
            select_cols.append("NULL as depth_km")
        if tiene_mag_type:
            select_cols.append("mag_type")
        else:
            select_cols.append("NULL as mag_type")
        if tiene_region:
            select_cols.append("region")
        else:
            select_cols.append("NULL as region")

        bloques_refrescar = set()

        filas = conn.execute(
            f"SELECT {', '.join(select_cols)} "
            "FROM TBL_HISTORICO_SISMICO "
            "WHERE event_id IS NOT NULL AND lat IS NOT NULL AND lon IS NOT NULL "
            f"AND {filtro_validos(conn, tabla='TBL_HISTORICO_SISMICO')}"
        ).fetchall()

        for event_id, ts, lat, lon, mag, depth_vivo, mag_type_vivo, region_vivo in filas:
            try:
                cuando = datetime.fromtimestamp(float(ts), tz=timezone.utc)
            except (TypeError, ValueError, OSError):
                stats["omitidos"] += 1
                continue

            time_utc = cuando.strftime("%Y-%m-%d %H:%M:%S.%f")
            blk_nuevo = cuando.strftime("%Y-%m-%d %H:00")
            nodo = nodo_mas_cercano(float(lat), float(lon))
            id_nodo_nuevo = int(nodo["id"])

            # No promover ids de centros de aviso de tsunami (red_de en REDES_PRELIMINARES)
            # Son avisos preliminares; en 14 años del catálogo oficial no queda ninguno
            # con ese id, y uno trajo un "M7.0" con la fecha de otro día.
            red = red_de(event_id)
            if red in REDES_PRELIMINARES:
                stats["omitidos"] += 1
                continue

            if event_id in guardados:
                g = guardados[event_id]
                # Si ya está marcado como duplicado, no tocar
                if g.get("duplicado_de") is not None:
                    continue

                hay_cambio, _, blk_viejo = _tiene_cambio_significativo(
                    g, mag, time_utc, float(lat), float(lon), id_nodo_nuevo
                )

                # Rellenar metadatos donde falten (siempre, aunque no haya otro cambio)
                if not dry_run:
                    _rellenar_metadatos_existente(
                        conn, event_id, g,
                        depth_vivo, mag_type_vivo, region_vivo,
                        tiene_depth, tiene_mag_type, tiene_region
                    )

                if not hay_cambio:
                    # Sin cambios significativos en mag/lat/lon/time: no actualizar, no refrescar
                    continue

                if not dry_run:
                    _actualizar_evento_existente(
                        conn, event_id, time_utc, float(lat), float(lon), mag,
                        id_nodo_nuevo, version, g,
                        depth_vivo, mag_type_vivo, region_vivo,
                        tiene_depth, tiene_mag_type, tiene_region
                    )

                stats["actualizados"] += 1
                if blk_viejo:
                    bloques_refrescar.add((blk_viejo, g["id_nodo"]))
                bloques_refrescar.add((blk_nuevo, id_nodo_nuevo))

            else:
                # Evento nuevo
                if not dry_run:
                    nuevos = _insertar_evento_nuevo(
                        conn, event_id, time_utc, float(lat), float(lon), mag,
                        id_nodo_nuevo, version,
                        depth_vivo, mag_type_vivo, region_vivo,
                        tiene_depth, tiene_mag_type, tiene_region
                    )
                    if nuevos:
                        stats["eventos_nuevos"] += 1
                        # Marcar repetidos del recién insertado
                        marcados = marcar_repetidos(conn, event_id)
                        if marcados:
                            stats["repetidos"] += len(marcados)
                            for _, t_marcado, id_nodo_marcado in marcados:
                                tm = datetime.strptime(t_marcado[:26], "%Y-%m-%d %H:%M:%S.%f")
                                tm = tm.replace(tzinfo=timezone.utc)
                                blk_m = tm.strftime("%Y-%m-%d %H:00")
                                bloques_refrescar.add((blk_m, id_nodo_marcado))
                        bloques_refrescar.add((blk_nuevo, id_nodo_nuevo))
                else:
                    stats["eventos_nuevos"] += 1
                    bloques_refrescar.add((blk_nuevo, id_nodo_nuevo))

        # Refresco INCREMENTAL de los bloques tocados: se recalcula cada
        # (hora, nodo) desde la tabla fuente, que es la verdad. Nada de DELETE
        # general --- eso borraría el histórico para reconstruirlo.
        for blk, id_nodo in sorted(bloques_refrescar):
            if dry_run:
                stats["bloques_refrescados"] += 1
                continue
            refrescar_bloque(conn, blk, id_nodo)
            stats["bloques_refrescados"] += 1

        if not dry_run:
            conn.commit()
    except sqlite3.Error as e:
        logger.warning("promover_eventos_vivos falló (non-blocking): %s", sin_credenciales(e))
    finally:
        conn.close()
    logger.info(
        "Eventos vivos promovidos: %d nuevos, %d actualizados, %d repetidos, %d bloques refrescados",
        stats["eventos_nuevos"], stats["actualizados"], stats["repetidos"], stats["bloques_refrescados"],
    )
    return stats

def volcar_telemetria_viva(
    db_path: str,
    horas_retencion: int = HORAS_RETENCION_VIVO,
    run_cascada: bool = True,
    dry_run: bool = False,
) -> Dict:
    """Vacia telemetría en vivo al histórico y dispara cascada de topología.

    Conserva en las tablas vivas solo las últimas `horas_retencion` horas.
    Idempotente: filas ya archivadas no se duplican (INSERT OR IGNORE).
    """
    from datetime import datetime, timedelta, timezone
    import json

    conn = conexion_de_lote(db_path)
    if not dry_run:
        conn.execute("PRAGMA journal_mode=WAL")
        _ensure_hist_tables(conn)

    ahora = datetime.now(timezone.utc)
    corte = ahora - timedelta(hours=horas_retencion)
    corte_blk = corte.strftime("%Y-%m-%d %H:%M")
    stats = {
        "corte_blk": corte_blk,
        "schumann_movidos": 0,
        "delta_movidos": 0,
        "cobertura_movidos": 0,
        "cascada_ok": 0,
        "dry_run": int(dry_run),
    }

    # ── 1) Schumann vivo → enjambre (histórico de entrenamiento) ──
    try:
        # Solo lo MEDIDO pasa al enjambre: un arrastre (en_vivo=0) no es
        # una lectura nueva. Igual se borra todo lo anterior al corte.
        from sentinel_omega.core.schumann_vivo import filtro_en_vivo
        # Desde el retiro del Hz (2026-10-09) la ACTIVIDAD es lo único
        # medido: si el volcado no la persistiera, el histórico de
        # entrenamiento perdería la única serie Schumann real. Columna
        # añadida forward-only (regla 5), igual que hace schumann_vivo.
        _cols_enj = {r[1] for r in conn.execute(
            "PRAGMA table_info(tbl_enjambre_telemetria)").fetchall()}
        if "schumann_activity" not in _cols_enj:
            conn.execute("ALTER TABLE tbl_enjambre_telemetria "
                         "ADD COLUMN schumann_activity REAL")
            logger.info("Columna añadida: tbl_enjambre_telemetria.schumann_activity")
        rows = conn.execute(
            "SELECT timestamp_blk, schumann_hz, schumann_activity "
            "FROM tbl_schumann_vivo WHERE timestamp_blk < ?"
            + filtro_en_vivo(conn),
            (corte_blk,),
        ).fetchall()
        if rows and not dry_run:
            for ts, hz, act in rows:
                # id_nodo=0 = serie global (no ligada a un nodo UVG)
                conn.execute(
                    """INSERT OR IGNORE INTO tbl_enjambre_telemetria
                       (timestamp_blk, id_nodo, schumann_hz, schumann_activity)
                       VALUES (?, 0, ?, ?)""",
                    (ts, hz, act),
                )
            # Se conserva la última lectura real (en_vivo=1) aunque sea más
            # vieja que el corte: es la fuente del arrastre sin límite. Sin
            # esto, una caída de más de 24 h volvía a dejar Schumann
            # "desconocido" (el mismo tope de antes, pero de 24 h).
            _cols = {r[1] for r in conn.execute("PRAGMA table_info(tbl_schumann_vivo)")}
            _keep = (
                " AND timestamp_blk <> COALESCE((SELECT MAX(timestamp_blk) "
                "FROM tbl_schumann_vivo WHERE COALESCE(en_vivo,1)=1), '')"
                if "en_vivo" in _cols else ""
            )
            conn.execute(
                "DELETE FROM tbl_schumann_vivo WHERE timestamp_blk < ?" + _keep,
                (corte_blk,),
            )
            conn.commit()
        stats["schumann_movidos"] = len(rows)
        logger.info(f"Volcado Schumann: {len(rows)} filas → enjambre (corte={corte_blk})")
    except sqlite3.Error as e:
        logger.warning(f"Volcado Schumann falló: {sin_credenciales(e)}")

    # ── 2) delta_cross → histórico ──
    try:
        cols_lista = [
            "timestamp_blk", "cross_coupling", "geomagnetic_coupling", "schumann_coupling",
            "sentiment_coupling", "composite_score", "regime_label", "confidence",
            "data_completeness", "geo_kp_max_3d", "geo_storm_active", "geo_schumann_deviation",
        ]
        # H06-3 hermano: archivar también trends_stress/spy_close si la
        # tabla viva los tiene (una DB vieja sin H06-3 no los trae).
        _vivas = {r[1] for r in conn.execute("PRAGMA table_info(tbl_delta_cross)").fetchall()}
        cols_lista += [c for c in DELTA_HIST_EXTRA_COLS if c in _vivas]
        cols = ", ".join(cols_lista)
        marcas = ",".join("?" * len(cols_lista))
        rows = conn.execute(
            f"SELECT {cols} FROM tbl_delta_cross WHERE timestamp_blk < ?",
            (corte_blk,),
        ).fetchall()
        if rows and not dry_run:
            conn.executemany(
                f"""INSERT OR IGNORE INTO tbl_delta_cross_historico
                    ({cols}) VALUES ({marcas})""",
                rows,
            )
            conn.execute(
                "DELETE FROM tbl_delta_cross WHERE timestamp_blk < ?",
                (corte_blk,),
            )
            conn.commit()
        stats["delta_movidos"] = len(rows)
        logger.info(f"Volcado delta_cross: {len(rows)} filas → histórico")
    except sqlite3.Error as e:
        logger.warning(f"Volcado delta_cross falló: {sin_credenciales(e)}")

    # ── 3) cobertura satelital → histórico (alfa2 sigue leyendo vivo reciente) ──
    try:
        rows = conn.execute(
            "SELECT timestamp_blk, zona, coverage_score, thermal_anomalies, "
            "clear_passes, total_passes, revisit_days "
            "FROM tbl_cobertura_satelital WHERE timestamp_blk < ?",
            (corte_blk,),
        ).fetchall()
        if rows and not dry_run:
            conn.executemany(
                """INSERT OR IGNORE INTO tbl_cobertura_satelital_historico
                   (timestamp_blk, zona, coverage_score, thermal_anomalies,
                    clear_passes, total_passes, revisit_days)
                   VALUES (?,?,?,?,?,?,?)""",
                rows,
            )
            conn.execute(
                "DELETE FROM tbl_cobertura_satelital WHERE timestamp_blk < ?",
                (corte_blk,),
            )
            conn.commit()
        stats["cobertura_movidos"] = len(rows)
        logger.info(f"Volcado cobertura: {len(rows)} filas → histórico")
    except sqlite3.Error as e:
        logger.warning(f"Volcado cobertura falló: {sin_credenciales(e)}")

    # ── 4) Log ──
    if not dry_run:
        conn.execute(
            """INSERT INTO tbl_volcado_vivo_log
               (corte_blk, schumann_movidos, delta_movidos, cobertura_movidos,
                cascada_ok, detalle_json)
               VALUES (?,?,?,?,?,?)""",
            (
                corte_blk,
                stats["schumann_movidos"],
                stats["delta_movidos"],
                stats["cobertura_movidos"],
                0,
                json.dumps(stats),
            ),
        )
        conn.commit()
    conn.close()

    # ── 5) Cascada de topología (sin red) ──
    if run_cascada and not dry_run:
        try:
            import subprocess
            import sys
            from pathlib import Path

            script = (
                Path(__file__).resolve().parent / "topologia_cascada.py"
            )
            if not script.exists():
                script = (
                    Path(__file__).resolve().parents[3]
                    / "deploy"
                    / "topologia_cascada.py"
                )
            if script.exists():
                # La cascada se salta cuando la base no trae eventos fuente:
                # lanzar el subproceso para que avise de que no hay nada cuesta
                # un proceso y un archivo de registro por llamada. Medido el
                # 2026-09-25 revisando la tubería: 236 archivos en
                # pipeline/logs/, casi todos de corridas de TESTS contra bases
                # temporales vacías --- el barrido diario se prueba en
                # test_firmas.py y arrastraba la cascada consigo.
                try:
                    _c = conexion_de_lote(db_path)
                    _hay = _c.execute(
                        "SELECT EXISTS(SELECT 1 FROM sqlite_master WHERE "
                        "type='table' AND name='tbl_eventos_sismicos_fuente')"
                    ).fetchone()[0]
                    if _hay:
                        _hay = _c.execute(
                            "SELECT EXISTS(SELECT 1 FROM tbl_eventos_sismicos_fuente)"
                        ).fetchone()[0]
                    _c.close()
                except sqlite3.Error:
                    _hay = 1      # ante la duda, que corra
                if not _hay:
                    logger.info(
                        "Cascada topología omitida: no hay eventos fuente en %s",
                        db_path,
                    )
                    stats["cascada_ok"] = None
                    return stats
                rc = subprocess.call(
                    [
                        sys.executable,
                        str(script),
                        "--db-path",
                        db_path,
                        "--solo-recalcular",
                    ],
                    timeout=3600,
                )
                stats["cascada_ok"] = 1 if rc == 0 else 0
                logger.info(f"Cascada topología tras volcado: rc={rc}")
                # actualizar log
                conn = conexion_de_lote(db_path)
                conn.execute(
                    "UPDATE tbl_volcado_vivo_log SET cascada_ok=? "
                    "WHERE id = (SELECT MAX(id) FROM tbl_volcado_vivo_log)",
                    (stats["cascada_ok"],),
                )
                conn.commit()
                conn.close()
            else:
                logger.warning("topologia_cascada.py no encontrado — cascada omitida")
        except Exception as e:
            logger.warning(f"Cascada tras volcado falló: {sin_credenciales(e)}")
            stats["cascada_ok"] = 0

    logger.info(f"Volcado telemetría 24h completo: {stats}")
    return stats


def _filtro_sch_vivo(conn) -> str:
    """Excluye arrastres de Schumann (en_vivo=0) de los cruces."""
    try:
        from sentinel_omega.core.schumann_vivo import filtro_en_vivo
        return filtro_en_vivo(conn)
    except Exception:  # noqa: BLE001
        return ""
