"""Capa ETL, número 1: la vara viva (2026-12-22)."""
import dataclasses
import random
import sqlite3
import time

import pytest

from sentinel_omega.core.precursor.baseline import evaluar_veredictos
from sentinel_omega.infrastructure import etl
from sentinel_omega.infrastructure.etl import vara as V

BOTS = ["alfa1", "delta", "padre"]


def _base(filas, ruta=":memory:"):
    c = sqlite3.connect(ruta)
    c.execute("CREATE TABLE TBL_JUEZ_AUDITORIA (id INTEGER PRIMARY KEY, timestamp REAL, "
              "bot_name TEXT, verdad TEXT, resultado TEXT, fase TEXT, en_vivo INTEGER)")
    c.execute("CREATE VIEW viva_real AS SELECT * FROM TBL_JUEZ_AUDITORIA WHERE fase='viva'")
    c.executemany("INSERT INTO TBL_JUEZ_AUDITORIA (timestamp, bot_name, verdad, resultado, "
                  "fase, en_vivo) VALUES (?,?,?,?,?,?)", filas)
    etl.asegurar(c)
    c.commit()
    return c


def _azar(n=400, semilla=7):
    rnd = random.Random(semilla)
    ahora = time.time()
    filas = []
    for _ in range(n):
        filas.append((ahora - rnd.uniform(0, 40) * 86400, rnd.choice(BOTS),
                      rnd.choice(["sin eventos M4.5+", "M5.1 nodo 3", "", None, "sin eventos",
                                  "sin evento cerca, M5 lejos"]),
                      rnd.choice(["ACIERTO", "FALLO", "FALSO_POSITIVO", "PENDIENTE"]),
                      rnd.choice(["viva", "viva", "viva", "pre_x"]),
                      rnd.choice([1, 1, 1, 0, None])))
    return filas


def _referencia(filas, bot=None, desde=None):
    pares = [(v, r) for ts, b, v, r, fase, en in filas
             if fase == "viva" and (en is None or en == 1) and r != "PENDIENTE"
             and v not in (None, "") and (bot is None or b == bot)
             and (desde is None or ts >= desde)]
    return evaluar_veredictos(pares)


@pytest.mark.parametrize("semilla", [1, 2, 3])
def test_la_vista_es_la_vara_canonica(semilla):
    filas = _azar(semilla=semilla)
    c = _base(filas)
    for bot in [None] + BOTS:
        for dias in (None, 7, 30, 12):
            desde = None if dias is None else time.time() - dias * 86400
            ref = _referencia(filas, bot, desde)
            got = V.resultado(c, bot, dias)
            if ref is None:
                assert got is None
                continue
            for campo in dataclasses.fields(ref):
                a, b = getattr(ref, campo.name), getattr(got, campo.name)
                assert (a is None) == (b is None), (bot, dias, campo.name)
                if a is not None:
                    assert a == pytest.approx(b, abs=1e-12), (bot, dias, campo.name)
            assert got.veredicto == ref.veredicto


def test_se_excluyen_vacias_duplicadas_pendientes_y_entrenamiento():
    ahora = time.time()
    c = _base([
        (ahora, "delta", "sin eventos", "FALSO_POSITIVO", "viva", 1),
        (ahora, "delta", "", "ACIERTO", "viva", 1),            # sin verdad
        (ahora, "delta", "M6", "ACIERTO", "viva", 0),          # duplicado del 27-sep
        (ahora, "delta", "M6", "PENDIENTE", "viva", 1),
        (ahora, "delta", "M6", "ACIERTO", "pre_2026", 1),      # entrenamiento
    ])
    f = V.vara(c, "delta")
    assert (f["ventanas"], f["falsos_positivos"], f["aciertos"]) == (1, 1, 0)
    assert f["ganancia"] is None and f["asertividad"] == 0.0


def test_sin_veredictos_no_hay_fila():
    c = _base([])
    assert V.vara(c) is None and V.resultado(c, "padre") is None


def test_el_digesto_lee_la_capa(tmp_path):
    from sentinel_omega.infrastructure.messaging.consenso_vigilante import get_vara_juez
    ruta = tmp_path / "d.db"
    ahora = time.time()
    _base([(ahora, "padre", "M6", "ACIERTO", "viva", 1),
           (ahora, "padre", "sin eventos", "FALSO_POSITIVO", "viva", 1),
           (ahora, "padre", "", "ACIERTO", "viva", 1)],      # la vacía ya no cuenta
          str(ruta)).close()
    txt = get_vara_juez(str(ruta))
    assert "en 2 ventanas" in txt and "1 con evento" in txt
