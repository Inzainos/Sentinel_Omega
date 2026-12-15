"""Persistencia del runner sin transacción colgada (2026-12-14).

Con GOES/Trends vacíos `_persist_xray_trends` solo corría CREATE/ALTER/UPDATE
sin commit y la conexión quedaba con la escritura abierta: la siguiente
conexión esperaba el candado 120 s (ESPERA_CANDADO_S).
"""
from sentinel_omega.infrastructure.pipeline.layer_runners import GeodynamicLayerRunner


def test_xray_trends_vacio_no_deja_transaccion_abierta():
    r = GeodynamicLayerRunner(enable_satellite=False)
    r._persist_xray_trends({})
    assert r._get_repo()._conn.in_transaction is False
