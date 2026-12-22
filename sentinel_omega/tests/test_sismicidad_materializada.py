"""Sismicidad por hora y nodo: materializada desde el catálogo (ETL, 2026-12-22)."""
import sqlite3
from pathlib import Path

import pandas as pd
import pytest

from sentinel_omega.core import sismicidad as S

ESQUEMA = Path(S.__file__).resolve().parents[1] / "infrastructure" / "pipeline" / "schema_topologia_cascada.sql"


def _catalogo(c):
    c.executescript(ESQUEMA.read_text(encoding="utf-8"))


def _ev(c, uid, t, mag, nodo=1, tipo=None, dup=None):
    c.execute("INSERT INTO tbl_eventos_sismicos_fuente (usgs_id, time_utc, lat, lon, mag, "
              "id_nodo, topologia_version, event_type, duplicado_de) "
              "VALUES (?,?,0,0,?,?,'v',?,?)", (uid, t, mag, nodo, tipo, dup))


def _mat(c):
    return c.execute("SELECT * FROM mat_sismicidad_hora_nodo ORDER BY 1, 2").fetchall()


def test_se_materializa_del_catalogo_una_sola_vez():
    c = sqlite3.connect(":memory:")
    _catalogo(c)
    _ev(c, "a", "2020-01-01 10:15:00.000000", 5.0)
    _ev(c, "b", "2020-01-01 10:40:00.000000", 3.0)             # chico, misma hora
    _ev(c, "c", "2020-01-01 11:00:00.000000", 2.0)             # bajo el piso: no cuenta
    _ev(c, "d", "2020-01-01 12:00:00.000000", 6.0, tipo="explosion")
    _ev(c, "e", "2020-01-01 13:00:00.000000", 6.0, dup="a")    # repetido
    assert S.asegurar_tabla(c) == 1
    assert _mat(c) == [("2020-01-01 10:00", 1, 1, 1, 5.0)]
    # ya existe: no se rehace (lo vivo lo mantiene el refresco por bloque)
    _ev(c, "f", "2021-01-01 00:10:00.000000", 5.5)
    assert S.asegurar_tabla(c) == 0
    assert len(_mat(c)) == 1


def test_refresco_incremental_igual_a_reconstruccion():
    c = sqlite3.connect(":memory:")
    _catalogo(c)
    S.asegurar_tabla(c)
    _ev(c, "a", "2020-01-01 10:15:00.000000", 5.0)
    _ev(c, "b", "2020-01-01 10:40:00.000000", 4.6, nodo=2)
    for blk, nodo in [("2020-01-01 10:00", 1), ("2020-01-01 10:00", 2)]:
        S.refrescar_bloque(c, blk, nodo)
    incremental = _mat(c)
    S.reconstruir_todo(c)
    assert _mat(c) == incremental == [("2020-01-01 10:00", 1, 1, 0, 5.0),
                                       ("2020-01-01 10:00", 2, 1, 0, 4.6)]


def test_el_bloque_que_queda_sin_sismos_se_borra():
    c = sqlite3.connect(":memory:")
    _catalogo(c)
    S.asegurar_tabla(c)
    _ev(c, "a", "2020-01-01 10:15:00.000000", 5.0)
    S.refrescar_bloque(c, "2020-01-01 10:00", 1)
    c.execute("UPDATE tbl_eventos_sismicos_fuente SET duplicado_de='RETIRADO_USGS'")
    S.refrescar_bloque(c, "2020-01-01 10:00", 1)
    assert _mat(c) == []


def test_una_fila_en_ceros_o_sin_magnitud_truena():
    c = sqlite3.connect(":memory:")
    S.asegurar_tabla(c)
    with pytest.raises(sqlite3.IntegrityError):
        c.execute("INSERT INTO mat_sismicidad_hora_nodo VALUES ('2020-01-01 10:00', 1, 0, 0, 5.0)")
    with pytest.raises(sqlite3.IntegrityError):
        c.execute("INSERT INTO mat_sismicidad_hora_nodo (timestamp_blk, id_nodo, sismo_count, "
                  "chicos_count) VALUES ('2020-01-01 10:00', 1, 1, 0)")


