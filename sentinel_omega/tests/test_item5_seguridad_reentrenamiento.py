"""Seguridad del reentrenamiento — ítem 5 §7 (C-M15, C-B11, C-M8).

C-M15 (MEDIA): `deploy/rebuild_completo.py` vaciaba la memoria sin respaldo.
El parche añade `respaldar_memoria()` (copia con timestamp de la DB +
verificación) y `respaldo_o_abortar()` (puerta: sin respaldo verificado el
wipe NO corre). Las pruebas usan DBs temporales: NUNCA tocan la DB viva.

C-B11 (BAJA): `models/train_onnx_from_db.py` sobrescribía el `.onnx`
in-place. El parche añade `_respaldar_onnx_existente()` (copia con
timestamp a `models/_archive/`) y lo llama antes de escribir.

C-M8 (MEDIA): la cifra "36 h" era del 2026-09-25; la corrida completa
medida es 3.35 h (12,064 s, 205 min, 2026-10-29, en SERIE). El parche
corrige los dos docstrings/comentarios que afirman el coste vigente.

No-vacuidad: en el código orig no existen `respaldar_memoria`,
`respaldo_o_abortar` ni `_respaldar_onnx_existente`, y los docstrings
dicen "36 h": estas pruebas FALLAN con orig y PASAN con el parche.
"""
from __future__ import annotations

import hashlib
import importlib.util
import re
import sqlite3
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
REBUILD_PATH = REPO / "deploy" / "rebuild_completo.py"


