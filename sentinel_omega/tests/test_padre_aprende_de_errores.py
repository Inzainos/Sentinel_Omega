"""El Padre aprende de SUS rondas vivas (el Capitán, 2026-12-16): hasta hoy sus
errores no le enseñaban a nadie y se entrenaba con otro piso que sus hijos."""
import datetime as dt
import json
import sqlite3

import numpy as np
import pytest

from sentinel_omega.core.firmas import signature_engine as se
from sentinel_omega.infrastructure.pipeline import entrenamiento as ent
from sentinel_omega.models import lecciones_juez as L
from sentinel_omega.models import train_onnx_from_db as T
from sentinel_omega.models import train_padre_meta as pm

F = "%Y-%m-%d %H:%M"
T0 = dt.datetime(2026, 10, 1)
D = 3


@pytest.fixture
def mundo(tmp_path, monkeypatch):
    """Un nodo con rondas cada 2 h y un M4.8 a las 100 h; dos hijos de 3 rasgos."""
    ruta = tmp_path / "x.db"
    c = sqlite3.connect(ruta)
    c.execute("CREATE TABLE TBL_JUEZ_AUDITORIA (id INTEGER PRIMARY KEY, timestamp REAL, bot_name TEXT,"
              " prediccion TEXT, fase TEXT, en_vivo INTEGER, detalles_json TEXT)")
    c.execute("CREATE TABLE tbl_historico_sismico_raw (timestamp_blk TEXT, id_nodo INT, sismo_count INT,"
              " sismo_max_mag REAL)")
    det = json.dumps({"nodos": [{"id": 7}]})
    for i in range(300):
        ep = (T0 + dt.timedelta(hours=2 * i)).replace(tzinfo=dt.timezone.utc).timestamp()
        c.execute("INSERT INTO TBL_JUEZ_AUDITORIA (timestamp,bot_name,prediccion,fase,en_vivo,detalles_json)"
                  " VALUES (?,'padre','neutral','viva',1,?)", (ep, det))
    for h, m in ((100, 4.8), (900, 2.5)):
        c.execute("INSERT INTO tbl_historico_sismico_raw VALUES (?,7,1,?)",
                  ((T0 + dt.timedelta(hours=h)).strftime(F), m))
    c.commit()
    c.close()
    monkeypatch.setattr(pm, "HIJOS_META", ("alfa1", "beta1"))
    monkeypatch.setattr(T, "_MODO_SOMBRA", True)
    monkeypatch.setattr(T, "purgar_no_medidos", lambda r: r)
    monkeypatch.setattr(T, "_features_to_vector", lambda r, b: np.full(D, r["x"], np.float32))
    monkeypatch.setattr(se, "extraer_features_ventana", lambda c, ts, n: {"x": 1.0})
    monkeypatch.setattr(ent, "BOT_FEATURES", {"alfa1": ["x"], "beta1": ["x"]})
    monkeypatch.setattr(ent, "MIN_FEATURES_POR_BOT", {"alfa1": 1, "beta1": 1})
    return str(ruta)


def _ventanas(futuro_miente=False):
    rng = np.random.default_rng(0)
    X = rng.choice([-1.0, 1.0], size=(400, D)).astype(np.float32)
    X[:] = X[:, :1]
    ts = np.array([(dt.datetime(2020, 1, 1) + dt.timedelta(days=i)).strftime(F) for i in range(200)]
                  + [(T0 + dt.timedelta(hours=i)).strftime(F) for i in range(200)])
    pos = X[:, 0] > 0
    if futuro_miente:
        pos[200:] = ~pos[200:]
    ys = np.where(pos, T.WATCH, T.NEUTRAL).astype(np.float32)
    v = (X, np.where(pos, .8, .3).astype(np.float32), ys, np.ones(400, np.float32), ts, np.zeros(400))
    return {"alfa1": v, "beta1": v}


def test_la_leccion_lleva_lo_que_diria_cada_hijo_y_marca_el_error(mundo):
    X, _, ys, w, ts, err = L.lecciones_del_padre(mundo, _ventanas())
    assert X.shape[1] == 6 and (X[:, [2, 5]] == 1).all()
    # el Padre calló: se equivocó justo en las rondas con el M4.8 por delante
    assert err.sum() == (ys >= T.WATCH).sum() == 50
    assert w[err].min() > 0


