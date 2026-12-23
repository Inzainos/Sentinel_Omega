"""Psique financiera normalizada (3NF), 2026-12-22.

Cada API su tabla (histórico diario y vivo por hora), los cálculos que no
salen de lo guardado en `calc_*`, el diferencial y la volatilidad diaria en
la vista, y la vista con la forma (y las cadenas de fecha) de la tabla vieja.
"""
import json
import sqlite3

import pytest

from sentinel_omega.infrastructure.database import finanzas


def _vieja(c):
    c.execute(
        "CREATE TABLE tbl_psique_financiera (timestamp_blk TEXT PRIMARY KEY, "
        "btc_precio_usd REAL, volatilidad_24h REAL, vix REAL, fear_greed REAL, "
        "yield_spread REAL, btc_dominance REAL, fetch_flags TEXT)")
    f = json.dumps({"btc": True, "btc_dominance": True, "fear_greed": True,
                    "vix": True, "yield_spread": True}, sort_keys=True)
    c.executemany("INSERT INTO tbl_psique_financiera VALUES (?,?,?,?,?,?,?,?)", [
        # diario: el primer día trae una volatilidad que NO sale de la tabla
        ("2014-09-17 00:00", 457.33, 7.19, 12.65, None, None, None, None),
        ("2014-09-18 00:00", 424.44, abs(424.44 / 457.33 - 1) * 100, 12.03, None, None, None, None),
        ("2014-09-20 00:00", 398.82, abs(398.82 / 424.44 - 1) * 100, None, None, None, None, None),
        # vivo
        ("2026-12-22 08:00:00", 45534.87, 1.22, 17.51, 12.0, 0.707, 0.5428, f),
        ("2026-12-22 09:00:00", None, None, 17.65, 12.0, None, None,
         json.dumps({"btc": False, "btc_dominance": False, "fear_greed": True,
                     "vix": True, "yield_spread": False})),
        # hora sin ningún dato (todas las fuentes fallaron)
        ("2026-12-15 00:00:00", None, None, None, None, None, None,
         json.dumps({"btc": False})),
    ])


def _vista(c):
    return {r[0]: r for r in c.execute(
        "SELECT timestamp_blk, btc_precio_usd, volatilidad_24h, vix, fear_greed, "
        "yield_spread, btc_dominance, fetch_flags FROM view_psique_financiera")}


def test_migra_a_tablas_por_api_y_la_vista_reproduce_la_vieja():
    c = sqlite3.connect(":memory:")
    _vieja(c)
    n = finanzas.asegurar(c)
    assert n["fact_fin_btc_diario"] == 3 and n["fact_fin_btc_vivo"] == 1
    assert n["fact_fin_vix_diario"] == 2 and n["fact_fin_vix_vivo"] == 2
    assert n["calc_fin_spread_10y3m"] == 1
    # solo la volatilidad que no se puede reproducir: el primer día + la viva
    assert n["calc_fin_btc_volatilidad"] == 2
    assert n["horas_sin_ningun_dato"] == 1 and "sin_destino" not in n
    assert finanzas.asegurar(c) == {}                      # no recopia
    v = _vista(c)
    viejas = {r[0]: r for r in c.execute("SELECT * FROM tbl_psique_financiera")}
    for ts, fila in viejas.items():
        if ts == "2026-12-15 00:00:00":
            assert ts not in v           # una hora sin dato no es una medición
            continue
        for i in range(1, 7):
            assert (fila[i] is None) == (v[ts][i] is None), (ts, i)
            if fila[i] is not None:
                assert v[ts][i] == pytest.approx(fila[i], abs=1e-9), (ts, i)
    # las cadenas de fecha se conservan (los lectores comparan texto)
    assert "2014-09-18 00:00" in v and "2026-12-22 08:00:00" in v
    assert json.loads(v["2026-12-22 09:00:00"][7]) == {
        "btc": False, "btc_dominance": False, "fear_greed": True,
        "vix": True, "yield_spread": False}
    assert v["2014-09-18 00:00"][7] is None


def test_vivo_guarda_tasas_crudas_y_la_vista_calcula_el_diferencial():
    c = sqlite3.connect(":memory:")
    finanzas.asegurar(c)
    finanzas.guardar_vivo(c, "2026-12-23 10:00:00", btc_precio_usd=46000.0,
                          volatilidad_24h=1.1, vix=18.0, tnx_10y=4.2, irx_3m=3.6)
    assert c.execute("SELECT tnx_10y, irx_3m FROM fact_fin_tasas_vivo").fetchone() == (4.2, 3.6)
    assert c.execute("SELECT COUNT(*) FROM calc_fin_spread_10y3m").fetchone()[0] == 0
    fila = _vista(c)["2026-12-23 10:00:00"]
    assert fila[5] == pytest.approx(0.6)
    assert fila[4] is None and fila[6] is None             # no medidos → NULL
    # la misma hora se reescribe (como el INSERT OR REPLACE de antes)
    finanzas.guardar_vivo(c, "2026-12-23 10:00:00", vix=19.0)
    assert _vista(c)["2026-12-23 10:00:00"][3] == 19.0
    assert c.execute("SELECT COUNT(*) FROM fact_fin_vix_vivo").fetchone()[0] == 1


def test_fred_y_yahoo_no_se_mezclan():
    c = sqlite3.connect(":memory:")
    finanzas.asegurar(c)
    finanzas.guardar_diario(c, "fact_fin_btc_diario", "2020-01-02", cierre_usd=7000.0)
    finanzas.guardar_diario(c, "fact_fin_t10y2y_diario", "2020-01-02", valor=0.30)
    fila = c.execute(
        "SELECT yield_spread, spread_10y2y FROM view_psique_financiera "
        "WHERE timestamp_blk = '2020-01-02 00:00'").fetchone()
    assert fila == (None, 0.30)


def test_guardar_diario_exige_todo_lo_de_su_api():
    c = sqlite3.connect(":memory:")
    finanzas.asegurar(c)
    with pytest.raises(ValueError):
        finanzas.guardar_diario(c, "fact_fin_tasas_diario", "2020-01-02", tnx_10y=1.8)
    with pytest.raises(ValueError):
        finanzas.guardar_diario(c, "fact_fin_vix_diario", "2020-01-02", cierre=None)
    with pytest.raises(ValueError):
        finanzas.guardar_diario(c, "tbl_psique_financiera", "2020-01-02", cierre=1.0)


def test_una_tasa_sola_no_deja_fila_de_tasas_ni_tumba_lo_demas():
    """Sin ^IRX no hay diferencial: la tabla de tasas exige las dos."""
    c = sqlite3.connect(":memory:")
    finanzas.asegurar(c)
    escritas = finanzas.guardar_vivo(c, "2026-12-23 11:00:00", vix=18.0, tnx_10y=4.2)
    assert "fact_fin_tasas_vivo" not in escritas
    assert c.execute("SELECT COUNT(*) FROM fact_fin_tasas_vivo").fetchone()[0] == 0
    fila = _vista(c)["2026-12-23 11:00:00"]
    assert fila[3] == 18.0 and fila[5] is None
