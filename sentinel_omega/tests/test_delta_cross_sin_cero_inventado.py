"""El launcher no inventa 0.0 en `tbl_delta_cross` (2026-12-22).

`data_pipeline` deja fuera del caché de Delta cada acoplamiento que no es
finito (D4, H-FETCH 2026-12-10: «no zero write»). El launcher lo leía con
`delta_cache.get("schumann_coupling", 0.0)` y volvía a escribir el 0.0; como
los dos escritores hacen INSERT OR REPLACE sobre la misma hora, ganaba el
último y la base guardaba «correlación cero» donde no había dato. Medido en
producción: todas las filas anteriores al arreglo de la amplitud de Schumann
traían `schumann_coupling = 0.0`. Lo mismo valía para geo, cross, composite,
confianza y completitud. Mismo patrón que H20-F4 corrigió para el sentimiento.
"""
from sentinel_omega.tests.test_h20f4_sentiment import FakeRepo, FakeRunner, FakeStatus

from sentinel_omega import launcher


def _kwargs(delta):
    repo = FakeRepo()
    launcher._log_cycle_summary(FakeStatus(), {}, repo, None, FakeRunner(delta))
    return repo.delta_cross_kwargs


def test_un_acoplamiento_sin_dato_va_none_no_cero():
    # El caché como lo deja data_pipeline cuando Schumann y geo salen NaN:
    # sin esas claves.
    kwargs = _kwargs({
        "cross_coupling": 0.36,
        "delta_composite_score": 0.54,
        "delta_regime_label": "EQUILIBRIUM",
        "delta_confidence": 0.7,
        "delta_data_completeness": 1.0,
        "fear_greed": 10,
    })
    assert kwargs is not None, "insert_delta_cross no se llamó"
    assert kwargs["schumann_coupling"] is None
    assert kwargs["geomagnetic_coupling"] is None
    assert kwargs["cross_coupling"] == 0.36


def test_composite_confianza_y_completitud_sin_dato_van_none():
    kwargs = _kwargs({"cross_coupling": 0.36, "fear_greed": 10})
    assert kwargs["composite_score"] is None
    assert kwargs["confidence"] is None
    assert kwargs["data_completeness"] is None


def test_los_valores_medidos_pasan_tal_cual():
    kwargs = _kwargs({
        "cross_coupling": 0.3363, "geo_coupling": 0.3254, "schumann_coupling": 0.295,
        "delta_composite_score": 0.5375, "delta_confidence": 0.7,
        "delta_data_completeness": 1.0, "fear_greed": 10,
    })
    assert (kwargs["schumann_coupling"], kwargs["geomagnetic_coupling"]) == (0.295, 0.3254)
    assert kwargs["composite_score"] == 0.5375
