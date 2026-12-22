"""Contratos del entrypoint E2E aislado de producción."""
from __future__ import annotations

import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "e2e_sandbox", ROOT / "scripts" / "e2e_sandbox.py"
)
e2e = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(e2e)


def test_parse_env_file_no_ejecuta_ni_imprime_secretos(tmp_path, capsys):
    archivo = tmp_path / "entorno.env"
    archivo.write_text(
        "# comentario\nexport OPENWEATHERMAP_KEY='valor-secreto'\n"
        "VACIA=\nMALFORMADA\nTELEGRAM_BOT_TOKEN=token\n",
        encoding="utf-8",
    )
    valores = e2e.parse_env_file(archivo)
    assert valores == {
        "OPENWEATHERMAP_KEY": "valor-secreto",
        "VACIA": "",
        "TELEGRAM_BOT_TOKEN": "token",
    }
    assert capsys.readouterr().out == ""


def test_backup_database_usa_imagen_consistente(tmp_path):
    origen = tmp_path / "origen.db"
    destino = tmp_path / "destino.db"
    conn = sqlite3.connect(origen)
    conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, valor TEXT)")
    conn.execute("INSERT INTO t VALUES (1, 'real')")
    conn.commit()
    conn.close()
    e2e.backup_database(origen, destino)
    conn = sqlite3.connect(destino)
    assert conn.execute("SELECT * FROM t").fetchall() == [(1, "real")]
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    conn.close()
    with pytest.raises(FileExistsError):
        e2e.backup_database(origen, destino)


def _db_valida(path: Path, banda="0.1-0.8nm"):
    ahora = time.time()
    hora = time.strftime("%Y-%m-%d %H:00", time.gmtime(ahora))
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE TBL_CICLOS (id INTEGER PRIMARY KEY, timestamp REAL,
            geo_signal TEXT, geo_confidence REAL, geo_consensus INTEGER);
        CREATE TABLE tbl_clima_espacial_raw (timestamp_blk TEXT);
        CREATE TABLE tbl_cobertura_satelital (timestamp_blk TEXT);
        CREATE TABLE tbl_alfa2_cobertura_zona (medido_at TEXT);
        CREATE TABLE tbl_xray_vivo (timestamp_blk TEXT, flux_max REAL, banda TEXT);
        CREATE TABLE TBL_HISTORICO_SISMICO (event_id TEXT, timestamp REAL,
            magnitude REAL, depth_km REAL, source TEXT, created_at TEXT);
        CREATE TABLE tbl_locf_cache (source_key TEXT, updated_at REAL,
            payload_json TEXT);
        CREATE TABLE TBL_JUEZ_AUDITORIA (id INTEGER PRIMARY KEY,
            bot_name TEXT, fase TEXT, en_vivo INTEGER);
        """
    )
    conn.execute("INSERT INTO TBL_CICLOS VALUES (11, ?, 'neutral', 0.2, 0)", (ahora,))
    conn.execute("INSERT INTO tbl_clima_espacial_raw VALUES (?)", (hora,))
    conn.execute("INSERT INTO tbl_cobertura_satelital VALUES (?)", (hora,))
    conn.execute("INSERT INTO tbl_alfa2_cobertura_zona VALUES (?)", (ahora,))
    conn.execute("INSERT INTO tbl_xray_vivo VALUES (?, 2e-6, ?)", (hora, banda))
    conn.execute(
        "INSERT INTO TBL_HISTORICO_SISMICO VALUES ('us1', ?, 5.1, 30, 'USGS', datetime('now'))",
        (ahora,),
    )
    conn.execute(
        "INSERT INTO tbl_locf_cache VALUES ('beta2', ?, ?)",
        (ahora, json.dumps({"pressure_gradient": {"mean_pressure": 1012.0}})),
    )
    # Psique normalizada (2026-12-22): el BTC medido va a su tabla; la vista
    # arma fetch_flags con lo que cada API tiene.
    from sentinel_omega.infrastructure.database import finanzas
    finanzas.asegurar(conn)
    from sentinel_omega.infrastructure.database import clima_espacial
    clima_espacial.asegurar(conn)   # la hora de clima → legado + vista
    finanzas.guardar_vivo(conn, hora, btc_precio_usd=90000.0)
    for bot in ("alfa1", "alfa2", "beta1", "beta2", "delta", "omega", "loki", "padre"):
        conn.execute(
            "INSERT INTO TBL_JUEZ_AUDITORIA (bot_name, fase, en_vivo) VALUES (?, 'viva', 1)",
            (bot,),
        )
    conn.commit()
    conn.close()


def test_validacion_verifica_los_cuatro_dominios_y_consenso(tmp_path):
    db = tmp_path / "valida.db"
    _db_valida(db)
    salida = e2e.validate_database(db, previous_cycle_id=10)
    assert salida["overall"] == "verified"
    assert salida["cycle_id"] == 11
    assert set(salida["domains"]) == {
        "space", "earth", "atmosphere", "financial", "consensus",
    }


def test_banda_goes_incompatible_degrada_espacio(tmp_path):
    db = tmp_path / "banda.db"
    _db_valida(db, banda="0.05-0.4nm")
    salida = e2e.validate_database(db, previous_cycle_id=10)
    assert salida["overall"] == "degraded"
    assert salida["domains"]["space"]["status"] == "degraded"
    assert "0.1-0.8nm" in salida["domains"]["space"]["reason"]


def test_guard_bloquea_sqlite_de_produccion(tmp_path):
    origen = tmp_path / "origen"
    origen.mkdir()
    (origen / "sentinel_omega" / "data").mkdir(parents=True)
    db_origen = origen / "sentinel_omega" / "data" / e2e.DB_NAME
    sqlite3.connect(db_origen).close()
    paths = e2e.prepare_sandbox(origen, tmp_path / "sandbox")
    assert paths["db"].exists()
    assert not (paths["src"] / "sentinel_omega" / "data" / "otra.db").exists()
    env = os.environ.copy()
    env["PYTHONPATH"] = str(paths["guard"])
    resultado = subprocess.run(
        [
            sys.executable, "-B", "-c",
            "import sqlite3; "
            "sqlite3.connect('/home/deamon/Sentinel_Omega/sentinel_omega/data/SENTINEL_OMEGA_PRO.db')",
        ],
        env=env, capture_output=True, text=True, check=False,
    )
    assert resultado.returncode != 0
    assert "SQLite producción prohibido" in resultado.stderr
