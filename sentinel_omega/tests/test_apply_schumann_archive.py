"""El archivo Schumann validado solo rellena huecos, nunca pisa mediciones."""
from __future__ import annotations

import importlib.util
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest

from sentinel_omega.core.schumann_vivo import asegurar_diario


ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "apply_schumann_archive", ROOT / "scripts" / "apply_schumann_archive.py"
)
aplicador = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(aplicador)


def _registro():
    return {
        "fecha": "2026-10-28",
        "actividad": 2.08,
        "actividad_raw": 2.08,
        "frecuencia_hz": None,
        "escala": "wpc_tomsk_pct",
        "calidad": "archive_image_wpc",
        "confianza": None,
        "fuente": "archive",
        "fuente_timestamp": "2026-10-28T00:00:15Z",
        "archivo_url": "https://schumannresonance.today/schumann-images/schumann-2026-10-28-0000-1793145902965.png",
        "archivo_sha256": "72fe491e0a9f76bb4b4e4ced84790cdcfe61a95325049932d4a2fff792daa9a2",
        "evidencia_sha256": "ecac837ec76aee23befebe785df345e728283f057751930d076a300552210e33",
    }


def _db():
    conn = sqlite3.connect(":memory:")
    asegurar_diario(conn)
    # Normalizado (2026-12-22): el hueco es un intento registrado, no una fila
    # de medición con NULL.
    from sentinel_omega.infrastructure.database import schumann_diario as sd
    sd.registrar_intento(conn, "2026-10-28", "sin_dato_historico")
    conn.commit()
    return conn


def test_dry_run_no_cambia_el_hueco():
    conn = _db()
    salida = aplicador.aplicar_registro(conn, _registro(), aplicar=False)
    assert salida["dry_run"] is True
    assert salida["escrituras_bd"] == 0
    assert conn.execute(
        "SELECT actividad FROM view_schumann_diario WHERE fecha='2026-10-28'"
    ).fetchone()[0] is None
    conn.close()


def test_apply_rellena_solo_el_hueco_con_toda_la_procedencia():
    conn = _db()
    salida = aplicador.aplicar_registro(
        conn, _registro(), aplicar=True,
        ahora=datetime(2026, 12, 2, 12, tzinfo=timezone.utc),
    )
    assert salida["escrituras_bd"] == 1
    fila = conn.execute(
        "SELECT actividad,actividad_raw,frecuencia_hz,fuente,escala,calidad,"
        "fuente_timestamp,archivo_url,archivo_sha256,evidencia_sha256 "
        "FROM view_schumann_diario WHERE fecha='2026-10-28'"
    ).fetchone()
    assert fila == (
        2.08, 2.08, None, "archive", "wpc_tomsk_pct", "archive_image_wpc",
        "2026-10-28T00:00:15Z", _registro()["archivo_url"],
        _registro()["archivo_sha256"], _registro()["evidencia_sha256"],
    )
    with pytest.raises(aplicador.ImportacionRechazada, match="medición existente"):
        aplicador.aplicar_registro(conn, _registro(), aplicar=True)
    conn.close()


def test_no_permite_importar_otra_fecha_por_accidente():
    conn = _db()
    with pytest.raises(aplicador.ImportacionRechazada, match="fecha exacta"):
        aplicador.aplicar_registro(
            conn, _registro(), aplicar=False, fecha="2026-10-29"
        )
    conn.close()
