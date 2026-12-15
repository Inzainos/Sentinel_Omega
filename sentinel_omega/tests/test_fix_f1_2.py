"""Tests del fix F1-2 (P1-P4) — paquete de revision, 2026-11-25.

P1 lee orig/parche del paquete unificado (/home/deamon/paquetes-sentinel/f1-2).
P2-P4 corren contra la RAIZ VIVA (/home/deamon/Sentinel_Omega): el staging
(/home/deamon/f1-2-paquete/staging) se borro en la unificacion 2026-11-26
(O-ITEM5-8). NO tocan la DB viva: todas las DB son temporales
(tempfile / :memory:).

P1: timer (parseo del archivo, no systemd).
P2: verificacion_juez usa conexion_de_lote (funcional, con stub del Juez);
    generar_reporte usa conexion_de_lote (cableado de import + fuente).
P3: commit por evento en biblioteca y schumann (contador de commits).
P4: retry fail-soft del INSERT y del commit final (con y sin lock).
"""

import configparser
import importlib.util
import inspect
import sqlite3
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest

PAQ = Path("/home/deamon/Sentinel_Omega/_trabajo/paquetes/UNIFICACION-2026-11-26/paquetes-sentinel/f1-2")  # reubicado 2026-12-14
VIVO = Path("/home/deamon/Sentinel_Omega")  # raiz viva (antes: staging, borrado en la unificacion)


# ── Utilidad: conexion que cuenta commits ────────────────────────────────────
class CommitCountingConn:
    """Envuelve una conexion real y cuenta los commit() (P3)."""

    def __init__(self, conn):
        self._conn = conn
        self.commits = 0

    def commit(self):
        self.commits += 1
        return self._conn.commit()

    def __getattr__(self, name):
        return getattr(self._conn, name)


def cargar_modulo_deploy(nombre, archivo):
    """Carga un script de deploy/ como modulo (no es paquete)."""
    spec = importlib.util.spec_from_file_location(nombre, str(archivo))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[nombre] = mod
    spec.loader.exec_module(mod)
    return mod


# ── P1: timer 00:00 -> 00:45 ─────────────────────────────────────────────────
def test_p1_timer_mantenimiento_a_0045():
    orig = configparser.ConfigParser()
    orig.read(PAQ / "orig" / "sentinel-omega-mantenimiento.timer")
    assert orig["Timer"]["OnCalendar"] == "daily"

    nuevo = configparser.ConfigParser()
    nuevo.read(PAQ / "parche" / "sentinel-omega-mantenimiento.timer")
    assert nuevo["Timer"]["OnCalendar"] == "*-*-* 00:45:00"
    assert nuevo["Timer"]["Persistent"] == "true"


# ── P2: verificacion_juez usa conexion_de_lote (funcional) ──────────────────
def test_p2_verificacion_juez_usa_conexion_de_lote(tmp_path):
    sys.path.insert(0, str(VIVO))
    from sentinel_omega.infrastructure.pipeline import verificacion as verif_mod

    db = tmp_path / "pro_test.db"
    mod = cargar_modulo_deploy(
        "verificacion_juez", VIVO / "deploy" / "verificacion_juez.py"
    )
    mod.DB = str(db)
    visto = {}

    def stub_verificar_juez(conn):
        visto["conn"] = conn
        return {"saltada": False, "resueltas": 0, "conteo": {}, "viva": 0}

    with patch.object(verif_mod, "verificar_juez", stub_verificar_juez):
        mod.main()
    conn = visto["conn"]
    try:
        # Lo que distingue conexion_de_lote de un sqlite3.connect pelado:
        # busy_timeout 120000 (no 5000), WAL (no delete), synchronous NORMAL=1 (no FULL=2).
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 120000
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert conn.execute("PRAGMA synchronous").fetchone()[0] == 1
    finally:
        conn.close()


# ── P2: generar_reporte usa conexion_de_lote (cableado + fuente) ────────────
def test_p2_generar_reporte_usa_conexion_de_lote():
    sys.path.insert(0, str(VIVO))
    from sentinel_omega.infrastructure.database import schema as schema_mod

    mod = cargar_modulo_deploy(
        "generar_reporte", VIVO / "deploy" / "generar_reporte.py"
    )
    # El import del modulo apunta a la funcion real de schema.
    assert mod.conexion_de_lote is schema_mod.conexion_de_lote
    # Y generar() la usa (no el connect pelado).
    fuente = inspect.getsource(mod.generar)
    assert "conn = conexion_de_lote(db_path)" in fuente
    assert "conn = sqlite3.connect(db_path)" not in fuente


