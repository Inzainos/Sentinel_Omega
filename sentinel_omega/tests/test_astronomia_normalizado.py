"""Astronomía normalizada (2026-12-22): LOD por día + Luna por hora + vista."""
import sqlite3
import sys
from pathlib import Path

import pandas as pd
import pytest

from sentinel_omega.infrastructure.database import astronomia

RAIZ = Path(__file__).resolve().parents[2]


def _vieja(c, filas):
    c.execute("CREATE TABLE tbl_astronomia_cinematica (timestamp_blk TEXT PRIMARY KEY, "
              "lod_ms REAL, fase_lunar_pct REAL, distancia_lunar_km REAL, es_sicigia INTEGER)")
    c.executemany("INSERT INTO tbl_astronomia_cinematica VALUES (?,?,?,?,?)", filas)


def test_migracion_lod_por_dia_y_vista_con_la_forma_de_siempre():
    c = sqlite3.connect(":memory:")
    filas = [
        ("2020-01-01 00:00", 1.5, 0.10, 380000.0, 0),
        ("2020-01-01 01:00", 1.5, 0.11, 380100.0, 0),
        ("2020-01-02 00:00", None, 0.14, 381000.0, 1),   # día sin LOD
        ("2020-01-03 00:00", 2.0, 0.18, 382000.0, 0),    # día ambiguo:
        ("2020-01-03 01:00", 2.1, 0.19, 382100.0, 0),    # dos LOD distintos
        ("2020-01-04 00:00", 1.7, None, None, None),      # marcador sin Luna
    ]
    _vieja(c, filas)
    n = astronomia.asegurar(c)
    assert n["fact_iers_lod_diario"] == 2      # el 01-04 sí tenía LOD medido
    assert n["dias_lod_ambiguos"] == 1
    assert n["calc_luna_hora"] == 5
    assert n["horas_sin_luna"] == 1
    # el ambiguo (01-03) no se copia; el del marcador sin Luna (01-04) sí:
    # es una medición del IERS, aunque esa hora no tenga Luna
    assert c.execute("SELECT fecha, lod_ms FROM fact_iers_lod_diario ORDER BY 1").fetchall() == [
        ("2020-01-01", 1.5), ("2020-01-04", 1.7)]
    vista = c.execute("SELECT * FROM view_astronomia_cinematica ORDER BY 1").fetchall()
    assert vista == [
        ("2020-01-01 00:00", 1.5, 0.10, 380000.0, 0),
        ("2020-01-01 01:00", 1.5, 0.11, 380100.0, 0),
        ("2020-01-02 00:00", None, 0.14, 381000.0, 1),
        # el ambiguo no se inventa: NULL, y queda contado
        ("2020-01-03 00:00", None, 0.18, 382000.0, 0),
        ("2020-01-03 01:00", None, 0.19, 382100.0, 0),
    ]
    assert {r[0] for r in c.execute("SELECT metodo FROM calc_luna_hora")} == {
        astronomia.METODO_LUNA}


def test_asegurar_es_idempotente_y_no_recopia():
    c = sqlite3.connect(":memory:")
    _vieja(c, [("2020-01-01 00:00", 1.5, 0.1, 380000.0, 0)])
    astronomia.asegurar(c)
    c.execute("INSERT INTO tbl_astronomia_cinematica VALUES ('2020-01-01 01:00', 1.5, 0.2, 1.0, 0)")
    assert astronomia.asegurar(c) == {}
    assert c.execute("SELECT count(*) FROM calc_luna_hora").fetchone()[0] == 1


def test_guardar_no_reescribe_y_descarta_nan():
    c = sqlite3.connect(":memory:")
    astronomia.asegurar(c)
    assert astronomia.guardar_lod(c, {"2020-01-01": 1.0, "2020-01-02": float("nan")}) == 1
    assert astronomia.guardar_lod(c, {"2020-01-01": 9.0}) == 0
    assert astronomia.guardar_luna(c, [(0.5, 1, 380000.0, "2020-01-01 00:00")]) == 1
    assert astronomia.guardar_luna(c, [(0.9, 0, 1.0, "2020-01-01 00:00")]) == 0
    assert c.execute("SELECT * FROM view_astronomia_cinematica").fetchall() == [
        ("2020-01-01 00:00", 1.0, 0.5, 380000.0, 1)]
    with pytest.raises(sqlite3.IntegrityError):
        astronomia.guardar_luna(c, [(0.5, 2, 380000.0, "2020-01-01 01:00")])


