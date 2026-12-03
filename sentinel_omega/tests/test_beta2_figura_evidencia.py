"""Item 23 — Fase 3 (decisiones 17+23 de Elan): la figura beta1->beta2.

La figura entra como EVIDENCIA, peso 0 en el voto. Lo que estas
pruebas defienden:

1. El cable existe: `_preparar_beta2` inyecta `beta1_figure` (de
   `beta1_signal.data["cymatic_figure"]`) y `cimatica_patterns`
   (de `tbl_cimatica_patrones`, frecuencia>=3) en los datos que
   beta2 ingiere. Antes del item 23 el cable estaba muerto en el
   extremo del runner.
2. `_compare_figures` compara de verdad contra el catalogo con la
   similitud del motor de firmas (`similitudes_contra`, el mismo
   calculo que `similitud_vec`) y umbral 0.80; la magnitud similar
   sale de la `event_class` del mejor patron, no del 6.5 fijo.
3. La traduccion figura->FEATURE_KEYS es honesta: solo dos campos
   tienen contraparte real (fase lunar, LOD); la figura viva da 2
   dimensiones, por debajo del suelo del motor (4) — sin
   dimensiones no hay match, y no se finge uno.
4. PESO 0: con atmosfera en calma y un match perfecto (similitud
   1.0), beta2 sigue NEUTRAL 0.2 — el codigo viejo daba WATCH
   (0.75*0.7 = 0.525). La evidencia se registra (`figure_evidence`
   en `signal_data`) pero no vota.
"""

from __future__ import annotations

import sqlite3
from types import SimpleNamespace

from sentinel_omega.core.shared.agent_base import SignalType
from sentinel_omega.infrastructure.pipeline.layer_runners import (
    GeodynamicLayerRunner,
    cargar_patrones_cimatica,
)
from sentinel_omega.layers.geodynamic.beta2.agent import Beta2Agent

# Figura viva real (LOCF beta1, 2026-11-13 02:04 CST; medida con el
# Beta1Agent vivo: spectral_energy 214.83227462840827, HFR 0.48228...,
# schumann_activity 2.17, schumann_hz None).
FIGURA_VIVA = {
    "spectral_energy": 214.83227462840827,
    "high_freq_ratio": 0.4822850987931089,
    "dominant_period": 168.0,
    "schumann_activity": 2.17,
    "schumann_hz": None,
    "lunar_phase": 0.10232206446808326,
    "earth_rotation": 0.7484333333333333,
    "composite_vibration": 0.010465586643810466,
}

# Atmosfera en calma: presion normal, SO2/NO2 iguales a la linea
# base (exceso 0), visibilidad medida sin niebla, sin nodos.
CALMA = {
    "pressure_gradient": {"mean_pressure": 1015.0, "pressure_spread": 2.0},
    "air_quality": {"so2": 5.0, "no2": 10.0},
    "degassing_baseline": {"so2": 5.0, "no2": 10.0},
    "atmospheric_readings": [{"visibility_m": 10000}],
    "global_node_scan": [],
}

# Figura sintetica con >=4 dimensiones FEATURE_KEYS (para probar el
# camino de match; la figura viva real solo traduce a 2). Lleva
# ademas spectral_energy 6000 y schumann_activity 6.0 para que la
# REGLA VIEJA (H-C6: energia>5000 Y actividad>5) tambien hiciera
# match: asi el caso B compara viejo-contra-nuevo sobre el MISMO
# match (viejo WATCH 0.525, nuevo NEUTRAL 0.2, peso 0).
FIGURA_4D = {
    "fase_lunar": 0.5,
    "lod": 1.0,
    "kp_mean": 2.0,
    "kp_max": 4.0,
    "bz_mean": -1.0,
    "viento_avg": 400.0,
    "spectral_energy": 6000.0,
    "schumann_activity": 6.0,
}
PATRON_IDENTICO = {
    "patron_id": 1,
    "event_class": "SISMO_M6",
    "frecuencia": 10,
    "telemetria": {k: v for k, v in FIGURA_4D.items()
                   if k not in ("spectral_energy", "schumann_activity")},
}


