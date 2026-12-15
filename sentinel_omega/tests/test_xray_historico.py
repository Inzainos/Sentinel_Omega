"""Histórico GOES XRS (A4, 2026-12-14): banderas, saturación, faltante=NULL,
elección de satélite y lectura de la firma de alfa2."""
import sqlite3

import h5py
import numpy as np
import pandas as pd

from sentinel_omega.infrastructure.pipeline import xray_historico as xh


def _nc(ruta, flux, flags, meanings, values, nom_flag="xrsb_flag",
        origen="2000-01-01 12:00:00"):
    t0 = pd.Timestamp("2010-06-01 00:00") - pd.Timestamp(origen)
    with h5py.File(ruta, "w") as f:
        t = f.create_dataset("time", data=t0.total_seconds() + 60.0 * np.arange(len(flux)))
        t.attrs["units"] = np.bytes_(f"seconds since {origen} UTC")
        f.create_dataset("xrsb_flux", data=np.asarray(flux, "float32"))
        fl = f.create_dataset(nom_flag, data=np.asarray(flags, "uint16"))
        fl.attrs["flag_meanings"] = np.bytes_(meanings)
        fl.attrs["flag_values"] = np.asarray(values, "uint16")


def test_banderas_saturacion_y_hora_vacia(tmp_path):
    # hora 00: 60 min, uno malo con valor enorme, uno saturado (pico X)
    # hora 01: 60 min todos en eclipse → no debe existir
    flux = [1e-6] * 120
    flags = [0] * 120
    flux[10], flags[10] = 9e-3, 4          # bad_missing_data: se descarta
    flux[20], flags[20] = 2e-3, 2          # saturation: se conserva
    for i in range(60, 120):
        flags[i] = 1                       # eclipsed_by_earth
    ruta = str(tmp_path / "v1.nc")
    _nc(ruta, flux, flags,
        "good_data eclipsed_by_earth saturation bad_missing_data temperature_recovery",
        [0, 1, 2, 4, 8], nom_flag="xrsb_flags", origen="1970-01-01 00:00:00")
    h = xh.horas_de_archivo(ruta, 8)
    assert list(h.index) == ["2010-06-01 00:00"]
    fila = h.iloc[0]
    assert fila.flux_max == np.float32(2e-3)
    assert fila.n_min == 59 and fila.n_saturado == 1


def test_elige_satelite_con_mas_minutos():
    i = ["2010-06-01 00:00"]
    a = pd.DataFrame({"flux_max": [1e-6], "flux_avg": [1e-6], "n_min": [40],
                      "n_saturado": [0], "satelite": [15]}, index=i)
    b = a.assign(n_min=[60], satelite=[14], flux_max=[2e-6])
    c = a.assign(n_min=[60], satelite=[13], flux_max=[3e-6])
    r = xh.elegir_por_hora([a, b, c])
    assert int(r.loc[i[0], "satelite"]) == 14      # 60 min, empate → el más nuevo


def test_firma_alfa2_lee_historico_y_prefiere_cientifico():
    from sentinel_omega.core.firmas import signature_engine as se
    conn = sqlite3.connect(":memory:")
    xh.migrar(conn)
    conn.execute("CREATE TABLE tbl_xray_vivo (timestamp_blk TEXT PRIMARY KEY,"
                 " flux_max REAL, flux_avg REAL, banda TEXT, n_min INTEGER)")
    conn.executemany(
        "INSERT INTO tbl_xray_historico VALUES (?,?,?,60,0,15,'0.1-0.8nm','t','f','x')",
        [("2010-06-01 00:00", 5e-5, 1e-6), ("2010-06-01 01:00", 1e-6, 1e-6)])
    # el vivo tiene la hora 00 subestimada (bug de hora parcial) y la 02 sola
    conn.executemany("INSERT INTO tbl_xray_vivo VALUES (?,?,?,'0.1-0.8nm',NULL)",
                     [("2010-06-01 00:00", 2e-7, 2e-7), ("2010-06-01 02:00", 3e-6, 3e-6)])
    feats = se._rasgos_xray(conn, "2010-06-01 03:00")
    assert feats["xray_max"] == 5e-5                     # científico gana en la 00
    assert abs(feats["xray_mean"] - (1e-6 + 1e-6 + 3e-6) / 3) < 1e-15
    assert se._rasgos_xray(conn, "1990-01-01 00:00") == {}   # sin dato → ausente
