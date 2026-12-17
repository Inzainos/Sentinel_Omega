"""La cimática conoce a los sismos chicos, pero su prioridad es del mínimo de
los bots (M4.5) para arriba (el Capitán, 2026-12-17).

Tras cargar 280 mil sismos M2.5-4.4, la etiqueta de cada patrón era la del
PRIMER evento que lo vio: 17 mil de los 23 mil patrones consistentes quedaron
como víspera de un sismo chico, y beta2 y el Padre comparaban contra eso.
"""
import sqlite3
from unittest.mock import patch

import pytest

from sentinel_omega.core.firmas import biblioteca_cimatica as bc
from sentinel_omega.core.firmas import cimatica
from sentinel_omega.infrastructure.pipeline.entrenamiento import es_prioridad, rango_clase
from sentinel_omega.infrastructure.pipeline.layer_runners import cargar_patrones_cimatica
from sentinel_omega.layers.geodynamic.beta2.agent import Beta2Agent
from sentinel_omega.tests.test_beta2_figura_evidencia import FIGURA_4D, PATRON_IDENTICO
from sentinel_omega.tests.test_biblioteca_cimatica import FEAT_A, _conn_minima

F = {"kp_max": 30.0}


def _clase(conn):
    return conn.execute("SELECT event_class FROM tbl_cimatica_patrones").fetchone()[0]


def test_el_orden_de_prioridad():
    assert [rango_clase(c) for c in (None, "SISMO_M2_obs", "SISMO_M4_obs", "SISMO_M4",
                                      "SISMO_M5_low", "SISMO_M5", "SISMO_M6", "SISMO_M7")] \
        == [0, 1, 1, 2, 3, 4, 5, 6]
    assert es_prioridad("ERUPCION_VEI3") and es_prioridad("TORMENTA_Kp6")
    assert not es_prioridad(None) and not es_prioridad("SISMO_M3_obs")


@pytest.mark.parametrize("orden, queda", [
    (("SISMO_M2_obs", "SISMO_M6"), "SISMO_M6"),
    (("SISMO_M6", "SISMO_M2_obs"), "SISMO_M6"),
    (("SISMO_M5", "SISMO_M4", "SISMO_M3_obs"), "SISMO_M5"),
    ((None, "SISMO_M3_obs"), "SISMO_M3_obs"),
])
def test_la_etiqueta_es_la_del_evento_mayor_no_la_del_primero(orden, queda):
    conn = sqlite3.connect(":memory:")
    for c in orden:
        cimatica.registrar_snapshot(conn, F, event_class=c, silencioso=True)
    assert _clase(conn) == queda


def test_beta2_carga_primero_lo_que_importa():
    conn = sqlite3.connect(":memory:")
    cimatica._ensure_tabla(conn)
    conn.executemany(
        "INSERT INTO tbl_cimatica_patrones (clave, clave_h, event_class, frecuencia) "
        "VALUES (?,?,?,?)",
        [(k, cimatica.clave_hash(k), c, f) for k, c, f in
         [("a", "SISMO_M2_obs", 900), ("b", "SISMO_M3_obs", 800), ("c", "SISMO_M4", 3),
          ("d", None, 50)]])
    assert [p["event_class"] for p in cargar_patrones_cimatica(conn, limite=2)] \
        == [None, "SISMO_M4"]


def test_beta2_cuenta_al_grande_y_solo_identifica_al_chico():
    chico = {**PATRON_IDENTICO, "patron_id": 2, "event_class": "SISMO_M3_obs",
             "frecuencia": 99}
    grande = {**PATRON_IDENTICO, "telemetria": {**PATRON_IDENTICO["telemetria"],
                                                 "kp_max": 4.4}}
    ag = Beta2Agent()
    ag.ingest({"beta1_figure": dict(FIGURA_4D), "cimatica_patterns": [chico, grande]})
    ev = ag._compare_figures(dict(FIGURA_4D))
    assert ev["best_event_class"] == "SISMO_M6" and ev["match_found"]
    assert 0.8 <= ev["similarity"] < 1.0
    assert ev["identifica_chico"] == {"event_class": "SISMO_M3_obs", "similarity": 1.0}


def test_beta2_con_puros_chicos_no_hace_match():
    chico = {**PATRON_IDENTICO, "event_class": "SISMO_M2_obs"}
    ag = Beta2Agent()
    ag.ingest({"beta1_figure": dict(FIGURA_4D), "cimatica_patterns": [chico]})
    ev = ag._compare_figures(dict(FIGURA_4D))
    assert ev["match_found"] is False and ev["best_event_class"] is None
    assert ev["identifica_chico"]["event_class"] == "SISMO_M2_obs"


@patch("sentinel_omega.core.firmas.signature_engine.extraer_features_ventana")
def test_el_padre_reporta_la_vispera_grande_aunque_haya_20_chicas_identicas(mock):
    bc._CONSULTA_CACHE.clear()
    """Una víspera chica idéntica y 24 figuras chicas más parecidas que la grande."""
    otra = {**FEAT_A, "bz_mean": -8.0}
    figura = {30: otra, 1: FEAT_A}
    figura.update({d: {**FEAT_A, f"x{d}": 1.0} for d in range(2, 26)})
    eventos = [(f"2020-01-{d:02d} 00:00", d, 3.1) for d in range(1, 26)]
    eventos.append(("2020-02-01 00:00", 30, 6.2))
    mock.side_effect = lambda conn, ts, nodo: dict(figura[nodo])
    conn = _conn_minima(eventos)
    bc.construir_biblioteca(conn)
    ev = bc.cimatica_evidencia(conn, dict(FEAT_A))
    assert ev["mejor_clase"] == "SISMO_M6" and not ev["match_exacto"]
    assert [t["clase"] for t in ev["top"]] == ["SISMO_M6"]
    assert ev["identifica_chico"] == {"clase": "SISMO_M3_obs", "sim": 1.0}