def test_la_tabla_vieja_no_se_toca():
    c = sqlite3.connect(":memory:")
    _catalogo(c)
    c.execute("CREATE TABLE tbl_historico_sismico_raw (timestamp_blk TEXT, id_nodo INTEGER, "
              "sismo_count INTEGER, sismo_max_mag REAL, PRIMARY KEY (timestamp_blk, id_nodo))")
    c.execute("INSERT INTO tbl_historico_sismico_raw VALUES ('1999-01-01 00:00', 9, 4, 7.0)")
    _ev(c, "a", "2020-01-01 10:15:00.000000", 5.0)
    S.asegurar_columnas(c)
    S.refrescar_bloque(c, "2020-01-01 10:00", 1)
    assert c.execute("SELECT * FROM tbl_historico_sismico_raw").fetchall() == [
        ("1999-01-01 00:00", 9, 4, 7.0, None)]       # + chicos_count añadida, NULL
    assert _mat(c) == [("2020-01-01 10:00", 1, 1, 0, 5.0)]


def test_fila_de_csv_y_lo_que_no_trae_queda_null():
    from sentinel_omega.infrastructure.pipeline.usgs_catalogo import fila_de_csv
    f = fila_de_csv({"id": "us1", "time": pd.Timestamp("2010-05-01 03:04:05.5"),
                     "latitude": 10.0, "longitude": 20.0, "mag": 5.1, "depth": 80.0,
                     "type": "earthquake", "magType": "mww", "place": "x", "status": "reviewed"})
    assert f["usgs_id"] == "us1" and f["time_utc"] == "2010-05-01 03:04:05.500000"
    assert f["segmento"] == "profundo" and f["depth_km"] == 80.0
    assert f["sig"] is None and f["tsunami"] is None
    assert fila_de_csv({"id": "us2", "time": pd.Timestamp("2010-05-01"), "latitude": 1.0,
                        "longitude": 2.0, "mag": float("nan")}) is None
    # una celda vacía del CSV llega como NaN: en un texto sería la cadena "nan"
    g = fila_de_csv({"id": "us3", "time": pd.Timestamp("2010-05-01"), "latitude": 1.0,
                     "longitude": 2.0, "mag": 5.0, "magType": float("nan"),
                     "place": float("nan")})
    assert g["mag_type"] is None and g["place"] is None


def test_el_backcast_va_por_el_catalogo_y_no_cuenta_doble(tmp_path):
    from sentinel_omega.infrastructure.pipeline import backcast as bc
    conn = sqlite3.connect(tmp_path / "b.db")
    bc._init_backcast_tables(conn)
    df = pd.DataFrame({
        "time": pd.to_datetime(["2010-03-01 05:10", "2010-03-01 05:50", "2010-03-02 00:00"]),
        "mag": [5.0, 6.1, 5.5], "latitude": [35.0, 35.0, 35.0],
        "longitude": [139.0, 139.0, 139.0], "depth": [10.0, 10.0, 10.0],
        "type": ["earthquake", "earthquake", "explosion"],
        "id": ["us_a", "us_b", "us_c"], "magType": ["mw"] * 3,
        "place": ["Japón"] * 3, "status": ["reviewed"] * 3})
    vacio = pd.DataFrame()
    for _ in range(2):                                     # el año se repite
        bc.ejecutar_bloque_anual(conn, 2010, vacio, df, vacio, vacio)
        conn.commit()
    assert conn.execute("SELECT COUNT(*) FROM tbl_eventos_sismicos_fuente").fetchone()[0] == 3
    filas = conn.execute("SELECT timestamp_blk, sismo_count, chicos_count, sismo_max_mag "
                         "FROM mat_sismicidad_hora_nodo").fetchall()
    # 2 sismos en la hora (no 4), la explosión no cuenta
    assert filas == [("2010-03-01 05:00", 2, 0, 6.1)]
    assert conn.execute("SELECT COUNT(*) FROM tbl_historico_sismico_raw").fetchone()[0] == 0
