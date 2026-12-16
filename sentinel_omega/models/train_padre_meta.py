"""Meta-modelo del Padre en SOMBRA (2026-12-14): patrones dentro de los patrones.

«El padre es el más cabrón porque es el que encuentra patrones dentro de los
patrones» (el Capitán, 2026-12-14). Los hijos miran rasgos; el Padre mira a los
HIJOS: su entrada es la salida cruda (confianza, señal) del modelo de cada hijo
más un indicador de presencia, sobre las MISMAS ventanas (ts, nodo real)
etiquetadas por lo que pasó después (`construir_ventanas_etiquetadas`: M≥5,5 en
190 h). Lo que puede aprender que ningún hijo ve solo son las combinaciones:
qué acuerdos y desacuerdos entre dominios preceden al evento.

Honestidad del apilado (stacking)
---------------------------------
El meta-modelo NUNCA ve una predicción de hijo hecha sobre una ventana con la
que ese hijo se entrenó --- si la viera, aprendería a confiar en un ajuste en
muestra que en vivo no existe. Las predicciones de los hijos salen en CADENA
HACIA ADELANTE: las ventanas de cada hijo se ordenan por tiempo y se parten en
`K_BLOQUES` tramos; el tramo k se predice con un hijo entrenado SOLO con los
tramos anteriores. El primer tramo no tiene predicción y no entra. En vivo pasa
lo mismo: el hijo opina sobre datos que no vio.

Sombra, no producción
---------------------
Se escribe SIEMPRE en `models/sombra/` con su habilidad medida en el metadato,
apruebe o no la compuerta (GO del Capitán: los modelos siempre arriba, el voto
sale de la ganancia medida en vivo por el Juez, `core/sombra.py`).

alfa2 queda fuera de la entrada: sus ventanas son de una sola clase (77, todas
calma, medido el 2026-12-14) y su modelo no tiene nada que aportar todavía. Se
reincorpora cambiando `HIJOS_META` cuando tenga historia con eventos.

Uso:  python -m sentinel_omega.models.train_padre_meta --db-path <db>
"""
from __future__ import annotations

import argparse
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np

logger = logging.getLogger("PADRE_META")

HIJOS_META: Tuple[str, ...] = ("alfa1", "beta1", "beta2", "delta", "omega", "loki")
K_BLOQUES = 5
ARCHIVO = "padre_meta_rf.onnx"
CLAVE_META = "padre_meta"


def orden_meta() -> List[str]:
    """Nombres de las columnas de entrada, en orden (contrato entrenar ↔ servir)."""
    cols: List[str] = []
    for b in HIJOS_META:
        cols += [f"{b}_conf", f"{b}_sig", f"{b}_presente"]
    return cols


def _modelo_hijo():
    from sklearn.ensemble import RandomForestRegressor
    from sklearn.multioutput import MultiOutputRegressor

    from sentinel_omega.models.train_onnx_from_db import RANDOM_SEED
    # Los MISMOS hiperparámetros que `train_export`: en vivo el hijo es ese.
    return MultiOutputRegressor(RandomForestRegressor(
        n_estimators=80, max_depth=10, min_samples_leaf=3,
        random_state=RANDOM_SEED, n_jobs=-1))


def predicciones_fuera_de_muestra(X, yc, ys, w, ts, k: int = K_BLOQUES) -> np.ndarray:
    """(n × 2) con (conf, sig) del hijo predichos en cadena hacia adelante.
    NaN en el primer tramo (no hay pasado con qué entrenar) y en tramos cuyo
    pasado es de una sola clase."""
    n = len(X)
    out = np.full((n, 2), np.nan)
    orden = np.argsort(np.asarray(ts, dtype="U"))
    bloques = np.array_split(orden, k)
    y = np.column_stack([yc, ys])
    for j in range(1, len(bloques)):
        pasado = np.concatenate(bloques[:j])
        if len(pasado) < 30 or len(np.unique(ys[pasado])) < 2:
            continue
        m = _modelo_hijo()
        m.fit(X[pasado], y[pasado], sample_weight=w[pasado])
        out[bloques[j]] = m.predict(X[bloques[j]])
    return out


