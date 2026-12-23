"""Lo roto de la auditoría del 2026-12-22 (sin cambiar decisiones).

- El Molchan por bot del tablero leía una tabla congelada el 2026-11-06.
- Los centroides del tono cimático no se reconstruían en ningún rebuild.
- El respaldo de rasgos tomaba la ÚLTIMA fila de Trends sin importar su edad.
- TBL_CICLOS guardaba el acumulado de alertas del proceso como si fuera del ciclo.
"""
import sqlite3
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import ast
from pathlib import Path

import pandas as pd

# El módulo del tablero importa `dash`, que no está en el venv de pruebas:
# la consulta se lee del fuente (es una constante literal) y se ejecuta aquí.
_VISTAS = Path(__file__).resolve().parents[1] / (
    "infrastructure/dashboard/dash/vistas_por_bot.py")
# Desde el 2026-12-22 el tablero ya no calcula la vara: la lee de la capa ETL
# (`v_out_vara_viva`). Se leen sus constantes literales del fuente.
def _constante(nombre):
    return next(ast.literal_eval(n.value) for n in ast.parse(_VISTAS.read_text()).body
                if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == nombre)


VISTAS_VARA = _constante("VISTAS_VARA")
COLUMNAS_VARA = _constante("COLUMNAS_VARA")


# ── Molchan del tablero: veredictos vivos ─────────────────────────────

def _viva(filas):
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE viva_real (bot_name TEXT, resultado TEXT, "
              "verdad TEXT, en_vivo INTEGER, timestamp REAL)")
    c.executemany("INSERT INTO viva_real VALUES (?,?,?,?,0)", filas)
    return c


def test_molchan_vivo_cuenta_como_la_vara():
    c = _viva([
        ("x", "ACIERTO", "M5.6 Japón", 1),          # alarmó y hubo evento
        ("x", "FALSO_POSITIVO", "sin eventos M5.5+", 1),
        ("x", "FALLO", "M6.0 Chile", 1),             # calló con evento
        ("x", "ACIERTO", "sin eventos M5.5+", 1),    # silencio acertado
        ("x", "ACIERTO", "M5.9 Perú", 0),            # duplicado no vivo
        ("x", "PENDIENTE", "", 1),
    ])
    from sentinel_omega.infrastructure import etl
    etl.asegurar(c)
    df = pd.read_sql_query(
        f"SELECT {COLUMNAS_VARA} FROM {VISTAS_VARA[None]} "
        "WHERE alcance = 'bot' AND bot_name = 'x'", c)
    fila = df.iloc[0]
    assert fila["ventanas"] == 4          # sin el duplicado ni el pendiente
    assert fila["falsos_positivos"] == 1 and fila["fallos"] == 1
    # acierto 1/2 ÷ alarma 2/4 = 1.0 (la misma cuenta que baseline.vara_viva)
    from sentinel_omega.core.precursor.baseline import vara_viva
    v = vara_viva(c, bot="x")
    assert abs(fila["hit_rate"] / fila["alarma"] - 1.0) < 1e-9
    assert abs(v.ganancia - fila["ganancia"]) < 1e-9
    assert abs(v.asertividad - fila["asertividad"]) < 1e-12


# ── Cimática: el rebuild reconstruye los centroides del tono ─────────

def test_entrenar_cimatica_reconstruye_centroides(monkeypatch, tmp_path):
    from sentinel_omega.core.firmas import biblioteca_cimatica, cimatica
    from sentinel_omega.core.firmas import cimatica_espectral
    from sentinel_omega.core.firmas import signature_engine as SE

    monkeypatch.setattr(SE, "extraer_features_ventana",
                        lambda conn, ts, nodo: {"kp_max": 30.0})
    monkeypatch.setattr(biblioteca_cimatica, "construir_biblioteca",
                        lambda conn: {})
    llamadas = []
    monkeypatch.setattr(
        cimatica_espectral, "construir_centroides",
        lambda conn: llamadas.append(conn) or {"sismico": {"n": 7}})
    db = tmp_path / "t.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE mat_sismicidad_hora_nodo "
              "(timestamp_blk, id_nodo, sismo_count, sismo_max_mag)")
    c.execute("INSERT INTO mat_sismicidad_hora_nodo "
              "VALUES ('2010-01-01 00:00', 14, 1, 6.0)")
    c.commit()
    c.close()
    stats = cimatica.entrenar_cimatica(str(db))
    assert len(llamadas) == 1
    assert stats["centroides_tono"] == {"sismico": 7}