def test_los_hijos_no_vieron_el_periodo_que_se_repasa(mundo):
    limpio = L.lecciones_del_padre(mundo, _ventanas())[0]
    trampa = L.lecciones_del_padre(mundo, _ventanas(futuro_miente=True))[0]
    assert np.allclose(limpio, trampa)


def test_un_desenlace_repetido_pesa_una_vez(mundo):
    _, _, _, w, _, err = L.lecciones_del_padre(mundo, _ventanas())
    unidad = np.where(err, T._SEV_EVENTO * L.PESO_ERROR, T._SEV_CALMA)
    # 600 h de rondas menos el plazo final: un puñado de desenlaces, no cientos
    assert len(w) > 200 and (w / unidad).sum() < 5


def test_rondas_muy_separadas_cuentan_completas():
    claves = [((T0 + dt.timedelta(hours=200 * i)).strftime(F), 7) for i in range(5)]
    assert L._una_vez_por_desenlace(claves).tolist() == [1.0] * 5
    juntas = [((T0 + dt.timedelta(hours=2 * i)).strftime(F), n) for i in range(5) for n in (7, 8)]
    assert np.allclose(L._una_vez_por_desenlace(sorted(juntas)), 1 / 5) or \
        L._una_vez_por_desenlace(sorted(juntas)).sum() < 4


def _entrenar(monkeypatch, tmp_path, aplicar):
    vistos = {}
    v = _ventanas()
    monkeypatch.setattr(T, "MODELS_DIR", tmp_path)

    def construir(db, n=None):
        vistos["piso"] = T.piso_de_etiqueta()
        return v
    monkeypatch.setattr(T, "construir_ventanas_etiquetadas", construir)
    monkeypatch.setattr(T, "_MODO_SOMBRA", False)          # como se corre suelto
    lec = (np.ones((40, 6), np.float32), np.full(40, .8), np.full(40, T.WATCH), np.ones(40),
           np.array(["2026-10-01 00:00"] * 40), np.ones(40, bool))
    monkeypatch.setattr(L, "lecciones_del_padre", lambda db, ve: lec)
    monkeypatch.setattr(L, "medir_efecto", lambda b, le: {"auc_sin": .8, "auc_con": .8 if aplicar else .6,
                                                           "n_prueba": 9, "n_leccion": 9})
    filas = []
    orig = pm._modelo_hijo

    class Espia:
        def __init__(self):
            self.m = orig()

        def fit(self, X, y, sample_weight=None):
            filas.append(len(X))
            self.m.fit(X, y, sample_weight=sample_weight)
            return self.m

        def predict(self, X):
            return self.m.predict(X)
    monkeypatch.setattr(pm, "_modelo_hijo", Espia)
    monkeypatch.setattr("skl2onnx.convert_sklearn",
                        lambda m, **k: type("O", (), {"SerializeToString": lambda s: b"x"})())
    r = pm.entrenar("x.db", None)
    return r, filas[-1], vistos


def test_el_padre_se_entrena_con_la_leccion_y_el_piso_de_sus_hijos(mundo, tmp_path, monkeypatch):
    r, n, vistos = _entrenar(monkeypatch, tmp_path, True)
    assert n == r["n"] + 40 and r["habilidad"]["leccion_errores"]["aplicada"]
    assert vistos["piso"] == T.MAG_APRENDER == 4.5
    assert T._MODO_SOMBRA is False                         # lo deja como estaba


def test_la_leccion_que_lo_empeora_no_entra(mundo, tmp_path, monkeypatch):
    r, n, _ = _entrenar(monkeypatch, tmp_path, False)
    assert n == r["n"] and r["habilidad"]["leccion_errores"]["aplicada"] is False


# --- Repaso de los 30 años: pre sin castigo, entrenamiento con castigo -------

class _Espia:
    """Puntúa el examen mejor o peor según lo que pesen los errores."""
    ajustes: list = []
    sirve = True

    def fit(self, X, y, sample_weight):
        self.k = float(sample_weight.max())
        _Espia.ajustes.append((X[:, 1].copy(), sample_weight.copy()))
        return self

    def predict(self, X):
        ruido = np.where(X[:, 1] % 7 == 0, -1.0, 1.0)     # voltea a 1 de cada 7
        voltea = ruido if (self.k > 1) != _Espia.sirve else 1.0
        return np.column_stack([X[:, 0], X[:, 0] * voltea])


