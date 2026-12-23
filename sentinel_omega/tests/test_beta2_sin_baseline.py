"""Sin baseline medido, SO₂ presente no es automáticamente una anomalía."""
from sentinel_omega.layers.geodynamic.beta2.agent import Beta2Agent


def test_nodo_sin_baseline_no_compara_so2_contra_cero():
    agente = Beta2Agent()
    agente.ingest({
        "global_node_scan": [
            {"node": "volcan_prueba", "tipo": "VOLCAN", "so2": 500.0},
            {"node": "mar_prueba", "tipo": "MARINO", "temp_c": 31.0},
        ],
        "degassing_baseline": None,
    })
    anomalias = agente._global_node_anomalies()
    assert not [a for a in anomalias if a["anomaly"] == "DEGASSING"]
    # La regla marina no depende del baseline químico y debe conservarse.
    assert [a for a in anomalias if a["anomaly"] == "MARINE_THERMAL"]
