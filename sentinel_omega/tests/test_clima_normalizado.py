"""Clima espacial normalizado (2026-12-22, opción A del Capitán).

La historia pasa intacta a `fact_clima_legado`; lo vivo va a una tabla por
API (NOAA mag, NOAA viento, GFZ Kp por bloque, GOES protones) y la vista
conserva la forma de la tabla vieja, con el legado primero.
"""
import sqlite3

import pytest

from sentinel_omega.infrastructure.database import clima_espacial as ce

COLS = ce.COLUMNAS


def _vieja(c):
    c.execute("CREATE TABLE tbl_clima_espacial_raw (timestamp_blk TEXT PRIMARY KEY, "
              + ", ".join(f"{k} REAL" for k in COLS) + ")")
    c.executemany(
        f"INSERT INTO tbl_clima_espacial_raw VALUES ({','.join('?' * 11)})", [
            ("1994-01-01 00:00", -2.0, None, -3.0, -1.0, 400.0, 420.0, 2.0, 1.7, None, 5.0),
            # una derivada vieja que NO es la diferencia (el fillna(0.0) de antes)
            ("1994-01-01 01:00", None, 0.0, None, None, 410.0, 430.0, 2.0, 1.7, None, 5.1),
            ("2026-12-22 06:00", 3.0, 0.5, 1.0, 5.0, None, None, None, None, None, None),
        ])


def test_el_legado_es_la_tabla_vieja_sin_tocar_un_numero():
    c = sqlite3.connect(":memory:")
    _vieja(c)
    assert ce.asegurar(c) == {ce.LEGADO: 3}
    assert ce.asegurar(c) == {}
    viejas = c.execute(f"SELECT timestamp_blk, {', '.join(COLS)} FROM tbl_clima_espacial_raw "
                       "ORDER BY 1").fetchall()
    vista = c.execute(f"SELECT timestamp_blk, {', '.join(COLS)} FROM {ce.VISTA} "
                      "ORDER BY 1").fetchall()
    assert vista == viejas
    assert {r[0] for r in c.execute(f"SELECT procedencia FROM {ce.LEGADO}")} == {
        "mezcla_sin_rastro_por_valor"}


def test_dividir_filas_una_tabla_por_api_y_kp_una_vez_por_bloque():
    filas = [
        # ts, bz, der, bzmin, bzmax, vavg, vmax, kpmax, kpprom, prot, dens
        ["2026-12-23 03:00", 1.0, None, 0.0, 2.0, 400.0, 450.0, 3.0, 3.0, 0.2, 4.0],
        ["2026-12-23 04:00", 1.5, 0.5, 1.0, 2.0, 410.0, 460.0, 3.0, 3.0, None, None],
        ["2026-12-23 05:00", None, None, None, None, None, None, 3.0, 3.0, None, None],
        ["2026-12-23 06:00", 2.0, 0.5, 1.0, 3.0, None, None, 9.0, 1.0, None, None],
    ]
    p = ce.dividir_filas(filas)
    assert [r[0] for r in p["mag"]] == ["2026-12-23 03:00", "2026-12-23 04:00",
                                        "2026-12-23 06:00"]
    assert p["viento"][1] == ("2026-12-23 04:00", 410.0, 460.0, None)
    assert p["goes"] == [("2026-12-23 03:00", 0.2)]
    # el bloque 03 una sola vez; la hora 06 con máx ≠ media no se guarda
    assert p["gfz"] == [("2026-12-23 03:00", 3.0)]
    assert [r[0] for r in p["bz_derivada"]] == ["2026-12-23 04:00", "2026-12-23 06:00"]


def test_lo_vivo_rellena_sin_pisar_el_legado_y_las_horas_nuevas_entran():
    c = sqlite3.connect(":memory:")
    _vieja(c)
    ce.asegurar(c)
    ce.guardar_por_api(c, ce.dividir_filas([
        # hora del legado: rellena viento/Kp/protones, NO pisa el Bz
        ["2026-12-22 06:00", 99.0, 9.9, 99.0, 99.0, 500.0, 550.0, 4.0, 4.0, 0.3, 6.0],
        # hora nueva del mismo bloque GFZ (06-08)
        ["2026-12-22 07:00", 4.0, 1.0, 3.0, 5.0, 510.0, 560.0, 4.0, 4.0, None, 6.1],
    ]))
    v = {r[0]: r[1:] for r in c.execute(
        f"SELECT timestamp_blk, {', '.join(COLS)} FROM {ce.VISTA}")}
    assert v["2026-12-22 06:00"] == (3.0, 0.5, 1.0, 5.0, 500.0, 550.0, 4.0, 4.0, 0.3, 6.0)
    assert v["2026-12-22 07:00"] == (4.0, 1.0, 3.0, 5.0, 510.0, 560.0, 4.0, 4.0, None, 6.1)
    # el Kp del bloque no crea horas solas: 08:00 no existe sin mag/viento
    assert "2026-12-22 08:00" not in v
    assert len(v) == 4
    # ni un bloque GFZ entero sin horas de NOAA (como en el armado vivo de antes)
    ce.guardar_por_api(c, {"gfz": [("2026-12-22 09:00", 5.0)]})
    assert c.execute(f"SELECT COUNT(*) FROM {ce.VISTA} WHERE timestamp_blk >= "
                     "'2026-12-22 09:00'").fetchone()[0] == 0


def test_omni2_va_a_su_tabla_y_queda_detras_de_lo_vivo():
    c = sqlite3.connect(":memory:")
    ce.asegurar(c)
    ce.guardar_omni2(c, [("2026-12-24 00:00", 1.0, 0.0, 2.0, 400.0, 420.0,
                          2.0, 2.0, None, 5.0)])
    ce.guardar_por_api(c, {"mag": [("2026-12-24 00:00", 7.0, 6.0, 8.0)]})
    fila = c.execute(f"SELECT bz_promedio, viento_solar_avg FROM {ce.VISTA}").fetchall()
    assert fila == [(7.0, 400.0)]


def test_bloque_gfz():
    assert ce.bloque_gfz("2026-12-22 00:00") == "2026-12-22 00:00"
    assert ce.bloque_gfz("2026-12-22 05:00") == "2026-12-22 03:00"
    assert ce.bloque_gfz("2026-12-22 23:00") == "2026-12-22 21:00"
