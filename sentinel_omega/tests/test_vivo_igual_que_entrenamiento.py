"""El ciclo vivo pregunta con la misma vara con que se entrenó (2026-12-16).

Medido ese día en 36 rondas: Bz y viento de 6 h contra 336 h, la magnitud
máxima del mundo contra la del nodo, rayos X de una hora, y beta2 sin
erupciones ni SO2. Aquí se exige que el vector de cada bot salga IDÉNTICO por
los dos caminos, sobre el esquema real.
"""
import logging
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

import sentinel_omega
from sentinel_omega import launcher
from sentinel_omega.core import sismicidad
from sentinel_omega.core.features_onnx import BOT_DIMS, FEATURE_ORDER, vector_para
from sentinel_omega.core.firmas.signature_engine import (
    FEATURE_KEYS, extraer_features_ventana,
)
from sentinel_omega.infrastructure.database.schema import init_database
from sentinel_omega.infrastructure.pipeline import usgs_catalogo
from sentinel_omega.layers.geodynamic.omega import agent as omega

SQL = next(Path(sentinel_omega.__file__).parent.rglob("schema_topologia_cascada.sql"))
AHORA = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0, tzinfo=None)


def _hora(h, formato="%Y-%m-%d %H:%M"):
    return (AHORA - timedelta(hours=h)).strftime(formato)


@pytest.fixture
def conn(tmp_path):
    ruta = str(tmp_path / "real.db")
    init_database(ruta).close()
    c = sqlite3.connect(ruta)
    c.executescript(SQL.read_text(encoding="utf-8"))
    usgs_catalogo.asegurar_columnas(c)
    sismicidad.asegurar_columnas(c)
    # Nodo 7 con 3 grandes y 5 chicos; el 9 con un solo M7.5: el ciclo mira el 7.
    for i, (nodo, h, mag) in enumerate(
            [(7, 10, 4.6), (7, 50, 5.1), (7, 200, 4.9), (9, 30, 7.5)]
            + [(7, 20 * k + 5, 2.6 + k / 10) for k in range(5)]):
        c.execute(
            "INSERT INTO tbl_eventos_sismicos_fuente (usgs_id, time_utc, lat, lon, "
            "mag, id_nodo, topologia_version, event_type) VALUES (?,?,0,0,?,?,'v','earthquake')",
            (f"e{i}", _hora(h, "%Y-%m-%d %H:%M:%S.000000"), mag, nodo))
    sismicidad.reconstruir_todo(c)
    c.executemany(
        "INSERT OR REPLACE INTO fact_clima_legado (timestamp_blk, bz_promedio, "
        "bz_min, viento_solar_avg, viento_solar_max, kp_promedio, kp_max) "
        "VALUES (?,?,?,?,?,?,?)",
        [(_hora(h), -1.0 - (h % 5) / 10, -4.0, 400.0 + h % 7, 480.0, 2.0, 3.0)
         for h in range(1, 336)])
    c.commit()
    yield c
    c.close()


def _runner(bz=-15.0):
    """El feed corto: seis horas, en plena tormenta."""
    omni = pd.DataFrame(
        {"bz_gsm": [bz] * 6, "plasma_speed": [700.0] * 6, "kp_index": [8.0] * 6},
        index=pd.to_datetime([_hora(h) for h in range(6)]))
    return SimpleNamespace(pipeline=SimpleNamespace(_cache={
        "alfa1": {"omni_dataframe": omni}, "beta1": {}, "beta2": {}, "delta": {}}))


@pytest.mark.parametrize("bot", sorted(BOT_DIMS))
def test_el_vector_vivo_es_el_del_entrenamiento(conn, bot, monkeypatch):
    # El vivo toma la hora del reloj al correr y `AHORA` se fija al importar el
    # módulo: si la suite cruza un cambio de hora entre las dos, las ventanas
    # quedan desfasadas una hora y la comparación fallaba sin que el código
    # tuviera nada (visto el 2026-12-22 en alfa1, beta2, loki y omega). Se
    # compara contra la MISMA hora y el MISMO nodo que usó el vivo.
    from sentinel_omega.core.firmas import signature_engine
    original = signature_engine.extraer_features_ventana
    llamadas = []

    def espia(c, ahora, nodo):
        llamadas.append((ahora, nodo))
        return original(c, ahora, nodo)

    monkeypatch.setattr(signature_engine, "extraer_features_ventana", espia)
    vivo = launcher._build_live_features(_runner(), conn)
    assert len(llamadas) == 1, "el vivo no preguntó al extractor"
    hora_vivo, nodo_vivo = llamadas[0]
    assert nodo_vivo == 7, "el vivo debe mirar el nodo con más sismos grandes"
    assert hora_vivo in {_hora(0), _hora(-1)}, "el vivo no preguntó a esta hora"
    esperado = original(conn, hora_vivo, 7)
    assert np.array_equal(vector_para(bot, vivo), vector_para(bot, esperado))
    if bot == "beta1":
        v = dict(zip(FEATURE_ORDER[bot], vector_para(bot, vivo)))
        assert (v["grandes_n30"], v["chicos_n336h"], v["chicos_medidos"]) == (3, 5, 1)
        assert v["sismo_max_mag_win"] == pytest.approx(5.1), "el M7.5 es de otro nodo"


def test_la_tormenta_se_ve_aunque_la_media_de_14_dias_sea_calma(conn):
    vivo = launcher._build_live_features(_runner(), conn)
    assert vivo["bz_mean"] > -2 and vivo["bz_reciente"] == pytest.approx(-15.0)
    assert omega.CLAVES_BZ_TORMENTA[0] == "bz_reciente"
    # La regla mira el reciente; el vector del modelo, el de la ventana.
    assert "bz_reciente" not in omega.CLAVES_BZ
    assert "bz_reciente" not in FEATURE_KEYS
    assert not any("bz_reciente" in orden for orden in FEATURE_ORDER.values())


def test_si_el_extractor_falla_usa_el_feed_y_avisa(conn, monkeypatch, caplog):
    def rota(_):
        raise sqlite3.OperationalError("no such table: x")

    monkeypatch.setattr(launcher, "_rasgos_del_extractor", rota)
    with caplog.at_level(logging.WARNING):
        vivo = launcher._build_live_features(_runner(), conn)
    assert vivo["bz_mean"] == pytest.approx(-15.0)
    assert "no such table: x" in caplog.text


def test_sin_sismos_en_14_dias_usa_el_feed_y_avisa(conn, caplog):
    conn.execute("DELETE FROM mat_sismicidad_hora_nodo")
    with caplog.at_level(logging.WARNING):
        vivo = launcher._build_live_features(_runner(), conn)
    assert vivo["bz_mean"] == pytest.approx(-15.0)
    assert "no hay nodo que mirar" in caplog.text


def test_un_nodo_con_puros_chicos_no_presume_un_maximo_grande(conn):
    conn.execute(
        "INSERT INTO tbl_eventos_sismicos_fuente (usgs_id, time_utc, lat, lon, mag, "
        "id_nodo, topologia_version, event_type) VALUES ('c',?,0,0,4.3,11,'v','earthquake')",
        (_hora(20, "%Y-%m-%d %H:%M:%S.000000"),))
    sismicidad.reconstruir_todo(conn)
    r = extraer_features_ventana(conn, _hora(0), 11)
    assert (r["sismo_count_win"], r["sismo_max_mag_win"]) == (0, 0)
    assert (r["chicos_n336h"], r["chicos_max336h"]) == (1, 4.3)
