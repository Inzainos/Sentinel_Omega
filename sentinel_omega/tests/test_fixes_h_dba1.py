"""Fix H-DBA1 (opción A) — `_persist_delta` por la MISMA conexión del ciclo.

Causa (reporte del DBA `HALLAZGO_H_DBA1_LOCK_2026-11-13.md`, revisión PASA
de la Vigía): el launcher corre el ciclo dentro de
`with SentinelRepository.defer_commit()` (launcher.py:620, Turno 2) y el
primer write LOCF de alfa1 toma el lock RESERVED antes del paso delta;
`_persist_delta` abría una SEGUNDA conexión (120 s) a mitad de la
transacción y chocaba siempre — journal 21:50:46 -> fallo 21:52:46
(+120 s exactos) -> "Ciclo persistido OK" 21:52:47 (+1 s). El fix de
120 s no podía funcionar: el lock se libera al FINAL del ciclo y el
intento cae a mitad. La cura es no abrir una segunda conexión.

El parche: si el pipeline tiene el repo enlazado (`_bind_locf`) y su
conexión apunta al mismo archivo que la DB derivada, `_persist_delta`
escribe por ESA conexión (sin commit ni close aquí: commitea
defer_commit al salir del bloque; fuera del bloque, repo._commit()
hace el commit, igual que save_locf). Sin repo se abre conexion_de_lote
como antes. En la ruta del ciclo se saltan ensure_schema/log_fetch
porque commitean (executescript commitea implícito + commit explícito)
y partirían la transacción a mitad de ciclo; el esquema se verifica
sin escribir y el log de fetch se inserta directo, sin commit.

Las pruebas se anclan a funciones y columnas (regla 12), no a literales
del código fuente. La prueba clave es de VISIBILIDAD: lo escrito por la
conexión del repo NO se ve desde otra conexión hasta que el repo
commitea — eso es exactamente "sin commit a mitad de ciclo" y es lo
que el lock impedía antes (el segundo escritor ni siquiera llegaba a
escribir). NUNCA se corre contra la DB viva: el fixture falsea
`__file__` a un tmp (patrón de test_fixes_f_delta.py).
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

import pytest

from sentinel_omega.infrastructure.pipeline.data_pipeline import GeodynamicPipeline


DDL_PSIQUE_COMPLETA = (
    "CREATE TABLE tbl_psique_financiera ("
    " timestamp_blk TEXT PRIMARY KEY,"
    " btc_precio_usd REAL,"
    " volatilidad_24h REAL DEFAULT 0.0,"
    " vix REAL, fear_greed REAL, yield_spread REAL,"
    " btc_dominance REAL, fetch_flags TEXT)"
)

DDL_DELTA_CROSS = (
    "CREATE TABLE tbl_delta_cross ("
    " timestamp_blk TEXT PRIMARY KEY,"
    " cross_coupling REAL, geomagnetic_coupling REAL, schumann_coupling REAL,"
    " sentiment_coupling REAL, composite_score REAL, regime_label TEXT,"
    " confidence REAL, data_completeness REAL, geo_kp_max_3d REAL,"
    " geo_storm_active INTEGER, geo_schumann_deviation REAL)"
)

DDL_FETCH_LOG = (
    "CREATE TABLE tbl_delta_fetch_log ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT,"
    " fetched_at TEXT NOT NULL DEFAULT (datetime('now')),"
    " source TEXT NOT NULL, ok INTEGER NOT NULL DEFAULT 0,"
    " n_rows INTEGER NOT NULL DEFAULT 0, error TEXT)"
)

DDL_VERSION = "CREATE TABLE TBL_SCHEMA_VERSION (version INTEGER)"


def _resultado_delta(**cambios):
    """Un resultado de ciclo con todo medido; `cambios` lo recorta."""
    base = {
        "sources_ok": ["fgi", "vix", "yield_spread", "btc_dominance"],
        "fetch_failures": [],
        "fear_greed": 20.0,
        "vix": 18.5,
        "yield_spread": 0.96,
        "btc_dominance": 0.60,
        "btc_precio_usd": 99000.0,
        "btc_vol_24h": 3.03,
        "delta_data_completeness": 0.8,
        "cross_coupling": 0.10,
        "geo_coupling": 0.05,
        "schumann_coupling": 0.02,
        "delta_composite_score": 0.5,
        "delta_regime_label": "EQUILIBRIUM",
        "delta_confidence": 0.6,
        "geo_kp_max_3d": 4.0,
        "geo_storm_active": 0,
        "geo_schumann_deviation": None,
    }
    base.update(cambios)
    return base


def _hora_actual_utc():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:00:00")


@pytest.fixture
def db_falsa(tmp_path, monkeypatch):
    """DB temporal en un árbol falso: `_persist_delta` deriva la ruta de
    `__file__` (parents[2]/data/SENTINEL_OMEGA_PRO.db), así que se le da
    un `__file__` falso apuntando al tmp. La DB real no se toca.
    El esquema ya está completo (como lo deja init_database en vivo):
    la ruta del ciclo NO corre ensure_schema, así que el fixture la
    crea entera. La versión 99 ataja init_database por el corto-circuito
    (sin DDL pesado) cuando se construye el repo real."""
    import sentinel_omega.infrastructure.pipeline.data_pipeline as dp

    raiz = tmp_path / "sentinel_omega"
    (raiz / "infrastructure" / "pipeline").mkdir(parents=True)
    (raiz / "data").mkdir(parents=True)
    falso_py = raiz / "infrastructure" / "pipeline" / "data_pipeline.py"
    falso_py.write_text("# falso para el test\n")
    db = raiz / "data" / "SENTINEL_OMEGA_PRO.db"
    db.write_bytes(b"")  # tiene que existir o _persist_delta retorna antes
    conn = sqlite3.connect(str(db))
    conn.execute(DDL_PSIQUE_COMPLETA)
    conn.execute(DDL_DELTA_CROSS)
    conn.execute(DDL_FETCH_LOG)
    conn.execute(DDL_VERSION)
    conn.execute("INSERT INTO TBL_SCHEMA_VERSION (version) VALUES (99)")
    # Psique normalizada (2026-12-22): en vivo las tablas por API ya existen
    # (las crea la migración del despliegue), así que el fixture también.
    from sentinel_omega.infrastructure.database import finanzas
    finanzas.asegurar(conn)
    conn.commit()
    conn.close()
    monkeypatch.setattr(dp, "__file__", str(falso_py))
    return str(db)


def _repo_enlazado(pipe, db):
    """El repo real contra la DB falsa, enlazado como lo hace _bind_locf
    en el ciclo (bind_repository del patch LOCF si está activo; si no,
    asignación directa del atributo que lee _persist_delta)."""
    from sentinel_omega.infrastructure.database.repository import SentinelRepository

    repo = SentinelRepository(str(db))
    bind = getattr(pipe, "bind_repository", None)
    if bind is not None:
        bind(repo)
    else:
        pipe._repo = repo
    return repo


def _nueva_conexion(db):
    return sqlite3.connect(str(db))


# ─── H-DBA1: la ruta del ciclo escribe por la conexión del repo ─────────────

def test_persist_delta_repo_escribe_y_difiere_el_commit(db_falsa):
    """Con el repo enlazado, la fila se escribe por SU conexión: se ve
    por el repo al momento, pero desde otra conexión NO se ve hasta que
    el ciclo commitea — eso es "sin commit a mitad de ciclo". El test
    reproduce el ciclo: el persist corre dentro de defer_commit (Turno 2);
    fuera del bloque, repo._commit() commitearía al momento (igual que
    save_locf), así que la invisibilidad solo se mide dentro del bloque.
    Antes del parche la segunda conexión ni escribía (120 s de espera y
    fallo); aquí el test de control (sin parche) falla porque la fila YA
    es visible desde fuera antes del commit."""
    from sentinel_omega.infrastructure.database.repository import SentinelRepository

    pipe = GeodynamicPipeline()
    repo = _repo_enlazado(pipe, db_falsa)
    # Como en el ciclo: el persist corre dentro de defer_commit (Turno 2).
    with SentinelRepository.defer_commit():
        pipe._persist_delta(_resultado_delta())
        # visible por la conexión del repo (misma transacción)
        fila_repo = repo._conn.execute(
            "SELECT btc_precio_usd, fear_greed FROM view_psique_financiera"
        ).fetchone()
        assert fila_repo == (99000.0, 20.0)
        # invisible desde fuera hasta el commit del ciclo
        fuera = _nueva_conexion(db_falsa)
        assert fuera.execute("SELECT COUNT(*) FROM view_psique_financiera").fetchone()[0] == 0
        assert fuera.execute("SELECT COUNT(*) FROM tbl_delta_cross").fetchone()[0] == 0
        assert fuera.execute("SELECT COUNT(*) FROM tbl_delta_fetch_log").fetchone()[0] == 0
        fuera.close()
    # al salir del bloque, commit_all commitea: ya visible
    fuera = _nueva_conexion(db_falsa)
    assert fuera.execute("SELECT COUNT(*) FROM view_psique_financiera").fetchone()[0] == 1
    assert fuera.execute("SELECT COUNT(*) FROM tbl_delta_cross").fetchone()[0] == 1
    # el log de fetch también se escribió (4 fuentes ok), sin commit propio
    assert fuera.execute("SELECT COUNT(*) FROM tbl_delta_fetch_log").fetchone()[0] == 4
    assert fuera.execute(
        "SELECT COUNT(*) FROM tbl_delta_fetch_log WHERE ok = 1"
    ).fetchone()[0] == 4
    fuera.close()


def test_persist_delta_repo_no_cierra_la_conexion(db_falsa):
    """La conexión del repo sigue viva después del persist (la usa el
    resto del ciclo): un segundo persist funciona y el commit final
    persiste ambas escrituras (mismo bloque-hora: INSERT OR REPLACE)."""
    pipe = GeodynamicPipeline()
    repo = _repo_enlazado(pipe, db_falsa)
    pipe._persist_delta(_resultado_delta(fear_greed=20.0))
    # la conexión no se cerró: sigue ejecutando
    assert repo._conn.execute("SELECT 1").fetchone() == (1,)
    pipe._persist_delta(_resultado_delta(fear_greed=28.0))
    repo.commit()
    fuera = _nueva_conexion(db_falsa)
    filas = fuera.execute("SELECT fear_greed FROM view_psique_financiera").fetchall()
    assert len(filas) == 1
    assert filas[0][0] == 28.0
    fuera.close()


def test_persist_delta_junk_skip_con_repo_tampoco_commitea(db_falsa):
    """El junk-skip (completeness 0) tampoco commitea a mitad: la fila
    psique —independiente del skip— queda en la transacción del ciclo
    hasta el commit, y delta_cross sigue en 0. Como el test anterior,
    se mide dentro de defer_commit."""
    from sentinel_omega.infrastructure.database.repository import SentinelRepository

    pipe = GeodynamicPipeline()
    repo = _repo_enlazado(pipe, db_falsa)
    res = _resultado_delta(
        delta_data_completeness=0.0,
        cross_coupling=None, geo_coupling=None, schumann_coupling=None,
    )
    with SentinelRepository.defer_commit():
        pipe._persist_delta(res)
        fuera = _nueva_conexion(db_falsa)
        assert fuera.execute("SELECT COUNT(*) FROM view_psique_financiera").fetchone()[0] == 0
        fuera.close()
    fuera = _nueva_conexion(db_falsa)
    assert fuera.execute("SELECT COUNT(*) FROM view_psique_financiera").fetchone()[0] == 1
    assert fuera.execute("SELECT COUNT(*) FROM tbl_delta_cross").fetchone()[0] == 0
    fuera.close()


def test_persist_delta_sin_repo_sigue_con_lote_y_commitea(db_falsa):
    """Sin repo enlazado, el comportamiento viejo se mantiene: conexión
    propia de lote, commit inmediato — la fila se ve desde fuera al
    momento. (Es el mismo camino que ya cubren los tests F-DELTA.)"""
    GeodynamicPipeline()._persist_delta(_resultado_delta())
    fuera = _nueva_conexion(db_falsa)
    assert fuera.execute("SELECT COUNT(*) FROM view_psique_financiera").fetchone()[0] == 1
    assert fuera.execute("SELECT COUNT(*) FROM tbl_delta_cross").fetchone()[0] == 1
    fuera.close()


def test_persist_delta_repo_otra_db_cae_a_lote(db_falsa, tmp_path):
    """Si el repo enlazado apunta a OTRA DB, no se escribe ahí: se cae
    a la conexión de lote sobre la DB derivada. La guarda es el PRAGMA
    database_list del helper."""
    otra = tmp_path / "otra.db"
    conn = sqlite3.connect(str(otra))
    conn.execute(DDL_PSIQUE_COMPLETA)
    conn.execute(DDL_DELTA_CROSS)
    conn.execute(DDL_FETCH_LOG)
    conn.execute(DDL_VERSION)
    conn.execute("INSERT INTO TBL_SCHEMA_VERSION (version) VALUES (99)")
    from sentinel_omega.infrastructure.database import finanzas
    finanzas.asegurar(conn)   # tablas por API, como en vivo (2026-12-22)
    conn.commit()
    conn.close()
    pipe = GeodynamicPipeline()
    _repo_enlazado(pipe, str(otra))
    pipe._persist_delta(_resultado_delta())
    # la fila cayó en la DB derivada (lote, commit inmediato)
    fuera = _nueva_conexion(db_falsa)
    assert fuera.execute("SELECT COUNT(*) FROM view_psique_financiera").fetchone()[0] == 1
    fuera.close()
    # y nada en la DB del repo
    fuera_otra = _nueva_conexion(str(otra))
    assert fuera_otra.execute("SELECT COUNT(*) FROM view_psique_financiera").fetchone()[0] == 0
    assert fuera_otra.execute("SELECT COUNT(*) FROM tbl_delta_cross").fetchone()[0] == 0
    fuera_otra.close()


def test_persist_delta_repo_esquema_incompleto_no_escribe(tmp_path, monkeypatch):
    """Si en la ruta del ciclo falta una tabla (aquí, el fetch log), el
    persist no escribe nada y no levanta: fail-soft con warning. La ruta
    del ciclo no corre ensure_schema (commitea), así que no puede
    autocrear el esquema; el lote sí lo hace cuando no hay repo."""
    import sentinel_omega.infrastructure.pipeline.data_pipeline as dp

    raiz = tmp_path / "sentinel_omega2"
    (raiz / "infrastructure" / "pipeline").mkdir(parents=True)
    (raiz / "data").mkdir(parents=True)
    falso_py = raiz / "infrastructure" / "pipeline" / "data_pipeline.py"
    falso_py.write_text("# falso para el test\n")
    db = raiz / "data" / "SENTINEL_OMEGA_PRO.db"
    db.write_bytes(b"")
    conn = sqlite3.connect(str(db))
    conn.execute(DDL_PSIQUE_COMPLETA)
    conn.execute(DDL_DELTA_CROSS)
    conn.execute(DDL_VERSION)
    conn.execute("INSERT INTO TBL_SCHEMA_VERSION (version) VALUES (99)")
    from sentinel_omega.infrastructure.database import finanzas
    finanzas.asegurar(conn)   # tablas por API, como en vivo (2026-12-22)
    conn.commit()
    conn.close()
    monkeypatch.setattr(dp, "__file__", str(falso_py))
    pipe = GeodynamicPipeline()
    _repo_enlazado(pipe, str(db))
    pipe._persist_delta(_resultado_delta())  # no debe levantar
    fuera = _nueva_conexion(str(db))
    assert fuera.execute("SELECT COUNT(*) FROM view_psique_financiera").fetchone()[0] == 0
    assert fuera.execute("SELECT COUNT(*) FROM tbl_delta_cross").fetchone()[0] == 0
    fuera.close()
