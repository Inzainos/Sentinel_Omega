"""P1 / H06 opción A (GO del Capitán 2026-12-14): el composite del Delta
enriquecido modula la confianza del WATCH de Delta (conf' = conf × composite);
el voto, el techo y la fuerza no cambian; sin composite no se inventa factor."""
import pytest

from sentinel_omega.core.shared.agent_base import SignalType
from sentinel_omega.layers.geodynamic.delta.agent import DeltaAgent

BASE = {"fear_greed": 6, "vix": 23.7, "btc_dominance": 0.549, "yield_spread": 0.64}


def _sig(**extra):
    a = DeltaAgent()
    a.ingest({**BASE, **extra})
    return a.analyze()


def test_sin_composite_confianza_de_la_regla():
    s = _sig()
    assert s.signal_type == SignalType.WATCH
    assert s.data["conf_modulada_opcion_a"] is False
    assert s.confidence == pytest.approx(s.data["conf_regla"])


def test_composite_modula_confianza_y_no_el_voto():
    base = _sig()
    s = _sig(delta_composite_score=0.5637)
    assert s.signal_type == base.signal_type == SignalType.WATCH
    assert s.data["conf_modulada_opcion_a"] is True
    assert s.confidence == pytest.approx(base.confidence * 0.5637)
    assert s.data["delta_composite"] == pytest.approx(0.5637)


def test_composite_no_finito_se_ignora():
    s = _sig(delta_composite_score=float("nan"))
    assert s.data["conf_modulada_opcion_a"] is False


def test_neutral_no_se_toca():
    a = DeltaAgent()
    a.ingest({"fear_greed": 50, "vix": 15, "btc_dominance": 0.5, "yield_spread": 1.0,
              "delta_composite_score": 0.5})
    s = a.analyze()
    assert s.signal_type != SignalType.WATCH
    assert "conf_modulada_opcion_a" not in s.data
