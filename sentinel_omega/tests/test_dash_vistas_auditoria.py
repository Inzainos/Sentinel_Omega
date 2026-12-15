"""Contrato de las vistas D1–D4 del Dash (auditoría docs originales 2026-12-14).

Anclado a comportamiento: hueco = NULL (no cero), percentil contra la
historia, lista blanca de reportes, fases antes/durante/después y figura
determinista idéntica al componente React (valores fijados contra node).
"""
import sys
from pathlib import Path

import pandas as pd
import pytest

DASH_DIR = Path(__file__).resolve().parents[1] / "infrastructure" / "dashboard" / "dash"
sys.path.insert(0, str(DASH_DIR))
pytest.importorskip("dash")
import vistas_auditoria as va  # noqa: E402


def test_figura_igual_al_tsx():
    # Valores obtenidos ejecutando el fnv1a/mulberry32 del TSX con node.
    assert va.fnv1a("abc") == 440920331
    r = va.prng(va.fnv1a("btc_ret_win:-5|vix:6"))
    assert f"{r():.12f}" == "0.942209862638"
    assert va.fnv1a("ñandú→Δ") == 945195891
    assert va.figura_svg("x") == va.figura_svg("x")
    assert va.figura_svg("x") != va.figura_svg("y")
    assert va.figura_svg(None) is None


def _raw(dias, mag=5.0, faltan=()):
    filas = []
    for d in pd.date_range("2000-01-01", periods=dias, freq="D"):
        if d.strftime("%Y-%m-%d") in faltan:
            continue
        filas.append({"timestamp_blk": d.strftime("%Y-%m-%d 03:00"), "sismo_max_mag": mag})
    return pd.DataFrame(filas)


def test_hueco_de_ingesta_es_nan_no_cero():
    diaria = va.serie_energia_diaria(_raw(10, faltan=("2000-01-05",)))
    assert pd.isna(diaria[pd.Timestamp("2000-01-05")])
    assert diaria[pd.Timestamp("2000-01-04")] == pytest.approx(va.energia_joules(5.0))


def test_bajo_el_piso_es_cero_medido():
    diaria = va.serie_energia_diaria(_raw(3, mag=4.0))
    assert (diaria == 0.0).all()


def test_ventana_con_huecos_da_sin_dato():
    faltan = tuple(d.strftime("%Y-%m-%d") for d in pd.date_range("2000-03-01", periods=5))
    raw = _raw(70, faltan=faltan)
    # la última ventana cubre del 2000-02-10 al 2000-03-10 → 5 huecos → 25 < 27
    raw = raw[raw["timestamp_blk"] <= "2000-03-10 23:59"]
    c = va.carga_estimada(va.serie_energia_diaria(raw))
    assert c["percentil"] is None and c["energia_j"] is None
    assert c["n_ventanas"] > 0


def test_percentil_sube_con_energia():
    raw = _raw(400, mag=5.0)
    base = va.carga_estimada(va.serie_energia_diaria(raw))
    raw2 = raw.copy()
    raw2.loc[raw2.index[-1], "sismo_max_mag"] = 7.5
    alto = va.carga_estimada(va.serie_energia_diaria(raw2))
    assert alto["percentil"] == pytest.approx(100.0)
    assert alto["percentil"] > 50.0 >= 0
    assert base["mag_eq"] == pytest.approx(va.magnitud_equivalente(30 * va.energia_joules(5.0)))


def test_fases_de_traza():
    ts = 1_000_000.0
    votos = pd.DataFrame([
        {"timestamp": ts - 7200, "bot_name": "alfa1", "prediccion": "watch", "confianza": 0.4},
        {"timestamp": ts + 10, "bot_name": "alfa1", "prediccion": "neutral", "confianza": 0.2},
        {"timestamp": ts + 7200, "bot_name": "alfa1", "prediccion": "alert", "confianza": 0.9},
    ])
    t = va.resumen_traza(votos, ts)
    fases = dict(zip(t["fase_evento"], t["no_neutrales"]))
    assert fases == {"antes": 1, "durante": 0, "después": 1}
    assert list(t["fase_evento"]) == ["antes", "durante", "después"]


def test_reportes_lista_blanca(tmp_path):
    (tmp_path / "REPORTE_SEMANAL.md").write_text("# S\n![g](graficas/x.png)\n", encoding="utf-8")
    (tmp_path / "historial" / "2026").mkdir(parents=True)
    (tmp_path / "historial" / "2026" / "a.md").write_text("h", encoding="utf-8")
    (tmp_path.parent / "secreto.md").write_text("no", encoding="utf-8")
    vals = {r["value"] for r in va.listar_reportes(tmp_path)}
    assert vals == {"REPORTE_SEMANAL.md", "historial/2026/a.md"}
    assert va.leer_reporte(tmp_path, "../secreto.md") is None
    texto = va.leer_reporte(tmp_path, "REPORTE_SEMANAL.md")
    assert "![" not in texto and "estado/graficas/x.png" in texto
