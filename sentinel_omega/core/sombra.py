"""Modelos de sombra: siempre corren, el Juez los califica, el voto sale de ahí.

GO del Capitán (2026-12-14): «no discriminar los modelos. Ellos siempre tienen
que estar aprendiendo, siempre tienen que estar arriba, porque al final al
discriminar, ¿en qué momento van a aprender?»

Antes: un modelo negado por la compuerta (o apagado en `onnx_config`) no corría
en vivo, así que nunca tenía veredicto del Juez y no había manera de saber si
mejoraba. Desde el 2026-10-07 los siete estaban apagados y el sistema votaba
solo con reglas (`onnx=0` en el 100 % de los ciclos medidos el 2026-12-14).

Ahora:
  1. `models/sombra/*.onnx` se reentrena con TODO el histórico real y se
     escribe siempre (`train_onnx_from_db --sombra`).
  2. En cada ciclo el modelo de sombra opina y su opinión se guarda en la fila
     del Juez (`sombra_senal`, `sombra_conf`, `sombra_peso`).
  3. `medir_sombra` califica esas opiniones contra la verdad del Juez (la misma
     ventana y los mismos nodos de la fila) y saca la ganancia de Molchan.
  4. Peso del voto = 1 − 1/G si la ganancia G > 1 ES SIGNIFICATIVA (binomial
     unilateral, p < 0,05); 0 si no. Es la fracción de sus aciertos que no se
     explica por alarmar al azar: G=1 → 0, G=2 → 0,5, G→∞ → 1. Sin parámetros
     libres. Un modelo que empeora pierde el peso solo.

Lo que NO cambia: las guardas de fuga de procedencia y de rasgo ausente
(`layer_runners.RASGOS_CON_FUGA`) siguen callando al modelo --- eso es
corrección del vector, no discriminación --- y el contrato de dimensiones
(`BOT_DIMS`) se exige igual que en producción.
"""
from __future__ import annotations

import bisect
import dataclasses
import logging
import math
import sqlite3
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

logger = logging.getLogger(__name__)

SOMBRA_DIR = Path(__file__).resolve().parent.parent / "models" / "sombra"
ALFA_SIGNIFICANCIA = 0.05
VENTANA_DIAS = 30
_SENALES_ALARMA = ("watch", "alert", "bullish", "bearish")

_SESIONES: Dict[str, Any] = {}
_CACHE_PESO: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_CACHE_TTL_S = 1800.0


def inferencia_sombra(bot: str):
    """Sesión del modelo de sombra del bot; None si no hay archivo o si su
    entrada no coincide con `BOT_DIMS[bot]`. Ignora `enabled` a propósito."""
    if bot in _SESIONES:
        return _SESIONES[bot]
    inferencia = None
    try:
        from sentinel_omega.config.onnx_config import onnx_config
        from sentinel_omega.core.features_onnx import BOT_DIMS
        from sentinel_omega.core.onnx_engine import ONNXBotInference, ONNXModelLoader
        from sentinel_omega.core.onnx_mixin import dimension_de_entrada

        cfg = getattr(onnx_config, bot, None)
        if cfg is not None and (SOMBRA_DIR / cfg.model_path).exists():
            cfg = dataclasses.replace(cfg, enabled=True)
            loader = ONNXModelLoader(onnx_config.runtime, models_dir=str(SOMBRA_DIR))
            session = loader.load_model(cfg)
            if session is not None:
                esperadas = BOT_DIMS.get(bot)
                reales = dimension_de_entrada(session)
                if esperadas is not None and reales is not None and reales != esperadas:
                    logger.error("%s: modelo de sombra espera %d rasgos y el vector "
                                 "canónico tiene %d --- no se usa", bot, reales, esperadas)
                else:
                    inferencia = ONNXBotInference(bot, cfg, session)
                    logger.info("%s: modelo de SOMBRA cargado (%s)", bot, cfg.model_path)
    except Exception as e:  # noqa: BLE001 — sin sombra, el ciclo sigue
        logger.info("%s: modelo de sombra no disponible (%s)", bot, e)
    _SESIONES[bot] = inferencia
    return inferencia