# ── Trends en el respaldo: misma ventana que la firma ────────────────

def _trends(filas):
    from sentinel_omega.infrastructure.database import atencion

    c = sqlite3.connect(":memory:")
    atencion.asegurar_atencion(c)
    for fecha, valor, fuente in filas:
        atencion.guardar(c, fuente, [(fecha, valor)])
    c.execute("CREATE TABLE tbl_xray_vivo (timestamp_blk TEXT PRIMARY KEY, "
              "flux_max REAL, flux_avg REAL, banda TEXT)")
    return c


def _dia(n):
    return (datetime.now(timezone.utc) - timedelta(days=n)).strftime("%Y-%m-%d")


def _runner():
    return SimpleNamespace(pipeline=SimpleNamespace(_cache={}))


def test_trends_viejo_no_pasa_por_dato_de_hoy():
    from sentinel_omega.launcher import _rasgos_del_feed

    c = _trends([(_dia(40), 80.0, "trends"), (_dia(2), 900.0, "wiki")])
    assert "trends_mean" not in _rasgos_del_feed(_runner(), c)


def test_trends_es_la_media_de_14_dias_solo_trends():
    from sentinel_omega.launcher import _rasgos_del_feed

    c = _trends([(_dia(3), 10.0, "trends"), (_dia(5), 30.0, "trends"),
                 (_dia(20), 99.0, "trends"), (_dia(3), 500.0, "wiki"),
                 (_dia(0), 77.0, "trends")])
    assert _rasgos_del_feed(_runner(), c)["trends_mean"] == 20.0


# ── TBL_CICLOS: alertas del ciclo, no el acumulado ───────────────────

def test_ciclo_guarda_sus_alertas_no_el_acumulado():
    from sentinel_omega.core.precursor.risk_calculator import compute_fantasma
    from sentinel_omega.launcher import _log_cycle_summary

    status = SimpleNamespace(
        last_precursor_risk=compute_fantasma(bz=-3.0, viento=400.0, sch_wpc=0.0),
        active_precursors=[], alerts_dispatched=76, alerts_cycle=5,
        uptime_s=1.0, last_muro=None)
    geo = SimpleNamespace(final_signal=SimpleNamespace(value="neutral"),
                          confidence=0.1, consensus_reached=False)
    repo = MagicMock()
    _log_cycle_summary(status, {"geodynamic": geo}, repo, None, runner=None)
    assert repo.insert_ciclo.call_args.kwargs["alerts_dispatched"] == 5


def test_run_cycle_pone_en_cero_las_alertas_del_ciclo():
    import time

    from sentinel_omega.orchestrator import SentinelOrchestrator, SystemStatus

    orch = SentinelOrchestrator.__new__(SentinelOrchestrator)
    orch._status = SystemStatus(alerts_dispatched=70, alerts_cycle=5)
    orch._runner = None
    orch._start_time = time.time()
    try:
        orch.run_cycle()
    except Exception:  # noqa: BLE001 — sin runner ni config; basta el arranque
        pass
    assert orch._status.alerts_cycle == 0
    assert orch._status.alerts_dispatched == 70


# ── Atención: una tabla por API, unión por día en una vista ──────────

def _vieja(c):
    c.execute("CREATE TABLE tbl_trends_vivo (fecha TEXT PRIMARY KEY, "
              "solar_interest REAL, fuente TEXT)")
    c.executemany("INSERT INTO tbl_trends_vivo VALUES (?,?,?)", [
        ("2026-11-12", 40.0, "trends"), ("2026-11-13", 55.0, "trends"),
        ("2026-11-14", 900.0, "wiki"), ("2026-11-15", None, "wiki")])


def test_migra_la_historia_una_sola_vez_y_por_fuente():
    from sentinel_omega.infrastructure.database import atencion

    c = sqlite3.connect(":memory:")
    _vieja(c)
    assert atencion.asegurar_atencion(c) == {"trends": 2, "wiki": 1}
    assert atencion.asegurar_atencion(c) == {}      # ya existían: no recopia
    assert c.execute("SELECT fecha, solar_interest FROM fact_atencion_trends "
                     "ORDER BY fecha").fetchall() == [
        ("2026-11-12", 40.0), ("2026-11-13", 55.0)]
    assert c.execute("SELECT fecha, solar_interest FROM fact_atencion_wiki"
                     ).fetchall() == [("2026-11-14", 900.0)]


