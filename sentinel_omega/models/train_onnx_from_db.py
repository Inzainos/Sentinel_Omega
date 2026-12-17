#!/usr/bin/env python3
"""
Reentrenamiento ONNX desde firmas reales (TBL_FIRMAS) + histórico.

Prioridad de datos:
  1. Features de TBL_FIRMAS (features_json) mapeadas al vector ONNX del bot
  2. Si hay pocas muestras (< MIN_SAMPLES), mezcla con bootstrap físico
  3. Si la DB está vacía, solo bootstrap (equivalente a train_onnx_bootstrap)

Exporta a sentinel_omega/models/*.onnx — listo para los agentes.

Uso:
  python -m sentinel_omega.models.train_onnx_from_db --db-path data/SENTINEL_OMEGA_PRO.db
  python sentinel_omega/models/train_onnx_from_db.py --db-path ... --min-samples 60
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import logging
import shutil
import sqlite3
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [ONNX_RETRAIN] %(levelname)s %(message)s",
)
logger = logging.getLogger("onnx_retrain")


MODELS_DIR = Path(__file__).resolve().parent
# Modo sombra (GO del Capitán 2026-12-14: «los modelos siempre tienen que estar
# aprendiendo, siempre tienen que estar arriba»). Los modelos de sombra se
# escriben SIEMPRE en `models/sombra/` ---aprueben o no la compuerta--- y corren
# en cada ciclo; el Juez los califica en vivo y su voto sale de esa medición
# (`core/sombra.py`). Producción (`models/*.onnx`) no se toca desde aquí.
SOMBRA_DIR = MODELS_DIR / "sombra"
# El destino se RESUELVE EN CADA USO a partir de `MODELS_DIR`, nunca se fija al
# importar: los tests redirigen `MODELS_DIR` a un tmp y un destino congelado
# los hacía escribir en los modelos reales (le pasó a la suite del
# 2026-12-14: pisó alfa1 y models_meta.json; restaurados byte a byte).
_MODO_SOMBRA = False


def _destino() -> Path:
    return MODELS_DIR / "sombra" if _MODO_SOMBRA else MODELS_DIR
MIN_SAMPLES = 60  # P2 2026-11-10: unificado en 60 (código 80 / servicio 50 / MIN_PARA_MEDIR 60)
RANDOM_SEED = 42

# ─── Coste de equivocarse, que es lo que pesa cada muestra ────────────────────
#
# Medido el 2026-09-25 sobre la fase viva: de 19.422 muestras del Juez, 19.089
# (98,3 %) enseñaban NEUTRAL y 333 (1,7 %) enseñaban ALARMAR --- 57 a 1 a favor
# de callarse, porque la calma es casi todo. Sin pesos, un FALLO (callarse y que
# pase algo) contaba EXACTAMENTE lo mismo que un falso positivo, cuando el Juez
# castiga el primero diez veces más. La asimetría del diseño --- que existe para
# que los bots no se acostumbren al silencio --- no llegaba al entrenamiento: el
# domingo siguiente los modelos habrían aprendido a callar.
#
# Por eso cada muestra pesa el coste de EQUIVOCARSE en su ventana: si hubo
# evento, equivocarse es perderlo (10); si hubo calma, equivocarse es dar una
# falsa alarma (1). Así el desbalance efectivo baja de 57:1 a 5,7:1 y queda
# exactamente en la proporción que el operador eligió al fijar las severidades.
#
# Se usan las severidades BASE del Juez, no la columna `severidad` de la
# auditoría: esa lleva gravedad² y un multiplicador de reincidencia acumulativa,
# y medida ese día iba de 12,5 a 22.080 (mediana 1.384). Con esos números tres
# muestras se comerían el bosque entero.
try:
    from sentinel_omega.core.juez.juez import (
        SEVERIDAD_FALLO_BASE as _SEV_EVENTO,
        SEVERIDAD_FALSO_POSITIVO as _SEV_CALMA,
    )
except Exception:  # noqa: BLE001 — el reentrenamiento corre igual
    _SEV_EVENTO, _SEV_CALMA = 10.0, 1.0

PESO_BOOTSTRAP = 1.0   # el prior sintético no manda sobre lo medido

# El orden de los rasgos y las dimensiones viven en core/features_onnx.py, que
# es la fuente UNICA: el 2026-09-25 se descubrió que la inferencia construía el
# vector por su cuenta y no coincidía (alfa1 entrenaba con `bz_mean` en la
# posición 0 y se le preguntaba con `bz_gsm`; en la 4, `bz_min` contra
# `dst_index`). Nada reventaba porque onnx_config solo declara CUÁNTOS rasgos.
from sentinel_omega.core.features_onnx import (  # noqa: E402
    BOT_DIMS,
    FEATURE_ORDER,
    SOLO_MODELO,
    vector_para,
)

NO_SIGNAL, NEUTRAL, WATCH, ALERT, BULLISH, BEARISH = 0, 1, 2, 3, 4, 5

EVENT_CLASS_LABEL = {
    "SISMO_M7": (ALERT, 0.90),
    "SISMO_M6": (ALERT, 0.80),
    "SISMO_M5": (WATCH, 0.65),
    "SISMO_M4": (WATCH, 0.50),
    "ERUPCION_VEI5": (ALERT, 0.85),
    "ERUPCION_VEI4": (ALERT, 0.75),
    "ERUPCION_VEI3": (WATCH, 0.55),
    "TORMENTA_Kp9": (ALERT, 0.90),
    "TORMENTA_Kp7": (ALERT, 0.80),
    "TORMENTA_Kp6": (WATCH, 0.60),
    "TSUNAMI_M7": (ALERT, 0.90),
    "TSUNAMI_M6": (ALERT, 0.75),
    "VOLCAN": (WATCH, 0.55),
    "DEFAULT": (NEUTRAL, 0.30),
}

ESTADO_BOOST = {
    "consolidada": 0.10,
    "recurrente": 0.05,
    "observada": 0.02,
    "nueva": 0.0,
}


def _label_from_row(event_class: str, estado: str) -> Tuple[float, float]:
    sig, conf = EVENT_CLASS_LABEL.get(event_class, EVENT_CLASS_LABEL["DEFAULT"])
    conf = min(0.95, conf + ESTADO_BOOST.get(estado, 0.0))
    return float(conf), float(sig)


def _features_to_vector(features: dict, bot: str) -> np.ndarray:
    """Delega en la fuente única para que entrenar y preguntar no se separen."""
    return vector_para(bot, features)


def purgar_no_medidos(features: dict) -> dict:
    """Quita del diccionario los números que NO son mediciones.

    Medido el 2026-09-27: 387 filas vivas de `TBL_JUEZ_AUDITORIA` traen
    `schumann_mean = 8.26` y **ningún** `schumann_std`. Ese 8,26 es
    `7.83 + 21.46 × 0.02`: la fundamental de libro más una actividad CONGELADA
    que precede en siete semanas a cualquier lectura, no un dato de Tomsk. Un
    solo valor en las 387 filas, además, no distingue nada.

    El daño no es el valor: es el **desajuste entre entrenar y preguntar**. El
    ciclo en vivo entrega ausencia —Schumann en NULL mientras Tomsk esté
    caído—, que `vector_para` convierte en 0,0; el entrenamiento entregaba
    8,26. El modelo aprendía con un número y luego se le preguntaba con otro.

    El criterio NO es el nombre del rasgo ni el valor 8,26, porque los dos
    envejecen mal: si Tomsk vuelve, filtrar por nombre seguiría descartando
    lecturas buenas —el mismo defecto al revés— y filtrar por valor se cae en
    cuanto cambie la fórmula del relleno. El criterio es la **forma**: un
    agregado de ventana produce media *y* dispersión, así que una media suelta
    no salió de una ventana de muestras.

    El relleno entraba por DOS caminos y este criterio los cubría los dos:

      * `detalles_json` --- 387 filas, lo que el bot vio en su momento
      * `tbl_juez_rasgos_reconstruidos` --- 72 filas. Esa tabla era
        MATERIALIZADA: se llenó antes de que existiera la bandera
        (`AND COALESCE(en_vivo,1)=1`, y las 21 filas de `tbl_schumann_vivo`
        están todas marcadas `en_vivo=0`), y un filtro correcto no limpia lo
        que ya se guardó sin él. Se RETIRÓ el 2026-12-04 (A.8, M3-M29/M31,
        GO del Capitán): la tabla se eliminó tras respaldo verificado y el
        reentrenamiento ya no la lee. Queda UN camino —`detalles_json`— y
        esta purga sigue siendo su cinturón.

    El coste de este criterio: si Tomsk vuelve y una ventana trae UNA sola
    lectura, `_schumann` devuelve su media sin desviación y aquí se descartaría.
    Hoy no cuesta nada --- en toda la base no hay una sola lectura viva de
    Schumann, las 72 reconstruidas eran el mismo 8,26 sin `std` (tabla retirada el 2026-12-04, A.8) --- y cuando
    haya serie real traerá las dos y pasará intacta.
    """
    fuera = dict(features)
    for base in ("schumann",):
        media, desv = f"{base}_mean", f"{base}_std"
        if media in fuera and desv not in fuera:
            fuera.pop(media)
    return fuera


def load_firmas_from_db(db_path: str) -> Dict[str, Tuple[np.ndarray, np.ndarray, np.ndarray]]:
    """bot -> (X, y_conf, y_sig)"""
    out: Dict[str, list] = {b: [] for b in BOT_DIMS}
    path = Path(db_path)
    if not path.exists():
        logger.warning(f"DB no existe: {db_path}")
        return {}

    conn = sqlite3.connect(str(path))
    try:
        rows = conn.execute(
            "SELECT bot_name, event_class, estado, features_json FROM TBL_FIRMAS"
        ).fetchall()
    except sqlite3.Error as e:
        logger.warning(f"No se pudo leer TBL_FIRMAS: {e}")
        conn.close()
        return {}
    conn.close()

    logger.info(f"Firmas en DB: {len(rows)}")
    for bot_name, event_class, estado, features_json in rows:
        bot = (bot_name or "").lower()
        if bot not in BOT_DIMS:
            continue
        try:
            features = json.loads(features_json) if features_json else {}
        except json.JSONDecodeError:
            continue
        if not isinstance(features, dict) or not features:
            continue
        vec = _features_to_vector(features, bot)
        if not np.any(np.abs(vec) > 1e-12):
            continue
        conf, sig = _label_from_row(event_class or "DEFAULT", estado or "nueva")
        out[bot].append((vec, conf, sig))

    result = {}
    for bot, samples in out.items():
        if not samples:
            continue
        X = np.stack([s[0] for s in samples]).astype(np.float32)
        y_conf = np.array([s[1] for s in samples], dtype=np.float32)
        y_sig = np.array([s[2] for s in samples], dtype=np.float32)
        result[bot] = (X, y_conf, y_sig)
        logger.info(f"  {bot}: {len(samples)} firmas reales")
    return result


# ─── El objetivo sale del DESENLACE, no de una tabla de clases (2026-10-07) ───
#
# Lo que había antes, y por qué no se podía arreglar en su sitio:
#
#   * los POSITIVOS salían de `TBL_FIRMAS` --- y una firma nace de un evento,
#     así que el 96-100 % de ellas llevaba etiqueta de alarma;
#   * los NEGATIVOS salían de `TBL_JUEZ_AUDITORIA` fase viva --- 28 filas por
#     bot, el 3,6 % de alarma;
#   * y `y_conf` se leía de `EVENT_CLASS_LABEL[clase] + ESTADO_BOOST[estado]`,
#     o sea **no era función de `X`**.
#
# Medido el 2026-10-07, el golpe de gracia: **AUC de «¿esta fila es una firma o
# una fila del Juez?» = 1,0000**. Las dos clases venían de tablas que se
# distinguen perfectamente, así que cualquier bosque sacaba 0,99 aprendiendo la
# procedencia. Es la fuga del 27-sep a nivel de DISTRIBUCIÓN: allí un rasgo
# valía 0 en toda la mitad de alarma y se cerró declarándolo; aquí todos los
# rasgos están declarados y llenos, y lo que difiere es de dónde salen.
#
# Un rasgo no se puede «declarar» para arreglar esto. La única salida es que
# las dos clases salgan de la MISMA extracción, y eso es lo que hace esto:
# se muestrean ventanas (hora, nodo) de la historia, se extraen con
# `extraer_features_ventana` --- la misma función que construye las firmas --- y
# la etiqueta es el DESENLACE: si hubo un sismo exigible en ese nodo dentro del
# horizonte aprendido. La calma no es «la otra tabla»: es una ventana igual que
# no fue seguida de nada.
#
# Medido sobre 7.000 pares al azar: el 72,8 % son calma y el 100 % da vector
# extraíble, así que el objetivo sale con una tasa base del ~29 % --- dos clases
# de verdad, sin inventar una sola fila (regla 2).
HORIZONTE_H = 190          # lag aprendido de SISMO_M6 en `tbl_lag_anticipacion`
MAG_OBJETIVO = 5.5         # MIN_MAGNITUD_FIRMA: el piso de lo exigible (Molchan gain > 1)
# Aprender de todas, alertar desde 5.5 (Capitán, 2026-12-15): hasta hoy un M4.5-5.4
# se enseñaba como CALMA. Solo en sombra: la compuerta mide contra la misma
# etiqueta, y en producción aprobar por acertar M4.5 daría voto sobre M5.5.
# Medido (14.000 ventanas, corte temporal): beta1 0.771 -> 0.797 contra M5.5; el
# resto sigue en azar con cualquiera de los dos pisos.
MAG_APRENDER = 4.5         # MIN_MAGNITUD_APRENDER
N_VENTANAS = 7000


def piso_de_etiqueta() -> float:
    return MAG_APRENDER if _MODO_SOMBRA else MAG_OBJETIVO

# La señal y la confianza del positivo salen de la magnitud que DE VERDAD
# ocurrió en esa ventana, no de la clase que llevaba pegada una firma. Sigue
# siendo una banda, pero ahora está indexada por el desenlace.
BANDAS_DESENLACE = (
    (7.0, ALERT, 0.90),
    (6.0, ALERT, 0.80),
    (5.0, WATCH, 0.65),
    (0.0, WATCH, 0.50),
)
CALMA_LABEL = (NEUTRAL, 0.30)


def _label_desde_desenlace(mag: Optional[float]) -> Tuple[float, float]:
    """(conf, señal) de una ventana, según lo que pasó DESPUÉS de ella."""
    if mag is None:
        sig, conf = CALMA_LABEL
        return float(conf), float(sig)
    for piso, sig, conf in BANDAS_DESENLACE:
        if float(mag) >= piso:
            return float(conf), float(sig)
    sig, conf = CALMA_LABEL
    return float(conf), float(sig)


def _eventos_por_nodo(conn: sqlite3.Connection, mag_min: float) -> Dict[int, list]:
    filas = conn.execute(
        "SELECT id_nodo, timestamp_blk, sismo_max_mag FROM tbl_historico_sismico_raw "
        "WHERE sismo_max_mag >= ? ORDER BY id_nodo, timestamp_blk", (mag_min,)
    ).fetchall()
    por_nodo: Dict[int, list] = {}
    for nodo, ts, mag in filas:
        por_nodo.setdefault(int(nodo), []).append((str(ts), float(mag)))
    return por_nodo


def _desenlace(por_nodo, nodo: int, ts: str, horizonte_h: int) -> Optional[float]:
    """La magnitud del MAYOR sismo del horizonte, o None si calma.

    Hasta el 2026-12-15 era la del primero: un M5.5 seguido de un M7 se
    enseñaba como M5.5."""
    import bisect
    from datetime import datetime, timedelta

    lista = por_nodo.get(int(nodo))
    if not lista:
        return None
    i = bisect.bisect_right([t for t, _ in lista], ts)
    if i >= len(lista):
        return None
    try:
        t0 = datetime.strptime(ts[:16], "%Y-%m-%d %H:%M")
    except ValueError:
        return None
    tope = (t0 + timedelta(hours=horizonte_h)).strftime("%Y-%m-%d %H:%M")
    j = i
    while j < len(lista) and lista[j][0] <= tope:
        j += 1
    return max((m for _, m in lista[i:j]), default=None)


def construir_ventanas_etiquetadas(
    db_path: str,
    n: int = N_VENTANAS,
    horizonte_h: int = HORIZONTE_H,
    mag_min: Optional[float] = None,
    semilla: int = RANDOM_SEED,
) -> Dict[str, Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]]:
    """bot -> (X, y_conf, y_sig, pesos, ts). Positivos y negativos de la MISMA
    extracción, etiquetados por lo que pasó después de cada ventana."""
    import random

    from sentinel_omega.core.firmas.signature_engine import extraer_features_ventana
    from sentinel_omega.core.shared.geometria_uvg import MATRIZ_UVG_125
    from sentinel_omega.infrastructure.pipeline.entrenamiento import (
        BOT_FEATURES, MIN_FEATURES_POR_BOT,
    )

    if mag_min is None:
        mag_min = piso_de_etiqueta()
    path = Path(db_path)
    if not path.exists():
        logger.warning("DB no existe: %s", db_path)
        return {}
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        por_nodo = _eventos_por_nodo(conn, mag_min)
        horas = [r[0] for r in conn.execute(
            "SELECT timestamp_blk FROM tbl_clima_espacial_raw ORDER BY timestamp_blk")]
        if not horas:
            logger.warning("sin horas en tbl_clima_espacial_raw: no hay ventanas")
            return {}
        reales = [int(nd["id"]) for nd in MATRIZ_UVG_125 if nd["tipo"] == "real"]
        rng = random.Random(semilla)

        acc: Dict[str, list] = {b: [] for b in BOT_DIMS}
        vistos = positivos = 0
        for _ in range(n):
            ts = horas[rng.randrange(len(horas))]
            nodo = reales[rng.randrange(len(reales))]
            rasgos = extraer_features_ventana(conn, ts, nodo)
            if not rasgos:
                continue
            rasgos = purgar_no_medidos(rasgos)
            if not rasgos:
                continue
            vistos += 1
            mag = _desenlace(por_nodo, nodo, ts, horizonte_h)
            if mag is not None:
                positivos += 1
            conf, sig = _label_desde_desenlace(mag)
            # El peso es el coste de EQUIVOCARSE en esa ventana, igual que en la
            # ruta del Juez: si hubo evento, equivocarse es perderlo (10); si
            # hubo calma, es una falsa alarma (1).
            peso = _SEV_EVENTO if mag is not None else _SEV_CALMA
            for bot, claves in BOT_FEATURES.items():
                if bot not in BOT_DIMS or not claves:
                    continue
                if sum(1 for k in claves if k in rasgos) < MIN_FEATURES_POR_BOT.get(bot, 4):
                    continue
                vec = _features_to_vector(rasgos, bot)
                if not np.any(np.abs(vec) > 1e-12):
                    continue
                acc[bot].append((vec, conf, sig, peso, ts, nodo))
    finally:
        conn.close()

    base = 100.0 * positivos / vistos if vistos else 0.0
    logger.info("Ventanas etiquetadas: %d muestreadas, %d con vector, "
                "%d positivas (tasa base %.1f %%, horizonte %d h, M>=%.1f)",
                n, vistos, positivos, base, horizonte_h, mag_min)
    salida = {}
    for bot, filas in acc.items():
        if not filas:
            continue
        X = np.stack([f[0] for f in filas]).astype(np.float32)
        yc = np.array([f[1] for f in filas], dtype=np.float32)
        ys = np.array([f[2] for f in filas], dtype=np.float32)
        w = np.array([f[3] for f in filas], dtype=np.float32)
        ts = np.array([f[4] for f in filas])
        nd = np.array([f[5] for f in filas])
        salida[bot] = (X, yc, ys, w, ts, nd)
        logger.info("  %s: %d ventanas · %.1f %% positivas",
                    bot, len(filas), 100.0 * float((ys >= WATCH).mean()))
    return salida


def _filtro_juez_en_vivo(conn: sqlite3.Connection) -> str:
    """``" AND COALESCE(en_vivo,1)=1"`` si TBL_JUEZ_AUDITORIA tiene la columna.

    Medido el 2026-09-27: 594 filas con fase='viva' venían de un proceso
    duplicado viejo con la fuga de `kp_mean` y se marcaron `en_vivo=0` (387 ya
    resueltas). Filtrar solo por fase las dejaba entrar al entrenamiento. NULL
    cuenta como vivo, igual que en el resto de lectores; una base sin la
    columna (anterior a la bandera) se lee entera, con un aviso.
    """
    cols = {r[1] for r in conn.execute("PRAGMA table_info(TBL_JUEZ_AUDITORIA)")}
    if "en_vivo" in cols:
        return " AND COALESCE(en_vivo,1)=1"
    logger.warning("TBL_JUEZ_AUDITORIA sin en_vivo: se entrena con todas las filas viva")
    return ""


def load_juez_feedback(db_path: str) -> Dict[str, Tuple[np.ndarray, np.ndarray, np.ndarray]]:
    """Etiquetas y PESOS desde TBL_JUEZ_AUDITORIA (ACIERTO/FALLO/FALSO_POSITIVO).

    El peso de cada muestra es el coste de equivocarse en su ventana (ver
    _SEV_EVENTO / _SEV_CALMA arriba): sin él, callarse ante un evento pesaba lo
    mismo que una falsa alarma y el entrenamiento aprendía a callar.
    """
    out: Dict[str, list] = {b: [] for b in BOT_DIMS}
    sin_rasgos: Dict[str, int] = {}
    path = Path(db_path)
    if not path.exists():
        return {}
    conn = sqlite3.connect(str(path))
    try:
        rows = conn.execute(
            "SELECT bot_name, prediccion, confianza, resultado, detalles_json "
            "FROM TBL_JUEZ_AUDITORIA "
            "WHERE resultado IN ('ACIERTO','FALLO','FALSO_POSITIVO') "
            "AND fase = 'viva'" + _filtro_juez_en_vivo(conn)
        ).fetchall()
    except sqlite3.Error as e:
        logger.info(f"Juez sin filas útiles: {e}")
        conn.close()
        return {}
    conn.close()
    logger.info(f"Juez feedback vivo: {len(rows)} filas")
    # RETIRADO 2026-12-04 (A.8, M3-M29/M31, GO del Capitán): aquí había un
    # respaldo para las filas anteriores al 2026-09-25 17:38, que llevan
    # `features_generales` vacío porque el lanzador no se lo pasaba: la
    # telemetría de su ventana, recompuesta desde `tbl_juez_rasgos_reconstruidos`.
    # Esa tabla era 100 % huérfana (19.791 filas) y se eliminó tras respaldo
    # verificado; no se rematerializa. Una fila sin rasgos hoy NO ENTRA al
    # entrenamiento (ver el descarte `sin_rasgos` abajo): faltante es faltante.
    n_purgadas = 0
    for bot_name, prediccion, confianza, resultado, det_json in rows:
        bot = (bot_name or "").lower()
        if bot in ("padre", "padre_geo"):
            bot = "omega"
        if bot not in BOT_DIMS:
            continue
        features = {}
        try:
            det = json.loads(det_json) if det_json else {}
            if isinstance(det, dict):
                features = {k: v for k, v in det.items() if isinstance(v, (int, float))}
                # `features_generales` es DONDE están los rasgos físicos del
                # ciclo (bz_mean, kp_mean, schumann_mean, so2_kt_win…). La
                # clave se añadió el 2026-08-20 para que el Juez pudiera
                # enseñar, y este lector nunca la abrió: leía las de primer
                # nivel y las de firma_matches, que son metadatos de la firma
                # (firma_id, similitud, recurrencia), no señales. Otra señal
                # medida y no conectada.
                generales = det.get("features_generales")
                if isinstance(generales, dict):
                    features.update(
                        {k: v for k, v in generales.items() if isinstance(v, (int, float))}
                    )
                for m in (det.get("firma_matches") or [])[:1]:
                    if isinstance(m, dict):
                        features.update({k: v for k, v in m.items() if isinstance(v, (int, float))})
        except json.JSONDecodeError:
            pass
        # La purga va DESPUÉS de leer los rasgos, porque el relleno entra por
        # `detalles_json` (387 filas con Schumann 8,26 sin `std`). El segundo
        # camino —`tbl_juez_rasgos_reconstruidos`, 72 filas con el 8,26— se
        # retiró el 2026-12-04 (A.8): la tabla se eliminó tras respaldo
        # verificado y ya no se lee.
        antes = len(features)
        features = purgar_no_medidos(features)
        if len(features) != antes:
            n_purgadas += 1
        vec = _features_to_vector(features, bot)
        pred = (prediccion or "").lower()
        conf0 = float(confianza or 0.3)
        # `peso` = coste de equivocarse en esta ventana. La ventana tuvo evento
        # en los dos casos en que el Juez lo vio: el FALLO (lo perdió) y el
        # ACIERTO por haber alarmado. Las otras dos casillas son ventanas en
        # calma, donde el error posible es la falsa alarma.
        if resultado == "ACIERTO":
            if pred in ("alert", "watch"):
                sig, conf = (ALERT if pred == "alert" else WATCH), min(0.95, conf0 + 0.05)
                peso = _SEV_EVENTO
            else:
                sig, conf = NEUTRAL, 0.35
                peso = _SEV_CALMA
        elif resultado == "FALSO_POSITIVO":
            sig, conf = NEUTRAL, 0.2
            peso = _SEV_CALMA
        else:
            sig, conf = ALERT, 0.7
            peso = _SEV_EVENTO
        # Si el vector sale vacío, la muestra NO ENTRA. Antes se rellenaba con
        # `vec[0] = conf`, que es fabricar el rasgo a partir de la etiqueta: el
        # modelo aprendía «con esta confianza, esta salida», sin mirar una sola
        # señal física. Medido el 2026-09-25: las 19.422 muestras vivas daban
        # vector de ceros --- el detalles_json guarda `firma_matches` (firma_id,
        # similitud, recurrencia, nodo_lat/lon), que no está en el FEATURE_ORDER
        # de ningún bot --- y eran entre el 57 % y el 100 % del entrenamiento
        # «real» de cada uno. Miles de entradas idénticas con un 98 % de
        # etiquetas NEUTRAL enseñan a callar pase lo que pase, y encima diluyen
        # las firmas, que sí traen rasgos. Faltante es faltante.
        if not np.any(np.abs(vec) > 1e-12):
            sin_rasgos[bot] = sin_rasgos.get(bot, 0) + 1
            continue
        out[bot].append((vec, conf, float(sig), float(peso)))
    if n_purgadas:
        logger.info(
            "Juez: %d muestras traían una media sin su desviación --- no es un "
            "agregado de ventana, es relleno. Se purgó para que el "
            "entrenamiento vea la misma ausencia que ve el ciclo en vivo",
            n_purgadas,
        )
    if sin_rasgos:
        logger.warning(
            "Juez: %d muestras DESCARTADAS por no traer rasgos (%s). Son las "
            "que ni el ciclo registró ni la telemetría guardada cubre --- "
            "beta2 (desgasificación, última el 2026-07-31) y delta (finanzas, "
            "2026-01-01) no tienen fuente en la ventana viva.",
            sum(sin_rasgos.values()),
            ", ".join(f"{b}:{n}" for b, n in sorted(sin_rasgos.items())),
        )
    result = {}
    for bot, samples in out.items():
        if not samples:
            continue
        X = np.stack([s[0] for s in samples]).astype(np.float32)
        y_conf = np.array([s[1] for s in samples], dtype=np.float32)
        y_sig = np.array([s[2] for s in samples], dtype=np.float32)
        w = np.array([s[3] for s in samples], dtype=np.float32)
        result[bot] = (X, y_conf, y_sig, w)
        n_ev = int((w == _SEV_EVENTO).sum())
        logger.info(
            f"  juez/{bot}: {len(samples)} muestras "
            f"({n_ev} de ventanas con evento, peso x{_SEV_EVENTO:.0f})"
        )
    return result


def _con_pesos(xy, peso: float = PESO_BOOTSTRAP):
    """Normaliza a (X, y_conf, y_sig, pesos). Lo que no trae peso pesa `peso`:
    las firmas y el prior sintético no llevan coste asociado."""
    if xy is None:
        return None
    if len(xy) == 4:
        return xy
    X, yc, ys = xy
    return X, yc, ys, np.full(len(X), peso, dtype=np.float32)


def _merge_xy(a, b):
    a, b = _con_pesos(a), _con_pesos(b)
    if not a:
        return b
    if not b:
        return a
    X = np.vstack([a[0], b[0]]).astype(np.float32)
    yc = np.concatenate([a[1], b[1]]).astype(np.float32)
    ys = np.concatenate([a[2], b[2]]).astype(np.float32)
    w = np.concatenate([a[3], b[3]]).astype(np.float32)
    return X, yc, ys, w


def bootstrap_xy(bot: str, n: int = 2500):
    """Prior sintético del bot, o None si no existe generador para él.

    `loki` y `jupiter` no tienen: son los dos más nuevos. Devolver None en vez
    de reventar con KeyError importa desde el 2026-09-25, cuando se dejaron de
    admitir las muestras sin rasgos: hasta entonces jupiter llegaba al
    entrenamiento con 2.158 vectores vacíos y nunca pedía el prior.
    """
    sys.path.insert(0, str(MODELS_DIR.parent.parent))
    from sentinel_omega.models.train_onnx_bootstrap import (
        gen_alfa1, gen_beta1, gen_beta2, gen_delta, gen_omega,
    )
    # alfa2 SALE del prior sintético el 2026-10-02, con medición.
    #
    # `gen_alfa2` fabrica 2.500 muestras con `RNG.uniform/poisson/normal`, y
    # **cinco de sus ocho columnas llevan otra magnitud** que las del vector
    # vigente: la posición 4 del prior es `revisit` (1-14 días) donde el vector
    # tiene `coverage_score` (0,30-0,93); la 5 es `cloud` (0-1) donde el vector
    # tiene `clear_passes` (~5.437, suma de ventana). Las dimensiones cuadran
    # (8 = 8), así que `test_onnx_dims` no puede verlo.
    #
    # Con 23 muestras reales, el reentreno salía `hybrid real=23+boot=2500`:
    # un 99 % de ruido en las posiciones de los rasgos. Sin prior, el camino es
    # «NO se reentrena» y se conserva el modelo en disco --- que es lo que
    # quiere su propio comentario: «inventar muestras para rellenar sería peor
    # que no reentrenar».
    #
    # Los demás conservan su prior porque hoy no lo usan (alfa1 entrena
    # `db-only (1407)`), pero su alineación NO se ha medido: si a alguno le
    # bajan las muestras reales por debajo del mínimo, hay que comprobar
    # columna por columna antes de dejarlo bootstrapear.
    gens = {
        "alfa1": gen_alfa1, "beta1": gen_beta1,
        "beta2": gen_beta2, "delta": gen_delta, "omega": gen_omega,
    }
    if bot not in gens:
        return None
    X, y_conf, y_sig = gens[bot](n)
    return X.astype(np.float32), y_conf.astype(np.float32), y_sig.astype(np.float32)


def merge_or_bootstrap(
    bot: str,
    firmas: Dict[str, Tuple[np.ndarray, ...]],
    min_samples: int,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, str]:
    """Devuelve (X, y_conf, y_sig, pesos, descripción). Los pesos viajan con las
    muestras: si se remuestrea lo real, su peso se remuestrea igual."""
    disponible = _con_pesos(firmas.get(bot))
    if disponible is not None and len(disponible[0]) >= min_samples:
        X, yc, ys, w = disponible
        return X, yc, ys, w, f"db-only ({len(X)})"
    prior = _con_pesos(bootstrap_xy(bot))
    if prior is None:
        # Sin prior y sin datos suficientes no se entrena NADA: se conserva el
        # modelo que ya está en disco. Inventar muestras para rellenar sería
        # peor que no reentrenar.
        n = 0 if disponible is None else len(disponible[0])
        return None, None, None, None, (
            f"NO se reentrena: {n} muestras reales (<{min_samples}) y sin prior")
    Xb, ycb, ysb, wb = prior
    if disponible is None or len(disponible[0]) == 0:
        return Xb, ycb, ysb, wb, f"bootstrap-only ({len(Xb)})"
    Xf, ycf, ysf, wf = disponible
    target_real = max(len(Xf), min(len(Xb) // 2, max(min_samples, len(Xf) * 8)))
    idx = np.random.default_rng(RANDOM_SEED).choice(len(Xf), size=target_real, replace=True)
    X = np.vstack([Xf[idx], Xb]).astype(np.float32)
    yc = np.concatenate([ycf[idx], ycb]).astype(np.float32)
    ys = np.concatenate([ysf[idx], ysb]).astype(np.float32)
    w = np.concatenate([wf[idx], wb]).astype(np.float32)
    return X, yc, ys, w, f"hybrid real={len(Xf)}+boot={len(Xb)} → {len(X)}"


# ─── La compuerta de habilidad (2026-10-07) ───────────────────────────────────
#
# Hasta hoy el ÚNICO control de calidad de este archivo era:
#
#     pred = model.predict(X)        # las MISMAS X del entrenamiento
#     mae  = np.mean(np.abs(pred[:,0] - y_conf))
#
# Error EN MUESTRA. Un bosque que memoriza saca MAE ~0 y se publica igual, y
# `models_meta.json` no guardaba ni un número de calidad --- solo `{path, n,
# source, reentrenado}`. Por eso el 2026-10-05 se publicaron OCHO modelos sin
# habilidad sin que nada chistara, y costó: cinco bots alarmando el 100 % de
# los ciclos, ganancia de Molchan 0,81x (peor que el azar) y 159 falsos
# positivos.
#
# Medido el 2026-10-07 con corte TEMPORAL sobre los rasgos de cada bot, contra
# el objetivo real (hubo evento en el horizonte aprendido): AUC 0,465-0,515 ---
# azar --- en los seis bots con material. Lo único que separaba era
# `sismo_count_win` (0,814), que es agrupamiento de Omori, no un precursor.
#
# Así que la compuerta no es una cortesía: es la diferencia entre un modelo y
# una alarma fija. Y niega el envío en los DOS casos que importan:
#
#   * objetivo degenerado --- una sola clase, o casi: no se PUEDE medir
#     habilidad, y es exactamente el estado de hoy (96-100 % de las muestras
#     etiquetadas como alarma, porque las firmas nacen de eventos);
#   * habilidad medida por debajo del azar útil.
#
# Se puede saltar con `--sin-compuerta`, que lo deja escrito en el log y en el
# metadato. Nunca en silencio.
AUC_MINIMA = 0.55          # por debajo de esto no hay nada que aprovechar

# Y un TECHO, que es la mitad que faltaba (medido el 2026-10-07).
#
# La primera versión de esta compuerta aprobó a los seis bots con AUC
# 0,989-0,999 --- o sea que habría dejado pasar exactamente los modelos que
# costaron 159 falsos positivos. La causa, comprobada:
#
#     AUC de «¿esta fila es una firma o una fila del Juez?» = 1,0000
#
# La clase ALARMA son las firmas (96-100 % de ellas llevan etiqueta de alarma,
# porque nacen de eventos) y la clase CALMA son las 28 filas vivas del Juez
# (3,6 %). Las dos tablas se distinguen PERFECTAMENTE, así que cualquier bosque
# saca 0,99 aprendiendo de qué tabla vino la fila, no física.
#
# Es la fuga de procedencia otra vez, pero a nivel de DISTRIBUCIÓN, no de
# ceros. La del 2026-09-27 era «este rasgo vale 0 en toda la mitad etiquetada
# como alarma» y se cerró declarando los rasgos; `test_fuga_de_procedencia.py`
# la vigila rasgo por rasgo y **no puede ver esta**, porque aquí todos los
# rasgos están declarados y llenos: lo que difiere es de dónde salen.
#
# Predecir un sismo con 0,99 de AUC no es un buen modelo, es una fuga. El techo
# lo dice con ese nombre, porque el número alto es lo que engaña.
AUC_MAXIMA_CREIBLE = 0.95

FRACCION_PRUEBA = 0.30
MIN_PARA_MEDIR = 60        # con menos, el AUC de prueba es ruido


# ─── El modelo nulo NO es 0,5: es la tasa base del nodo (2026-10-07) ─────────
#
# La segunda cosa que esta compuerta no veía, y es peor que la primera porque
# el número sale bonito. Medido:
#
#     tasa base por nodo, SOLA                     AUC 0,899
#     los 3 rasgos del nodo (conductividad, saturación, energía)  0,897
#     conductividad telúrica SOLA (es estática)    0,786
#
# El nodo 26 es 100 % positivo a 190 h y los nodos 8, 47, 11, 48 y 43 son 0 %.
# Así que un rasgo que simplemente IDENTIFIQUE el nodo ---y uno estático lo
# hace--- saca AUC 0,89 sin pronosticar nada: dice QUÉ nodo, no CUÁNDO. Es un
# mapa de peligrosidad, que es útil, pero no es detección de precursores.
#
# Y la prueba anidada cierra el caso: puestos ENCIMA de la tasa base del nodo,
# los rasgos de los seis bots dan ganancia **negativa** (-0,002 a -0,009), y
# los `sismo_*` de beta1 ---su 0,80 de Omori--- dan -0,003. O sea que aquel
# 0,80 también era, en el fondo, saber qué nodo es.
#
# Por eso lo que se exige es GANANCIA sobre el modelo nulo correcto, que es la
# misma lógica de Molchan que el resto del sistema ya usa: «ganancia <= 1 = sin
# habilidad real» (`core/precursor/baseline.py`). Un AUC alto contra 0,5 no
# dice nada cuando las clases se reparten por nodo.
#
# El margen es pragmático y está calibrado contra la banda de ruido medida ese
# día (-0,009 a -0,002): 0,02 queda por encima de ella.
GANANCIA_MINIMA = 0.02


def medir_habilidad(
    bot: str,
    X: np.ndarray,
    y_conf: np.ndarray,
    y_sig: np.ndarray,
    pesos: Optional[np.ndarray] = None,
    ts: Optional[np.ndarray] = None,
    nodos: Optional[np.ndarray] = None,
) -> dict:
    """AUC sobre un holdout, con corte TEMPORAL si hay marcas de tiempo.

    Devuelve `{'auc', 'n_train', 'n_test', 'base_test', 'corte', 'motivo'}`.
    `auc` es None cuando no se puede medir, y entonces `motivo` dice por qué ---
    que es la mitad útil del resultado.
    """
    from sklearn.ensemble import RandomForestRegressor
    from sklearn.metrics import roc_auc_score

    # El objetivo binario es «¿esta ventana merecía alarma?». Es lo que el
    # sistema hace con la salida, así que es lo que hay que medir.
    alarma = (np.asarray(y_sig) >= WATCH).astype(int)
    n = len(X)
    clases = set(np.unique(alarma).tolist())
    if len(clases) < 2:
        return {"auc": None, "n_train": 0, "n_test": 0, "base_test": None,
                "corte": None,
                "motivo": (f"objetivo degenerado: las {n} muestras son de una "
                           f"sola clase ({'alarma' if 1 in clases else 'calma'}), "
                           "así que no hay nada que discriminar")}
    if n < MIN_PARA_MEDIR:
        return {"auc": None, "n_train": 0, "n_test": 0, "base_test": None,
                "corte": None,
                "motivo": f"solo {n} muestras; por debajo de {MIN_PARA_MEDIR} el AUC es ruido"}

    if ts is not None and len(ts) == n:
        orden = np.argsort(np.asarray(ts, dtype="U"))
        corte_tipo = "temporal"
    else:
        rng = np.random.RandomState(RANDOM_SEED)
        orden = rng.permutation(n)
        corte_tipo = "aleatorio (sin marcas de tiempo --- puede sobrestimar)"
    k = int(n * (1.0 - FRACCION_PRUEBA))
    tr, te = orden[:k], orden[k:]
    if len(set(alarma[tr].tolist())) < 2 or len(set(alarma[te].tolist())) < 2:
        return {"auc": None, "n_train": len(tr), "n_test": len(te),
                "base_test": float(alarma[te].mean()) if len(te) else None,
                "corte": corte_tipo,
                "motivo": ("el corte deja una sola clase a un lado: con este "
                           "reparto no se puede medir")}

    def _auc(cols=None):
        Xt = X if cols is None else X[:, cols]
        rf = RandomForestRegressor(
            n_estimators=80, max_depth=10, min_samples_leaf=3,
            random_state=RANDOM_SEED, n_jobs=-1,
        )
        w = None if pesos is None else np.asarray(pesos)[tr]
        rf.fit(Xt[tr], y_conf[tr], sample_weight=w)
        return float(roc_auc_score(alarma[te], rf.predict(Xt[te])))

    auc = _auc()

    # ── El AUC va con su barra de error, no suelto (regla dura 8) ────────────
    #
    # Un 0,551 con 729 muestras de prueba NO es «mejor que el azar»: es azar con
    # ruido. `delta` dio exactamente eso el 2026-10-07 y habría pasado el suelo
    # por 0,001. Lo que tiene que cruzar el suelo es el EXTREMO INFERIOR, que es
    # la forma honesta de poner un umbral sobre una estimación.
    n1 = int(alarma[te].sum())
    n0 = int(len(te) - n1)
    se = float(np.sqrt(max(auc * (1.0 - auc), 1e-9) / max(min(n1, n0), 1)))
    auc_inf = auc - 1.96 * se

    # ── ¿La habilidad es un precursor o es Omori? ────────────────────────────
    #
    # Medido el 2026-10-07: `beta1` da AUC 0,814 con sus 16 rasgos `sismo_*`, y
    # **un solo rasgo** ---`sismo_count_win`, cuántos sismos hubo ya en ese
    # nodo--- da los mismos 0,814. Sin ellos: 0,470. Eso es agrupamiento de
    # Omori (réplicas), que es real y predice, pero NO es un precursor y además
    # comparte catálogo y nodo con el objetivo.
    #
    # Es habilidad de verdad, así que no se puede negar como si fuera ruido ---
    # pero tampoco se puede vender como detección de precursores. Se mide por
    # separado y queda ETIQUETADA, para que el que lea el metadato sepa qué
    # compró.
    from sentinel_omega.core.features_onnx import FEATURE_ORDER
    orden = FEATURE_ORDER.get(bot, ())
    cols_sin_sismo = [i for i, k in enumerate(orden) if not k.startswith("sismo_")]
    auc_sin_sismo = None
    origen = "rasgos_propios"
    if cols_sin_sismo and len(cols_sin_sismo) < len(orden) and len(cols_sin_sismo) >= 2:
        auc_sin_sismo = _auc(cols_sin_sismo)
        if auc >= AUC_MINIMA and auc_sin_sismo < AUC_MINIMA:
            origen = "agrupamiento_omori"

    # ── El modelo nulo: la tasa base del nodo, calculada SOLO con el tramo de
    # entrenamiento (si se calculara con todo, se filtraría el futuro).
    auc_nulo = None
    ganancia = None
    if nodos is not None and len(nodos) == len(X):
        from collections import defaultdict
        p, t = defaultdict(int), defaultdict(int)
        for i in tr:
            t[nodos[i]] += 1
            p[nodos[i]] += int(alarma[i])
        glob = float(alarma[tr].mean())
        pred_nulo = np.array([
            (p[nodos[i]] / t[nodos[i]]) if t[nodos[i]] >= 5 else glob
            for i in te])
        if len(set(pred_nulo.tolist())) > 1:
            auc_nulo = float(roc_auc_score(alarma[te], pred_nulo))
            ganancia = auc - auc_nulo

    cv = (cv_por_bloques(X, y_conf, alarma, pesos, ts, nodos)
          if ts is not None and len(ts) == n else None)

    return {"auc": auc, "auc_inferior": auc_inf, "auc_sin_sismo": auc_sin_sismo,
            "auc_nulo_por_nodo": auc_nulo, "ganancia_sobre_nulo": ganancia,
            "origen": origen, "n_train": int(len(tr)), "n_test": int(len(te)),
            "n_pos_test": n1, "base_test": float(alarma[te].mean()),
            "corte": corte_tipo, "motivo": None, "cv_bloques": cv}


# ── A5: validación por bloques temporales mezclados ──────────────────────────
#
# Diseño («sentinel Omega 2», Drive): bloques de 3 meses de años distintos,
# mezclados, para no aprender el calendario. Aquí es la VALIDACIÓN: los bloques
# de 3 meses se reparten al azar (semilla fija) en K pliegues; cada pliegue se
# prueba con un modelo entrenado en el resto. Purga: ninguna ventana de
# entrenamiento a menos de PURGA_H de un bloque de prueba, porque la ventana
# mira 336 h atrás y su etiqueta 190 h adelante --- sin la purga, la misma
# réplica cae en los dos lados. Se reporta JUNTO al corte temporal; la
# compuerta sigue siendo el corte temporal (lo que pasa en vivo: el futuro).
MESES_BLOQUE_CV = 3
K_PLIEGUES_CV = 5
PURGA_H = 336 + HORIZONTE_H
SEMILLA_CV = 20261214


def cv_por_bloques(X, y_conf, alarma, pesos, ts, nodos=None,
                   k: int = K_PLIEGUES_CV, meses: int = MESES_BLOQUE_CV,
                   purga_h: int = PURGA_H) -> Optional[dict]:
    """AUC y nulo por nodo en K pliegues de bloques de `meses` meses."""
    import pandas as pd
    from sklearn.ensemble import RandomForestRegressor
    from sklearn.metrics import roc_auc_score

    t = pd.to_datetime(pd.Series(np.asarray(ts, dtype="U")), errors="coerce")
    if t.isna().any():
        return {"motivo": "marcas de tiempo ilegibles", "pliegues": 0}
    bloque = (t.dt.year * 12 + (t.dt.month - 1) // meses * meses).to_numpy()
    claves = np.unique(bloque)
    if len(claves) < k:
        return {"motivo": f"solo {len(claves)} bloques de {meses} meses", "pliegues": 0}
    rng = np.random.RandomState(SEMILLA_CV)
    pliegue_de = dict(zip(claves, rng.permutation(len(claves)) % k))
    pl = np.array([pliegue_de[b] for b in bloque])
    horas = (t - t.min()).dt.total_seconds().to_numpy() / 3600.0
    aucs, nulos, n_purgadas = [], [], 0
    for f in range(k):
        te = np.where(pl == f)[0]
        cand = np.where(pl != f)[0]
        # distancia de cada candidata al bloque de prueba más cercano
        lim = []
        for b in np.unique(bloque[te]):
            h = horas[bloque == b]
            lim.append((h.min(), h.max()))
        lim = np.array(lim)
        hc = horas[cand][:, None]
        dist = np.maximum(0.0, np.maximum(lim[:, 0][None, :] - hc, hc - lim[:, 1][None, :]))
        tr = cand[dist.min(axis=1) >= purga_h]
        n_purgadas += len(cand) - len(tr)
        if len(set(alarma[tr].tolist())) < 2 or len(set(alarma[te].tolist())) < 2:
            continue
        rf = RandomForestRegressor(n_estimators=80, max_depth=10, min_samples_leaf=3,
                                   random_state=RANDOM_SEED, n_jobs=-1)
        rf.fit(X[tr], y_conf[tr], sample_weight=None if pesos is None else np.asarray(pesos)[tr])
        aucs.append(float(roc_auc_score(alarma[te], rf.predict(X[te]))))
        if nodos is not None and len(nodos) == len(X):
            from collections import defaultdict
            p_, t_ = defaultdict(int), defaultdict(int)
            for i in tr:
                t_[nodos[i]] += 1
                p_[nodos[i]] += int(alarma[i])
            glob = float(alarma[tr].mean())
            pred = np.array([(p_[nodos[i]] / t_[nodos[i]]) if t_[nodos[i]] >= 5 else glob
                             for i in te])
            nulos.append(float(roc_auc_score(alarma[te], pred))
                         if len(set(pred.tolist())) > 1 else float("nan"))
    if not aucs:
        return {"motivo": "ningún pliegue con las dos clases", "pliegues": 0}
    out = {"pliegues": len(aucs), "meses_bloque": meses, "purga_h": purga_h,
           "bloques": int(len(claves)), "ventanas_purgadas": int(n_purgadas),
           "auc_media": float(np.mean(aucs)), "auc_sd": float(np.std(aucs)),
           "auc_pliegues": [round(a, 4) for a in aucs], "motivo": None}
    if nulos and np.isfinite(nulos).all():
        out["auc_nulo_media"] = float(np.mean(nulos))
        out["ganancia_media"] = float(np.mean(np.array(aucs) - np.array(nulos)))
    return out


def _respaldar_onnx_existente(out: Path) -> Path:
    """Copia con timestamp del `.onnx` existente ANTES de sobrescribirlo.

    C-B11: `train_export` sobrescribía el modelo in-place sin respaldo ni
    versionado; un retrain que aprueba destruía el fósil sin copia. El
    respaldo va a `models/_archive/` (donde ya vive el fósil manual) con
    marca UTC al segundo. Si el respaldo falla, levanta y la escritura NO
    ocurre: no se destruye un modelo sin haberlo copiado antes.
    """
    archivo = _destino() / "_archive"
    archivo.mkdir(parents=True, exist_ok=True)
    marca = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    destino = archivo / f"{out.stem}.{marca}.onnx"
    if destino.exists():
        raise RuntimeError(f"respaldo imposible: ya existe {destino}")
    shutil.copy2(out, destino)
    if destino.stat().st_size != out.stat().st_size:
        raise RuntimeError(
            f"respaldo con tamaño distinto: origen "
            f"{out.stat().st_size} B, copia {destino.stat().st_size} B")
    logger.info("  respaldo del modelo anterior: %s (%d bytes)",
                destino.name, destino.stat().st_size)
    return destino


def train_export(
    bot: str,
    X: np.ndarray,
    y_conf: np.ndarray,
    y_sig: np.ndarray,
    pesos: Optional[np.ndarray] = None,
    ts: Optional[np.ndarray] = None,
    nodos: Optional[np.ndarray] = None,
    con_compuerta: bool = True,
    leccion: Optional[tuple] = None,
) -> Tuple[Optional[Path], dict]:
    """Entrena y escribe el `.onnx` **solo si pasa la compuerta de habilidad**.

    Devuelve `(ruta_o_None, habilidad)`. Cuando la compuerta niega, el modelo
    anterior se queda en disco intacto: preferimos el de ayer, cuya habilidad
    al menos es conocida, a uno nuevo del que no sabemos nada.
    """
    from sklearn.ensemble import RandomForestRegressor
    from sklearn.multioutput import MultiOutputRegressor
    from skl2onnx import convert_sklearn
    from skl2onnx.common.data_types import FloatTensorType

    habilidad = medir_habilidad(bot, X, y_conf, y_sig, pesos, ts, nodos)
    auc = habilidad["auc"]
    if auc is None:
        logger.warning("  %s: NO se puede medir la habilidad --- %s",
                       bot, habilidad["motivo"])
    else:
        logger.info("  %s: AUC de prueba %.3f (corte %s, n_test=%d, base %.1f %%)",
                    bot, auc, habilidad["corte"], habilidad["n_test"],
                    100 * habilidad["base_test"])
    inf = habilidad.get("auc_inferior")
    if auc is not None and auc > AUC_MAXIMA_CREIBLE:
        habilidad["motivo"] = (
            f"AUC {auc:.3f} es DEMASIADO BUENO para este problema: predecir un "
            "sismo así no pasa. Casi seguro las dos clases vienen de fuentes "
            "distintas y el bosque está aprendiendo la procedencia --- el "
            "2026-10-07 la clase alarma eran las firmas y la calma las filas "
            "vivas del Juez, y adivinar la tabla daba AUC 1,0000. Las muestras "
            "positivas y negativas tienen que salir de la MISMA extracción.")
    elif auc is not None and inf is not None and inf < AUC_MINIMA:
        habilidad["motivo"] = (
            f"AUC {auc:.3f} pero su extremo inferior es {inf:.3f}, por debajo "
            f"de {AUC_MINIMA}: con {habilidad.get('n_pos_test')} positivas de "
            f"prueba no se distingue del azar. Un punto suelto por encima del "
            "suelo no es habilidad --- lo que tiene que cruzarlo es la barra de "
            "error (regla dura 8).")
    elif (habilidad.get("ganancia_sobre_nulo") is not None
          and habilidad["ganancia_sobre_nulo"] < GANANCIA_MINIMA):
        habilidad["motivo"] = (
            f"AUC {auc:.3f} pero la tasa base POR NODO sola da "
            f"{habilidad['auc_nulo_por_nodo']:.3f}: la ganancia es "
            f"{habilidad['ganancia_sobre_nulo']:+.3f}, por debajo de "
            f"{GANANCIA_MINIMA}. El modelo dice QUÉ nodo, no CUÁNDO --- eso es "
            "un mapa de peligrosidad, no detección de precursores. El modelo "
            "nulo de este problema es la tasa base del nodo, no 0,5 (misma "
            "lógica de Molchan que `core/precursor/baseline.py`).")
    elif habilidad.get("origen") == "agrupamiento_omori":
        habilidad["motivo"] = (
            f"la habilidad es REAL (AUC {auc:.3f}) pero sale de los rasgos "
            f"`sismo_*` del propio nodo: sin ellos cae a "
            f"{habilidad.get('auc_sin_sismo'):.3f}. Eso es agrupamiento de "
            "Omori --- predice RÉPLICAS, comparte catálogo y nodo con el "
            "objetivo, y no es un precursor. Si se quiere usar, que sea con ese "
            "nombre y con su propia vara, no como detección de precursores.")
    gan = habilidad.get("ganancia_sobre_nulo")
    aprueba = (auc is not None
               and inf is not None and inf >= AUC_MINIMA
               and auc <= AUC_MAXIMA_CREIBLE
               and (gan is None or gan >= GANANCIA_MINIMA)
               and habilidad.get("origen") != "agrupamiento_omori")
    habilidad["aprueba"] = bool(aprueba)
    habilidad["auc_minima"] = AUC_MINIMA
    habilidad["auc_maxima_creible"] = AUC_MAXIMA_CREIBLE
    habilidad["ganancia_minima"] = GANANCIA_MINIMA
    if not aprueba:
        if con_compuerta:
            logger.error(
                "  %s: NO se escribe el modelo. %s. El `.onnx` anterior se "
                "queda: preferimos el de ayer, cuya habilidad al menos es "
                "conocida, a uno nuevo del que no sabemos nada. Para forzarlo, "
                "`--sin-compuerta`.",
                bot,
                habilidad["motivo"] or f"AUC {auc:.3f} < {AUC_MINIMA}")
            habilidad["escrito"] = False
            return None, habilidad
        logger.warning("  %s: la compuerta lo habría negado y se escribe "
                       "igual (%s): %s", bot,
                       "sombra" if _MODO_SOMBRA else "--sin-compuerta",
                       habilidad["motivo"] or f"AUC {auc:.3f} < {AUC_MINIMA}")
        habilidad["forzado"] = True

    if leccion is not None:
        # DESPUÉS de medir la habilidad: las rondas vivas son todas recientes y
        # caerían enteras en la prueba. Aquí solo entran al ajuste final.
        X = np.vstack([X, leccion[0]])
        y_conf = np.concatenate([y_conf, leccion[1]])
        y_sig = np.concatenate([y_sig, leccion[2]])
        previos = pesos if pesos is not None else np.ones(len(X) - len(leccion[0]))
        pesos = np.concatenate([previos, leccion[3]])
    y = np.column_stack([y_conf, y_sig])
    model = MultiOutputRegressor(
        RandomForestRegressor(
            n_estimators=80, max_depth=10, min_samples_leaf=3,
            random_state=RANDOM_SEED, n_jobs=-1,
        )
    )
    # sample_weight es lo que lleva la asimetría del Juez al bosque: perder un
    # evento pesa diez veces una falsa alarma. Sin esto, con 57 calmas por cada
    # evento el modelo aprende a decir NEUTRAL siempre.
    if pesos is not None:
        model.fit(X, y, sample_weight=pesos)
    else:
        model.fit(X, y)
    pred = model.predict(X)
    mae = float(np.mean(np.abs(pred[:, 0] - y_conf)))
    peso_info = ""
    if pesos is not None:
        peso_info = (f"  pesos: min={pesos.min():.0f} max={pesos.max():.0f} "
                     f"suma={pesos.sum():.0f}")
    # EN MUESTRA, y se dice: durante meses este número fue el único control de
    # calidad y no mide generalización. Lo que decide es `medir_habilidad`.
    logger.info(f"  {bot}: MAE EN MUESTRA conf={mae:.4f} (no mide "
                f"generalización)  n={len(X)}{peso_info}")
    habilidad["mae_en_muestra"] = mae

    onnx_model = convert_sklearn(
        model,
        initial_types=[("input", FloatTensorType([None, X.shape[1]]))],
        target_opset=12,
    )
    names = {
        "alfa1": "alfa1_spaceweather_rf.onnx",
        "alfa2": "alfa2_satellite_cnn.onnx",
        "beta1": "beta1_schumann_fft.onnx",
        "beta2": "beta2_atmospheric_cnn.onnx",
        "delta": "delta_financial_lstm.onnx",
        "omega": "omega_espacial_rf.onnx",
        "loki": "loki_unificado_rf.onnx",
    }
    _destino().mkdir(parents=True, exist_ok=True)
    out = _destino() / names[bot]
    if out.exists():
        _respaldar_onnx_existente(out)
    else:
        logger.info("  sin modelo anterior: nada que respaldar")
    with open(out, "wb") as f:
        f.write(onnx_model.SerializeToString())
    logger.info(f"  wrote {out.name} ({out.stat().st_size} bytes)")
    habilidad["escrito"] = True
    return out, habilidad


def retrain(db_path: str, min_samples: int = MIN_SAMPLES,
            bots: Optional[List[str]] = None,
            con_compuerta: bool = True,
            fuente: str = "ventanas",
            n_ventanas: int = N_VENTANAS) -> dict:
    """Reentrena los ONNX.

    `fuente="ventanas"` (por defecto, desde el 2026-10-07) construye el
    conjunto con `construir_ventanas_etiquetadas`: positivos y negativos de la
    MISMA extracción, etiquetados por desenlace.

    `fuente="firmas"` es la ruta vieja ---firmas como positivos, filas del Juez
    como negativos--- y está **demostrada contaminada**: adivinar de qué tabla
    viene una fila daba AUC 1,0000, así que el modelo aprendía la procedencia.
    Se conserva para poder reproducir el defecto, no para entrenar con ella.
    """
    bots = bots or list(BOT_DIMS.keys())
    tss: Dict[str, np.ndarray] = {}
    nds: Dict[str, np.ndarray] = {}
    if fuente == "ventanas":
        datos = construir_ventanas_etiquetadas(db_path, n=n_ventanas)
        firmas = {b: (v[0], v[1], v[2]) for b, v in datos.items()}
        pesos_por_bot = {b: v[3] for b, v in datos.items()}
        tss = {b: v[4] for b, v in datos.items()}
        nds = {b: v[5] for b, v in datos.items()}
    elif fuente == "firmas":
        logger.warning(
            "fuente='firmas': conjunto DEMOSTRADO CONTAMINADO (AUC 1,0000 para "
            "adivinar la tabla de origen). Solo para reproducir el defecto.")
        nds = {}
        firmas = load_firmas_from_db(db_path)
        juez = load_juez_feedback(db_path)
        for bot in SOLO_MODELO:
            logger.warning("%s: fuera de fuente='firmas', las firmas no traen "
                           "%d de sus rasgos", bot, len(SOLO_MODELO[bot]))
            firmas.pop(bot, None)
            juez.pop(bot, None)
        for bot, xy in juez.items():
            firmas[bot] = _merge_xy(firmas.get(bot), xy)
            logger.info(f"  merge juez→{bot}: n={len(firmas[bot][0])}")
        pesos_por_bot = {}
    else:
        raise ValueError(f"fuente desconocida: {fuente!r} (ventanas|firmas)")

    lecciones: Dict[str, tuple] = {}
    if _MODO_SOMBRA and fuente == "ventanas":
        # Los errores en vivo enseñan, de momento solo a la sombra (2026-12-15).
        from sentinel_omega.models.lecciones_juez import (
            castigar_repaso, conviene, construir_lecciones, medir_efecto,
        )
        lecciones = construir_lecciones(db_path)

    results = {}
    for bot in bots:
        X, yc, ys, w, source = merge_or_bootstrap(bot, firmas, min_samples)
        if X is not None and _MODO_SOMBRA and not source.startswith("db-only"):
            # Sin datos sintéticos (regla del workspace): un modelo de sombra
            # aprende SOLO de ventanas reales; con prior inventado no se escribe.
            logger.warning(f"=== {bot}: sombra rechaza conjunto no real ({source}) ===")
            results[bot] = {"path": None, "n": 0, "source": source,
                            "reentrenado": False, "motivo": "relleno sintético"}
            continue
        if X is None:
            logger.warning(f"=== {bot}: {source} ===")
            results[bot] = {"path": None, "n": 0, "source": source,
                            "reentrenado": False}
            continue
        # Los pesos de la ruta de ventanas vienen del propio desenlace; solo se
        # usan si el conjunto NO se rellenó con el prior sintético, porque el
        # bootstrap cambia el número de filas.
        if bot in pesos_por_bot and len(pesos_por_bot[bot]) == len(X):
            w = pesos_por_bot[bot]
        ts = tss.get(bot)
        if ts is not None and len(ts) != len(X):
            ts = None          # el bootstrap desalineó: mejor sin corte temporal
        logger.info(f"=== {bot}: {source} ===")
        nd = nds.get(bot)
        if nd is not None and len(nd) != len(X):
            nd = None          # el bootstrap desalineo: sin modelo nulo por nodo
        leccion = lecciones.get(bot)
        efecto = repaso = None
        if _MODO_SOMBRA and fuente == "ventanas" and ts is not None and w is not None:
            w, repaso = castigar_repaso(X, yc, ys, w, ts)
            logger.info("  %s: errores de su repaso histórico %s", bot, repaso)
        if leccion is not None and ts is not None and w is not None:
            efecto = medir_efecto((X, yc, ys, w, ts), leccion)
            logger.info("  %s: lección de errores, AUC sin %s / con %s (%d de prueba)", bot,
                        *(f"{efecto[k]:.3f}" if efecto[k] is not None else "sin dato"
                          for k in ("auc_sin", "auc_con")), efecto["n_prueba"])
            efecto["aplicada"] = conviene(efecto)
            if not efecto["aplicada"]:
                logger.warning("  %s: la lección lo empeora; entrena sin ella", bot)
                leccion = None
        elif leccion is not None:
            leccion = None     # sin fechas no se puede medir: no entra a ciegas
        path, habilidad = train_export(bot, X, yc, ys, w, ts=ts, nodos=nd,
                                       con_compuerta=con_compuerta, leccion=leccion)
        habilidad["leccion_errores"], habilidad["repaso_historico"] = efecto, repaso
        results[bot] = {
            "path": str(path) if path else None,
            "n": int(len(X)),
            "source": source,
            "fuente": fuente,
            "reentrenado": path is not None,
            # La habilidad va al metadato SIEMPRE, también cuando la compuerta
            # niega: así «no se escribió» viene con el motivo al lado y no hay
            # que adivinarlo después (regla dura 10).
            "habilidad": habilidad,
        }
    aprobados = [b for b, r in results.items()
                 if (r.get("habilidad") or {}).get("aprueba")]
    negados = [b for b, r in results.items()
               if r.get("n") and not (r.get("habilidad") or {}).get("aprueba")]
    logger.info("Compuerta de habilidad: aprueban %s · niega %s",
                aprobados or "ninguno", negados or "ninguno")
    meta = {
        # P2 2026-11-10: utcnow() deprecado; mismo formato de salida (...Z), valor naive-equivalente
        "retrained_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).replace(tzinfo=None).isoformat() + "Z",
        "db_path": str(db_path),
        "fuente": fuente,
        "objetivo": {"horizonte_h": HORIZONTE_H, "mag_min": piso_de_etiqueta(),
                     "n_ventanas": n_ventanas} if fuente == "ventanas" else None,
        "compuerta": {"auc_minima": AUC_MINIMA,
                      "auc_maxima_creible": AUC_MAXIMA_CREIBLE,
                      "activa": bool(con_compuerta),
                      "aprueban": aprobados, "niega": negados},
        "bots": results,
    }
    if _MODO_SOMBRA:
        meta["modo"] = "sombra"
    (_destino() / "models_meta.json").write_text(json.dumps(meta, indent=2))
    return results


def main():
    ap = argparse.ArgumentParser(description="Reentrenar modelos ONNX desde firmas/DB")
    ap.add_argument("--db-path", required=True)
    ap.add_argument("--min-samples", type=int, default=MIN_SAMPLES)
    ap.add_argument("--bots", nargs="*", default=None)
    ap.add_argument(
        "--sin-compuerta", action="store_true",
        help=("escribe el .onnx aunque no se pueda medir su habilidad o esté "
              f"por debajo de AUC {AUC_MINIMA}. Queda en el log y en "
              "models_meta.json; no es un atajo, es una decisión que se firma"))
    ap.add_argument(
        "--fuente", choices=("ventanas", "firmas"), default="ventanas",
        help=("ventanas (por defecto): positivos y negativos de la MISMA "
              "extracción, etiqueta por desenlace. firmas: la ruta vieja, "
              "DEMOSTRADA CONTAMINADA (AUC 1,0000 para adivinar la tabla de "
              "origen) --- solo para reproducir el defecto"))
    ap.add_argument("--n-ventanas", type=int, default=N_VENTANAS)
    ap.add_argument(
        "--sombra", action="store_true",
        help=("escribe TODOS los modelos en models/sombra/ (aprueben o no la "
              "compuerta; la habilidad queda en su models_meta.json). No toca "
              "producción. Rechaza conjuntos con relleno sintético."))
    args = ap.parse_args()
    global _MODO_SOMBRA
    if args.sombra:
        _MODO_SOMBRA = True
    res = retrain(args.db_path, min_samples=args.min_samples, bots=args.bots,
                  con_compuerta=not (args.sin_compuerta or args.sombra),
                  fuente=args.fuente, n_ventanas=args.n_ventanas)
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
