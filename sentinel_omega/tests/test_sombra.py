"""Modelos de sombra (GO del Capitán 2026-12-14): siempre opinan, el Juez los
califica y el peso del voto sale de su ganancia en vivo."""
import json
import sqlite3

import pytest

from sentinel_omega.core import sombra


@pytest.fixture
def conn():
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE TBL_JUEZ_AUDITORIA (bot_name TEXT, verdad TEXT, resultado TEXT,"
              " detalles_json TEXT, fase TEXT, en_vivo INTEGER, created_at TEXT)")
    return c


def _fila(c, senal, evento, fase="viva", en_vivo=1, bot="beta1"):
    verdad = ("1 eventos en ventana de 2h (máx M4.8, nodos de la predicción)" if evento
              else "sin eventos en ventana de 2h (nodos de la predicción)")
    c.execute("INSERT INTO TBL_JUEZ_AUDITORIA VALUES (?,?,?,?,?,?,datetime('now','-1 day'))",
              (bot, verdad, "ACIERTO", json.dumps({"sombra_senal": senal}), fase, en_vivo))


def test_modelo_con_habilidad_gana_peso(conn):
    # 20 eventos: alarma en 16; 180 calmas: alarma en 20 → G = 0.8 / 0.18 ≈ 4.44
    for i in range(20):
        _fila(conn, "watch" if i < 16 else "neutral", True)
    for i in range(180):
        _fila(conn, "watch" if i < 20 else "neutral", False)
    m = sombra.medir_sombra(conn, "beta1")
    assert m["eventos"] == 20 and m["alarmas"] == 36 and m["aciertos"] == 16
    assert m["ganancia"] == pytest.approx((16 / 20) / (36 / 200), rel=1e-3)
    assert m["p"] < 0.05
    assert m["peso"] == pytest.approx(1 - 1 / m["ganancia"], abs=1e-3)


def test_alarmar_siempre_no_gana_peso(conn):
    for i in range(30):
        _fila(conn, "watch", i < 5)
    m = sombra.medir_sombra(conn, "beta1")
    assert m["ganancia"] == pytest.approx(1.0)
    assert m["peso"] == 0.0


def test_pocos_datos_no_significativos_no_votan(conn):
    _fila(conn, "watch", True)
    _fila(conn, "neutral", False)
    _fila(conn, "neutral", False)
    m = sombra.medir_sombra(conn, "beta1")
    assert m["ganancia"] > 1 and m["p"] >= 0.05
    assert m["peso"] == 0.0


def test_solo_filas_vivas_cuentan(conn):
    for _ in range(50):
        _fila(conn, "watch", True, fase="backcast")
        _fila(conn, "watch", True, en_vivo=0)
    assert sombra.medir_sombra(conn, "beta1")["n"] == 0
