"""Tablas por modelo, vistas primero (2026-12-22)."""
import sqlite3

import pytest

from sentinel_omega.infrastructure.database import por_modelo as P
from sentinel_omega.infrastructure.database.vistas_seguras import crear_si_valida


def test_el_nombre_de_la_vista_se_valida():
    assert P.vista("firmas") == "view_firmas"
    assert P.vista("firmas", "padre") == "view_firmas_padre"
    with pytest.raises(ValueError):
        P.vista("firmas", "padre'; DROP TABLE x; --")
    with pytest.raises(ValueError):
        P.vista("TBL_JUEZ_AUDITORIA")


def test_una_base_nueva_no_tiene_vistas_rotas_y_se_puede_migrar(tmp_path):
    """Una vista rota tumba RENAME y DROP COLUMN en TODA la base."""
    from sentinel_omega.infrastructure.database.schema import init_database
    c = init_database(str(tmp_path / "n.db"))
    vistas = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='view'")]
    assert "view_firmas_padre" in vistas and "view_lag_anticipacion_bot" in vistas
    for v in vistas:
        c.execute(f"SELECT * FROM {v} LIMIT 0")
    c.execute("CREATE TABLE zz (a, b)")
    c.execute("ALTER TABLE zz DROP COLUMN b")
    c.execute("ALTER TABLE zz RENAME TO zz2")


def test_cada_bot_ve_solo_lo_suyo_y_la_suma_cuadra():
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE TBL_FIRMAS (firma_id INTEGER PRIMARY KEY, bot_name TEXT, x)")
    c.execute("CREATE TABLE tbl_firma_eventos (firma_id INTEGER, evento_ref TEXT)")
    c.executemany("INSERT INTO TBL_FIRMAS VALUES (?,?,?)",
                  [(1, "padre", 1), (2, "padre", 2), (3, "omega", 3)])
    c.executemany("INSERT INTO tbl_firma_eventos VALUES (?,?)", [(1, "a"), (3, "b"), (3, "c")])
    P.asegurar(c)
    assert c.execute("SELECT firma_id FROM view_firmas_padre ORDER BY 1").fetchall() == [(1,), (2,)]
    assert c.execute("SELECT count(*) FROM view_firmas").fetchone() == (3,)
    assert c.execute("SELECT evento_ref FROM view_firma_eventos_omega ORDER BY 1").fetchall() == [
        ("b",), ("c",)]
    assert c.execute("SELECT count(*) FROM view_firmas_alfa1").fetchone() == (0,)
    assert P.bots_sin_vista(c) == {}
    c.execute("INSERT INTO TBL_FIRMAS VALUES (9, 'nuevo_bot', 0)")
    assert P.bots_sin_vista(c) == {"firmas": ["nuevo_bot"]}


def test_sin_tabla_base_no_hay_vista_y_aparece_al_crearla():
    c = sqlite3.connect(":memory:")
    P.asegurar(c)
    assert c.execute("SELECT 1 FROM sqlite_master WHERE name='view_peso_sombra'").fetchone() is None
    from sentinel_omega.core.juez import castigo_azar
    c.execute(castigo_azar.SQL_TABLA)
    P.asegurar(c)
    assert c.execute("SELECT 1 FROM sqlite_master WHERE name='view_peso_sombra_padre'").fetchone()


def test_una_vista_rota_de_antes_se_quita():
    c = sqlite3.connect(":memory:")
    c.execute("CREATE VIEW v AS SELECT * FROM no_existe")
    assert crear_si_valida(c, "v", "CREATE VIEW IF NOT EXISTS v AS SELECT * FROM no_existe") is False
    assert c.execute("SELECT 1 FROM sqlite_master WHERE name='v'").fetchone() is None
    c.execute("CREATE TABLE t (a)")
    assert crear_si_valida(c, "v", "CREATE VIEW IF NOT EXISTS v AS SELECT * FROM t") is True


def test_los_creadores_al_vuelo_aseguran_sus_vistas(tmp_path):
    from sentinel_omega.core.firmas import bandas_lugar_memoria as blm
    c = sqlite3.connect(":memory:")
    blm.asegurar_tablas(c)
    assert c.execute("SELECT 1 FROM sqlite_master WHERE name='view_bandas_lugar_lectura_beta1'"
                     ).fetchone()


def test_el_juez_no_se_parte():
    """`TBL_JUEZ_AUDITORIA` es del Juez, no de un bot: se queda ENTERA y se lee
    por bot con vistas (decisión del Capitán, 2026-12-22)."""
    assert P.TABLAS["juez_auditoria"] == ("TBL_JUEZ_AUDITORIA", "bot_name")
    vistas = dict(P.ddl())
    assert vistas["view_juez_auditoria_padre"].endswith(
        "FROM TBL_JUEZ_AUDITORIA WHERE bot_name = 'padre'")
