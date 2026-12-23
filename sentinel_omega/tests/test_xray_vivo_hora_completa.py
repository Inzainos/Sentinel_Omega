"""La hora en curso del xray vivo se completa (2026-12-14).

Con INSERT OR IGNORE la hora se congelaba con los minutos del primer ciclo:
contra GOES científico el vivo perdió 2 llamaradas M y rebajó 37 h de C a B.
"""
import pandas as pd

from sentinel_omega.infrastructure.pipeline.layer_runners import GeodynamicLayerRunner


def _df(minutos, pico=None):
    t = pd.date_range("2031-01-01 05:00", periods=minutos, freq="1min")
    flux = [1e-7] * minutos
    if pico is not None:
        flux[-1] = pico
    return pd.DataFrame({"time_tag": t, "flux": flux, "energy": "0.1-0.8nm"})


def _fila(r):
    return r._get_repo()._conn.execute(
        "SELECT flux_max, n_min FROM tbl_xray_vivo "
        "WHERE timestamp_blk='2031-01-01 05:00'").fetchone()


def test_hora_parcial_se_completa_y_no_retrocede():
    r = GeodynamicLayerRunner(enable_satellite=False)
    r._persist_xray_trends({"xray_df": _df(10)})
    assert _fila(r) == (1e-7, 10)
    # el ciclo siguiente ve la hora completa, con una M al minuto 60
    r._persist_xray_trends({"xray_df": _df(60, pico=2e-5)})
    assert _fila(r) == (2e-5, 60)
    # una lectura con menos minutos (feed recortado) no pisa la completa
    r._persist_xray_trends({"xray_df": _df(5)})
    assert _fila(r) == (2e-5, 60)