def _cargar_rebuild():
    spec = importlib.util.spec_from_file_location(
        "rebuild_completo_item5", REBUILD_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


rc = _cargar_rebuild()


# ---------------------------------------------------------------- C-M15 ---

def _db_temporal(tmp_path, filas=True):
    """DB temporal con las tablas que el WIPE vacía (WAL, como la viva)."""
    db = tmp_path / "prueba.db"
    conn = sqlite3.connect(str(db))
    conn.execute("PRAGMA journal_mode=WAL")
    for nombre, _sql in rc.WIPE:
        tabla = nombre.split("(")[0]
        conn.execute(
            f'CREATE TABLE "{tabla}" (id INTEGER PRIMARY KEY, fase TEXT)')
    if filas:
        conn.execute("INSERT INTO TBL_FIRMAS VALUES (1,'x'),(2,'x'),(3,'x')")
        conn.execute("INSERT INTO tbl_firma_eventos VALUES (1,'x'),(2,'x')")
        conn.execute("INSERT INTO TBL_PESOS_BOTS VALUES (1,'x')")
        conn.execute("INSERT INTO TBL_JUEZ_AUDITORIA VALUES "
                     "(1,'viva'),(2,'entren')")
    conn.commit()
    conn.close()
    return db


def test_c_m15_existe_en_codigo():
    assert hasattr(rc, "respaldar_memoria"), "sin parche no hay respaldo"
    assert hasattr(rc, "respaldo_o_abortar"), "sin parche no hay puerta"


def test_c_m15_respaldo_crea_y_verifica(tmp_path, monkeypatch):
    db = _db_temporal(tmp_path)
    respaldos = tmp_path / "respaldos-rebuild"
    monkeypatch.setattr(rc, "DB", str(db))
    monkeypatch.setattr(rc, "RESPALDOS_DIR", respaldos)
    rc.resumen["pasos"] = []
    detalle = rc.respaldar_memoria()
    copia = Path(detalle["respaldo"])
    assert re.fullmatch(r"SENTINEL_OMEGA_PRO_\d{8}_\d{6}\.db", copia.name)
    assert copia.exists()
    assert detalle["bytes"] == db.stat().st_size == copia.stat().st_size
    assert detalle["integridad"] == "ok"
    assert detalle["sha256"] == hashlib.sha256(db.read_bytes()).hexdigest()
    assert detalle["conteos"]["TBL_FIRMAS"] == 3
    assert detalle["conteos"]["tbl_firma_eventos"] == 2
    assert detalle["conteos"]["TBL_PESOS_BOTS"] == 1
    assert detalle["conteos"]["TBL_JUEZ_AUDITORIA"] == 2
    # La fuente queda intacta: el respaldo no borra nada.
    conn = sqlite3.connect(str(db))
    assert conn.execute("SELECT COUNT(*) FROM TBL_FIRMAS").fetchone()[0] == 3
    conn.close()


def test_c_m15_sin_db_se_niega(tmp_path, monkeypatch):
    monkeypatch.setattr(rc, "DB", str(tmp_path / "no-existe.db"))
    monkeypatch.setattr(rc, "RESPALDOS_DIR", tmp_path / "respaldos")
    with pytest.raises(RuntimeError, match="no existe la DB"):
        rc.respaldar_memoria()
    assert not (tmp_path / "respaldos").exists()


def test_c_m15_dir_bloqueado_se_niega(tmp_path, monkeypatch):
    db = _db_temporal(tmp_path)
    bloqueo = tmp_path / "respaldos"
    bloqueo.write_text("soy un archivo, no un directorio")
    monkeypatch.setattr(rc, "DB", str(db))
    monkeypatch.setattr(rc, "RESPALDOS_DIR", bloqueo)
    with pytest.raises(Exception):
        rc.respaldar_memoria()


def test_c_m15_wal_ocupado_se_niega(tmp_path, monkeypatch):
    db = _db_temporal(tmp_path)
    monkeypatch.setattr(rc, "DB", str(db))
    monkeypatch.setattr(rc, "RESPALDOS_DIR", tmp_path / "respaldos")
    conn2 = sqlite3.connect(str(db))
    conn2.execute("BEGIN IMMEDIATE")
    conn2.execute("INSERT INTO TBL_FIRMAS VALUES (99,'x')")
    try:
        with pytest.raises(RuntimeError, match="checkpoint WAL ocupado"):
            rc.respaldar_memoria()
    finally:
        conn2.rollback()
        conn2.close()


def test_c_m15_puerta_aborta_sin_respaldo(tmp_path, monkeypatch):
    monkeypatch.setattr(rc, "DB", str(tmp_path / "no-existe.db"))
    monkeypatch.setattr(rc, "RESPALDOS_DIR", tmp_path / "respaldos")
    rc.resumen["pasos"] = []
    with pytest.raises(SystemExit):
        rc.respaldo_o_abortar()
    assert rc.resumen["pasos"][-1]["ok"] is False


def test_c_m15_puerta_pasa_con_respaldo(tmp_path, monkeypatch):
    db = _db_temporal(tmp_path)
    monkeypatch.setattr(rc, "DB", str(db))
    monkeypatch.setattr(rc, "RESPALDOS_DIR", tmp_path / "respaldos")
    rc.resumen["pasos"] = []
    detalle = rc.respaldo_o_abortar()
    assert detalle["integridad"] == "ok"
    assert rc.resumen["pasos"][-1]["ok"] is True


# ---------------------------------------------------------------- C-B11 ---

def test_c_b11_existe_en_codigo():
    from sentinel_omega.models.train_onnx_from_db import (
        _respaldar_onnx_existente,
    )
    assert callable(_respaldar_onnx_existente)


def test_c_b11_respaldo_onnx_crea_y_verifica(tmp_path, monkeypatch):
    import sentinel_omega.models.train_onnx_from_db as mod
    modelos = tmp_path / "models"
    modelos.mkdir()
    viejo = modelos / "delta_financial_lstm.onnx"
    viejo.write_bytes(b"MODELO-VIEJO" * 100)
    monkeypatch.setattr(mod, "MODELS_DIR", modelos)
    destino = mod._respaldar_onnx_existente(viejo)
    assert re.fullmatch(r"delta_financial_lstm\.\d{8}_\d{6}\.onnx",
                        destino.name)
    assert destino.parent == modelos / "_archive"
    assert destino.read_bytes() == viejo.read_bytes()
    assert viejo.read_bytes() == b"MODELO-VIEJO" * 100  # fuente intacta


def test_c_b11_sin_modelo_se_niega(tmp_path, monkeypatch):
    import sentinel_omega.models.train_onnx_from_db as mod
    modelos = tmp_path / "models"
    modelos.mkdir()
    monkeypatch.setattr(mod, "MODELS_DIR", modelos)
    with pytest.raises(FileNotFoundError):
        mod._respaldar_onnx_existente(modelos / "no-existe.onnx")


def test_c_b11_archive_bloqueado_se_niega(tmp_path, monkeypatch):
    import sentinel_omega.models.train_onnx_from_db as mod
    assert hasattr(mod, "_respaldar_onnx_existente"), "sin parche no hay helper"
    modelos = tmp_path / "models"
    modelos.mkdir()
    (modelos / "_archive").write_text("soy un archivo")
    viejo = modelos / "delta_financial_lstm.onnx"
    viejo.write_bytes(b"x")
    monkeypatch.setattr(mod, "MODELS_DIR", modelos)
    with pytest.raises(Exception):
        mod._respaldar_onnx_existente(viejo)


def test_c_b11_train_export_llama_al_respaldo():
    fuente = (REPO / "sentinel_omega" / "models"
              / "train_onnx_from_db.py").read_text(encoding="utf-8")
    llamada = fuente.index("_respaldar_onnx_existente(out)")
    escritura = fuente.index('with open(out, "wb")')
    assert llamada < escritura, "el respaldo debe ir ANTES de sobrescribir"


# ----------------------------------------------------------------- C-M8 ---

def test_c_m8_docstring_entrenamiento():
    texto = (REPO / "sentinel_omega" / "infrastructure" / "pipeline"
             / "entrenamiento.py").read_text(encoding="utf-8")
    inicio = texto.index("def entrenar_incremental")
    region = texto[inicio:inicio + 1200]
    assert "tarda 36 h" not in region
    assert "tarda 3.35 h" in region
    assert "2026-10-29" in region
    assert "12,064 s" in region


def test_c_m8_comentario_mantenimiento():
    texto = (REPO / "sentinel_omega" / "infrastructure" / "pipeline"
             / "mantenimiento.py").read_text(encoding="utf-8")
    i = texto.index("la corrida COMPLETA")
    region = texto[i - 200:i + 400]
    assert "tarda 36 h" not in region
    assert "3.35 h" in region
    assert "2026-10-29" in region
