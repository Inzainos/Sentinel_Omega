"""H06-3 hermano (2026-12-14): el volcado vivo → histórico de tbl_delta_cross
debe conservar trends_stress y spy_close (antes se perdían a las 24 h)."""
import sqlite3

from sentinel_omega.infrastructure.pipeline import mantenimiento as m

HIST_VIEJO = """CREATE TABLE tbl_delta_cross_historico (
    timestamp_blk TEXT PRIMARY KEY, cross_coupling REAL, geomagnetic_coupling REAL,
    schumann_coupling REAL, sentiment_coupling REAL, composite_score REAL,
    regime_label TEXT, confidence REAL, data_completeness REAL, geo_kp_max_3d REAL,
    geo_storm_active INTEGER, geo_schumann_deviation REAL,
    archivada_at TEXT DEFAULT (datetime('now')))"""


def _db(tmp_path, con_extras=True):
    p = tmp_path / "t.db"
    c = sqlite3.connect(p)
    extra = ", trends_stress REAL, spy_close REAL" if con_extras else ""
    c.execute("CREATE TABLE tbl_delta_cross (timestamp_blk TEXT PRIMARY KEY, cross_coupling REAL,"
              " geomagnetic_coupling REAL, schumann_coupling REAL, sentiment_coupling REAL,"
              " composite_score REAL, regime_label TEXT, confidence REAL, data_completeness REAL,"
              " geo_kp_max_3d REAL, geo_storm_active INTEGER, geo_schumann_deviation REAL" + extra + ")")
    c.execute(HIST_VIEJO)  # histórico previo a la migración (12 columnas)
    vals = ["2000-01-01 00:00:00", .3, .1, .2, .88, .56, "EQ", .5, 1.0, 3.0, 0, None]
    if con_extras:
        vals += [0.42, 601.5]
    c.execute(f"INSERT INTO tbl_delta_cross VALUES ({','.join('?' * len(vals))})", vals)
    for t in ("tbl_schumann_vivo", "tbl_cobertura_satelital"):
        pass
    c.commit(); c.close()
    return str(p)


def _volcar(db):
    m.volcar_telemetria_viva(db, horas_retencion=24, run_cascada=False)
    c = sqlite3.connect(db)
    cols = {r[1] for r in c.execute("PRAGMA table_info(tbl_delta_cross_historico)")}
    fila = c.execute("SELECT * FROM tbl_delta_cross_historico").fetchone()
    nombres = [d[0] for d in c.execute("SELECT * FROM tbl_delta_cross_historico").description]
    vivas = c.execute("SELECT COUNT(*) FROM tbl_delta_cross").fetchone()[0]
    c.close()
    return cols, dict(zip(nombres, fila)) if fila else None, vivas


def test_volcado_conserva_trends_y_spy(tmp_path):
    cols, fila, vivas = _volcar(_db(tmp_path))
    assert {"trends_stress", "spy_close"} <= cols
    assert fila["trends_stress"] == 0.42 and fila["spy_close"] == 601.5
    assert fila["sentiment_coupling"] == 0.88
    assert vivas == 0


def test_db_sin_h06_3_sigue_volcando(tmp_path):
    cols, fila, vivas = _volcar(_db(tmp_path, con_extras=False))
    assert fila is not None and fila["trends_stress"] is None and fila["spy_close"] is None
    assert vivas == 0
