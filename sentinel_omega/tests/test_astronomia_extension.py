"""Extensión diaria de la astronomía (hallazgo 2026-12-14).

Normalizada el 2026-12-22: la Luna va a `calc_luna_hora`, el LOD a
`fact_iers_lod_diario` y se lee en `view_astronomia_cinematica`. La semilla
va en la tabla vieja para ejercitar también la copia de la historia."""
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
    c.execute("INSERT INTO tbl_astronomia_cinematica VALUES ('2026-12-01 00:00', NULL, 0.3, 380000, 0)")
    c.commit(); c.close()
    return str(p)


def _filas(p):
    """Lo que leen los consumidores: la vista (o la tabla vieja si aún no
    se migró, como tras un --dry-run)."""
    c = sqlite3.connect(p)
    hay_vista = c.execute("SELECT 1 FROM sqlite_master WHERE name="
                          "'view_astronomia_cinematica'").fetchone()
    tabla = "view_astronomia_cinematica" if hay_vista else "tbl_astronomia_cinematica"
    r = c.execute(f"SELECT timestamp_blk, lod_ms, fase_lunar_pct, distancia_lunar_km, "
                  f"es_sicigia FROM {tabla} ORDER BY 1").fetchall()
    c.close()
    return r


def _vieja(p):
    c = sqlite3.connect(p)
    n = c.execute("SELECT count(*) FROM tbl_astronomia_cinematica").fetchone()[0]
    c.close()
    return n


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
    assert filas[0] == ("2026-12-01 00:00", 1.1, 0.3, 380000.0, 0)  # LOD del día, unido por la vista
    # la tabla vieja ya no recibe filas (forward-only: no se borra)
    assert _vieja(p) == 1


def test_lod_solo_medido_y_sin_dato_queda_null(tmp_path):
    p = _db(tmp_path)
    st = extender_astronomia(p, ahora=datetime(2026, 12, 2, 0, 0),
                             fuente_lod=lambda: {"2026-12-01": 1.1})
    filas = {f[0]: f for f in _filas(p)}
    assert filas["2026-12-01 05:00"][1] == 1.1
    # un día, una medición: la vista lo une a las 24 horas
    c = sqlite3.connect(p)
    assert c.execute("SELECT fecha, lod_ms FROM fact_iers_lod_diario").fetchall() == [
        ("2026-12-01", 1.1)]
    c.close()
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


def test_lod_medido_no_se_reescribe(tmp_path):
    p = _db(tmp_path)
    extender_astronomia(p, ahora=datetime(2026, 12, 1, 3, 0),
                        fuente_lod=lambda: {"2026-12-01": 1.1})
    st = extender_astronomia(p, ahora=datetime(2026, 12, 1, 3, 0),
                             fuente_lod=lambda: {"2026-12-01": 9.9})
    assert st["insertadas"] == 0 and st["lod"] == 0
    assert {f[1] for f in _filas(p)} == {1.1}


def test_sin_tablas_se_omite(tmp_path):
    p = str(tmp_path / "v.db")
    sqlite3.connect(p).close()
    st = extender_astronomia(p, ahora=datetime(2026, 12, 2, 0, 0), fuente_lod=lambda: {})
    assert st.get("omitido") == "sin tabla"
