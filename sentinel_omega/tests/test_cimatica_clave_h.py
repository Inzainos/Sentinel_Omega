"""Migración de las tablas cimáticas al índice por clave_h (2026-12-17).

La clave entera vivía otra vez en los índices únicos (2.8 GB medidos). La
migración tiene que conservar cada fila, cada patron_id y el contador del
AUTOINCREMENT, y la búsqueda nueva tiene que encontrar lo mismo que la vieja.
"""
import json
import sqlite3

import pytest

from sentinel_omega.core.firmas import biblioteca_cimatica as bc
from sentinel_omega.core.firmas import cimatica

VIEJA_PATRONES = (
    "CREATE TABLE tbl_cimatica_patrones (patron_id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "clave TEXT NOT NULL, ambito TEXT NOT NULL DEFAULT 'general' "
    "CHECK(ambito IN ('general','nodo')), id_nodo INTEGER, event_class TEXT, "
    "telemetria_json TEXT NOT NULL DEFAULT '{}', frecuencia INTEGER NOT NULL DEFAULT 1, "
    "primera_vez TEXT DEFAULT (datetime('now')), ultima_vez TEXT DEFAULT (datetime('now')), "
    "frec_entrenada INTEGER, UNIQUE(clave, ambito, id_nodo))")
VIEJA_BIB = (
    "CREATE TABLE tbl_cimatica_biblioteca (id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "clave_figura TEXT, event_class TEXT, n_eventos INTEGER DEFAULT 0, figura_json TEXT, "
    "factores_json TEXT, updated_at TEXT DEFAULT (datetime('now')))")


@pytest.fixture
def vieja(tmp_path):
    ruta = str(tmp_path / "v.db")
    c = sqlite3.connect(ruta, isolation_level=None)
    c.execute(VIEJA_PATRONES)
    c.execute("CREATE INDEX idx_cimatica_frecuencia ON tbl_cimatica_patrones(frecuencia DESC)")
    c.execute(VIEJA_BIB)
    c.execute("CREATE UNIQUE INDEX idx_cimatica_bib_clave_clase "
              "ON tbl_cimatica_biblioteca(clave_figura, event_class)")
    for i in range(1, 41):
        c.execute("INSERT INTO tbl_cimatica_patrones (patron_id, clave, ambito, id_nodo, "
                  "event_class, frecuencia, frec_entrenada) VALUES (?,?,?,?,?,?,?)",
                  (i * 3, f"kp:{i}|bz:{i % 4}", "nodo" if i % 2 else "general",
                   i % 5 if i % 2 else None, "SISMO_M6" if i % 7 == 0 else None, i, i % 3))
        c.execute("INSERT INTO tbl_cimatica_biblioteca (clave_figura, event_class, n_eventos) "
                  "VALUES (?,?,?)", (f"kp:{i}|bz:{i % 4}", "SISMO_M5", i))
    # Patrones podados al final: el contador va por delante del máximo vivo.
    c.execute("INSERT INTO tbl_cimatica_patrones (patron_id, clave) VALUES (500, 'podado')")
    c.execute("DELETE FROM tbl_cimatica_patrones WHERE patron_id = 500")
    yield c
    c.close()


def _filas(c):
    return c.execute("SELECT patron_id, clave, ambito, id_nodo, event_class, frecuencia, "
                     "frec_entrenada FROM tbl_cimatica_patrones ORDER BY patron_id").fetchall()


