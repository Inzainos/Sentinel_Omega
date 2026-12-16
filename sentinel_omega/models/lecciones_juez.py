"""Los errores en vivo como lección del entrenamiento EN SOMBRA (2026-12-15).

Hasta el 7-oct los veredictos del Juez entraban como negativos y las firmas como
positivos: el modelo aprendía de qué TABLA venía la fila (AUC 1.0). Aquí cada
ronda viva, acertada o no, pasa por la MISMA extracción y la MISMA etiqueta que
el resto de las ventanas; lo único que cambia es el peso: donde el bot se
equivocó, la ventana pesa `PESO_ERROR` veces más.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import sqlite3
from typing import Any, Dict, Optional

import numpy as np

logger = logging.getLogger(__name__)

PESO_ERROR = 3.0
CASTIGOS = (1.0, 2.0, PESO_ERROR)   # cuánto puede pesar un error del repaso
EMPEORA = 0.02          # lo que puede bajar el AUC sin que sea empeorar
AVISOS = ("alert", "watch")
_F = "%Y-%m-%d %H:%M"


def _ventanas_vivas(conn: sqlite3.Connection, bots):
    """(bot, ts, nodo, predicción, rasgos, mag) de cada ronda viva con plazo
    vencido, por la MISMA extracción y etiqueta que las ventanas históricas."""
    from sentinel_omega.core.firmas.signature_engine import extraer_features_ventana
    from sentinel_omega.models import train_onnx_from_db as T

    por_nodo = T._eventos_por_nodo(conn, T.piso_de_etiqueta())
    fin = conn.execute("SELECT MAX(timestamp_blk) FROM tbl_historico_sismico_raw").fetchone()[0]
    if not fin:
        return
    # Una ronda cuyo plazo no ha vencido todavía no tiene desenlace.
    tope = dt.datetime.strptime(fin[:16], _F) - dt.timedelta(hours=T.HORIZONTE_H)
    rondas = conn.execute(
        "SELECT LOWER(bot_name), timestamp, LOWER(prediccion), detalles_json "
        "FROM TBL_JUEZ_AUDITORIA WHERE (fase = 'viva' OR fase LIKE 'pre\\_%' ESCAPE '\\') "
        "AND COALESCE(en_vivo, 1) = 1 AND detalles_json IS NOT NULL "
        "ORDER BY timestamp, id").fetchall()
    cache: Dict[tuple, Any] = {}
    for bot, epoch, pred, det in rondas:
        if bot not in bots:
            continue
        cuando = dt.datetime.fromtimestamp(epoch, dt.timezone.utc).replace(
            tzinfo=None, minute=0, second=0, microsecond=0)
        if cuando > tope:
            continue
        ts = cuando.strftime(_F)
        for nd in json.loads(det).get("nodos") or []:
            nodo = int(nd["id"])
            if (ts, nodo) not in cache:
                r = extraer_features_ventana(conn, ts, nodo)
                cache[ts, nodo] = (T.purgar_no_medidos(r) if r else None,
                                   T._desenlace(por_nodo, nodo, ts, T.HORIZONTE_H))
            rasgos, mag = cache[ts, nodo]
            if rasgos:
                yield bot, ts, nodo, pred, rasgos, mag


def _vector(rasgos: dict, bot: str) -> Optional[np.ndarray]:
    from sentinel_omega.infrastructure.pipeline.entrenamiento import (
        BOT_FEATURES, MIN_FEATURES_POR_BOT,
    )
    from sentinel_omega.models import train_onnx_from_db as T

    if sum(k in rasgos for k in BOT_FEATURES[bot]) < MIN_FEATURES_POR_BOT.get(bot, 4):
        return None
    vec = T._features_to_vector(rasgos, bot)
    return vec if np.any(np.abs(vec) > 1e-12) else None


def _etiqueta(pred: str, mag: Optional[float]) -> tuple:
    """(conf, señal, peso, error): el error se juzga por lo que DIJO en vivo."""
    from sentinel_omega.models import train_onnx_from_db as T

    error = (pred in AVISOS) != (mag is not None)
    conf, sig = T._label_desde_desenlace(mag)
    base = T._SEV_EVENTO if mag is not None else T._SEV_CALMA
    return conf, sig, base * (PESO_ERROR if error else 1.0), error


def _empacar(bot: str, filas: Dict[tuple, tuple]) -> tuple:
    claves = sorted(filas)
    f = [filas[k] for k in claves]
    errores = np.array([x[4] for x in f], dtype=bool)
    vale = _una_vez_por_desenlace(claves)
    logger.info("  lecciones %s: %d ventanas vivas, %d errores, %.0f desenlaces distintos",
                bot, len(f), int(errores.sum()), vale.sum())
    return (np.stack([x[0] for x in f]).astype(np.float32),
            *(np.array([x[i] for x in f], dtype=np.float32) for i in (1, 2)),
            (np.array([x[3] for x in f]) * vale).astype(np.float32),
            np.array([k[0] for k in claves]), errores)


def _una_vez_por_desenlace(claves) -> np.ndarray:
    """1/N por (ts, nodo), con N = rondas de ese nodo que comparten desenlace.

    Hay una ronda cada ~2 h y el plazo es de 190 h: un sismo se repetía hasta 95
    veces y el modelo se lo aprendía de memoria. Medido el 2026-12-16 con el
    Padre (3,001 rondas = 170 desenlaces): repetidas, AUC 0.774 -> 0.742;
    contadas una vez, 0.774 -> 0.774."""
    from sentinel_omega.models import train_onnx_from_db as T

    h = np.array([dt.datetime.strptime(ts, _F).timestamp() / 3600.0 for ts, _ in claves])
    nodo = np.array([n for _, n in claves])
    vale = np.ones(len(claves))
    for n in np.unique(nodo):
        i = np.where(nodo == n)[0]
        x = h[i]                                       # claves ordenadas por hora
        antes = np.arange(len(x)) + 1 - np.searchsorted(x, x - T.HORIZONTE_H, "right")
        despues = np.searchsorted(x, x + T.HORIZONTE_H, "left") - np.arange(len(x))
        vale[i] = 1.0 / np.maximum(antes, despues)
    return vale


def construir_lecciones(db_path: str) -> Dict[str, tuple]:
    """bot -> (X, y_conf, y_sig, pesos, ts, errores), en orden de tiempo."""
    from sentinel_omega.infrastructure.pipeline.entrenamiento import BOT_FEATURES
    from sentinel_omega.models import train_onnx_from_db as T

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=60)
    try:
        acc: Dict[str, dict] = {}
        bots = {b for b in T.BOT_DIMS if BOT_FEATURES.get(b)}
        for bot, ts, nodo, pred, rasgos, mag in _ventanas_vivas(conn, bots):
            vec = _vector(rasgos, bot)
            if vec is not None:
                # Una hora y un nodo, una fila: la última ronda manda.
                acc.setdefault(bot, {})[ts, nodo] = (vec, *_etiqueta(pred, mag))
    finally:
        conn.close()
    return {bot: _empacar(bot, filas) for bot, filas in acc.items()}


def lecciones_del_padre(db_path: str, ventanas: Dict[str, tuple]) -> Optional[tuple]:
    """Las rondas vivas del PADRE, con lo que cada hijo le habría dicho.

    Los hijos llevaban aprendiendo de sus errores desde el 2026-12-15 y al Padre
    nadie se los enseñaba (2026-12-16, el Capitán: «él debe aprender a qué bot le
    hace caso y a qué bot no»). Cada hijo opina entrenado SOLO con ventanas
    cuyo desenlace ya se conocía antes de la primera ronda: con uno que ya vio
    el periodo, el Padre aprendería una confianza que en vivo no existe.
    """
    from sentinel_omega.models import train_onnx_from_db as T
    from sentinel_omega.models.train_padre_meta import HIJOS_META, _modelo_hijo

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=60)
    try:
        rondas = {(ts, nodo): (pred, rasgos, mag) for _, ts, nodo, pred, rasgos, mag
                  in _ventanas_vivas(conn, {"padre"})}
    finally:
        conn.close()
    if not rondas:
        return None
    claves = sorted(rondas)
    corte = (dt.datetime.strptime(claves[0][0], _F)
             - dt.timedelta(hours=T.HORIZONTE_H)).strftime(_F)
    X = np.zeros((len(claves), 3 * len(HIJOS_META)), dtype=np.float32)
    for j, b in enumerate(HIJOS_META):
        if b not in ventanas:
            continue
        Vx, yc, ys, w, ts = ventanas[b][:5]
        antes = np.array([str(t)[:16] for t in ts]) < corte
        if antes.sum() < 30 or len(np.unique(ys[antes])) < 2:
            continue                                    # sin historia: ausente
        vecs = [(i, _vector(rondas[k][1], b)) for i, k in enumerate(claves)]
        vecs = [(i, v) for i, v in vecs if v is not None]
        if not vecs:
            continue
        m = _modelo_hijo()
        m.fit(Vx[antes], np.column_stack([yc, ys])[antes], sample_weight=w[antes])
        i = [k for k, _ in vecs]
        X[i, 3 * j:3 * j + 2] = m.predict(np.stack([v for _, v in vecs]))
        X[i, 3 * j + 2] = 1.0
    filas = {k: (X[i], *_etiqueta(rondas[k][0], rondas[k][2]))
             for i, k in enumerate(claves) if X[i].any()}
    return _empacar("padre", filas) if filas else None


def conviene(efecto: Optional[dict]) -> bool:
    """Aprender del error solo si no estropea lo que ya sabía: en la primera
    medición beta1 cayó de 0.764 a 0.608. Sin con qué medir (alfa2 no tiene ni
    una ventana positiva en el histórico) la lección entra: no hay qué perder."""
    if not efecto or efecto["auc_sin"] is None or efecto["auc_con"] is None:
        return True
    return efecto["auc_con"] >= efecto["auc_sin"] - EMPEORA


def medir_efecto(base: tuple, leccion: tuple) -> Dict[str, Optional[float]]:
    """¿Aprender de los errores ayuda? AUC sobre el último 30 % de las rondas
    vivas, con y sin las lecciones anteriores. Purga de ventana + horizonte."""
    from sklearn.ensemble import RandomForestRegressor
    from sklearn.metrics import roc_auc_score

    from sentinel_omega.models import train_onnx_from_db as T

    X, yc, ys, w, ts = base[:5]
    Lx, Lc, Ls, Lw, Lt, _ = leccion
    nada = {"auc_sin": None, "auc_con": None, "n_prueba": 0, "n_leccion": 0}
    corte = Lt[int(len(Lt) * (1 - T.FRACCION_PRUEBA))]
    purga = (dt.datetime.strptime(corte, _F) - dt.timedelta(hours=T.HORIZONTE_H)).strftime(_F)
    te, tr = Lt >= corte, Lt < purga
    b = np.array([str(t)[:16] for t in ts]) < purga
    y = (Ls[te] >= T.WATCH).astype(int)
    if y.min(initial=1) == y.max(initial=0) or tr.sum() < T.MIN_PARA_MEDIR or b.sum() < T.MIN_PARA_MEDIR:
        return {**nada, "n_prueba": int(te.sum()), "n_leccion": int(tr.sum())}

    def auc(A, c, p):
        rf = RandomForestRegressor(n_estimators=80, max_depth=10, min_samples_leaf=3,
                                   random_state=T.RANDOM_SEED, n_jobs=-1)
        return float(roc_auc_score(y, rf.fit(A, c, sample_weight=p).predict(Lx[te])))

    return {"auc_sin": auc(X[b], yc[b], w[b]),
            "auc_con": auc(np.vstack([X[b], Lx[tr]]), np.r_[yc[b], Lc[tr]], np.r_[w[b], Lw[tr]]),
            "n_prueba": int(te.sum()), "n_leccion": int(tr.sum())}


def castigar_repaso(X, yc, ys, w, ts) -> tuple:
    """(pesos, informe): los errores que el modelo comete al repasar la historia.

    Las dos fases del Capitán (2026-12-07), también para los modelos ONNX
    (2026-12-16: «esto tiene que estar activo desde los entrenamientos y el
    preentrenamiento»). Preentrenamiento: repasa los 30 años en cadena hacia
    adelante, sin castigo, y se anota dónde falló. Entrenamiento: esas ventanas
    pesan más. Cuánto más no lo fija este script: se prueba cada castigo en el
    último 30 %, que el modelo no vio, y gana el de mejor AUC; si ninguno
    supera a no castigar, no se castiga."""
    from sklearn.metrics import roc_auc_score

    from sentinel_omega.models import train_onnx_from_db as T
    from sentinel_omega.models.train_padre_meta import (
        _modelo_hijo, predicciones_fuera_de_muestra,
    )

    sin = {"castigo": 1.0, "auc": None, "errores": None, "motivo": None}
    t = np.array([str(x)[:16] for x in ts])
    w = np.asarray(w, dtype=np.float32)
    if len(t) < 2 * T.MIN_PARA_MEDIR:
        return w, {**sin, "motivo": "muy pocas ventanas para medirlo"}
    corte = np.sort(t)[int(len(t) * (1 - T.FRACCION_PRUEBA))]
    purga = (dt.datetime.strptime(corte, _F) - dt.timedelta(hours=T.HORIZONTE_H)).strftime(_F)
    tr, te = t < purga, t >= corte
    fue = np.asarray(ys) >= T.WATCH
    if tr.sum() < T.MIN_PARA_MEDIR or len(np.unique(fue[te])) < 2 or len(np.unique(fue[tr])) < 2:
        return w, {**sin, "motivo": "sin las dos clases para medirlo"}

    dijo = predicciones_fuera_de_muestra(X, yc, ys, w, t)[:, 1]
    error = np.isfinite(dijo) & ((dijo >= T.WATCH) != fue)
    y, auc = np.column_stack([yc, ys]), {}
    for k in CASTIGOS:
        m = _modelo_hijo()
        m.fit(X[tr], y[tr], sample_weight=w[tr] * np.where(error[tr], k, 1.0))
        auc[k] = float(roc_auc_score(fue[te], m.predict(X[te])[:, 1]))
    mejor = max(CASTIGOS, key=lambda k: (auc[k], -k))       # empate: el menor
    return (w * np.where(error, mejor, 1.0)).astype(np.float32), {
        "castigo": mejor, "auc": {f"x{k:g}": round(a, 4) for k, a in auc.items()},
        "errores": int(error.sum()), "no_avisados": int((error & fue).sum()),
        "n_prueba": int(te.sum()), "motivo": None}
