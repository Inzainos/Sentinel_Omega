"""Meta-modelo del Padre en sombra (2026-12-14): apilado honesto y destino."""
import json

import numpy as np
import pytest

from sentinel_omega.models import train_padre_meta as pm
from sentinel_omega.models import train_onnx_from_db as tr


def _ventanas_hijo(n, rng, invertir_despues=False, t0=0):
    X = rng.normal(size=(n, 3)).astype(np.float32)
    ts = np.array([f"2020-{1 + (t0 + i) // 28 % 12:02d}-{1 + (t0 + i) % 28:02d} "
                   f"{(t0 + i) % 24:02d}:00" for i in range(n)])
    ts = np.array(sorted(ts))
    pos = X[:, 0] > 0
    if invertir_despues:
        pos[n // 2:] = ~pos[n // 2:]
    ys = np.where(pos, tr.WATCH, tr.NEUTRAL).astype(np.float32)
    yc = np.where(pos, 0.8, 0.3).astype(np.float32)
    w = np.where(pos, 10.0, 1.0).astype(np.float32)
    nd = np.arange(n) % 7
    return X, yc, ys, w, ts, nd


def test_la_prediccion_del_hijo_no_ve_el_futuro():
    """Con dos tramos, el segundo se predice SOLO con el primero. Si la regla
    se invierte en el segundo, la predicción sigue la regla vieja: un apilado
    que mirara el futuro la seguiría a la nueva."""
    rng = np.random.default_rng(0)
    X, yc, ys, w, ts, _ = _ventanas_hijo(400, rng, invertir_despues=True)
    oof = pm.predicciones_fuera_de_muestra(X, yc, ys, w, ts, k=2)
    primero = np.argsort(ts.astype("U"))[:200]
    segundo = np.argsort(ts.astype("U"))[200:]
    assert np.isnan(oof[primero]).all()                 # sin pasado, sin predicción
    corr = np.corrcoef(X[segundo, 0], oof[segundo, 0])[0, 1]
    assert corr > 0.5                                    # regla del pasado (x>0 → alarma)


def test_construir_meta_une_por_ventana_y_marca_presencia(monkeypatch):
    rng = np.random.default_rng(1)
    a = _ventanas_hijo(300, rng)
    b = tuple(v[:150] for v in a)                        # beta1 solo ve la mitad
    monkeypatch.setattr(pm, "HIJOS_META", ("alfa1", "beta1"))
    Xm, yc, ys, w, ts, nd, cob = pm.construir_meta({"alfa1": a, "beta1": b})
    assert Xm.shape[1] == 6 and cob["alfa1"] > cob["beta1"] > 0
    pres_a, pres_b = Xm[:, 2], Xm[:, 5]
    assert set(np.unique(pres_a)) <= {0.0, 1.0} and pres_b.sum() < pres_a.sum()
    # ausente = 0 en conf y sig, no un valor inventado
    assert (Xm[pres_b == 0][:, 3:5] == 0).all()


def test_entrenar_escribe_solo_en_sombra_con_habilidad(tmp_path, monkeypatch):
    rng = np.random.default_rng(2)
    vent = {"alfa1": _ventanas_hijo(500, rng), "beta1": _ventanas_hijo(500, rng)}
    monkeypatch.setattr(tr, "MODELS_DIR", tmp_path)       # NUNCA los modelos reales
    monkeypatch.setattr(tr, "construir_ventanas_etiquetadas", lambda db, n=None: vent)
    monkeypatch.setattr(pm, "HIJOS_META", ("alfa1", "beta1"))
    monkeypatch.setattr("sentinel_omega.models.lecciones_juez.lecciones_del_padre", lambda db, v: None)
    r = pm.entrenar("no_importa.db")
    out = tmp_path / "sombra" / pm.ARCHIVO
    assert r["escrito"] and out.exists()
    meta = json.loads((tmp_path / "sombra" / "models_meta.json").read_text())
    ent = meta["bots"][pm.CLAVE_META]
    assert ent["modo"] == "sombra" and ent["entrada"] == pm.orden_meta()
    assert "auc" in ent["habilidad"] and "mejor_hijo_solo" in ent["habilidad"]
    # segunda corrida: respalda DENTRO de sombra
    pm.entrenar("no_importa.db")
    assert list((tmp_path / "sombra" / "_archive").glob("padre_meta_rf.*.onnx"))
    assert not (tmp_path / "_archive").exists()