def construir_meta(ventanas: Dict[str, tuple]):
    """Une las ventanas de los hijos por (ts, nodo) y arma la entrada del Padre.

    Devuelve (X_meta, y_conf, y_sig, pesos, ts, nodos, cobertura)."""
    filas: Dict[Tuple[str, int], dict] = {}
    cobertura: Dict[str, int] = {}
    for b in HIJOS_META:
        if b not in ventanas:
            cobertura[b] = 0
            continue
        X, yc, ys, w, ts, nd = ventanas[b]
        oof = predicciones_fuera_de_muestra(X, yc, ys, w, ts)
        cobertura[b] = int(np.isfinite(oof[:, 0]).sum())
        for i in range(len(X)):
            clave = (str(ts[i]), int(nd[i]))
            f = filas.setdefault(clave, {"yc": float(yc[i]), "ys": float(ys[i]),
                                         "w": float(w[i]), "hijos": {}})
            if np.isfinite(oof[i, 0]):
                f["hijos"][b] = (float(oof[i, 0]), float(oof[i, 1]))
    claves = sorted(k for k, f in filas.items() if f["hijos"])
    d = len(orden_meta())
    Xm = np.zeros((len(claves), d), dtype=np.float32)
    yc = np.zeros(len(claves), dtype=np.float32)
    ys = np.zeros(len(claves), dtype=np.float32)
    w = np.zeros(len(claves), dtype=np.float32)
    for r, clave in enumerate(claves):
        f = filas[clave]
        for j, b in enumerate(HIJOS_META):
            if b in f["hijos"]:
                Xm[r, 3 * j], Xm[r, 3 * j + 1] = f["hijos"][b]
                Xm[r, 3 * j + 2] = 1.0
        yc[r], ys[r], w[r] = f["yc"], f["ys"], f["w"]
    ts = np.array([k[0] for k in claves])
    nd = np.array([k[1] for k in claves])
    return Xm, yc, ys, w, ts, nd, cobertura


def entrenar(db_path: str, n_ventanas: Optional[int] = None) -> dict:
    """Entrena al Padre con la vara de sus hijos en sombra: aprende desde M4.5.

    Corriendo solo, `piso_de_etiqueta()` daba 5.5 y un M4.5-5.4 se le enseñaba
    como CALMA, al revés que a los hijos que escucha (2026-12-16)."""
    from sentinel_omega.models import train_onnx_from_db as tr

    previo, tr._MODO_SOMBRA = tr._MODO_SOMBRA, True
    try:
        return _entrenar(db_path, n_ventanas)
    finally:
        tr._MODO_SOMBRA = previo


