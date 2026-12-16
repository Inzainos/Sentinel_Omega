"""Ventana de 72 h para calificar, y un sismo = un solo castigo."""
import json
import time

import pytest

from sentinel_omega.core.juez import juez as mj
from sentinel_omega.core.juez.pesos import CASTIGO_HIJO, castigar, reforzar
from sentinel_omega.infrastructure.pipeline import juez_cycle_register as reg

T0, H = 1_790_000_000.0, 3600.0
NODO = [{"id": 1, "lat": 15.0, "lon": -95.0}]


@pytest.fixture
def juez(tmp_path):
    from sentinel_omega.infrastructure.database.schema import init_database
    c = init_database(str(tmp_path / "juez.db"))
    yield mj.Juez(c)
    c.close()


def _filas(j, n, pred, nodos=NODO, bot="beta1", cada_h=2, ventana=72):
    for i in range(n):
        j._conn.execute(
            "INSERT INTO TBL_JUEZ_AUDITORIA (timestamp, bot_name, prediccion, confianza, ventana_h, "
            "detalles_json, fase, resultado) VALUES (?,?,?,.5,?,?,'viva','PENDIENTE')",
            (T0 + i * cada_h * H, bot, pred, ventana, json.dumps({"nodos": nodos})))


def _resolver(j, eventos):
    return j.evaluar_pendientes(False, eventos=eventos, fase="viva", ahora=T0 + 1e4 * H)


def _sismo(h, lat=15.0, mag=5.5):
    return {"epoch": T0 + h * H, "lat": lat, "lon": -95.0, "magnitude": mag}


def test_un_sismo_callado_cuesta_un_solo_castigo(juez):
    _filas(juez, 60, "neutral")
    fallos = [r for r in _resolver(juez, [_sismo(80)]) if r["resultado"] == "FALLO"]
    assert len(fallos) == 37                       # las de 8 h a 80 h
    assert sum(r["parte"] for r in fallos) == pytest.approx(1.0)
    for r in fallos:
        castigar(juez._conn, "beta1", gravedad=r["gravedad"] * r["parte"])
    peso = juez._conn.execute("SELECT peso FROM TBL_PESOS_BOTS WHERE bot_name='beta1'").fetchone()[0]
    assert peso == pytest.approx(CASTIGO_HIJO)


def test_tres_dias_de_falsa_alarma_cuestan_una(juez):
    _filas(juez, 360, "watch")                     # 30 días seguidos avisando
    falsas = _resolver(juez, [])
    assert sum(r["parte"] for r in falsas) == pytest.approx(10.0)   # 30 d / 72 h


def test_filas_de_otro_lugar_no_diluyen_el_castigo(juez):
    _filas(juez, 36, "neutral")
    _filas(juez, 36, "neutral", nodos=[{"id": 2, "lat": -40.0, "lon": 175.0}])
    fallos = [r for r in _resolver(juez, [_sismo(71)]) if r["resultado"] == "FALLO"]
    assert sum(r["parte"] for r in fallos) == pytest.approx(1.0)


def test_una_fila_suelta_paga_completo(juez):
    _filas(juez, 1, "neutral")
    assert _resolver(juez, [_sismo(1)])[0]["parte"] == 1.0


def test_el_refuerzo_se_reparte(juez):
    c = juez._conn
    castigar(c, "beta1", gravedad=3.0)
    antes = c.execute("SELECT peso FROM TBL_PESOS_BOTS").fetchone()[0]
    for _ in range(36):
        despues = reforzar(c, "beta1", parte=1 / 36)
    assert despues == pytest.approx(antes * 1.02)


def test_se_califica_a_72_y_el_episodio_sigue_en_2(monkeypatch):
    from types import SimpleNamespace as NS
    vistas, filas = [], []
    monkeypatch.setattr(reg, "_episodio_abierto", lambda c, b, f, v: vistas.append(v))
    j = NS(registrar_prediccion=lambda **k: filas.append(k))
    s = NS(value="watch")
    geo = NS(final_signal=s, confidence=.5, metadata={},
             agent_signals=[NS(agent_name="beta1", signal_type=s, confidence=.5, reasoning="", data={})])
    reg.register_cycle_predictions(j, geo, features={"a": 1.0})
    assert [f["ventana_h"] for f in filas] == [72, 72] and vistas == [2, 2]


def test_la_disciplina_aplica_la_parte(monkeypatch, juez):
    """Punta a punta por `verificar_juez`: el peso final, no solo el veredicto."""
    import pandas as pd
    from sentinel_omega.infrastructure.api import usgs
    from sentinel_omega.infrastructure.pipeline.verificacion import verificar_juez
    base = time.time() - 200 * H
    monkeypatch.setitem(globals(), "T0", base)
    _filas(juez, 36, "neutral")
    juez._conn.commit()
    ev = pd.DataFrame([{"time": pd.Timestamp(base + 71 * H, unit="s", tz="UTC"), "latitude": 15.0,
                        "longitude": -95.0, "magnitude": 5.5}])
    monkeypatch.setattr(usgs, "fetch_earthquakes", lambda **k: ev)
    r = verificar_juez(juez._conn, forzar=True)
    assert len(r["castigos"]) == 36 and r["castigos"][-1]["peso"] == pytest.approx(CASTIGO_HIJO)
