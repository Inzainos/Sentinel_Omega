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
EMPEORA = 0.02          # lo que puede bajar el AUC sin que sea empeorar
AVISOS = ("alert", "watch")
_F = "%Y-%m-%d %H:%M"


def construir_lecciones(db_path: str) -> Dict[str, tuple]:
    """bot -> (X, y_conf, y_sig, pesos, ts, errores), en orden de tiempo."""
    from sentinel_omega.core.firmas.signature_engine import extraer_features_ventana
    from sentinel_omega.infrastructure.pipeline.entrenamiento import (
        BOT_FEATURES, MIN_FEATURES_POR_BOT,
    )
    from sentinel_omega.models import train_onnx_from_db as T

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=60)
    try:
        por_nodo = T._eventos_por_nodo(conn, T.piso_de_etiqueta())
        fin = conn.execute("SELECT MAX(timestamp_blk) FROM tbl_historico_sismico_raw").fetchone()[0]
        if not fin:
            return {}
        # Una ronda cuyo plazo no ha vencido todavía no tiene desenlace.
        tope = dt.datetime.strptime(fin[:16], _F) - dt.timedelta(hours=T.HORIZONTE_H)
        rondas = conn.execute(
            "SELECT LOWER(bot_name), timestamp, LOWER(prediccion), detalles_json "
            "FROM TBL_JUEZ_AUDITORIA WHERE (fase = 'viva' OR fase LIKE 'pre\\_%' ESCAPE '\\') "
            "AND COALESCE(en_vivo, 1) = 1 AND detalles_json IS NOT NULL "
            "ORDER BY timestamp, id").fetchall()
        cache: Dict[tuple, Any] = {}
        acc: Dict[str, dict] = {}
        for bot, epoch, pred, det in rondas:
            claves = BOT_FEATURES.get(bot)
            if bot not in T.BOT_DIMS or not claves:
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
                if not rasgos or sum(k in rasgos for k in claves) < MIN_FEATURES_POR_BOT.get(bot, 4):
                    continue
                vec = T._features_to_vector(rasgos, bot)
                if not np.any(np.abs(vec) > 1e-12):
                    continue
                error = (pred in AVISOS) != (mag is not None)
                conf, sig = T._label_desde_desenlace(mag)
                base = T._SEV_EVENTO if mag is not None else T._SEV_CALMA
                # Una hora y un nodo, una fila: la última ronda manda.
                acc.setdefault(bot, {})[ts, nodo] = (
                    vec, conf, sig, base * (PESO_ERROR if error else 1.0), ts, error)
    finally:
        conn.close()
    fuera = {}
    for bot, filas in acc.items():
        f = [filas[k] for k in sorted(filas)]
        fuera[bot] = (np.stack([x[0] for x in f]).astype(np.float32),
                      *(np.array([x[i] for x in f], dtype=np.float32) for i in (1, 2, 3)),
                      np.array([x[4] for x in f]), np.array([x[5] for x in f], dtype=bool))
        logger.info("  lecciones %s: %d ventanas vivas, %d errores", bot, len(f),
                    int(fuera[bot][5].sum()))
    return fuera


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
