"""Los backfills no pueden reetiquetar una lectura viva como historia."""
from __future__ import annotations

import importlib.util
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]


def _cargar(nombre: str):
    ruta = ROOT / "scripts" / f"{nombre}.py"
    spec = importlib.util.spec_from_file_location(f"test_{nombre}", ruta)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def test_missing_rechaza_fecha_pasada_antes_de_abrir_bd_o_red(monkeypatch):
    script = _cargar("backfill_schumann_missing")
    ayer = "2026-12-01"
    hoy = datetime(2026, 12, 2, tzinfo=timezone.utc)
    conn = sqlite3.connect(":memory:")

    def conectar(*_args, **_kwargs):
        return conn

    with patch(
        "sentinel_omega.core.schumann_vivo.corte_diario"
    ) as corte, patch.object(script.sqlite3, "connect", side_effect=conectar):
        resultado = script.try_backfill_one_day(ayer, ahora=hoy.timestamp())
    assert resultado is False
    corte.assert_not_called()
    conn.close()


def test_missing_solo_permite_el_corte_del_dia_actual(monkeypatch):
    script = _cargar("backfill_schumann_missing")
    hoy = datetime(2026, 12, 2, 12, tzinfo=timezone.utc)
    conn = sqlite3.connect(":memory:")

    def conectar(*_args, **_kwargs):
        return conn

    with patch(
        "sentinel_omega.core.schumann_vivo.corte_diario",
        return_value={"estado": "en_vivo"},
    ) as corte, patch.object(script.sqlite3, "connect", side_effect=conectar):
        resultado = script.try_backfill_one_day("2026-12-02", ahora=hoy.timestamp())
    assert resultado is True
    corte.assert_called_once()
    conn.close()


def test_diario_actual_conserva_escala_y_procedencia():
    script = _cargar("backfill_schumann_diario")
    conn = sqlite3.connect(":memory:")
    ahora = datetime(2026, 12, 2, 1, 30, tzinfo=timezone.utc)
    meta = {
        "schumann_index_raw": 43.0,
        "calidad": "backup",
        "confidence_score": 45,
        "calibration_factor": None,
        "escala": "resonanceone_index",
        "fuente_timestamp": "2026-12-02T00:00:00Z",
    }
    with patch.object(
        script, "fetch_resonanceone",
        return_value=(None, 43.0, "resonanceone_backup", meta),
    ):
        assert script.backfill_from_resonanceone(
            conn, "2026-12-02", ahora=ahora.timestamp()
        ) is True
    fila = conn.execute(
        "SELECT actividad, escala, fuente_timestamp, atraso_segundos, "
        "sesgo_aplicado FROM view_schumann_diario WHERE fecha='2026-12-02'"
    ).fetchone()
    assert fila == (
        43.0, "resonanceone_index", "2026-12-02T00:00:00Z", 5400.0, None,
    )
    conn.close()


def test_diario_no_consulta_resonanceone_para_fecha_pasada():
    script = _cargar("backfill_schumann_diario")
    conn = sqlite3.connect(":memory:")
    with patch.object(script, "fetch_resonanceone") as fetch:
        resultado = script.backfill_from_resonanceone(conn, "2026-10-28")
    assert resultado is False
    fetch.assert_not_called()
    conn.close()