def test_la_migracion_conserva_todo_y_el_contador(vieja):
    antes = _filas(vieja)
    bib_antes = vieja.execute("SELECT id, clave_figura, event_class, n_eventos "
                              "FROM tbl_cimatica_biblioteca ORDER BY id").fetchall()
    assert cimatica.migrar_clave_h(vieja) == 40
    assert bc.migrar_clave_h(vieja) == 40
    assert _filas(vieja) == antes
    assert vieja.execute("SELECT id, clave_figura, event_class, n_eventos "
                         "FROM tbl_cimatica_biblioteca ORDER BY id").fetchall() == bib_antes
    for clave, h in vieja.execute("SELECT clave, clave_h FROM tbl_cimatica_patrones"):
        assert h == cimatica.clave_hash(clave)
    nuevo = vieja.execute("INSERT INTO tbl_cimatica_patrones (clave, clave_h) "
                          "VALUES ('n', 1)").lastrowid
    assert nuevo == 501
    sql = " ".join(r[0] or "" for r in vieja.execute(
        "SELECT sql FROM sqlite_master WHERE tbl_name LIKE 'tbl_cimatica_%'"))
    assert "UNIQUE(clave" not in sql and "(clave_figura, event_class)" not in sql
    # Idempotente.
    assert cimatica.migrar_clave_h(vieja) == 0 and bc.migrar_clave_h(vieja) == 0


def test_tras_migrar_el_registro_encuentra_el_patron_viejo(vieja):
    cimatica.migrar_clave_h(vieja)
    feats = {"kp": 1.0}
    clave = cimatica.clave_patron(feats)
    vieja.execute("INSERT INTO tbl_cimatica_patrones (clave, clave_h, ambito, id_nodo, "
                  "frecuencia, telemetria_json) VALUES (?,?,?,?,?,?)",
                  (clave, cimatica.clave_hash(clave), "nodo", 9, 4, json.dumps(feats)))
    pid, nuevo, frec = cimatica.registrar_snapshot(vieja, feats, id_nodo=9, silencioso=True)
    assert not nuevo and frec == 5
    # Mismo número, clave distinta (una colisión, ~1e-8): no se suma al patrón
    # ajeno, porque la búsqueda compara la clave, y el índice rechaza el alta
    # a la vista en vez de crear un duplicado.
    vieja.execute("UPDATE tbl_cimatica_patrones SET clave = 'otra' WHERE patron_id = ?", (pid,))
    with pytest.raises(sqlite3.IntegrityError):
        cimatica.registrar_snapshot(vieja, feats, id_nodo=9, silencioso=True)
    assert vieja.execute("SELECT frecuencia FROM tbl_cimatica_patrones WHERE patron_id = ?",
                         (pid,)).fetchone()[0] == 5


def test_el_upsert_de_la_biblioteca_suma_por_clave_h(vieja):
    bc.migrar_clave_h(vieja)
    clave = "kp:7|bz:3"
    for _ in range(2):
        vieja.execute(
            "INSERT INTO tbl_cimatica_biblioteca (clave_figura, clave_h, event_class, "
            "n_eventos, figura_json) VALUES (?, ?, 'SISMO_M5', 1, '{}') "
            "ON CONFLICT(clave_h, event_class) DO UPDATE SET n_eventos = n_eventos + 1",
            (clave, cimatica.clave_hash(clave)))
    assert vieja.execute("SELECT COUNT(*), MAX(n_eventos) FROM tbl_cimatica_biblioteca "
                         "WHERE clave_figura = ?", (clave,)).fetchone() == (1, 9)


def test_sin_migrar_falla_a_la_vista(vieja):
    with pytest.raises(RuntimeError, match="migrar_cimatica_clave_h"):
        cimatica.registrar_snapshot(vieja, {"kp": 1.0}, silencioso=True)
    with pytest.raises(RuntimeError, match="migrar_cimatica_clave_h"):
        bc.ensure_biblioteca(vieja)


def test_una_copia_incompleta_deja_la_tabla_vieja(vieja, monkeypatch):
    antes = _filas(vieja)
    real = cimatica.clave_hash
    llamadas = {"n": 0}

    def falla(clave):
        llamadas["n"] += 1
        if llamadas["n"] == 20:
            raise ValueError("corte a la mitad")
        return real(clave)
    monkeypatch.setattr(cimatica, "clave_hash", falla)
    with pytest.raises(Exception):
        cimatica.migrar_clave_h(vieja)
    assert _filas(vieja) == antes
    assert "clave_h" not in {r[1] for r in vieja.execute(
        "PRAGMA table_info(tbl_cimatica_patrones)")}
