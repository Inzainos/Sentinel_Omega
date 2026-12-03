"""La ausencia de SO₂ permanece NULL en ambos escritores volcánicos."""
import sqlite3

import numpy as np
import pandas as pd

from sentinel_omega.infrastructure.pipeline import backcast, topologia_cascada


def _frame():
    return pd.DataFrame([{
        "volcano": "Prueba",
        "lat": 19.0,
        "lon": -97.0,
        "fecha": pd.Timestamp("2024-01-02"),
        "type": "ERUPCION",
        "vei": 3.0,
        "so2_kt": np.nan,
    }])


def test_backfill_secundario_no_convierte_so2_ausente_en_cero(tmp_path, monkeypatch):
    ruta = tmp_path / "backfill.db"
    monkeypatch.setattr(backcast, "extraer_desgasificacion_volcanica", _frame)
    monkeypatch.setattr(
        backcast, "extraer_btc_yahoo", lambda: pd.DataFrame()
    )
    monkeypatch.setattr(
        backcast, "nodo_mas_cercano", lambda *_args: {"id": 1}
    )
    backcast.run_backfill_secundario(str(ruta))
    conn = sqlite3.connect(ruta)
    assert conn.execute(
        "SELECT so2_kt FROM tbl_desgasificacion_raw"
    ).fetchone()[0] is None
    conn.close()


def test_topologia_no_convierte_so2_ausente_en_cero(monkeypatch):
    monkeypatch.setattr(
        topologia_cascada, "fetch_volcanes_nasa",
        lambda: _frame().drop(columns=["so2_kt"]),
    )
    monkeypatch.setattr(
        topologia_cascada, "calcular_version_topologia", lambda: "test-v1"
    )
    monkeypatch.setattr(
        "sentinel_omega.core.shared.geometria_uvg.nodo_mas_cercano",
        lambda *_args: {"id": 1},
    )
    conn = sqlite3.connect(":memory:")
    conn.execute(
        "CREATE TABLE tbl_eventos_volcanicos_fuente ("
        "evento_id TEXT PRIMARY KEY, volcan TEXT, fecha TEXT, lat REAL, "
        "lon REAL, tipo_erupcion TEXT, vei REAL, so2_kt REAL, id_nodo INTEGER, "
        "topologia_version TEXT, updated_at TEXT)"
    )
    assert topologia_cascada.poblar_eventos_volcanicos_fuente(
        conn, dry_run=False
    ) == 1
    assert conn.execute(
        "SELECT so2_kt FROM tbl_eventos_volcanicos_fuente"
    ).fetchone()[0] is None
    conn.close()
