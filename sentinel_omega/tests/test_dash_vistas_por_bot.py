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


def test_ganancia_molchan_sin_denominador_es_nan():
    df = pd.DataFrame({"bot_name": ["a"] * 4 + ["b"] * 2,
                       "predijo_evento": [1, 1, 0, 0, 0, 0],
                       "evento_ocurrio": [1, 0, 1, 0, 1, 1]})
    df["acierto_evento"] = df["predijo_evento"] * df["evento_ocurrio"]
    g = vb.ganancia_molchan(df).set_index("bot_name")
    assert g.loc["a", "hit_rate"] == pytest.approx(0.5)
    assert g.loc["a", "alarma"] == pytest.approx(0.5)
    assert g.loc["a", "ganancia"] == pytest.approx(1.0)
    assert np.isnan(g.loc["b", "ganancia"])  # nunca alarmó: sin dato, no 0


def test_asertividad_cuenta_fp_y_fallo():
    df = pd.DataFrame({"bot_name": ["x"] * 4, "resultado": ["ACIERTO", "ACIERTO", "FALLO", "FALSO_POSITIVO"]})
    r = vb.asertividad(df).iloc[0]
    assert r["resueltos"] == 4 and r["asertividad"] == pytest.approx(0.5)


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