def test_el_mismo_dia_cabe_en_las_dos_y_la_vista_las_une():
    from sentinel_omega.infrastructure.database import atencion

    c = sqlite3.connect(":memory:")
    atencion.asegurar_atencion(c)
    assert atencion.guardar(c, "wiki", [("2026-12-20", 812.0)]) == 1
    assert atencion.guardar(c, "trends", [("2026-12-20", 47.0),
                                          ("2026-12-21", 51.0)]) == 2
    # el primer valor del día se conserva (Trends reescala la ventana)
    assert atencion.guardar(c, "trends", [("2026-12-20", 99.0)]) == 0
    assert c.execute("SELECT fecha, trends, wiki FROM view_atencion_diaria "
                     "ORDER BY fecha").fetchall() == [
        ("2026-12-20", 47.0, 812.0), ("2026-12-21", 51.0, None)]


def test_el_ciclo_guarda_las_dos_fuentes_en_su_tabla(tmp_path):
    from sentinel_omega.infrastructure.pipeline.layer_runners import (
        GeodynamicLayerRunner,
    )

    ruta = str(tmp_path / "a.db")
    r = GeodynamicLayerRunner.__new__(GeodynamicLayerRunner)
    from sentinel_omega.infrastructure.database.repository import (
        SentinelRepository,
    )
    repo = SentinelRepository(ruta)
    r._get_repo = lambda: repo
    hoy = pd.Timestamp("2026-12-21")
    r._persist_xray_trends({
        "trends_df": pd.DataFrame({"date": [hoy], "solar_interest": [47.0]}),
        "wiki_df": pd.DataFrame({"date": [hoy], "solar_interest": [812.0]}),
    })
    c = sqlite3.connect(ruta)
    assert c.execute("SELECT fecha, trends, wiki FROM view_atencion_diaria"
                     ).fetchall() == [("2026-12-21", 47.0, 812.0)]


def test_se_piden_las_dos_fuentes_aunque_wikipedia_responda(monkeypatch):
    from sentinel_omega.infrastructure.api import atencion_wiki
    from sentinel_omega.infrastructure.pipeline import data_pipeline as dp

    pedidas = []
    df = pd.DataFrame({"date": [pd.Timestamp("2026-12-21")],
                       "solar_interest": [1.0]})
    monkeypatch.setattr(dp, "fetch_kp_history", lambda days: None)
    monkeypatch.setattr(dp, "fetch_goes_xray", lambda: None)
    monkeypatch.setattr(dp, "fetch_solar_storm_trends",
                        lambda timeframe: pedidas.append("trends") or df)
    monkeypatch.setattr(atencion_wiki, "fetch_atencion_wiki",
                        lambda: pedidas.append("wiki") or df)
    p = dp.GeodynamicPipeline.__new__(dp.GeodynamicPipeline)
    p._cache, p._cache_ts = {}, {}
    out = p.fetch_space_weather_attention()
    assert sorted(pedidas) == ["trends", "wiki"]
    assert out["trends_df"] is df and out["wiki_df"] is df


# ── Huérfanos del Dash: contra el catálogo real, no una tabla vacía ───

def test_huerfano_es_el_sismo_vivo_que_falta_en_el_catalogo():
    app = _VISTAS.with_name("app.py")
    sql = next(ast.literal_eval(n.value) for n in ast.parse(app.read_text()).body
               if isinstance(n, ast.Assign)
               and getattr(n.targets[0], "id", "") == "SQL_HUERFANOS")
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE v_out_sismos_vivos (event_id TEXT, magnitude REAL, "
              "timestamp REAL, region TEXT)")
    c.execute("CREATE TABLE tbl_eventos_sismicos_fuente (usgs_id TEXT)")
    c.execute("CREATE TABLE tbl_eventos_catalogo (event_id TEXT)")  # vacía, como en prod
    c.executemany("INSERT INTO v_out_sismos_vivos VALUES (?,?,?,?)",
                  [("a", 5.0, 1, "x"), ("b", 5.4, 2, "Islandia")])
    c.execute("INSERT INTO tbl_eventos_sismicos_fuente VALUES ('a')")
    assert c.execute(sql).fetchall() == [
        (5.4, "1970-01-01 00:00:02", "Islandia")]
