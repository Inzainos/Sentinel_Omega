"""Sin efemérides no existe luna llena ni serie lunar sintética."""
import sys

import numpy as np

from sentinel_omega.infrastructure.api.geophysical import (
    compute_lunar_phase,
    compute_lunar_phase_series,
)


def test_sin_ephem_fase_actual_es_null(monkeypatch):
    monkeypatch.setitem(sys.modules, "ephem", None)
    assert compute_lunar_phase() == {
        "phase_fraction": None,
        "illumination_pct": None,
        "phase_angle_deg": None,
    }


def test_sin_ephem_serie_es_nan_no_luna_llena(monkeypatch):
    monkeypatch.setitem(sys.modules, "ephem", None)
    serie = compute_lunar_phase_series(days=4)
    assert len(serie) == 4
    assert np.isnan(serie).all()
