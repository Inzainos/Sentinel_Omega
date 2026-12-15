"""Extensión diaria de tbl_astronomia_cinematica (hallazgo 2026-12-14)."""
import sqlite3
from datetime import datetime

from sentinel_omega.core.astronomia_extension import extender_astronomia

ESQUEMA = """CREATE TABLE tbl_astronomia_cinematica (
    timestamp_blk TEXT PRIMARY KEY, lod_ms REAL DEFAULT 0.0,
    fase_lunar_pct REAL DEFAULT 0.0, distancia_lunar_km REAL DEFAULT 384400.0,
    es_sicigia INTEGER DEFAULT 0)"""


def _db(tmp_path):
    p = tmp_path / "a.db"
    c = sqlite3.connect(p)
    c.execute(ESQUEMA)
    c.execute("INSERT INTO tbl_astronomia_cinematica VALUES ('2026-12-01 00:00', 0.5, 0.3, 380000, 0)")
    c.commit(); c.close()
    return str(p)


def _filas(p):
    c = sqlite3.connect(p)
    r = c.execute("SELECT * FROM tbl_astronomia_cinematica ORDER BY 1").fetchall()
    c.close()
    return r


def test_extiende_hasta_ahora_con_valores_calculados(tmp_path):
    p = _db(tmp_path)
    st = extender_astronomia(p, ahora=datetime(2026, 12, 2, 0, 0),
                             fuente_lod=lambda: {"2026-12-01": 1.1})
    assert st["insertadas"] == 24
    filas = _filas(p)
    assert len(filas) == 25 and filas[-1][0] == "2026-12-02 00:00"
    nuevas = filas[1:]
    # fase/distancia calculadas, nunca el DEFAULT benigno
    assert all(f[2] is not None and 0 <= f[2] < 1 for f in nuevas)
    assert all(f[3] is not None and 356000 < f[3] < 407000 for f in nuevas)
    assert all(f[3] != 384400.0 for f in nuevas)
    # la fila previa no se toca
    assert filas[0] == ("2026-12-01 00:00", 0.5, 0.3, 380000.0, 0)


def test_lod_solo_medido_y_sin_dato_queda_null(tmp_path):
    p = _db(tmp_path)
    st = extender_astronomia(p, ahora=datetime(2026, 12, 2, 0, 0),
                             fuente_lod=lambda: {"2026-12-01": 1.1})
    filas = {f[0]: f for f in _filas(p)}
    assert filas["2026-12-01 05:00"][1] == 1.1
    assert filas["2026-12-02 00:00"][1] is None  # día sin medición IERS
    assert st["lod_pendiente"] == 1


def test_iers_caido_no_inventa_lod(tmp_path):
    p = _db(tmp_path)

    def caida():
        raise ConnectionError("x")

    extender_astronomia(p, ahora=datetime(2026, 12, 1, 3, 0), fuente_lod=caida)
    assert all(f[1] is None for f in _filas(p)[1:])


def test_dry_run_no_escribe(tmp_path):
    p = _db(tmp_path)
    st = extender_astronomia(p, dry_run=True, ahora=datetime(2026, 12, 2, 0, 0),
                             fuente_lod=lambda: {})
    assert st["insertadas"] == 24 and len(_filas(p)) == 1
