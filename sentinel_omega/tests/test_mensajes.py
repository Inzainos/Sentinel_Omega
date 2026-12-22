"""Los mensajes de Telegram (2026-12-15): cortos, uno por cosa, sin inventar."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

import pytest

from sentinel_omega.infrastructure.api import telegram
from sentinel_omega.infrastructure.messaging import consenso_vigilante as cv
from sentinel_omega.infrastructure.messaging import mensajes as m
from sentinel_omega.infrastructure.messaging import plantillas_concilio as pc
from sentinel_omega.infrastructure.messaging.alert_service import (
    AlertTemplates, FormattedMessage, Severity)

T0 = datetime(2026, 12, 15, 14, 0, tzinfo=timezone.utc).timestamp()   # 8:00 MX


def _utc(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


@pytest.fixture(autouse=True)
def _aislado(monkeypatch, tmp_path):
    monkeypatch.setattr(cv, "LOG_TUNEL_EXPERTO", tmp_path / "sin.log")
    monkeypatch.delenv("TELEGRAM_WEBAPP_URL", raising=False)
    monkeypatch.delenv("SENTINEL_DRY_RUN", raising=False)
    monkeypatch.setattr(pc, "DIR_PLANTILLAS", tmp_path / "plantillas")
    (tmp_path / "plantillas").mkdir()
    cv.reset_vigilante()
    yield
    cv.reset_vigilante()


@pytest.fixture
def conn(tmp_path):
    c = sqlite3.connect(tmp_path / "s.db")
    c.executescript("""
        CREATE TABLE TBL_MURO_EVENTOS (id INTEGER PRIMARY KEY, timestamp REAL,
            active_types_json TEXT, wall_geofisico INT, wall_atmosferico INT,
            wall_oceanico INT, wall_solar INT, walls_active INT);
        CREATE TABLE TBL_HISTORICO_SISMICO (event_id TEXT, timestamp REAL, lat REAL,
            lon REAL, depth_km REAL, magnitude REAL, region TEXT, created_at TEXT);
        CREATE TABLE TBL_NODOS_TOPOLOGIA (node_id INT, nombre TEXT, lat REAL, lon REAL);
        CREATE TABLE TBL_CICLOS (timestamp REAL, fantasma REAL);
        CREATE TABLE viva_real (resultado TEXT, en_vivo INT, resuelto_at TEXT);
    """)
    # Los sismos se leen de la capa ETL (2026-12-22).
    from sentinel_omega.infrastructure.etl import sismos
    sismos.asegurar(c)
    yield c
    c.close()


def _sismo(c, mag, origen, llegada, lat=19.0, lon=-104.0, id_="a", lugar="Colima"):
    c.execute("INSERT INTO TBL_HISTORICO_SISMICO VALUES (?,?,?,?,?,?,?,?)",
              (id_, origen, lat, lon, 10.0, mag, lugar, _utc(llegada)))


def _app(color="AZUL", n_muros=0, senales=None, **k):
    from sentinel_omega.infrastructure.messaging.lenguaje_claro import COLOR_TXT
    return {"ts": T0, "semaforo": {"color": color, "texto": COLOR_TXT.get(color),
                                   "muros": n_muros, "total_muros": 4},
            "ciclo": {"fantasma": 12.9, "nivel_riesgo": "MODERATE"},
            "senales": senales, **k}


def _senal(nodo, sitio, evento, sim, exigible, rest=None):
    from sentinel_omega.infrastructure.messaging.lenguaje_claro import evento_txt
    return {"id_nodo": nodo, "sitio": sitio, "evento": evento, "similitud": sim,
            "evento_txt": evento_txt(evento), "exigible": exigible, "lag_restante_h": rest}


# ── Reporte de cada hora ──

def test_la_hora_distingue_sin_cambios_de_sin_poder_leer():
    calma = m.texto_hora(_app(), [], ahora=T0)
    roto = m.texto_hora(_app(), None, ahora=T0)
    assert "Sin cambios." in calma
    assert "Sin cambios" not in roto and "No se pudieron leer" in roto
    assert "15 dic, 8:00" in calma, "la hora va en la del Capitán, no en UTC"


def test_lo_exigible_va_primero_y_una_linea_por_zona():
    s = [_senal(1, "Zona A (Nodo 1)", "SISMO_M2_obs", 0.99, False),
         _senal(1, "Zona A (Nodo 1)", "SISMO_M3_obs", 0.98, False),
         _senal(2, "Zona B", "SISMO_M6", 0.86, True, 48.0),
         _senal(3, "Zona C", "SISMO_M3_obs", 0.9, False),
         _senal(4, "Zona D", "SISMO_M3_obs", 0.88, False)]
    L = m.lineas_senales(_app(senales=s))
    assert L[0].startswith("• Zona B") and "hacia el 17 dic" in L[0]
    assert sum("Zona A" in x for x in L) == 1
    assert L[-1] == "• y 1 zona más en el panel"
    assert "_obs" not in "".join(L)


def test_senales_ilegibles_no_son_ninguna_zona():
    assert m.lineas_senales(_app(senales=None)) == []
    assert "Ninguna zona" in m.lineas_senales(_app(senales=[]))[0]


def test_confianza_sin_eventos_se_dice_sin_medir():
    a = {"auditoria": {"juzgadas": 8, "con_evento": 0, "ganancia": None, "asertividad": 0.62}}
    assert "sin medir" in m.linea_confianza(a) and "62" not in m.linea_confianza(a)
    a["auditoria"]["ganancia"] = 0.8
    assert "no le gana al azar" in m.linea_confianza(a)


def test_un_bucle_muerto_se_dice(tmp_path):
    v = cv.ConsensoVigilante(dry_run=True, now_fn=lambda: T0)
    html, _ = v._build_digest({"fantasma": 3.0, "muro_n": 0, "ciclo_age_min": 300}, [])
    assert "dejó de medir hace 300 min" in html


def test_cimatica_nueva_se_cuenta_en_la_hora_y_no_pagina():
    v = cv.ConsensoVigilante(dry_run=True, now_fn=lambda: T0)
    for pid in (1, 2, 2):
        r = v.ingest(AlertTemplates.cimatica_nuevo(pid, '{"bz": 1}'),
                     extra={"unprecedented": False, "es_nuevo": True, "patron_id": pid})
        assert r["action"] == "buffered"
    html = v.flush_digest(force=True, snapshot={"fantasma": 3.0, "muro_n": 0}).html
    assert "2 combinaciones de mediciones" in html and "bz" not in html


# ── Ventana ──

def test_muro_horas_causa_y_hueco(conn):
    f = "INSERT INTO TBL_MURO_EVENTOS VALUES (NULL,?,?,0,?,0,0,0)"
    tipos = json.dumps(["niebla_anomala"])
    from sentinel_omega.core.precursor.muro_cinco_eventos import WALL_ATMOSFERICO, WALL_MEMBERS
    tipo = sorted(t.value for t in WALL_MEMBERS[WALL_ATMOSFERICO])[0]
    tipos = json.dumps([tipo])
    for i in range(4):                                  # 0–15 min encendido
        conn.execute(f, (T0 + 300 * i, tipos, 1))
    conn.execute(f, (T0 + 36000, tipos, 1))             # 10 h después: no suma el hueco
    conn.execute(f, (T0 + 36300, "[]", 0))
    t = m.tramos_muros(conn, T0, T0 + 40000)["Atmósfera"]
    assert t["horas"] == pytest.approx((900 + 900 + 300) / 3600)
    assert not t["activo"] and len(t["causas"]) == 1
    assert "ya se apagó" in m.lineas_muros({"Atmósfera": t})[0]


def test_sismo_cuenta_cuando_llega_y_no_se_duplica_por_red(conn):
    _sismo(conn, 5.6, T0 - 7200, T0 - 60, id_="us1")           # ocurrió antes, llegó ahora
    _sismo(conn, 5.5, T0 - 7195, T0 - 50, lat=19.1, id_="emsc1")
    _sismo(conn, 5.9, T0 - 9000, T0 - 8000, lat=-30, id_="us2")  # ya se había contado
    q = m.sismos_llegados(conn, T0 - 3600, T0, 5.0)
    assert [x["id"] for x in q] == ["us1"]


def test_lugar_en_espanol():
    assert m.lugar_txt("8 km WNW of Nuevo México, Mexico") == "8 km al ONO de Nuevo México, Mexico"
    assert m.lugar_txt("Fiji region") == "Fiji region"


# ── Episodios ──

def test_un_aviso_por_episodio():
    e = {}
    assert m.toca_avisar(e, "GRIETA", 6.0, 0)
    assert not m.toca_avisar(e, "GRIETA", 6.5, 1800)
    assert m.toca_avisar(e, "GRIETA", 9.0, 3600), "empeoró 3 nT"
    assert not m.toca_avisar(e, "GRIETA", 9.0, 3600 + 10000), "sigue: no pasaron 3 h sin verla"
    assert m.toca_avisar(e, "GRIETA", 5.5, 3600 + 10000 + 10801), "volvió"


def test_una_fulguracion_no_pagina_todo_el_dia():
    e = {}
    assert m.toca_avisar(e, "FULGURACION_M", 2e-5, 0)
    assert not any(m.toca_avisar(e, "FULGURACION_M", 2e-5, 1800 * i) for i in range(1, 48))


def test_el_vigilante_aplica_el_episodio_entre_procesos(monkeypatch, tmp_path):
    monkeypatch.setenv("TG_IMMEDIATE_STATE", str(tmp_path / "inm.json"))
    enviados = []
    monkeypatch.setattr(telegram, "send_alert_gated",
                        lambda h, t, **k: enviados.append((t, h)) or True)
    reloj = {"t": T0}

    def ciclo(bz):
        v = cv.ConsensoVigilante(dry_run=False, now_fn=lambda: reloj["t"])
        monkeypatch.setattr(cv, "_VIGILANTE", v)
        telegram.dispatch_cycle_alerts(fantasma=12.0, bz=bz, wind=400.0)
        return v

    ciclo(-6.0)
    reloj["t"] += 3600
    v = ciclo(-6.2)
    assert [t for t, _ in enviados] == ["GRIETA"], "otro proceso repitió el mismo episodio"
    assert any(b.msg.alert_type == "GRIETA" for b in v.buffer), "lo que sigue va a la hora"
    reloj["t"] += 300
    ciclo(-10.0)
    assert len(enviados) == 2
    reloj["t"] += 300
    ciclo(-14.0)
    assert len(enviados) == 3, "empeoró a los 5 min: el enfriamiento de 30 no lo calla"
    assert "SIN PRECEDENTES" not in enviados[0][1]


def test_si_no_salio_el_episodio_se_reintenta(monkeypatch, tmp_path):
    monkeypatch.setenv("TG_IMMEDIATE_STATE", str(tmp_path / "inm.json"))
    respuestas = [False, True]
    monkeypatch.setattr(telegram, "send_alert_gated", lambda *a, **k: respuestas.pop(0))
    v = cv.ConsensoVigilante(dry_run=False, now_fn=lambda: T0)
    msg = AlertTemplates.centinela_grieta(-6.0)
    assert v.ingest(msg, extra={"valor_episodio": 6.0})["sent"] is False
    assert v.ingest(msg, extra={"valor_episodio": 6.0})["sent"] is True


def test_el_watchdog_si_llega():
    v = cv.ConsensoVigilante(dry_run=True, now_fn=lambda: T0)

    def av(asunto):
        return v.ingest(FormattedMessage(html="detalle", markdown="", plain="", subject=asunto,
                                         severity=Severity.AMARILLO, alert_type="WATCHDOG"))
    assert av("[WATCHDOG] Medic API caída (8788)")["sent"] is True
    assert av("[SENTINEL] Red restaurada")["sent"] is True, "una falla calló a otra distinta"
    assert av("[SENTINEL] Red restaurada")["sent"] is False
    assert "SIN PRECEDENTES" not in v.dispatched[0].html


# ── Color y sismos fuertes ──

def test_aviso_de_color_solo_al_subir():
    e = {}
    muros = {"lista": [{"nombre": "Sol", "activo": True, "causas": ["viento solar"]}]}
    nar, rojo = _app("NARANJA", 3, muros=muros), _app("ROJO", 4, muros=muros)
    assert m.aviso_color(_app("AMARILLO", 1), e, 0) is None
    assert "Sol: viento solar" in m.aviso_color(nar, e, 0)
    assert m.aviso_color(nar, e, 300) is None
    assert m.aviso_color(rojo, e, 600), "subir a Crítico sí avisa"
    assert m.aviso_color(nar, e, 900) is None, "bajar no avisa"
    directo = {}
    assert m.aviso_color(rojo, directo, 0)
    assert m.aviso_color(nar, directo, 300) is None, "bajar de Crítico a Aviso no avisa"
    assert m.aviso_color(nar, e, 900 + m.REPETIR_COLOR_S + 1)


def test_sismo_fuerte_la_primera_vez_solo_marca(conn, tmp_path):
    db, salidas = str(tmp_path / "s.db"), []
    enviar = lambda t, alert_type: salidas.append((alert_type, t)) or True  # noqa: E731
    _sismo(conn, 7.0, T0 - 9000, T0 - 8000, id_="viejo")
    conn.execute("INSERT INTO TBL_NODOS_TOPOLOGIA VALUES (5,'Colima',19.5,-104.5)")
    previo = {"senales": [_senal(5, "Colima", "SISMO_M6", 0.9, True)]}
    pedidos = []

    def leer(ts):
        pedidos.append(ts)
        return previo

    assert m.revisar_avisos(conn, db, _app(), leer, enviar, ahora=T0) == 0
    _sismo(conn, 6.4, T0 + 60, T0 + 400, id_="us")
    assert m.revisar_avisos(conn, db, _app(), leer, enviar, ahora=T0 + 600) == 1
    assert "sí traía la zona" in salidas[0][1] and salidas[0][0] == "SISMO_FUERTE"
    assert pedidos == [T0 + 60], "se compara contra lo que había ANTES del sismo"
    _sismo(conn, 6.3, T0 + 65, T0 + 700, lat=19.1, id_="emsc")
    assert m.revisar_avisos(conn, db, _app(), leer, enviar, ahora=T0 + 900) == 0


def test_sismo_que_no_salio_se_reintenta(conn, tmp_path):
    db = str(tmp_path / "s.db")
    m.revisar_avisos(conn, db, _app(), lambda ts: None, lambda *a, **k: True, ahora=T0)
    _sismo(conn, 6.4, T0 + 60, T0 + 400)
    assert m.revisar_avisos(conn, db, _app(), lambda ts: None, lambda *a, **k: False, ahora=T0 + 600) == 0
    assert m.revisar_avisos(conn, db, _app(), lambda ts: None, lambda *a, **k: True, ahora=T0 + 900) == 1


def test_zona_lejana_no_se_presume(conn):
    conn.execute("INSERT INTO TBL_NODOS_TOPOLOGIA VALUES (5,'Chile',-33,-71)")
    s = {"lat": 19.0, "lon": -104.0}
    txt = m.zona_prevista(conn, s, {"senales": [_senal(5, "Chile", "SISMO_M6", .9, True)]})
    assert "no traía esa zona" in txt
    assert "No hay un corte anterior" in m.zona_prevista(conn, s, None)


# ── Cortes ──

def _cascada(monkeypatch, tocan, sale=True):
    marcas, enviados = [], []
    monkeypatch.setattr(pc, "debidas", lambda *a, **k: list(tocan))
    monkeypatch.setattr(pc, "generar", lambda t, c: True)
    monkeypatch.setattr(pc, "marcar", lambda d, t: marcas.append(t))
    monkeypatch.setattr(pc, "enviar_corte", lambda t, c: enviados.append(t) or sale)
    pc.correr_debidas(None, "x")
    return enviados, marcas


def test_a_medianoche_sale_un_solo_corte(monkeypatch):
    todo = ["p2h", "p6h", "p12h", "p24h"]
    assert _cascada(monkeypatch, todo) == (["p24h"], todo)


def test_la_p2h_se_guarda_pero_no_se_manda(monkeypatch):
    assert _cascada(monkeypatch, ["p2h"]) == ([], ["p2h"])


def test_corte_que_no_salio_queda_debido(monkeypatch):
    assert _cascada(monkeypatch, ["p2h", "p6h"], sale=False) == (["p6h"], ["p2h"])


def test_el_corte_sustituye_al_reporte_de_la_hora(monkeypatch, conn, tmp_path):
    v = cv.ConsensoVigilante(dry_run=True, db_path=str(tmp_path / "s.db"), now_fn=lambda: T0)
    monkeypatch.setattr(pc, "debidas", lambda *a, **k: ["p2h", "p6h"])
    assert v.maybe_flush(snapshot={"fantasma": 1.0}) is None
    monkeypatch.setattr(pc, "debidas", lambda *a, **k: ["p2h"])
    assert v.maybe_flush(snapshot={"fantasma": 1.0}) is not None


def test_el_digesto_de_otro_proceso_cuenta(monkeypatch, tmp_path):
    """El launcher leía la marca solo al nacer: las rutinas mandaban el suyo
    y el launcher otro en la misma hora."""
    monkeypatch.setenv("TG_DIGEST_STATE", str(tmp_path / "d.json"))
    monkeypatch.setattr(cv.ConsensoVigilante, "_send", lambda *a, **k: True)
    launcher = cv.ConsensoVigilante(dry_run=False, now_fn=lambda: T0)
    rutinas = cv.ConsensoVigilante(dry_run=False, now_fn=lambda: T0)
    assert rutinas.maybe_flush(snapshot={"fantasma": 1.0}) is not None
    assert launcher.maybe_flush(snapshot={"fantasma": 1.0}) is None


def test_texto_y_envio_del_corte(monkeypatch, conn):
    for i in range(73):
        conn.execute("INSERT INTO TBL_CICLOS VALUES (?,?)", (T0 - 21600 + 300 * i, 10 + i / 36))
        conn.execute("INSERT INTO TBL_MURO_EVENTOS VALUES (NULL,?,'[]',0,0,0,0,0)",
                     (T0 - 21600 + 300 * i,))
    conn.execute("INSERT INTO viva_real VALUES ('ACIERTO',1,?)", (_utc(T0 - 60),))
    antes = {"senales": [_senal(1, "Japón", "SISMO_M5_low", .9, False)]}
    app = _app(senales=[_senal(2, "Chile", "SISMO_M6", .9, True)])
    txt = m.texto_corte(6, conn, app, antes, ahora=T0)
    assert "de 10.0 a 12.0 (subió)" in txt and "sin medir" not in txt
    assert "Zonas nuevas: Chile" in txt and "Ya no se parecen: Japón" in txt
    assert "1 bien" in txt
    monkeypatch.setattr(pc, "snapshot_miniapp", lambda c: app)
    fotos, textos = [], []
    monkeypatch.setattr(telegram, "send_photo",
                        lambda r, caption="", **k: fotos.append(caption) or bool(salida))
    monkeypatch.setattr(telegram, "send_alert", lambda t, **k: textos.append(t) or True)
    salida = [1]
    assert pc.enviar_corte("p6h", conn, ahora=T0) is True
    assert len(fotos) == 1 and not textos, "un solo mensaje"
    assert (pc.DIR_PLANTILLAS / "corte_p6h.png").stat().st_size > 5000
    salida.clear()                                     # falla la foto: sale el texto
    assert pc.enviar_corte("p6h", conn, ahora=T0) is True
    assert len(textos) == 1


def test_leer_previo_no_toma_uno_posterior_ni_viejo():
    for h, v in ((0, "viejo"), (9, "bueno"), (13, "posterior")):
        s = datetime.fromtimestamp(T0 + h * 3600, timezone.utc).strftime("%Y%m%d_%H%M")
        (pc.DIR_PLANTILLAS / f"p2h_{s}.json").write_text(json.dumps({"v": v}))
    assert pc.leer_previo(T0 + 12 * 3600)["v"] == "bueno"
    assert pc.leer_previo(T0 + 8 * 3600) is None


# ── Centinela y reportes ──

def test_textos_del_centinela_cortos_y_sin_jerga():
    for a in ((12, -7.2, 540), (35, -1, 540), (12, -1, 690)):
        tipo, h = telegram.format_centinela_threat(
            *a, muro_walls_active=1, muro_total_walls=4,
            goes_flare={"flux_max": 2e-5, "flare_class": "M"})
        assert len(h) < 480, tipo
        assert "No es un pronóstico" in h and "clase M2.0" in h
        assert not any(x in h for x in ("MODERATE", "HIGH", "30 min", "W/m²"))


def test_el_reporte_no_deja_titulos_vacios():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "deploy"))
    import reporte_periodico as r
    t = r._texto_telegram(["# Semanal", "", "## Tabla", "| a | b |", "", "## Resumen",
                           "- **x** < 3", "## 📻 Cobertura Schumann", "interno",
                           "## ℹ️ Glosario", "nada"])
    assert t == "<b>Semanal</b>\n\n<b>Resumen</b>\n- x &lt; 3"


# ── La cola ──

def test_sin_variables_la_cola_es_la_del_despachador():
    """Sin SENTINEL_DATA_DIR (rutinas, watchdog) caía en un archivo que nadie
    lee: 114 avisos guardados ahí en 7 días, dados por enviados."""
    import os
    import subprocess
    import sys
    from pathlib import Path
    repo = Path(__file__).resolve().parents[2]
    env = {k: v for k, v in os.environ.items()
           if k not in ("ALERT_QUEUE_PATH", "SENTINEL_DATA_DIR")}
    r = subprocess.run(
        [sys.executable, "-c", "from sentinel_omega.infrastructure.messaging.alert_queue "
         "import alert_queue; print(alert_queue.queue_path)"],
        cwd=repo, env=env, capture_output=True, text=True, check=True)
    assert Path(r.stdout.strip()) == repo / "sentinel_omega" / "data" / "alert_queue.json"


def test_la_suite_no_escribe_en_la_cola_viva():
    from sentinel_omega.infrastructure.messaging.alert_queue import alert_queue
    assert "cola_suite_" in str(alert_queue.queue_path)
