"""Duplicados NASA: deduplicar sin tirar observaciones en conflicto."""
import json
import sqlite3

import pandas as pd

from sentinel_omega.infrastructure.pipeline import backcast


def test_duplicados_conflicto_quedan_registrados_sin_sobrescribir(tmp_path, monkeypatch):
    df = pd.DataFrame([
        {"volcano": "Kilauea", "lat": 19.4, "lon": -155.2,
         "fecha": pd.Timestamp("2026-02-15"), "type": "eff", "vei": 1.0, "so2_kt": 11.0},
        {"volcano": "Kilauea", "lat": 19.4, "lon": -155.2,
         "fecha": pd.Timestamp("2026-02-15"), "type": "eff", "vei": 1.0, "so2_kt": 43.0},
        {"volcano": "Otro", "lat": 10.0, "lon": 20.0,
         "fecha": pd.Timestamp("2024-01-01"), "type": "exp", "vei": 2.0, "so2_kt": 1.0},
        {"volcano": "Otro", "lat": 10.0, "lon": 20.0,
         "fecha": pd.Timestamp("2024-01-01"), "type": "exp", "vei": 2.0, "so2_kt": 1.0},
    ])
    monkeypatch.setattr(backcast, "extraer_desgasificacion_volcanica", lambda: df)
    monkeypatch.setattr(backcast, "extraer_btc_yahoo", lambda: pd.DataFrame())
    monkeypatch.setattr(backcast, "nodo_mas_cercano", lambda *_args: {"id": 113})
    salida = backcast.run_backfill_secundario(str(tmp_path / "nasa.db"))
    assert salida["dedup_exactos"] == 1
    assert salida["conflictos"] == 1

    conn = sqlite3.connect(tmp_path / "nasa.db")
    assert conn.execute(
        "SELECT so2_kt FROM tbl_desgasificacion_raw WHERE volcan='Kilauea'"
    ).fetchone()[0] == 11.0
    conflicto = conn.execute(
        "SELECT observaciones_json,motivo FROM tbl_desgasificacion_conflictos "
        "WHERE volcan='Kilauea'"
    ).fetchone()
    assert [r["so2_kt"] for r in json.loads(conflicto[0])] == [11.0, 43.0]
    assert conflicto[1] == "valores_so2_distintos"
    conn.close()
