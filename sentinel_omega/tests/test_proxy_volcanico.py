"""OWM mide concentración ambiental, no kilotones NASA ni erupciones."""
from types import SimpleNamespace

from sentinel_omega.launcher import _build_live_features


def test_proxy_owm_no_se_convierte_en_erupciones_ni_kilotones():
    runner = SimpleNamespace(
        pipeline=SimpleNamespace(
            _cache={
                "beta2": {
                    "global_node_scan": [
                        {"tipo": "VOLCAN", "so2": 500.0},
                        {"tipo": "TECTONICO", "so2": 300.0},
                    ],
                    # Sin baseline no puede compararse contra cero.
                    "degassing_baseline": None,
                }
            }
        )
    )
    rasgos = _build_live_features(runner, conn=None)
    for clave in (
        "erupciones_win", "erupciones_90d", "so2_kt_win", "so2_kt_90d",
    ):
        assert clave not in rasgos
