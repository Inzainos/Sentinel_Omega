"""Castigo contra el azar y lecciones del error, en sombra (2026-12-15)."""
import json
import random
import sqlite3

import pytest

from sentinel_omega.core.juez import castigo_azar as K

T0 = 1_790_000_000.0
PASO = 7200.0


def _base(series, sismos, fase="viva"):
    """series: {bot: [pred, ...]} una ronda cada 2 h; sismos: rondas con sismo."""
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE TBL_JUEZ_AUDITORIA (id INTEGER PRIMARY KEY, timestamp REAL, bot_name TEXT,"
              " prediccion TEXT, ventana_h INTEGER, fase TEXT, en_vivo INTEGER, detalles_json TEXT)")
    c.execute("CREATE TABLE TBL_PESOS_BOTS (bot_name TEXT PRIMARY KEY, peso REAL)")
    c.execute("CREATE TABLE tbl_eventos_sismicos_fuente (usgs_id TEXT, time_utc TEXT, mag REAL, id_nodo INTEGER)")
    from sentinel_omega.infrastructure.database import por_modelo as _pm
    _pm.asegurar(c)   # vistas por modelo (2026-12-22)
    det = json.dumps({"nodos": [{"id": 7}], "ciclos": 1})
    for bot, preds in series.items():
        c.execute("INSERT INTO TBL_PESOS_BOTS VALUES (?, 1.0)", (bot,))
        c.executemany("INSERT INTO TBL_JUEZ_AUDITORIA (timestamp,bot_name,prediccion,ventana_h,fase,en_vivo,"
                      "detalles_json) VALUES (?,?,?,2,?,1,?)",
                      [(T0 + i * PASO, bot, p, fase, det) for i, p in enumerate(preds)])
    n = max(len(p) for p in series.values())
    filas = [(f"e{i}", T0 + i * PASO + 600, 5.0, 7) for i in sismos]
    filas.append(("fin", T0 + (n + 5) * PASO, 2.5, 99))
    c.executemany("INSERT INTO tbl_eventos_sismicos_fuente VALUES (?, datetime(?, 'unixepoch'), ?, ?)", filas)
    return c


@pytest.fixture
def azar():
    r = random.Random(3)
    return sorted(r.sample(range(600), 60)), r


def test_avisar_siempre_no_es_merito(azar):
    sismos, _ = azar
    m = K.pesos_contra_azar(_base({"x": ["watch"] * 600}, sismos))["x"]
    assert m["vistos"] == 60 and m["peso"] == pytest.approx(1.0) and not m["supera_azar"]


def test_quien_acierta_sube_y_quien_falla_baja(azar):
    sismos, r = azar
    bueno = ["watch" if i in sismos or r.random() < .1 else "neutral" for i in range(600)]
    malo = ["neutral" if i in sismos or r.random() < .5 else "watch" for i in range(600)]
    m = K.pesos_contra_azar(_base({"bueno": bueno, "malo": malo}, sismos))
    assert m["bueno"]["peso"] == K.PESO_MAX and m["bueno"]["supera_azar"]
    assert m["malo"]["peso"] < K.UMBRAL_VOZ and not m["malo"]["supera_azar"]


def test_coincidir_en_la_misma_racha_no_es_acierto():
    """alfa1: avisaba el 90 % en el mes con sismos y 0 % después."""
    r = random.Random(5)
    preds = ["watch" if i < 300 and r.random() < .9 else "neutral" for i in range(600)]
    m = K.pesos_contra_azar(_base({"a": preds}, sorted(r.sample(range(300), 30))))["a"]
    assert m["vistos"] > 2 * 30 * m["alarma"] * .8          # con el promedio global parecía el doble
    assert 0.85 < m["peso"] < 1.15 and not m["supera_azar"]


def test_sin_avisos_ni_premio_ni_castigo(azar):
    assert K.pesos_contra_azar(_base({"mudo": ["neutral"] * 600}, azar[0]))["mudo"]["peso"] == 1.0


def test_reentrenar_no_borra_los_errores(azar):
    sismos, r = azar
    malo = ["neutral" if i in sismos or r.random() < .5 else "watch" for i in range(600)]
    viva = K.pesos_contra_azar(_base({"m": malo}, sismos))
    assert viva == K.pesos_contra_azar(_base({"m": malo}, sismos, fase="pre_abc_2026"))
    assert K.pesos_contra_azar(_base({"m": malo}, sismos, fase="reconocimiento")) == {}


def test_una_ronda_sin_catalogo_no_cuenta_como_calma():
    c = _base({"x": ["watch"] * 10}, [2])
    c.execute("DELETE FROM tbl_eventos_sismicos_fuente WHERE usgs_id='fin'")
    assert K.pesos_contra_azar(c)["x"]["rondas"] == 2


def test_la_sombra_no_toca_los_pesos_reales(azar):
    c = _base({"x": ["watch"] * 600}, azar[0])
    assert K.guardar_sombra(c, ts=1.0) == 1
    assert c.execute("SELECT * FROM TBL_PESOS_BOTS").fetchall() == [("x", 1.0)]
    assert c.execute("SELECT peso_vivo FROM tbl_peso_sombra").fetchone() == (1.0,)


def test_la_leccion_que_empeora_no_entra():
    from sentinel_omega.models.lecciones_juez import conviene
    assert not conviene({"auc_sin": .764, "auc_con": .608})
    assert conviene({"auc_sin": .566, "auc_con": .599})
    assert conviene({"auc_sin": None, "auc_con": None})


def test_produccion_no_usa_las_lecciones(tmp_path, monkeypatch):
    from sentinel_omega.models import lecciones_juez as L
    from sentinel_omega.models import train_onnx_from_db as T
    llamadas = []
    monkeypatch.setattr(T, "_destino", lambda: tmp_path)
    monkeypatch.setattr(T, "construir_ventanas_etiquetadas", lambda *a, **k: {})
    monkeypatch.setattr(T, "merge_or_bootstrap", lambda *a, **k: (None, None, None, None, "vacío"))
    monkeypatch.setattr(L, "construir_lecciones", lambda db: llamadas.append(db) or {})
    monkeypatch.setattr(T, "_MODO_SOMBRA", False)
    T.retrain("x.db", bots=["alfa1"])
    assert llamadas == []
    monkeypatch.setattr(T, "_MODO_SOMBRA", True)
    T.retrain("x.db", bots=["alfa1"])
    assert llamadas == ["x.db"]
