"""Cuarentena Schumann: marcar sin borrar ni cambiar la medición original."""
from __future__ import annotations

import importlib.util
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "cuarentena_schumann", ROOT / "scripts" / "cuarentena_schumann.py"
)
MODULO = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULO)


def _db():
    conn = sqlite3.connect(":memory:")
    conn.executescript(
        """
        CREATE TABLE tbl_eventos_schumann (
            event_epoch REAL PRIMARY KEY, event_class TEXT, actividad_h REAL,
            media_24h REAL, n_lecturas INTEGER, fuente TEXT
        );
        CREATE TABLE tbl_schumann_diario (
            fecha TEXT PRIMARY KEY, actividad REAL, actividad_raw REAL,
            frecuencia_hz REAL, fuente TEXT, calidad TEXT, confianza REAL,
            sesgo_aplicado REAL, tomado_en TEXT
        );
        INSERT INTO tbl_eventos_schumann VALUES
            (1, 'SISMO_M5', 3.01, NULL, 0, 'tbl_schumann_vivo'),
            (2, 'SISMO_M5', 2.68, 2.68, 1, 'tbl_schumann_vivo');
        INSERT INTO tbl_schumann_diario VALUES
            ('2025-11-08', 3.01, 43, NULL, 'resonanceone_backup',
             'backup', 45, 0.07, '2026-11-07 01:03:27'),
            ('2026-11-07', 3.01, 43, NULL, 'resonanceone_backup',
             'backup', 45, 0.07, '2026-11-07 01:03:27'),
            ('2026-12-01', 4.66, NULL, NULL, 'tomsk_wpc_corte_diario',
             'live', 100, 0, '2026-12-01 00:03:54');
        """
    )
    return conn


def test_dry_run_cuenta_487_contract_sin_migrar_ni_escribir():
    conn = _db()
    salida = MODULO.cuarentenar(conn, aplicar=False)
    assert salida["dry_run"] is True
    assert salida["eventos_candidatos"] == 1
    assert salida["diario_candidatos"] == 1
    assert salida["eventos_actualizados"] == 0
    assert "cuarentena_motivo" not in MODULO._columnas(
        conn, "tbl_eventos_schumann"
    )
    conn.close()


def test_apply_es_idempotente_conserva_valores_y_no_borra():
    conn = _db()
    ahora = datetime(2026, 12, 2, tzinfo=timezone.utc)
    salida = MODULO.cuarentenar(conn, aplicar=True, ahora=ahora)
    assert salida["eventos_actualizados"] == 1
    assert salida["diario_actualizado"] == 1
    assert salida["eliminaciones"] == 0
    assert conn.execute(
        "SELECT COUNT(*) FROM tbl_eventos_schumann"
    ).fetchone()[0] == 2
    assert conn.execute(
        "SELECT COUNT(*) FROM tbl_schumann_diario"
    ).fetchone()[0] == 3
    assert conn.execute(
        "SELECT actividad_h, cuarentena_motivo, cuarentena_en "
        "FROM tbl_eventos_schumann WHERE event_epoch=1"
    ).fetchone() == (
        3.01, MODULO.MOTIVO_EVENTOS, "2026-12-02T00:00:00Z"
    )
    # Normalizado (2026-12-22): la historia se copió a las tablas por API; la
    # cuarentena es una anotación hija y la vista la muestra con la medición
    # intacta. La tabla vieja no se tocó (las 3 filas siguen, sin borrar).
    assert conn.execute(
        "SELECT actividad, actividad_raw, escala, cuarentena_motivo "
        "FROM view_schumann_diario WHERE fecha='2025-11-08'"
    ).fetchone() == (
        3.01, 43, "wpc_estimado_factor_0_07_no_calibrado",
        MODULO.MOTIVO_DIARIO,
    )
    assert conn.execute(
        "SELECT escala FROM view_schumann_diario WHERE fecha='2026-12-01'"
    ).fetchone()[0] == "wpc_tomsk_pct"
    assert conn.execute(
        "SELECT cuarentena_motivo FROM view_schumann_diario WHERE fecha='2026-11-07'"
    ).fetchone()[0] is None

    segunda = MODULO.cuarentenar(conn, aplicar=True, ahora=ahora)
    assert segunda["eventos_candidatos"] == 0
    assert segunda["diario_candidatos"] == 0
    assert segunda["eventos_actualizados"] == 0
    assert segunda["diario_actualizado"] == 0
    conn.close()
