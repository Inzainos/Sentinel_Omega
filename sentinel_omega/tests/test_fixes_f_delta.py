"""Fixes F-DELTA-1 / F-DELTA-3 / F-DELTA-4 + P-CV-1 — paquete 2026-11-13.

Orden de Elán vía Coordinador (2026-11-13 ~20:57): Programación va primero
con la cola de fixes del diagnóstico del Vigía
(`DIAGNOSTICO_DEFECTO_DELTA_2026-11-13.md`).

F-DELTA-1: `_persist_delta` escribe la psique (normalizada el 2026-12-22: tablas por API, leída por `view_psique_financiera`) — una fila por
    bloque-hora UTC (mismo `ts` que `tbl_delta_cross`), solo valores
    medidos, NULL donde la fuente falló este ciclo. La fila psique es
    independiente del junk-skip de delta_cross.
F-DELTA-3: `market_signal` fuera del conteo ≥2 del scanner
    CORRELACION_FINANCIERA — el conteo es ≥2 de las 3 señales
    independientes (FGI, VIX, BTC). market_signal sigue en `values`.
F-DELTA-4: FGI>80 suma 0.4 (como FGI<20); el WATCH fuerte es `>= 0.6`
    (antes `> 0.6` dejaba fuera el 0.6 exacto).
P-CV-1: el glosario del comparativo dice "Muro de los 4" (D11 retiró el
    muro financiero; eran 5 paredes, son 4).

Las pruebas se anclan a funciones y columnas (regla 12), no a literales
del código fuente — salvo el glosario, que ES el texto del reporte.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

import pytest

from sentinel_omega.core.precursor.precursor_types import PrecursorType
from sentinel_omega.core.precursor.scanner import PrecursorScanner
from sentinel_omega.core.shared.agent_base import SignalType
from sentinel_omega.infrastructure.pipeline.data_pipeline import GeodynamicPipeline
from sentinel_omega.layers.geodynamic.delta.agent import DeltaAgent


# ─── F-DELTA-1: _persist_delta escribe tbl_psique_financiera ───────────────

DDL_PSIQUE_BASE = (
    "CREATE TABLE tbl_psique_financiera ("
    " timestamp_blk TEXT PRIMARY KEY,"
    " btc_precio_usd REAL,"
    " volatilidad_24h REAL DEFAULT 0.0)"
)

DDL_DELTA_CROSS = (
    "CREATE TABLE tbl_delta_cross ("
    " timestamp_blk TEXT PRIMARY KEY,"
    " cross_coupling REAL, geomagnetic_coupling REAL, schumann_coupling REAL,"
    " sentiment_coupling REAL, composite_score REAL, regime_label TEXT,"
    " confidence REAL, data_completeness REAL, geo_kp_max_3d REAL,"
    " geo_storm_active INTEGER, geo_schumann_deviation REAL)"
)


def _resultado_delta(**cambios):
    """Un resultado de ciclo con todo medido; `cambios` lo recorta."""
    base = {
        "sources_ok": ["fgi", "vix", "yield_spread", "btc_dominance"],
        "fetch_failures": [],
        "fear_greed": 20.0,
        "vix": 18.5,
        "yield_spread": 0.96,
        # Tasas crudas de Yahoo (2026-12-22): se guardan ellas, no la resta.
        "tnx_10y": 4.46,
        "irx_3m": 3.50,
        "btc_dominance": 0.60,
        "btc_precio_usd": 99000.0,
        "btc_vol_24h": 3.03,
        "delta_data_completeness": 0.8,
        "cross_coupling": 0.10,
        "geo_coupling": 0.05,
        "schumann_coupling": 0.02,
        "delta_composite_score": 0.5,
        "delta_regime_label": "EQUILIBRIUM",
        "delta_confidence": 0.6,
        "geo_kp_max_3d": 4.0,
        "geo_storm_active": 0,
        "geo_schumann_deviation": None,
    }
    base.update(cambios)
    return base


@pytest.fixture
def db_falsa(tmp_path, monkeypatch):
    """DB temporal en un árbol falso: `_persist_delta` deriva la ruta de
    `__file__` (parents[2]/data/SENTINEL_OMEGA_PRO.db), así que se le da
    un `__file__` falso apuntando al tmp. La DB real no se toca."""
    import sentinel_omega.infrastructure.pipeline.data_pipeline as dp

    raiz = tmp_path / "sentinel_omega"
    (raiz / "infrastructure" / "pipeline").mkdir(parents=True)
    (raiz / "data").mkdir(parents=True)
    falso_py = raiz / "infrastructure" / "pipeline" / "data_pipeline.py"
    falso_py.write_text("# falso para el test\n")
    db = raiz / "data" / "SENTINEL_OMEGA_PRO.db"
    db.write_bytes(b"")  # tiene que existir o _persist_delta retorna antes
    conn = sqlite3.connect(str(db))
    conn.execute(DDL_PSIQUE_BASE)
    conn.execute(DDL_DELTA_CROSS)
    conn.commit()
    conn.close()
    monkeypatch.setattr(dp, "__file__", str(falso_py))
    return str(db)


def _hora_actual_utc():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:00:00")


def test_persist_delta_escribe_psique_con_valores_medidos(db_falsa):
    GeodynamicPipeline()._persist_delta(_resultado_delta())
    conn = sqlite3.connect(db_falsa)
    filas = conn.execute(
        "SELECT timestamp_blk, btc_precio_usd, volatilidad_24h, vix,"
        " fear_greed, yield_spread, btc_dominance, fetch_flags"
        " FROM view_psique_financiera"
    ).fetchall()
    assert len(filas) == 1
    ts, precio, vol, vix, fgi, spread, dom, flags = filas[0]
    assert ts == _hora_actual_utc()
    assert precio == 99000.0
    assert vol == 3.03
    assert vix == 18.5
    assert fgi == 20.0
    assert spread == pytest.approx(0.96)   # la vista calcula ^TNX − ^IRX
    assert dom == 0.60
    assert json.loads(flags) == {
        "btc": True, "btc_dominance": True, "fear_greed": True,
        "vix": True, "yield_spread": True,
    }
    # y la escritura vieja (delta_cross) no se rompió por la nueva
    cross = conn.execute(
        "SELECT sentiment_coupling, composite_score, regime_label,"
        " confidence, data_completeness FROM tbl_delta_cross"
    ).fetchone()
    assert cross is not None
    assert cross[0] == pytest.approx(abs(20.0 - 50) / 50.0)
    assert cross[1] == 0.5
    assert cross[2] == "EQUILIBRIUM"
    conn.close()


def test_persist_delta_psique_null_donde_falta_la_fuente(db_falsa):
    res = _resultado_delta(
        sources_ok=["fgi"],
        fetch_failures=["vix", "yield_spread", "btc_dominance"],
        vix=None, yield_spread=None, tnx_10y=None, irx_3m=None,
        btc_dominance=None, btc_precio_usd=None, btc_vol_24h=None,
    )
    GeodynamicPipeline()._persist_delta(res)
    conn = sqlite3.connect(db_falsa)
    fila = conn.execute(
        "SELECT btc_precio_usd, volatilidad_24h, vix, fear_greed,"
        " yield_spread, btc_dominance, fetch_flags"
        " FROM view_psique_financiera"
    ).fetchone()
    assert fila is not None
    assert fila[0] is None and fila[1] is None and fila[2] is None
    assert fila[3] == 20.0
    assert fila[4] is None and fila[5] is None
    flags = json.loads(fila[6])
    assert flags["fear_greed"] is True
    assert flags["vix"] is False and flags["yield_spread"] is False
    assert flags["btc"] is False and flags["btc_dominance"] is False
    conn.close()


def test_persist_delta_sin_nada_medido_no_escribe_fila(db_falsa):
    res = _resultado_delta(
        sources_ok=[],
        fetch_failures=["fgi", "vix", "yield_spread", "btc_dominance"],
        fear_greed=None, vix=None, yield_spread=None, btc_dominance=None,
        tnx_10y=None, irx_3m=None, btc_precio_usd=None, btc_vol_24h=None,
        delta_data_completeness=0.0,
        cross_coupling=None, geo_coupling=None, schumann_coupling=None,
    )
    GeodynamicPipeline()._persist_delta(res)
    conn = sqlite3.connect(db_falsa)
    assert conn.execute("SELECT COUNT(*) FROM view_psique_financiera").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM tbl_delta_cross").fetchone()[0] == 0
    conn.close()


def test_persist_delta_psique_aunque_delta_cross_sea_basura(db_falsa):
    """El junk-skip (completeness 0) no se lleva la historia psique: los
    acoplamientos son basura, las mediciones FGI/VIX no."""
    res = _resultado_delta(
        delta_data_completeness=0.0,
        cross_coupling=None, geo_coupling=None, schumann_coupling=None,
    )
    GeodynamicPipeline()._persist_delta(res)
    conn = sqlite3.connect(db_falsa)
    assert conn.execute("SELECT COUNT(*) FROM tbl_delta_cross").fetchone()[0] == 0
    fila = conn.execute(
        "SELECT fear_greed, vix FROM view_psique_financiera"
    ).fetchone()
    assert fila == (20.0, 18.5)
    conn.close()


def test_persist_delta_segundo_ciclo_misma_hora_reemplaza(db_falsa):
    pipe = GeodynamicPipeline()
    pipe._persist_delta(_resultado_delta(fear_greed=20.0))
    pipe._persist_delta(_resultado_delta(fear_greed=28.0))
    conn = sqlite3.connect(db_falsa)
    filas = conn.execute(
        "SELECT fear_greed FROM view_psique_financiera"
    ).fetchall()
    assert len(filas) == 1  # una fila por bloque-hora: la hora se reescribe
    assert filas[0][0] == 28.0
    conn.close()


def test_fetch_delta_data_anade_precio_y_vol24h(monkeypatch):
    """El fetch ya trae los cierres BTC: el precio es el último cierre y
    volatilidad_24h es el |cambio % diario| más reciente — la misma
    definición del backfill histórico."""
    import pandas as pd

    import sentinel_omega.infrastructure.pipeline.data_pipeline as dp

    monkeypatch.setattr(dp, "fetch_fear_greed_index", lambda: {"value": 25.0})
    monkeypatch.setattr(dp, "fetch_coingecko_dominance", lambda: None)
    monkeypatch.setattr(dp, "fetch_binance_klines", lambda *a, **k: None)
    monkeypatch.setattr(dp, "fetch_vix", lambda: None)
    monkeypatch.setattr(
        dp, "fetch_yahoo_quote",
        lambda *a, **k: pd.DataFrame({"close": [100.0, 110.0, 99.0]}),
    )
    monkeypatch.setattr(dp, "fetch_tasas_yahoo", lambda: None)
    monkeypatch.setattr(dp, "fetch_sector_etfs", lambda *a, **k: {})
    monkeypatch.setattr(
        "sentinel_omega.core.delta_enriched.fetchers.fetch_all",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("sin red en test")),
    )
    llamadas = []
    pipe = GeodynamicPipeline()
    monkeypatch.setattr(pipe, "_persist_delta", lambda r: llamadas.append(dict(r)))
    result = pipe.fetch_delta_data()
    assert result["btc_precio_usd"] == 99.0
    assert result["btc_vol_24h"] == pytest.approx(10.0)  # pct_change flota
    assert result["btc_ret_win"] == -1.0
    assert len(llamadas) == 1
    assert llamadas[0]["btc_precio_usd"] == 99.0
    assert llamadas[0]["btc_vol_24h"] == pytest.approx(10.0)


# ─── F-DELTA-3: market_signal fuera del conteo ──────────────────────────────

def _fin(financial):
    scanner = PrecursorScanner()
    detections = scanner.scan({}, {}, {}, financial_data=financial)
    return [d for d in detections if d.tipo == PrecursorType.CORRELACION_FINANCIERA]


def test_echo_solo_no_dispara():
    """FGI extremo + market_signal alert = 1 señal independiente: antes
    disparaba (extremo + eco = 2), ahora no."""
    fin = _fin({"fear_greed": 10, "vix": 15.0, "btc_change_pct": 2.0,
                "market_signal": "alert"})
    assert len(fin) == 0


def test_dos_independientes_sin_echo_si():
    fin = _fin({"fear_greed": 10, "vix": 40.0, "btc_change_pct": -2.0,
                "market_signal": "neutral"})
    assert len(fin) == 1
    assert fin[0].values["active_financial_signals"] == 2


def test_tres_independientes_conteo_3_y_echo_registrado():
    fin = _fin({"fear_greed": 8, "vix": 45.0, "btc_change_pct": -15.0,
                "market_signal": "bearish"})
    assert len(fin) == 1
    assert fin[0].values["active_financial_signals"] == 3
    assert fin[0].values["market_signal"] == "bearish"


def test_sin_datos_sigue_sin_emitir():
    fin = _fin({"fear_greed": None, "vix": 40.0, "btc_change_pct": -15.0,
                "market_signal": "alert"})
    assert len(fin) == 0


# ─── F-DELTA-4: FGI>80 +0.4 y `>= 0.6` ──────────────────────────────────────

def test_fgi_mayor_80_sola_llega_a_watch():
    """FGI 85 sola: antes 0.3 → NEUTRAL (por debajo de 0.35); ahora 0.4 →
    WATCH moderado, como FGI<20."""
    ag = DeltaAgent()
    ag.ingest({"fear_greed": 85.0})
    assert ag._market_fear_score() == 0.4
    sig = ag.analyze()
    assert sig.signal_type == SignalType.WATCH
    assert sig.confidence == pytest.approx(0.48)


def test_borde_060_suma_04_mas_02_es_watch_fuerte():
    """FGI<20 (0.4) + spread<0 (0.2) = 0.6: WATCH fuerte, conf 0.68.
    Nota honesta: en float 0.4+0.2 = 0.6000000000000001, así que esta
    suma YA pasaba el `> 0.6` viejo; el cambio a `>=` se prueba en el
    test siguiente con el 0.6 exacto."""
    ag = DeltaAgent()
    ag.ingest({"fear_greed": 10.0, "yield_spread": -0.5})
    assert ag._market_fear_score() == pytest.approx(0.6)  # 0.4 + 0.2 flota
    sig = ag.analyze()
    assert sig.signal_type == SignalType.WATCH
    assert sig.confidence == pytest.approx(0.68)
    assert "Financial stress" in (sig.reasoning or "")


def test_borde_060_exacto_dispara_watch_fuerte(monkeypatch):
    """El `>= 0.6` de verdad: con el 0.6 EXACTO el `> 0.6` viejo se caía
    al moderado (conf 0.52). El mock es necesario porque ninguna suma de
    las fuentes vivas da 0.6 exacto en float (0.4+0.2 =
    0.6000000000000001); el mock prueba la rama, no la suma."""
    ag = DeltaAgent()
    ag.ingest({"fear_greed": 10.0, "yield_spread": -0.5})
    monkeypatch.setattr(ag, "_market_fear_score", lambda: 0.6)
    sig = ag.analyze()
    assert sig.signal_type == SignalType.WATCH
    assert sig.confidence == pytest.approx(0.68)
    assert "Financial stress" in (sig.reasoning or "")


def test_fgi_menor_20_sola_sigue_moderado():
    ag = DeltaAgent()
    ag.ingest({"fear_greed": 10.0})
    assert ag._market_fear_score() == 0.4
    sig = ag.analyze()
    assert sig.signal_type == SignalType.WATCH
    assert sig.confidence == pytest.approx(0.48)
    assert "Moderate financial anomaly" in (sig.reasoning or "")


# ─── P-CV-1: el glosario dice "Muro de los 4" ───────────────────────────────

def test_glosario_dice_muro_de_los_4():
    """El glosario ES el pie del comparativo (lineas += ["", GLOSARIO]):
    D11 retiró el muro financiero, son 4 paredes."""
    from deploy.reporte_periodico import GLOSARIO

    assert "Muro de los 4" in GLOSARIO
    assert "Muro de los 5" not in GLOSARIO
    idx = GLOSARIO.index("Muro de los")
    entrada = GLOSARIO[idx:idx + 300]
    assert "cuatro" in entrada
    assert "cinco" not in entrada
    assert "financiera" not in entrada
    for pared in ("geofísica", "atmosférica", "oceánica", "solar/geomagnética"):
        assert pared in entrada