# ── P3a: biblioteca commit por evento ───────────────────────────────────────
def _db_biblioteca():
    from datetime import datetime, timezone

    conn = sqlite3.connect(":memory:")
    conn.execute(
        "CREATE TABLE tbl_cimatica_patrones ("
        "clave TEXT, telemetria_json TEXT, event_class TEXT, ultima_vez TEXT)"
    )
    base = 1700000000
    for i in range(3):
        epoch = base + i * 100000
        ult = datetime.fromtimestamp(epoch - 3600, tz=timezone.utc).strftime(
            "%Y-%m-%d %H:%M:%S"
        )
        conn.execute(
            "INSERT INTO tbl_cimatica_patrones VALUES (?,?,?,?)",
            (f"clave{i}", "{}", "SISMO_M5", ult),
        )
    conn.commit()
    return conn, base


def test_p3_biblioteca_commit_por_evento():
    sys.path.insert(0, str(VIVO))
    from sentinel_omega.core.firmas import biblioteca_cimatica as bc

    conn_real, base = _db_biblioteca()
    env = CommitCountingConn(conn_real)
    eventos = [
        {"epoch": base + i * 100000, "magnitude": 5.7} for i in range(3)
    ]
    stats = bc.integrar_evento_biblioteca(env, eventos)
    assert stats["integrados"] == 3
    # 3 commits por evento + 1 final de red de seguridad. Sin el parche seria 1.
    assert env.commits == 4
    filas = conn_real.execute(
        "SELECT COUNT(*) FROM tbl_cimatica_biblioteca"
    ).fetchone()[0]
    assert filas == 3


# ── P3b: schumann commit por evento ─────────────────────────────────────────
def test_p3_schumann_commit_por_evento():
    sys.path.insert(0, str(VIVO))
    from sentinel_omega.core import schumann_vivo as sv

    conn_real = sqlite3.connect(":memory:")
    conn_real.execute(
        "CREATE TABLE tbl_schumann_vivo ("
        "timestamp_blk TEXT, schumann_activity REAL, en_vivo INTEGER)"
    )
    # Lectura real dentro de la ventana de 24 h de los tres eventos.
    base = 1700000000
    bloque = sv.time.strftime(sv.FMT_BLK, sv.time.gmtime(base))
    conn_real.execute(
        "INSERT INTO tbl_schumann_vivo VALUES (?, 5.0, 1)", (bloque,)
    )
    conn_real.commit()
    env = CommitCountingConn(conn_real)
    eventos = [
        {"epoch": base + i * 3600, "magnitude": 5.0} for i in range(3)
    ]
    stats = sv.enriquecer_eventos(env, eventos)
    assert stats["con_dato"] == 3
    # 3 commits por evento + 1 final. Sin el parche seria 1.
    assert env.commits == 4
    filas = conn_real.execute(
        "SELECT COUNT(*) FROM tbl_eventos_schumann"
    ).fetchone()[0]
    assert filas == 3


# ── P4: retry fail-soft del INSERT ──────────────────────────────────────────
def _db_firmas(path):
    conn = sqlite3.connect(str(path))
    conn.execute(
        "CREATE TABLE tbl_firmas_menores ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, bot_name TEXT, "
        "event_class TEXT, id_nodo INTEGER, mag REAL, "
        "features_json TEXT, ts_evento TEXT, "
        "creada_at TEXT DEFAULT (datetime('now')))"
    )
    conn.commit()
    return conn


def test_p4_insert_sin_lock_ok(tmp_path):
    sys.path.insert(0, str(VIVO))
    from sentinel_omega.infrastructure.pipeline import entrenamiento as ent

    db = tmp_path / "f.db"
    conn = _db_firmas(db)
    ok = ent._insert_firma_menor_con_reintento(
        conn, "alfa1", "SISMO_M5", 25, 5.2, {"kp_max": 3.0}, "2026-11-25 00:00"
    )
    assert ok is True
    n = conn.execute("SELECT COUNT(*) FROM tbl_firmas_menores").fetchone()[0]
    assert n == 1
    conn.close()


def test_p4_insert_con_lock_fail_soft(tmp_path):
    """DB bloqueada: no levanta excepcion, devuelve False y no escribe."""
    sys.path.insert(0, str(VIVO))
    from sentinel_omega.infrastructure.pipeline import entrenamiento as ent

    db = tmp_path / "f.db"
    conn = _db_firmas(db)
    conn.close()
    # Tenedor: otra conexion con BEGIN IMMEDIATE (lock de escritura retenido).
    tenedor = sqlite3.connect(str(db))
    tenedor.execute("BEGIN IMMEDIATE")
    tenedor.execute(
        "INSERT INTO tbl_firmas_menores "
        "(bot_name, event_class, id_nodo, mag, features_json, ts_evento) "
        "VALUES ('x','SISMO_M5',1,5.0,'{}','2026-11-25 00:00')"
    )
    # Conexion de prueba con busy_timeout corto (si no, cada intento espera 120 s).
    prueba = sqlite3.connect(str(db), timeout=0.1)
    prueba.execute("PRAGMA busy_timeout=100")
    try:
        with patch.object(ent, "_F1_2_ESPERA_REINTENTO_S", 0.05):
            ok = ent._insert_firma_menor_con_reintento(
                prueba, "alfa1", "SISMO_M5", 25, 5.2, {"kp_max": 3.0},
                "2026-11-25 00:00",
            )
        assert ok is False  # fail-soft: no excepcion, se salta el evento
    finally:
        prueba.close()
        tenedor.rollback()
        tenedor.close()
    # El tenedor hizo rollback: su fila tampoco quedo. La del intento, menos.
    check = sqlite3.connect(str(db))
    n = check.execute("SELECT COUNT(*) FROM tbl_firmas_menores").fetchone()[0]
    check.close()
    assert n == 0


