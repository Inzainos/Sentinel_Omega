"""Mini app en lenguaje claro (2026-12-15): snapshot, textos, URL y página."""
import json
import re
import sqlite3
import time
from pathlib import Path

import numpy as np
import pytest

from sentinel_omega.core.precursor.risk_calculator import RISK_THRESHOLDS
from sentinel_omega.core.precursor.scanner import PrecursorScanner
from sentinel_omega.core.precursor.semaforo import (
    ORDEN, color_sistema, reglas_txt, semaforo)
from sentinel_omega.infrastructure.messaging import consenso_vigilante as cv
from sentinel_omega.infrastructure.messaging import lenguaje_claro as claro
from sentinel_omega.infrastructure.messaging import plantillas_concilio as pc
from sentinel_omega.infrastructure.pipeline.entrenamiento import _event_class

MINI = Path(__file__).resolve().parents[2] / "sentinel_experto/static/mini.html"


@pytest.mark.parametrize("mag,txt,exigible", [
    (2.5, "sismo M2.0–2.9", False), (3.5, "sismo M3.0–3.9", False),
    (4.2, "sismo M4.0–4.4", False), (4.7, "sismo M4.5–4.9", False),
    (5.2, "sismo M5.0–5.4", False), (5.7, "sismo M5.5–5.9", True),
    (6.5, "sismo M6.0–6.9", True), (7.8, "sismo M7 o mayor", True)])
def test_evento_sigue_a_las_clases_del_entrenamiento(mag, txt, exigible):
    clase = _event_class(mag)
    assert claro.evento_txt(clase) == txt
    assert claro.evento_exigible(clase) is exigible


def test_lo_desconocido_se_ensena_tal_cual_y_lo_ausente_es_none():
    assert claro.evento_txt("CLASE_NUEVA") == "CLASE_NUEVA"
    assert claro.evento_txt(None) is None
    assert claro.senal_txt(None) is None and claro.nivel_txt("") is None
    assert claro.evento_exigible("TORMENTA_Kp7") is None
    assert set(claro.NIVEL_TXT) == set(RISK_THRESHOLDS)


@pytest.mark.parametrize("flujo,clase", [
    (9.8e-7, "B9.8"), (9.99e-7, "C1.0"), (3.2e-8, "A3.2"), (1.5e-5, "M1.5"),
    (2.3e-4, "X2.3"), (None, None), (0, None), (float("nan"), None)])
def test_clase_goes(flujo, clase):
    assert claro.clase_goes(flujo) == clase


def _snap(**k):
    base = {"ciclo": {"fantasma": 13.1, "nivel_riesgo": "MODERATE"},
            "semaforo": semaforo(13.1, 0, 0, .93),
            "bots": [{"bot": "padre", "senal_txt": "Atento", "confianza": .055}],
            "senales": [{"id_nodo": 61, "exigible": False},
                        {"id_nodo": 61, "exigible": False}]}
    return {**base, **k}


def test_resumen_dice_muros_indice_padre_y_zonas_sin_contar_doble():
    f = claro.resumen_ahora(_snap())
    assert f[0] == "0 de 4 muros activos, índice medio (13.1), parecido máximo de 93 %."
    assert "al menos un muro" in f[1]
    assert "6 % de confianza" in f[2]
    assert f[3].startswith("1 zona se parece") and "ninguna señal" in f[3]


def test_resumen_avisa_si_hay_senal_exigible_y_no_inventa_lo_ausente():
    f = claro.resumen_ahora(_snap(senales=[{"id_nodo": 1, "exigible": True}]))
    assert "1 de las 1 señales apuntan a M5.5 o más" in f[-1]
    f = claro.resumen_ahora({"ciclo": {}, "senales": None, "bots": None})
    assert f == ["Sin lectura de muros ni de índice en el último ciclo."]


