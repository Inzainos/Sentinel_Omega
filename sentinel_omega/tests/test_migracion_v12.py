"""Esquema v12 (2026-12-22, GO del Capitán): la normalización migra sola y atómica."""
import sqlite3

import pytest

from sentinel_omega.infrastructure.database import schema as S


def _version(ruta):
    c = sqlite3.connect(ruta)
    v = c.execute("SELECT MAX(version) FROM TBL_SCHEMA_VERSION").fetchone()[0]
    c.close()
    return v


def _existe(ruta, nombre):
    c = sqlite3.connect(ruta)
    r = c.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (nombre,)).fetchone()
    c.close()
    return r is not None


def test_version_12_y_atajo_despues(tmp_path):
    ruta = str(tmp_path / "a.db")
    assert S.SCHEMA_VERSION == 12
    S.init_database(ruta).close()
    assert _version(ruta) == 12
    assert _existe(ruta, "v_out_vara_viva") and _existe(ruta, "view_firmas_padre")


def test_una_base_en_v11_migra_sola(tmp_path):
    ruta = str(tmp_path / "b.db")
    S.init_database(ruta).close()
    c = sqlite3.connect(ruta)            # simula la base viva: v11, sin lo normalizado
    c.execute("DELETE FROM TBL_SCHEMA_VERSION")
    c.execute("INSERT INTO TBL_SCHEMA_VERSION (version) VALUES (11)")
    c.execute("DROP VIEW v_out_vara_viva")
    c.commit(); c.close()
    S.init_database(ruta).close()        # sin hacer nada más
    assert _version(ruta) == 12 and _existe(ruta, "v_out_vara_viva")


def test_si_falla_se_deshace_todo_y_se_reintenta(tmp_path, monkeypatch):
    ruta = str(tmp_path / "c.db")
    from sentinel_omega.infrastructure import etl

    def revienta(conn):
        raise RuntimeError("falla simulada a mitad de la migración")

    monkeypatch.setattr(etl, "asegurar", revienta)
    with pytest.raises(RuntimeError):
        S.init_database(ruta)
    # nada a medias: ni las tablas nuevas ni la versión
    assert not _existe(ruta, "fact_clima_legado")
    assert not _existe(ruta, "calc_luna_hora")
    assert _version(ruta) is None
    monkeypatch.undo()
    S.init_database(ruta).close()        # el siguiente arranque lo completa
    assert _version(ruta) == 12 and _existe(ruta, "fact_clima_legado")


def test_los_indices_duplicados_del_juez_no_vuelven(tmp_path):
    ruta = str(tmp_path / "d.db")
    S.init_database(ruta).close()
    c = sqlite3.connect(ruta)
    idx = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='index' "
                                   "AND tbl_name='TBL_JUEZ_AUDITORIA'")}
    assert "idx_juez_ts" not in idx and "idx_juez_bot" not in idx
    assert {"idx_juez_ts_bot", "idx_juez_bot_id"} <= idx