@pytest.fixture
def repaso(monkeypatch):
    n = 400
    y = np.where(np.arange(n) % 2 == 0, 1.0, -1.0).astype(np.float32)
    X = np.column_stack([y, np.arange(n)]).astype(np.float32)
    ts = np.array([(dt.datetime(2000, 1, 1) + dt.timedelta(days=i)).strftime(F) for i in range(n)])
    ys = np.where(y > 0, T.WATCH, T.NEUTRAL).astype(np.float32)
    dijo = np.column_stack([ys, ys]).astype(float)
    dijo[100:110, 1] = np.where(y[100:110] > 0, T.NEUTRAL, T.WATCH)      # 10 errores
    dijo[:80] = np.nan                                                    # sin pasado
    monkeypatch.setattr(pm, "predicciones_fuera_de_muestra", lambda *a, **k: dijo)
    monkeypatch.setattr(pm, "_modelo_hijo", _Espia)
    _Espia.ajustes = []
    return X, ys, ys, np.ones(n, np.float32), ts


def test_el_repaso_castiga_solo_los_errores_si_le_sirve(repaso, monkeypatch):
    monkeypatch.setattr(_Espia, "sirve", True)
    w, inf = L.castigar_repaso(*repaso)
    assert inf["castigo"] == 2.0 and inf["errores"] == 10 and inf["no_avisados"] == 5
    assert (w[100:110] == 2.0).all() and w.sum() == 400 + 10
    # el examen es el último 30 %, con el horizonte purgado: nadie lo vio
    assert max(x.max() for x, _ in _Espia.ajustes) < 280 - T.HORIZONTE_H / 24


def test_el_repaso_no_castiga_si_le_baja_la_punteria(repaso, monkeypatch):
    monkeypatch.setattr(_Espia, "sirve", False)
    w, inf = L.castigar_repaso(*repaso)
    assert inf["castigo"] == 1.0 and (w == 1.0).all()
    assert inf["auc"]["x1"] > inf["auc"]["x3"]      # y queda dicho con cuánto


def test_el_repaso_sin_con_que_medir_no_castiga_y_lo_dice(repaso):
    w, inf = L.castigar_repaso(*(a[:50] for a in repaso))
    assert (w == 1.0).all() and inf["castigo"] == 1.0 and inf["motivo"]


def test_hijos_y_padre_se_entrenan_con_el_repaso(monkeypatch, tmp_path):
    """El castigo llega al modelo final y al metadato, solo en sombra."""
    n = 30
    marca = np.full(n, 7.0, np.float32)
    monkeypatch.setattr(L, "castigar_repaso", lambda X, yc, ys, w, ts: (marca, {"castigo": 7.0}))
    monkeypatch.setattr(L, "construir_lecciones", lambda db: {})
    monkeypatch.setattr(L, "lecciones_del_padre", lambda db, v: None)
    monkeypatch.setattr(T, "MODELS_DIR", tmp_path)
    (tmp_path / "sombra").mkdir()
    ts = np.array([(T0 + dt.timedelta(days=i)).strftime(F) for i in range(n)])
    X, y = np.ones((n, 3), np.float32), np.ones(n, np.float32)
    v = {"beta1": (X, y, y, np.ones(n, np.float32), ts, np.zeros(n))}
    monkeypatch.setattr(T, "construir_ventanas_etiquetadas", lambda *a, **k: v)
    monkeypatch.setattr(T, "merge_or_bootstrap", lambda b, f, m: (X, y, y, np.ones(n), "db-only"))
    vistos = []
    monkeypatch.setattr(T, "train_export",
                        lambda b, X, yc, ys, w, **k: (vistos.append(w), (None, {}))[1])
    for sombra in (True, False):
        monkeypatch.setattr(T, "_MODO_SOMBRA", sombra)
        res = T.retrain("x.db", bots=["beta1"], con_compuerta=False)
        hijo = res["beta1"]["habilidad"]["repaso_historico"]
        assert (vistos[-1].max() == 7.0) == sombra and (hijo == {"castigo": 7.0}) == sombra

    class Fin(Exception):
        pass

    class Modelo:
        def fit(self, X, y, sample_weight):
            vistos.append(sample_weight)
            raise Fin
    monkeypatch.setattr(pm, "construir_meta", lambda v: (
        np.zeros((n, 18), np.float32), y, y, np.ones(n, np.float32), ts, np.zeros(n), {}))
    monkeypatch.setattr(T, "medir_habilidad", lambda *a, **k: {"auc": None})
    monkeypatch.setattr(pm, "_modelo_hijo", Modelo)
    with pytest.raises(Fin):
        pm.entrenar("x.db")
    assert (vistos[-1] == 7.0).all()