def test_nunca_amarillo_o_mas_sin_muro_activo():
    """Regla del Capitán, 2026-12-15, sobre toda la rejilla."""
    for f in (None, 0, 11.4, 11.5, 28.6, 77.7, 300):
        for s in (None, .5, .80, .85, 1.0):
            assert color_sistema(f, 0, False, s) in ("VERDE", "AZUL")
    assert color_sistema(13.0, 1, False, .93) == "AMARILLO"
    assert color_sistema(13.0, 1, False, None) == "AMARILLO"
    assert color_sistema(5.0, 1, False, .5) == "AZUL"
    assert color_sistema(5.0, 3, True, None) == "NARANJA"
    assert color_sistema(80.0, 3, True, None) == "ROJO"
    assert color_sistema(None, None, False, .9) is None
    assert set(reglas_txt()) == set(ORDEN) == set(claro.COLOR_TXT)


def test_muros_dicen_causa_propia_ultima_vez_y_pico_del_dia():
    c = sqlite3.connect(":memory:"); c.row_factory = sqlite3.Row
    c.execute("CREATE TABLE TBL_MURO_EVENTOS(id INTEGER PRIMARY KEY, timestamp REAL, walls_active INT,"
              "wall_geofisico INT, wall_atmosferico INT, wall_oceanico INT, wall_solar INT, active_types_json TEXT)")
    from sentinel_omega.infrastructure.etl import muro   # capa ETL (2026-12-22)
    muro.asegurar(c)
    assert pc._muros_miniapp(c)["lista"] is None
    def mete(ts, g, a, o, s, tipos):
        c.execute("INSERT INTO TBL_MURO_EVENTOS VALUES(NULL,?,?,?,?,?,?,?)",
                  (ts, g + a + o + s, g, a, o, s, json.dumps(tipos)))
    mete(1000, 1, 0, 1, 1, ["SEISMIC_CLUSTER", "TSUNAMI", "TORMENTA_SOLAR"])
    mete(100000, 0, 1, 0, 1, ["NIEBLA_TULE", "PERTURBACION_GEOMAGNETICA"])
    mete(100300, 0, 1, 0, 0, ["NIEBLA_TULE", "CORRELACION_FINANCIERA"])
    r = pc._muros_miniapp(c)
    m = {x["nombre"]: x for x in r["lista"]}
    assert (r["max_24h"], r["max_24h_ts"]) == (2, 100000)
    assert m["Atmósfera"]["activo"] and m["Atmósfera"]["causas"] == ["niebla anómala"]
    assert not m["Sol"]["activo"] and m["Sol"]["ultima_vez"] == 100000
    assert m["Sol"]["ultima_causa"] == ["perturbación geomagnética"]
    assert m["Océano"]["ultima_vez"] == 1000


def test_m7_fuera_de_los_500_mantiene_el_muro_oceanico():
    """El M7.4 de Attu (2026-11-30) se apagó a los 4.5 días de 7."""
    esc = PrecursorScanner()
    ahora = time.time()
    chico = {"timestamp": ahora - 3600, "magnitude": 4.0, "depth_km": 10.0}
    attu = {"timestamp": ahora - 5 * 86400, "magnitude": 7.4, "depth_km": 10.0}
    datos = {"seismic_events": [chico], "max_quake_depth_km": 10.0}
    mags = np.array([4.0])
    assert esc._scan_tsunami(mags, {}, datos) == []
    assert len(esc._scan_tsunami(mags, {}, {**datos, "sismos_grandes": [attu]})) == 1
    viejo = {**attu, "timestamp": ahora - 8 * 86400}
    assert esc._scan_tsunami(mags, {}, {**datos, "sismos_grandes": [viejo]}) == []