def senal_sombra(bot: str, rasgos: Dict[str, Any], *, permitir_alerta: bool = True):
    """(SignalType, conf, nombre) del modelo de sombra, o None."""
    import numpy as np

    from sentinel_omega.core.features_onnx import vector_para
    from sentinel_omega.core.onnx_mixin import predict_signal

    inf = inferencia_sombra(bot)
    if inf is None:
        return None
    try:
        vec = vector_para(bot, rasgos)
    except (KeyError, ValueError):
        return None
    if not np.any(np.abs(vec) > 1e-12):
        return None
    return predict_signal(inf, vec, allow_alert=permitir_alerta)


def _binom_cola_superior(k: int, n: int, p: float) -> float:
    """P(X ≥ k), X ~ Bin(n, p)."""
    from scipy.stats import binom
    if k <= 0:
        return 1.0
    return float(binom.sf(k - 1, n, p))


def _valor_independiente(filas) -> list:
    """1/N por fila (timestamp, ventana_h); N = filas a menos de una ventana,
    del lado más poblado (igual que `Juez._parte`)."""
    ts = sorted(float(t) for t, _ in filas)
    fuera = []
    for t, v in filas:
        t, ancho = float(t), float(v) * 3600.0
        antes = bisect.bisect_right(ts, t) - bisect.bisect_right(ts, t - ancho)
        despues = bisect.bisect_left(ts, t + ancho) - bisect.bisect_left(ts, t)
        fuera.append(1.0 / max(1, antes, despues))
    return fuera


def medir_sombra(conn: sqlite3.Connection, bot: str,
                 dias: int = VENTANA_DIAS) -> Dict[str, Any]:
    """Califica las opiniones de sombra del bot contra la verdad del Juez.

    Universo: filas vivas (`fase='viva'`, `en_vivo` 1) ya resueltas del bot,
    de los últimos `dias`, con `sombra_senal`. Evento = la verdad de la fila
    registró al menos un sismo en su ventana y sus nodos.

    La significancia NO se calcula sobre filas sueltas: con ventanas de 72 h y
    una fila cada ~2 h, un solo sismo aparece en unas 36 filas y una racha de
    suerte parecería 36 aciertos. Cada fila vale 1/N, con N = filas cuya ventana
    se encima con la suya; así n, eventos y aciertos son los independientes.
    """
    filas = conn.execute(
        "SELECT json_extract(detalles_json,'$.sombra_senal'), verdad, "
        "timestamp, COALESCE(ventana_h, 0) "
        "FROM TBL_JUEZ_AUDITORIA "
        "WHERE fase='viva' AND COALESCE(en_vivo,1)=1 AND lower(bot_name)=? "
        "AND resultado IN ('ACIERTO','FALLO','FALSO_POSITIVO') "
        "AND json_extract(detalles_json,'$.sombra_senal') IS NOT NULL "
        "AND created_at >= datetime('now', ?)",
        (bot.lower(), f"-{int(dias)} days"),
    ).fetchall()
    n = len(filas)
    out: Dict[str, Any] = {"bot": bot, "n": n, "dias": dias, "eventos": 0,
                           "alarmas": 0, "aciertos": 0, "ganancia": None,
                           "p": None, "peso": 0.0}
    if n == 0:
        return out
    ev = [bool(v) and not str(v).startswith("sin eventos") for _, v, _, _ in filas]
    al = [str(s).lower() in _SENALES_ALARMA for s, _, _, _ in filas]
    n_ev, n_al = sum(ev), sum(al)
    ac = sum(1 for e, a in zip(ev, al) if e and a)
    out.update(eventos=n_ev, alarmas=n_al, aciertos=ac)
    if n_ev == 0 or n_al == 0:
        return out                     # sin eventos o sin alarmas: G indefinida
    tasa_alarma = n_al / n
    ganancia = (ac / n_ev) / tasa_alarma
    vale = _valor_independiente([(f[2], f[3]) for f in filas])
    ev_ind = sum(v for v, e in zip(vale, ev) if e)
    ac_ind = sum(v for v, e, a in zip(vale, ev, al) if e and a)
    # Redondeo en contra del modelo: la duda no regala voto.
    p = _binom_cola_superior(int(ac_ind + 1e-9), max(1, math.ceil(ev_ind - 1e-9)),
                             tasa_alarma)
    out.update(eventos_independientes=round(ev_ind, 2))
    out.update(ganancia=round(ganancia, 4), p=round(p, 6))
    if ganancia > 1.0 and p < ALFA_SIGNIFICANCIA:
        out["peso"] = round(1.0 - 1.0 / ganancia, 4)
    return out


