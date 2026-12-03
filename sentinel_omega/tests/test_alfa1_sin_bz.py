"""Una columna Bz completamente NaN no es calma geomagnética."""
import numpy as np
import pandas as pd

from sentinel_omega.core.shared.agent_base import SignalType
from sentinel_omega.layers.geodynamic.alfa1.agent import Alfa1Agent


def test_bz_todo_nan_es_no_signal_no_rango_normal():
    agente = Alfa1Agent()
    agente.ingest({
        "omni_dataframe": pd.DataFrame({
            "bz_gsm": [np.nan, np.nan],
            "plasma_speed": [400.0, 410.0],
        })
    })
    señal = agente.analyze()
    assert señal.signal_type == SignalType.NO_SIGNAL
    assert señal.data["bz_mean"] is None
    assert "normal range" not in (señal.reasoning or "")
