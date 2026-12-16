"""Aprender y alertar llevan pisos distintos (Capitán, 2026-12-15)."""
import pytest

from sentinel_omega.core.firmas.signature_engine import umbral_para
from sentinel_omega.infrastructure.pipeline import entrenamiento as E
from sentinel_omega.tests.test_firmas import _seed_backcast, db  # noqa: F401


@pytest.mark.parametrize("mag,castiga", [(4.2, False), (4.8, True), (5.6, True)])
def test_perder_un_sismo_castiga_desde_el_piso_de_aprender(db, monkeypatch, mag, castiga):  # noqa: F811
    conn, path = db
    _seed_backcast(conn, n_eventos=6)
    conn.execute("UPDATE tbl_historico_sismico_raw SET sismo_max_mag = ?", (mag,))
    conn.commit()
    E.entrenar_reconocimiento(path)
    monkeypatch.setattr(E, "_evaluar", lambda *a, **k: (0.0, 1.0))   # no reconoce nada
    stats = E.backtest_disciplinario(path)
    assert stats["fallos"] > 0
    assert (stats["castigos_hijo"] > 0) is castiga
    assert any(p < 1.0 for p in stats["pesos"].values()) is castiga


def test_bajar_el_piso_de_aprender_no_mueve_la_alerta():
    assert E.MIN_MAGNITUD_OBSERVAR < E.MIN_MAGNITUD_APRENDER < E.MIN_MAGNITUD_FIRMA
    assert E.MIN_MAGNITUD_FIRMA == 5.5 and E.MIN_MAGNITUD_ALERTA == 6.0
    assert not E.dispara_alerta(E._event_class(4.8))
    assert not E.dispara_alerta(E._event_class(5.6))


def test_beta1_no_vuelve_al_parecido_que_empareja_con_la_calma():
    # Con 0.70 alguna de sus ~2.700 firmas emparejaba en el 70 % de la calma.
    assert umbral_para("beta1") >= 0.75


def test_la_etiqueta_toma_el_sismo_mayor_de_la_ventana():
    from sentinel_omega.models import train_onnx_from_db as T
    ev = {1: [("2020-01-02 00:00", 4.6), ("2020-01-03 00:00", 7.1), ("2020-03-01 00:00", 8.0)]}
    assert T._desenlace(ev, 1, "2020-01-01 00:00", 190) == 7.1
    assert T._desenlace(ev, 1, "2020-01-02 12:00", 190) == 7.1
    assert T._desenlace(ev, 1, "2020-02-01 00:00", 190) is None
    assert T._desenlace(ev, 2, "2020-01-01 00:00", 190) is None


def test_solo_la_sombra_aprende_bajo_el_piso_de_alerta(monkeypatch):
    from sentinel_omega.models import train_onnx_from_db as T
    assert T.piso_de_etiqueta() == 5.5
    monkeypatch.setattr(T, "_MODO_SOMBRA", True)
    assert T.piso_de_etiqueta() == E.MIN_MAGNITUD_APRENDER