def peso_sombra(conn: Optional[sqlite3.Connection], bot: str) -> Tuple[float, Dict[str, Any]]:
    """Peso del voto del modelo de sombra (cacheado 30 min). Sin base → 0."""
    ahora = time.monotonic()
    hit = _CACHE_PESO.get(bot)
    if hit is not None and ahora - hit[0] < _CACHE_TTL_S:
        return hit[1]["peso"], hit[1]
    if conn is None:
        return 0.0, {"bot": bot, "n": 0, "peso": 0.0}
    try:
        m = medir_sombra(conn, bot)
    except Exception as e:  # noqa: BLE001 — medir no debe tumbar el ciclo
        logger.warning("%s: no se pudo medir la sombra (%s)", bot, e)
        m = {"bot": bot, "n": 0, "peso": 0.0, "error": str(e)}
    _CACHE_PESO[bot] = (ahora, m)
    return m["peso"], m


# ─── Meta-modelo del Padre en sombra (2026-12-14) ─────────────────────────────
#
# «Patrones dentro de los patrones»: la entrada del Padre es la salida CRUDA
# (confianza, señal) del modelo de sombra de cada hijo más un indicador de
# presencia, en el orden de `train_padre_meta.orden_meta()` --- el mismo
# contrato con que se entrenó. Un hijo sin modelo, con vector vacío o CALLADO
# por una guarda del vector (fuga de procedencia, rasgo requerido ausente)
# entra como ausente (0, 0, 0): eso es «no lo sé», igual que en el
# entrenamiento cuando el hijo no tenía ventana. Nunca se rellena.
#
# El Padre ES el Meta-Core (doc. de diseño «8 pasos», paso 8): su opinión va a
# la fila del Juez del Padre (`sombra_*`), se califica con
# `medir_sombra(conn, "padre")` y vota con el peso ganado, igual que los hijos
# (`layer_runners._sombra_padre`).

META_BOT = "padre_meta"


def salida_cruda_sombra(bot: str, rasgos: Dict[str, Any]) -> Optional[Tuple[float, float]]:
    """(conf, sig) crudos del modelo de sombra del hijo, sin recortar ni mapear;
    None si no hay modelo, el vector sale vacío o la inferencia falla."""
    import numpy as np

    from sentinel_omega.core.features_onnx import vector_para
    from sentinel_omega.core.onnx_engine import ONNXModelLoader

    inf = inferencia_sombra(bot)
    if inf is None or getattr(inf, "session", None) is None:
        return None
    try:
        vec = vector_para(bot, rasgos)
    except (KeyError, ValueError):
        return None
    if not np.any(np.abs(vec) > 1e-12):
        return None
    from sentinel_omega.config.onnx_config import onnx_config
    salida = ONNXModelLoader(onnx_config.runtime).run_inference(inf.session, vec)
    if salida is None or salida.ndim != 2 or salida.shape[0] < 1 or salida.shape[1] < 2:
        return None
    conf, sig = float(salida[0, 0]), float(salida[0, 1])
    if not (np.isfinite(conf) and np.isfinite(sig)):
        return None
    return conf, sig