def _base():
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE TBL_JUEZ_AUDITORIA (id INTEGER PRIMARY KEY, timestamp REAL,"
              "bot_name TEXT, prediccion TEXT, confianza REAL, verdad TEXT, resultado TEXT,"
              "detalles_json TEXT, fase TEXT, en_vivo INT, created_at TEXT, ventana_h REAL)")
    c.execute("CREATE VIEW viva_real AS SELECT * FROM TBL_JUEZ_AUDITORIA WHERE fase='viva'")
    def mete(ts, bot, pred, det, fase="viva"):
        c.execute("INSERT INTO TBL_JUEZ_AUDITORIA(timestamp,bot_name,prediccion,confianza,"
                  "resultado,detalles_json,fase,en_vivo,created_at) VALUES"
                  "(?,?,?,.3,'PENDIENTE',?,?,1,datetime('now'))",
                  (ts, bot, pred, json.dumps(det), fase))
    mete(1, "alfa1", "watch", {})
    mete(2, "alfa1", "neutral", {"sombra_senal": "NEUTRAL", "sombra_conf": .5})
    mete(3, "alfa1", "alert", {}, fase="pre_memoria")
    mete(2, "alfa2", "neutral", {})
    return c


def test_bots_ultima_fila_viva_y_sombra_callada_no_es_calma():
    b = {x["bot"]: x for x in pc._bots_miniapp(_base())}
    assert list(b) == list(claro.BOTS)
    assert b["alfa1"]["senal_txt"] == "Calma" and b["alfa1"]["sombra_txt"] == "Calma"
    assert b["alfa2"]["senal_txt"] == "Calma" and b["alfa2"]["sombra_txt"] is None
    assert b["loki"]["senal"] is None and b["loki"]["confianza"] is None


def test_volcanes_solo_con_calor_reciente_y_hasta_cuando_hay_dato():
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE tbl_firms_log(hasta TEXT)")
    c.execute("CREATE TABLE tbl_firms_volcan_dia(volcan TEXT, fecha TEXT, n_focos INT)")
    assert pc._volcanes_miniapp(c) == {"dias": 7, "hasta": None, "lista": []}
    c.execute("INSERT INTO tbl_firms_log VALUES('2026-12-14')")
    for v, d, n in (("Kilauea", "-1 day", 5), ("Kilauea", "-2 day", 4),
                    ("Frio", "-1 day", 0), ("Viejo", "-30 day", 9)):
        c.execute("INSERT INTO tbl_firms_volcan_dia VALUES(?,date('now',?),?)", (v, d, n))
    r = pc._volcanes_miniapp(c)
    assert r["hasta"] == "2026-12-14"
    assert [(x["volcan"], x["focos"], x["dias_con_calor"]) for x in r["lista"]] == [("Kilauea", 9, 2)]


def test_url_viva_gana_a_la_variable_vieja(monkeypatch, tmp_path):
    log = tmp_path / "t.log"
    monkeypatch.setattr(cv, "LOG_TUNEL_EXPERTO", log)
    monkeypatch.setenv("TELEGRAM_WEBAPP_URL", "https://vieja.example.org/mini")
    assert cv.webapp_url() == "https://vieja.example.org/mini"
    log.write_text("sin url todavía")
    assert cv.webapp_url() == "https://vieja.example.org/mini"
    log.write_text("https://uno-a.trycloudflare.com\nx https://dos-b.trycloudflare.com |")
    assert cv.webapp_url() == "https://dos-b.trycloudflare.com/mini"
    urls = [f[0]["web_app"]["url"] for f in cv.webapp_reply_markup()["inline_keyboard"]]
    assert urls == ["https://dos-b.trycloudflare.com/mini",
                    "https://dos-b.trycloudflare.com/mini?ver=bots"]


def test_la_pagina_escapa_de_verdad_y_no_fija_umbrales():
    h = MINI.read_text(encoding="utf-8")
    assert "'&#' + c.charCodeAt(0) + ';'" in h
    assert "get('ver') === 'bots'" in h
    js = h.split("<script>")[1]
    assert not re.search(r"\b(11\.5|28\.6|77\.7)\b", js)