def test_init_database_y_backcast_crean_la_vista(tmp_path):
    from sentinel_omega.infrastructure.database.schema import init_database
    from sentinel_omega.infrastructure.pipeline.backcast import _init_backcast_tables
    conn = init_database(str(tmp_path / "s.db"))
    nombres = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
    assert {"fact_iers_lod_diario", "calc_luna_hora", "view_astronomia_cinematica"} <= nombres
    conn.close()
    c = sqlite3.connect(tmp_path / "b.db")
    _init_backcast_tables(c)
    assert c.execute("SELECT 1 FROM sqlite_master WHERE name='view_astronomia_cinematica'"
                     ).fetchone()


def _script(nombre):
    import importlib.util
    spec = importlib.util.spec_from_file_location(nombre, RAIZ / "scripts" / f"{nombre}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_backfill_astronomia_solo_horas_del_clima_sin_luna(tmp_path):
    from sentinel_omega.infrastructure.database import clima_espacial
    ruta = tmp_path / "x.db"
    c = sqlite3.connect(ruta)
    clima_espacial.asegurar(c)
    astronomia.asegurar(c)
    for h in ("2020-01-01 00:00", "2020-01-01 01:00", "2020-01-01 02:00"):
        c.execute("INSERT INTO fact_clima_legado (timestamp_blk, bz_promedio) VALUES (?, -1)", (h,))
    astronomia.guardar_luna(c, [(0.99, 0, 1.0, "2020-01-01 00:00")])
    c.commit()
    c.close()
    m = _script("db_backfill_astronomia")
    assert m.main(["--db", str(ruta), "--dry-run"]) == 0
    c = sqlite3.connect(ruta)
    assert c.execute("SELECT count(*) FROM calc_luna_hora").fetchone()[0] == 1
    c.close()
    assert m.main(["--db", str(ruta)]) == 0
    c = sqlite3.connect(ruta)
    filas = c.execute("SELECT timestamp_blk, fase_lunar_pct, distancia_lunar_km "
                      "FROM calc_luna_hora ORDER BY 1").fetchall()
    assert [f[0] for f in filas] == ["2020-01-01 00:00", "2020-01-01 01:00", "2020-01-01 02:00"]
    assert filas[0][1:] == (0.99, 1.0)                 # la calculada no se reescribe
    assert all(0 <= f[1] < 1 and 356000 < f[2] < 407000 for f in filas[1:])


def test_backfill_lod_escribe_por_dia(tmp_path, monkeypatch):
    import sentinel_omega.infrastructure.api.geophysical as geo
    df = pd.DataFrame({"date": pd.to_datetime(["2020-01-01", "2020-01-02"]),
                       "lod_ms": [1.25, float("nan")]})
    monkeypatch.setattr(geo, "fetch_lod_series", lambda **k: df)
    ruta = tmp_path / "l.db"
    m = _script("db_backfill_lod")
    assert m.main(["--db", str(ruta), "--dry-run"]) == 0
    c = sqlite3.connect(ruta)
    assert not c.execute("SELECT 1 FROM sqlite_master WHERE name='fact_iers_lod_diario'").fetchone()
    c.close()
    assert m.main(["--db", str(ruta)]) == 0
    c = sqlite3.connect(ruta)
    assert c.execute("SELECT fecha, lod_ms FROM fact_iers_lod_diario").fetchall() == [
        ("2020-01-01", 1.25)]
    monkeypatch.setattr(geo, "fetch_lod_series", lambda **k: None)
    assert m.main(["--db", str(ruta)]) == 1             # IERS caído: aborta, no inventa