def entrada_padre_meta(rasgos: Dict[str, Any], callados=()):
    """(vector float32 en `orden_meta()`, lista de hijos presentes)."""
    import numpy as np

    from sentinel_omega.models.train_padre_meta import HIJOS_META, orden_meta

    vec = np.zeros(len(orden_meta()), dtype=np.float32)
    presentes = []
    for j, bot in enumerate(HIJOS_META):
        if bot in callados:
            continue
        cruda = salida_cruda_sombra(bot, rasgos)
        if cruda is None:
            continue
        vec[3 * j], vec[3 * j + 1], vec[3 * j + 2] = cruda[0], cruda[1], 1.0
        presentes.append(bot)
    return vec, presentes


def inferencia_padre_meta():
    """Sesión del meta-modelo del Padre (cacheada); None si no hay archivo o si
    su entrada no tiene las columnas de `orden_meta()`."""
    if META_BOT in _SESIONES:
        return _SESIONES[META_BOT]
    inferencia = None
    try:
        from sentinel_omega.config.onnx_config import ONNXModelConfig, onnx_config
        from sentinel_omega.core.onnx_engine import ONNXBotInference, ONNXModelLoader
        from sentinel_omega.core.onnx_mixin import dimension_de_entrada
        from sentinel_omega.models.train_padre_meta import ARCHIVO, orden_meta

        if (SOMBRA_DIR / ARCHIVO).exists():
            d = len(orden_meta())
            # Sin umbral de confianza: aún no hay calibración medida en vivo
            # para el Padre-meta, y un umbral inventado sería numerología.
            cfg = ONNXModelConfig(name=META_BOT, model_path=ARCHIVO,
                                  input_features=d, output_shape=(1, 2),
                                  confidence_threshold=None, enabled=True)
            loader = ONNXModelLoader(onnx_config.runtime, models_dir=str(SOMBRA_DIR))
            session = loader.load_model(cfg)
            if session is not None:
                reales = dimension_de_entrada(session)
                if reales is not None and reales != d:
                    logger.error("padre_meta: el modelo espera %d entradas y "
                                 "orden_meta() tiene %d --- no se usa", reales, d)
                else:
                    inferencia = ONNXBotInference(META_BOT, cfg, session)
                    logger.info("padre_meta: meta-modelo de SOMBRA cargado")
    except Exception as e:  # noqa: BLE001 — sin meta, el ciclo sigue
        logger.info("padre_meta: no disponible (%s)", e)
    _SESIONES[META_BOT] = inferencia
    return inferencia


def senal_padre_meta(rasgos: Dict[str, Any], callados=(),
                     conn: Optional[sqlite3.Connection] = None) -> Optional[Dict[str, Any]]:
    """Opinión del meta-modelo del Padre para el ciclo, o None.

    None si no hay meta-modelo o si ningún hijo pudo opinar (el meta solo se
    entrenó con ventanas donde al menos un hijo tenía predicción)."""
    from sentinel_omega.core.onnx_mixin import predict_signal
    from sentinel_omega.models.train_padre_meta import HIJOS_META

    inf = inferencia_padre_meta()
    if inf is None:
        return None
    vec, presentes = entrada_padre_meta(rasgos, callados)
    if not presentes:
        return None
    salida = predict_signal(inf, vec, allow_alert=True)
    if salida is None:
        return None
    peso, _ = peso_sombra(conn, "padre")
    return {
        "sombra_senal": salida[2],
        "sombra_conf": round(float(salida[1]), 4),
        "sombra_peso": peso,
        "sombra_hijos": presentes,
        # Lo que le dijo cada hijo, crudo: con esto y lo que pasó después, el
        # reentrenamiento puede aprender a quién no debió creerle.
        "sombra_entrada": {b: [round(float(vec[3 * HIJOS_META.index(b) + k]), 5)
                               for k in (0, 1)] for b in presentes},
    }