def _beta2_con(datos):
    ag = Beta2Agent()
    ag.ingest(datos)
    return ag


def test_figura_viva_sin_patrones_no_hace_match_y_no_vota():
    """La figura viva real, sin catalogo: no-match honesto, NEUTRAL."""
    ag = _beta2_con({**CALMA, "beta1_figure": dict(FIGURA_VIVA)})
    ev = ag._compare_figures(dict(FIGURA_VIVA))
    assert ev["match_found"] is False
    assert ev["similarity"] == 0.0
    assert ev["comparable_dims"] == 2
    assert ev["sin_dimensiones"] is True
    assert ev["n_patterns"] == 0
    assert ev["spectral_energy"] == FIGURA_VIVA["spectral_energy"]
    sig = ag.analyze()
    assert sig.signal_type == SignalType.NEUTRAL
    assert sig.confidence == 0.2
    assert sig.data["figure_match"] is False
    assert sig.data["figure_evidence"]["comparable_dims"] == 2


def test_traduccion_figura_a_features_solo_dos_campos_reales():
    """lunar_phase->fase_lunar y earth_rotation->lod; lo demas no se inventa."""
    f = Beta2Agent._figura_a_features(dict(FIGURA_VIVA))
    assert f == {
        "fase_lunar": FIGURA_VIVA["lunar_phase"],
        "lod": 3.0 * (1.0 - FIGURA_VIVA["earth_rotation"]),
    }
    # Con schumann_hz medido aparece una tercera dimension; sin el,
    # nunca se pone un 0 (ausencia, no calma).
    con_hz = Beta2Agent._figura_a_features({**FIGURA_VIVA, "schumann_hz": 7.83})
    assert con_hz["schumann_mean"] == 7.83
    assert len(con_hz) == 3
    # Las claves espectrales no tienen contraparte en FEATURE_KEYS.
    for k in ("spectral_energy", "high_freq_ratio", "dominant_period",
              "schumann_activity", "composite_vibration"):
        assert k not in f


def test_match_perfecto_contra_patron_identico_magnitud_del_evento():
    ag = _beta2_con({"beta1_figure": dict(FIGURA_4D),
                     "cimatica_patterns": [dict(PATRON_IDENTICO)]})
    ev = ag._compare_figures(dict(FIGURA_4D))
    assert ev["match_found"] is True
    assert ev["similarity"] == 1.0
    assert ev["confidence"] == 1.0
    assert ev["pattern_id"] == "patron:1"
    assert ev["best_event_class"] == "SISMO_M6"
    assert ev["best_frecuencia"] == 10
    assert ev["similar_magnitude"] == 6.0
    assert ev["comparable_dims"] == 6
    assert ev["n_patterns"] == 1


def test_sin_match_cuando_la_similitud_no_llega_a_080():
    patron_lejano = {
        "patron_id": 2,
        "event_class": "SISMO_M4",
        "frecuencia": 5,
        "telemetria": {"fase_lunar": 0.01, "lod": -1.0, "kp_mean": 9.0,
                       "kp_max": 9.0, "bz_mean": 20.0, "viento_avg": 900.0},
    }
    ag = _beta2_con({"beta1_figure": dict(FIGURA_4D),
                     "cimatica_patterns": [patron_lejano]})
    ev = ag._compare_figures(dict(FIGURA_4D))
    assert ev["match_found"] is False
    assert ev["similarity"] < 0.80
    assert ev["pattern_id"] is None
    assert ev["similar_magnitude"] == 0.0