def _entrenar(db_path: str, n_ventanas: Optional[int]) -> dict:
    from skl2onnx import convert_sklearn
    from skl2onnx.common.data_types import FloatTensorType

    from sentinel_omega.models import train_onnx_from_db as tr

    ventanas = tr.construir_ventanas_etiquetadas(db_path, n=n_ventanas or tr.N_VENTANAS)
    Xm, yc, ys, w, ts, nd, cobertura = construir_meta(ventanas)
    logger.info("Padre meta: %d ventanas con al menos un hijo fuera de muestra; "
                "cobertura por hijo %s", len(Xm), cobertura)
    if len(Xm) == 0:
        return {"escrito": False, "motivo": "sin ventanas con predicción de hijos"}

    # Primero repasa su historia sin castigo y se anota dónde falló; luego esos
    # errores pesan lo que a él le sirva (pre y entrenamiento, 2026-12-16).
    from sentinel_omega.models.lecciones_juez import (
        castigar_repaso, conviene, lecciones_del_padre, medir_efecto,
    )
    w_igual = w
    w, repaso = castigar_repaso(Xm, yc, ys, w, ts)
    logger.info("Padre meta: errores de su repaso histórico %s", repaso)

    # Habilidad del Padre con la vara de los hijos (corte temporal, nulo por
    # nodo, barra de error). Se mide con nombre propio para que la etiqueta de
    # Omori no busque columnas `sismo_*` que esta entrada no tiene.
    hab = tr.medir_habilidad(CLAVE_META, Xm, yc, ys, w, ts, nd)
    # Contra qué se compara: el MEJOR hijo solo, en las mismas ventanas y con
    # el mismo corte. Si el Padre no supera a su mejor hijo, no está viendo
    # patrones entre patrones: está copiando a uno.
    mejor_hijo = None
    for j, b in enumerate(HIJOS_META):
        cols = [3 * j, 3 * j + 1, 3 * j + 2]
        if Xm[:, 3 * j + 2].sum() < 30:
            continue
        h = tr.medir_habilidad(CLAVE_META, Xm[:, cols], yc, ys, w_igual, ts, nd)
        if h.get("auc") is not None and (mejor_hijo is None or h["auc"] > mejor_hijo[1]):
            mejor_hijo = (b, h["auc"])
    hab["mejor_hijo_solo"] = ({"bot": mejor_hijo[0], "auc": mejor_hijo[1]}
                              if mejor_hijo else None)
    logger.info("Padre meta: AUC %s (inferior %s) · nulo por nodo %s · ganancia %s · "
                "mejor hijo solo %s", hab.get("auc"), hab.get("auc_inferior"),
                hab.get("auc_nulo_por_nodo"), hab.get("ganancia_sobre_nulo"),
                hab["mejor_hijo_solo"])

    # Aprende de SUS errores en vivo, con el mismo freno que los hijos: la
    # lección entra solo si no estropea lo que ya sabía (`conviene`).
    leccion, efecto = lecciones_del_padre(db_path, ventanas), None
    Xe, ye, we = Xm, np.column_stack([yc, ys]), w
    if leccion is not None:
        efecto = medir_efecto((Xm, yc, ys, w, ts), leccion)
        efecto.update(aplicada=conviene(efecto), rondas=len(leccion[0]),
                      errores=int(leccion[5].sum()))
        logger.info("Padre meta: lección de errores %s", efecto)
        if efecto["aplicada"]:
            Xe = np.vstack([Xm, leccion[0]])
            ye = np.vstack([ye, np.column_stack(leccion[1:3])])
            we = np.r_[w, leccion[3]]
    hab["leccion_errores"], hab["repaso_historico"] = efecto, repaso

    modelo = _modelo_hijo()
    modelo.fit(Xe, ye, sample_weight=we)
    onnx_model = convert_sklearn(
        modelo, initial_types=[("input", FloatTensorType([None, Xm.shape[1]]))],
        target_opset=12)
    destino = tr.MODELS_DIR / "sombra"
    destino.mkdir(parents=True, exist_ok=True)
    out = destino / ARCHIVO
    if out.exists():
        # Respaldo DENTRO de sombra: `_respaldar_onnx_existente` respalda en
        # el destino de producción si no está en modo sombra, y este archivo
        # no pertenece ahí.
        import shutil
        arch = destino / "_archive"
        arch.mkdir(parents=True, exist_ok=True)
        marca = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        copia = arch / f"{out.stem}.{marca}.onnx"
        if copia.exists():
            raise RuntimeError(f"respaldo imposible: ya existe {copia}")
        shutil.copy2(out, copia)
        logger.info("Padre meta: respaldo del anterior en %s", copia.name)
    out.write_bytes(onnx_model.SerializeToString())
    logger.info("Padre meta: escrito %s (%d bytes)", out, out.stat().st_size)

    meta_path = destino / "models_meta.json"
    try:
        meta = json.loads(meta_path.read_text()) if meta_path.exists() else {}
    except ValueError:
        meta = {}
    meta.setdefault("bots", {})[CLAVE_META] = {
        "path": str(out), "modo": "sombra", "hijos": list(HIJOS_META),
        "entrada": orden_meta(), "n": int(len(Xm)), "cobertura_hijos": cobertura,
        "apilado": f"cadena hacia adelante, {K_BLOQUES} tramos temporales",
        "habilidad": {k: v for k, v in hab.items()},
        "entrenado_at": datetime.now(timezone.utc).isoformat(),
    }
    meta_path.write_text(json.dumps(meta, indent=2, default=str))
    return {"escrito": True, "path": str(out), "n": int(len(Xm)),
            "cobertura": cobertura, "habilidad": hab}


def main() -> None:
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [PADRE_META] %(levelname)s %(message)s")
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--db-path", required=True)
    ap.add_argument("--n-ventanas", type=int, default=None)
    args = ap.parse_args()
    print(json.dumps(entrenar(args.db_path, args.n_ventanas), indent=2, default=str))


if __name__ == "__main__":
    main()