class _ConnFallaDosVeces:
    """Finge un lock transitorio: falla 2 veces y luego escribe de verdad."""

    def __init__(self, real):
        self._real = real
        self.llamadas_execute = 0

    def execute(self, *args, **kwargs):
        self.llamadas_execute += 1
        if self.llamadas_execute <= 2:
            raise sqlite3.OperationalError("database is locked")
        return self._real.execute(*args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._real, name)


def test_p4_insert_reintenta_y_recupera(tmp_path):
    sys.path.insert(0, str(VIVO))
    from sentinel_omega.infrastructure.pipeline import entrenamiento as ent

    db = tmp_path / "f.db"
    real = _db_firmas(db)
    falso = _ConnFallaDosVeces(real)
    with patch.object(ent, "_F1_2_ESPERA_REINTENTO_S", 0.01):
        ok = ent._insert_firma_menor_con_reintento(
            falso, "alfa1", "SISMO_M5", 25, 5.2, {"kp_max": 3.0},
            "2026-11-25 00:00",
        )
    assert ok is True
    assert falso.llamadas_execute == 3  # 2 fallos + 1 exito
    n = real.execute("SELECT COUNT(*) FROM tbl_firmas_menores").fetchone()[0]
    assert n == 1
    real.close()


def test_p4_insert_otro_error_no_se_reintenta(tmp_path):
    """Un error que NO es lock se propaga como antes (no se traga)."""
    sys.path.insert(0, str(VIVO))
    from sentinel_omega.infrastructure.pipeline import entrenamiento as ent

    db = tmp_path / "f.db"
    real = _db_firmas(db)

    class _ConnRota:
        def execute(self, *args, **kwargs):
            raise sqlite3.OperationalError("no such table: tbl_inexistente")

    with pytest.raises(sqlite3.OperationalError):
        ent._insert_firma_menor_con_reintento(
            _ConnRota(), "alfa1", "SISMO_M5", 25, 5.2, {}, "2026-11-25 00:00"
        )
    real.close()


# ── P4: retry fail-soft del commit final ─────────────────────────────────────
def test_p4_commit_con_reintento_ok(tmp_path):
    sys.path.insert(0, str(VIVO))
    from sentinel_omega.infrastructure.pipeline import entrenamiento as ent

    db = tmp_path / "f.db"
    conn = _db_firmas(db)
    conn.execute(
        "INSERT INTO tbl_firmas_menores "
        "(bot_name, event_class, id_nodo, mag, features_json, ts_evento) "
        "VALUES ('x','SISMO_M5',1,5.0,'{}','2026-11-25 00:00')"
    )
    assert ent._commit_con_reintento(conn) is True
    conn.close()


class _CommitFalla:
    """Finge un commit que falla por lock N veces y luego funciona."""

    def __init__(self, fallos):
        self.fallos = fallos
        self.llamadas = 0

    def commit(self):
        self.llamadas += 1
        if self.llamadas <= self.fallos:
            raise sqlite3.OperationalError("database is locked")
        return None


def test_p4_commit_con_lock_fail_soft():
    """Commit bloqueado: reintenta y, si no se libera, devuelve False sin excepcion."""
    sys.path.insert(0, str(VIVO))
    from sentinel_omega.infrastructure.pipeline import entrenamiento as ent

    with patch.object(ent, "_F1_2_ESPERA_REINTENTO_S", 0.01):
        falso = _CommitFalla(fallos=99)
        assert ent._commit_con_reintento(falso) is False
        assert falso.llamadas == 3  # 3 intentos, luego se rinde fail-soft


def test_p4_commit_reintenta_y_recupera():
    sys.path.insert(0, str(VIVO))
    from sentinel_omega.infrastructure.pipeline import entrenamiento as ent

    with patch.object(ent, "_F1_2_ESPERA_REINTENTO_S", 0.01):
        falso = _CommitFalla(fallos=2)
        assert ent._commit_con_reintento(falso) is True
        assert falso.llamadas == 3  # 2 fallos + 1 exito