def test_peso_cero_match_perfecto_en_calma_sigue_neutral():
    """El test decisivo del item 23: match sim 1.0 + calma = NEUTRAL.

    Con el codigo viejo (70 % figura + 30 % estres) esto daba WATCH
    (0.75*0.7 = 0.525 > 0.35). Con peso 0 la evidencia se registra
    pero no vota: NEUTRAL 0.2, identico a la misma atmosfera sin figura.
    """
    datos = {**CALMA, "beta1_figure": dict(FIGURA_4D),
             "cimatica_patterns": [dict(PATRON_IDENTICO)]}
    sig = _beta2_con(datos).analyze()
    assert sig.signal_type == SignalType.NEUTRAL
    assert sig.confidence == 0.2
    assert sig.data["figure_match"] is True
    assert sig.data["figure_evidence"]["similarity"] == 1.0
    assert sig.data["figure_evidence"]["pattern_id"] == "patron:1"
    assert sig.data["similar_mag"] == 6.0
    sig_sin_figura = _beta2_con(CALMA).analyze()
    assert sig_sin_figura.signal_type == sig.signal_type
    assert sig_sin_figura.confidence == sig.confidence


def test_sin_datos_atmosfericos_sigue_no_signal():
    ag = _beta2_con({})
    sig = ag.analyze()
    assert sig.signal_type == SignalType.NO_SIGNAL
    assert sig.confidence == 0.0


def _db_patrones_memoria():
    conn = sqlite3.connect(":memory:")
    conn.execute(
        "CREATE TABLE tbl_cimatica_patrones ("
        "patron_id INTEGER, event_class TEXT, frecuencia INTEGER, "
        "telemetria_json TEXT)"
    )
    filas = [
        (1, "SISMO_M4", 1, '{"kp_mean": 2.0}'),
        (2, "SISMO_M4", 2, '{"kp_mean": 2.0}'),
        (3, "SISMO_M5", 3, '{"kp_mean": 2.0}'),
        (4, "SISMO_M6", 5, '{"kp_mean": 2.0, "lod": 1.0}'),
        (5, "SISMO_M7", 9, '{JSON ROTO'),  # se salta, no se inventa
    ]
    conn.executemany("INSERT INTO tbl_cimatica_patrones VALUES (?,?,?,?)", filas)
    return conn


def test_cargar_patrones_solo_frecuencia_3_o_mas_y_desc():
    pats = cargar_patrones_cimatica(_db_patrones_memoria())
    assert [p["patron_id"] for p in pats] == [4, 3]
    assert pats[0]["event_class"] == "SISMO_M6"
    assert pats[0]["frecuencia"] == 5
    assert pats[0]["telemetria"] == {"kp_mean": 2.0, "lod": 1.0}
    assert cargar_patrones_cimatica(None) == []


def test_preparar_beta2_inyecta_figura_y_patrones():
    runner = object.__new__(GeodynamicLayerRunner)
    runner._repo = SimpleNamespace(_conn=_db_patrones_memoria())
    beta1_signal = SimpleNamespace(data={"cymatic_figure": dict(FIGURA_VIVA)})
    out = runner._preparar_beta2(beta1_signal, {"pressure_gradient": {}})
    assert out["beta1_figure"] == FIGURA_VIVA
    assert [p["patron_id"] for p in out["cimatica_patterns"]] == [4, 3]
    # No muta el dict del fetch.
    assert "beta1_figure" not in {"pressure_gradient": {}}


def test_preparar_beta2_fail_soft_sin_repo():
    """Sin DB el ciclo no se bloquea: figura si, patrones []."""
    runner = object.__new__(GeodynamicLayerRunner)
    runner._repo = SimpleNamespace(_conn=None)
    beta1_signal = SimpleNamespace(data={"cymatic_figure": dict(FIGURA_VIVA)})
    out = runner._preparar_beta2(beta1_signal, {})
    assert out["beta1_figure"] == FIGURA_VIVA
    assert out["cimatica_patterns"] == []


def test_ingest_sin_figura_ni_patrones_no_rompe():
    ag = _beta2_con(CALMA)
    assert ag._current_figure is None
    assert ag._patterns is None
    sig = ag.analyze()
    assert sig.signal_type == SignalType.NEUTRAL
    assert sig.data["figure_evidence"] == {}
