"""Contrato del tablero por módulo (A7, 2026-12-14): orden de Doc(6), ninguna
pestaña perdida, asertividad junto a Molchan, correlación sin constantes."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "infrastructure" / "dashboard" / "dash"))
pytest.importorskip("dash")
import vistas_por_bot as vb  # noqa: E402


def test_orden_doc6_y_ninguna_pestana_perdida():
    tabs = [{"id": i, "label": i} for i in
            ["tab-loteria", "tab-presentacion", "tab-padre", "tab-operacion", "tab-reportes", "tab-x-nueva"]]
    out = vb.ordenar_tabs(tabs)
    assert [t["id"] for t in out] == ["tab-presentacion", "tab-operacion", "tab-padre",
                                     "tab-reportes", "tab-loteria", "tab-x-nueva"]
    assert out[-1]["seccion"] == "Otras"
    secs = [s for s, _ in vb.SECCIONES]
    assert secs[:10] == ["Inicio", "Operación", "Red VG 3D", "SNT", "Beta", "Alfa", "Delta",
                         "Padre", "Reportes", "Auditoría"]


def test_la_vara_se_lee_de_la_capa_etl_y_cuenta_las_falsas_alarmas():
    """2026-12-22: el Dash ya no calcula la vara; la lee de `v_out_vara_viva*`.
    La pestaña ASERTIVIDAD daba A/(A+F) y Delta salía con 100 %."""
    import sqlite3
    import time
    from sentinel_omega.infrastructure import etl
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE TBL_JUEZ_AUDITORIA (id INTEGER PRIMARY KEY, timestamp REAL, "
              "bot_name TEXT, verdad TEXT, resultado TEXT, fase TEXT, en_vivo INTEGER)")
    c.execute("CREATE VIEW viva_real AS SELECT * FROM TBL_JUEZ_AUDITORIA WHERE fase='viva'")
    ahora = time.time()
    filas = [("delta", "sin eventos", "FALSO_POSITIVO")] * 3 + [("delta", "M6 en nodo 3", "ACIERTO")]
    c.executemany("INSERT INTO TBL_JUEZ_AUDITORIA (timestamp, bot_name, verdad, resultado, fase, "
                  "en_vivo) VALUES (?,?,?,?, 'viva', 1)", [(ahora - 60, *f) for f in filas])
    etl.asegurar(c)
    for dias in (None, 7, 30):
        fila = c.execute(vb.sql_vara(dias, 1), ("delta",)).fetchone()
        cols = [d[0] for d in c.execute(vb.sql_vara(dias, 1), ("delta",)).description]
        r = dict(zip(cols, fila))
        assert r["ventanas"] == 4 and r["falsos_positivos"] == 3
        assert r["asertividad"] == pytest.approx(0.25)      # no 1.0
        assert r["asertividad_muda"] == pytest.approx(0.75)
        assert r["ganancia"] == pytest.approx(1.0)


def test_correlacion_descarta_constantes():
    h = np.arange(100) * 3600.0
    rng = np.random.default_rng(1)
    s = rng.random(100)
    votos = pd.concat([
        pd.DataFrame({"timestamp": h, "bot_name": "a", "confianza": s}),
        pd.DataFrame({"timestamp": h, "bot_name": "b", "confianza": s * 2}),
        pd.DataFrame({"timestamp": h, "bot_name": "c", "confianza": 0.3}),
    ])
    c = vb.matriz_correlacion(votos)
    assert "c" not in c.columns
    assert c.loc["a", "b"] == pytest.approx(1.0)


def test_graficas_no_se_pierden_por_truthiness():
    # Regresión 2026-12-14: un dcc.Graph sin hijos es «falso»; `if graf` lo descartaba.
    from dash import dcc
    assert not bool(dcc.Graph(figure={}))
    src = (Path(vb.__file__)).read_text(encoding="utf-8")
    for nombre in ("fig", "graf", "heat"):
        assert f"if {nombre} else" not in src


def test_antipoda():
    n = pd.DataFrame({"node_id": [1, 2, 3], "nombre": ["A", "B", "C"],
                      "lat": [10.0, -10.0, 50.0], "lon": [20.0, -160.0, 0.0]})
    a = vb.antipoda_mas_cercano(n).set_index("node_id")
    assert a.loc[1, "simetrico_id"] == 2 and a.loc[1, "dist_a_antipoda_km"] < 1
