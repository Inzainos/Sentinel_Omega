"""Cruce geo↔financiero H20 (C-M6 + C-M13) — tests del paquete H20.

Reproduce el vivo medido 2026-11-26 06:24:41 (journal del launcher PID
138961): `Delta enriquecido: composite=0.423, cross_coupling=None,
regime=EQUILIBRIUM, completeness=0.75`, con los warnings `cross: sin pares
válidos para {'schumann_amplitude'}` y `{'trends_stress'}` cada ciclo. El
repro (`diagnostico_h20_repro.py`, corrido en la Kali) lo precisa:
  - schumann: serie de 1 DÍA (2026-11-26, amplitud 0.0633, es_locf=False)
    — el WPC devuelve hoy y `fetch_schumann` lo devolvía tal cual;
    `cross._pearson` exige MIN_POINTS=7 → pares NaN.
  - trends: None — `fetch_trends` pedía `today 14-d` y Google devuelve
    400 siempre (medido: 7-d, 14-d, 30-d y 90-d → 400; "today 3-m" → 200).
  - geomagnetic: 0.2299 (SÍ computa) — el composite era NaN solo porque
    la fórmula `0.35*geo + 0.40*schu + 0.25*sent` se envenena con un NaN.

Discriminadores (FALLAN con el código original):
  - `test_compute_cross_repro_vivo`: schumann n=1 + trends None → con el
    código viejo el composite es NaN; con el parche es el geomagnético
    renormalizado (finito) y `missing_components` nombra lo que falta.
  - `test_vector_lleva_cross` (en test_vector.py): el vector de 16 no
    llevaba `delta_cross_coupling`.
  - `test_fetch_trends_usa_3m_y_cola`: el timeframe viejo ("today 14-d")
    es el que devuelve 400; el parche pide "today 3-m" y recorta la cola.
"""

import sqlite3
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from sentinel_omega.core.delta_enriched import cross as cross_mod
from sentinel_omega.core.delta_enriched import fetchers
from sentinel_omega.core.delta_enriched.cross import _agrega_composite, compute_cross
from sentinel_omega.infrastructure.pipeline.entrenamiento import BOT_FEATURES

NAN = float("nan")


# ---------------------------------------------------------------------------
# D3 — agregación renormalizada (números calculados a mano)
# ---------------------------------------------------------------------------

def test_agrega_composite_completo():
    # 0.35*0.5 + 0.40*0.25 + 0.25*0.1 = 0.175 + 0.10 + 0.025 = 0.3000
    comp, faltan = _agrega_composite(0.5, 0.25, 0.1)
    assert comp == 0.3000
    assert faltan == ()


def test_agrega_composite_solo_geomagnetico():
    # Solo geo finito: 0.35*0.2299 / 0.35 = 0.2299 (el valor medido en vivo).
    comp, faltan = _agrega_composite(0.2299, NAN, NAN)
    assert comp == 0.2299
    assert faltan == ("schumann", "sentiment")


def test_agrega_composite_sin_sentiment():
    # (0.35*0.4 + 0.40*0.2) / 0.75 = 0.22/0.75 = 0.29333… → 0.2933
    comp, faltan = _agrega_composite(0.4, 0.2, NAN)
    assert comp == 0.2933
    assert faltan == ("sentiment",)


def test_agrega_composite_sin_schumann():
    # (0.35*0.3 + 0.25*0.2) / 0.60 = 0.155/0.60 = 0.25833… → 0.2583
    comp, faltan = _agrega_composite(0.3, NAN, 0.2)
    assert comp == 0.2583
    assert faltan == ("schumann",)


def test_agrega_composite_sin_nada():
    comp, faltan = _agrega_composite(NAN, NAN, NAN)
    assert np.isnan(comp)
    assert faltan == ("geomagnetic", "schumann", "sentiment")


# ---------------------------------------------------------------------------
# D3 — compute_cross con FetchedData sintético
# ---------------------------------------------------------------------------

def _datos_sinteticos(schumann_nan=False, trends_none=False, todo_nan=False,
                      schumann_un_dia=False):
    n = 14
    if todo_nan:
        kp = bz = viento = np.full(n, NAN)
        amp = np.full(n, NAN)
        stress = np.full(n, NAN)
    else:
        kp = np.arange(1.0, 15.0)
        bz = -np.arange(1.0, 15.0)
        viento = np.arange(300.0, 314.0)
        amp = np.full(n, NAN) if schumann_nan else np.arange(0.05, 0.19, 0.01)
        stress = np.arange(10.0, 24.0)
    if schumann_un_dia:
        amp = np.array([0.0633])  # el valor vivo del WPC (1 día)
    return SimpleNamespace(
        window_days=14,
        prices=SimpleNamespace(closes={
            "^VIX": np.arange(10.0, 24.0),
            "BTC-USD": np.arange(100.0, 114.0),
            "SPY": np.arange(50.0, 64.0),
            "ETH-USD": np.arange(20.0, 34.0),
            "GLD": np.arange(30.0, 44.0),
        }),
        space_weather=SimpleNamespace(kp_max=kp, bz_min=bz,
                                      solar_wind_speed=viento),
        schumann=SimpleNamespace(amplitude=amp),
        trends=None if trends_none else SimpleNamespace(composite_stress=stress),
    )


def test_compute_cross_todo_finito():
    res = compute_cross(_datos_sinteticos())
    assert np.isfinite(res.geomagnetic_coupling)
    assert np.isfinite(res.schumann_coupling)
    assert np.isfinite(res.sentiment_coupling)
    assert res.missing_components == []
    esperado = round(0.35 * res.geomagnetic_coupling
                     + 0.40 * res.schumann_coupling
                     + 0.25 * res.sentiment_coupling, 4)
    assert res.composite_coupling == esperado


def test_compute_cross_schumann_nan():
    res = compute_cross(_datos_sinteticos(schumann_nan=True))
    assert np.isnan(res.schumann_coupling)
    assert np.isfinite(res.composite_coupling)
    assert res.missing_components == ["schumann"]
    esperado = round((0.35 * res.geomagnetic_coupling
                      + 0.25 * res.sentiment_coupling) / 0.60, 4)
    assert res.composite_coupling == esperado


def test_compute_cross_sin_trends():
    res = compute_cross(_datos_sinteticos(trends_none=True))
    assert np.isnan(res.sentiment_coupling)
    assert np.isfinite(res.composite_coupling)
    assert res.missing_components == ["sentiment"]


def test_compute_cross_todo_nan():
    res = compute_cross(_datos_sinteticos(todo_nan=True))
    assert np.isnan(res.composite_coupling)
    assert res.missing_components == ["geomagnetic", "schumann", "sentiment"]


def test_compute_cross_repro_vivo():
    """Discriminador H20: el vivo (schumann n=1 + trends None).

    Con el código original el composite es NaN (la fórmula se envenena);
    con el parche es el geomagnético renormalizado (finito) y lo que falta
    queda nombrado en `missing_components`, no callado con un 0.0.
    """
    res = compute_cross(_datos_sinteticos(schumann_un_dia=True, trends_none=True))
    assert np.isnan(res.schumann_coupling)
    assert np.isnan(res.sentiment_coupling)
    assert np.isfinite(res.geomagnetic_coupling)
    assert np.isfinite(res.composite_coupling)
    assert res.composite_coupling == round(res.geomagnetic_coupling, 4)
    assert res.missing_components == ["schumann", "sentiment"]
    # Los pares de schumann se descartan por n=1 (< MIN_POINTS=7).
    pares_sch = [p for p in res.pairs if p.driver == "schumann_amplitude"]
    assert pares_sch and all(p.n == 1 and np.isnan(p.pearson_r) for p in pares_sch)


# ---------------------------------------------------------------------------
# D1 — Schumann multi-día desde view_schumann_diario (antes tbl_schumann_diario)
# ---------------------------------------------------------------------------

ACTIVIDADES_14D = [  # tbl_schumann_diario real, 2026-11-13..26
    (2.17, 7.83), (1.65, None), (1.87, None), (1.81, None), (1.85, None),
    (1.80, None), (1.70, None), (1.72, None), (1.69, None), (1.71, None),
    (1.68, None), (7.37, None), (9.73, None), (6.33, None),
]


def _db_diario(tmp_path, filas):
    """Diario normalizado (2026-12-22): medición de Tomsk en su tabla; un día
    sin dato es un intento, no una fila de medición. `hz` ya no se guarda:
    Tomsk no mide frecuencia y el 7.83 era el nominal de ResonanceOne."""
    from sentinel_omega.infrastructure.database import schumann_diario as sd
    db = tmp_path / "sch.db"
    con = sqlite3.connect(str(db))
    sd.asegurar(con)
    base = datetime(2026, 11, 13, tzinfo=timezone.utc)
    for i, (act, _hz) in enumerate(filas):
        fecha = (base + timedelta(days=i)).strftime("%Y-%m-%d")
        if act is None:
            sd.registrar_intento(con, fecha, "tomsk_fallido")
        else:
            sd.guardar_tomsk(con, fecha, "corte_diario", act)
    con.commit()
    con.close()
    return db


def test_schumann_from_diario_14_dias(tmp_path, monkeypatch):
    # El diario trae 14 días; el corte de `days` se calcula desde hoy, así
    # que se fija "hoy" al 2026-11-26 para que la ventana cubra las filas.
    class _Fecha(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 11, 26, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(fetchers, "datetime", _Fecha)
    db = _db_diario(tmp_path, ACTIVIDADES_14D)
    s = fetchers._schumann_from_diario(14, db_path=db)
    assert s is not None and len(s.dates) == 14
    assert s.dates[0] == "2026-11-13" and s.dates[-1] == "2026-11-26"
    assert s.es_locf is False  # cada fila es la medición de su día, no LOCF
    # Amplitud = act/100, sin piso (2026-12-22): el `max(0.05, …)` aplanaba la
    # actividad real (2.17 → 0.05) y dejaba constante la serie viva.
    assert s.amplitude[0] == pytest.approx(0.0217)
    assert s.amplitude[12] == pytest.approx(0.0973)
    assert s.amplitude[-1] == pytest.approx(0.0633)
    # Frecuencia: NaN en todos los días. El «7.83 real» del 2026-11-13 era
    # el nominal de ResonanceOne (P1 2026-11-13); el diario normalizado no
    # lo guarda (2026-12-22) y la desviación propaga el NaN.
    assert np.isnan(s.freq_hz).all()
    assert np.isnan(s.freq_deviation).all()


def test_schumann_from_diario_sin_columna_hz(tmp_path, monkeypatch):
    class _Fecha(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 11, 26, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(fetchers, "datetime", _Fecha)
    from sentinel_omega.infrastructure.database import schumann_diario as sd
    db = tmp_path / "sch.db"
    con = sqlite3.connect(str(db))
    sd.asegurar(con)
    sd.guardar_tomsk(con, "2026-11-26", "corte_diario", 6.33)
    con.commit()
    con.close()
    s = fetchers._schumann_from_diario(14, db_path=db)
    assert s is not None and len(s.dates) == 1
    assert s.amplitude[0] == pytest.approx(0.0633)
    assert np.isnan(s.freq_hz[0])


def test_schumann_from_diario_actividad_null(tmp_path, monkeypatch):
    class _Fecha(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 11, 26, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(fetchers, "datetime", _Fecha)
    db = _db_diario(tmp_path, [(None, None), (6.33, None)])
    s = fetchers._schumann_from_diario(14, db_path=db)
    # El día fallido no es una medición de Tomsk: no entra a la serie (como
    # en producción, donde el filtro de escala ya lo excluía) y nunca como 0.0.
    assert s is not None and s.dates == ["2026-11-14"]
    assert s.amplitude[0] == pytest.approx(0.0633)


def test_merge_schumann_hoy():
    from sentinel_omega.core.delta_enriched.fetchers import (
        SchumannData, _merge_schumann_hoy)
    diario = SchumannData(
        dates=["2026-11-24", "2026-11-25"],
        freq_hz=np.array([np.nan, np.nan]),
        amplitude=np.array([0.0737, 0.0973]),
        freq_deviation=np.array([np.nan, np.nan]))
    hoy_mismo = SchumannData(
        dates=["2026-11-25"], freq_hz=np.array([np.nan]),
        amplitude=np.array([0.0973]), freq_deviation=np.array([np.nan]))
    assert _merge_schumann_hoy(diario, hoy_mismo).dates == diario.dates
    hoy_nuevo = SchumannData(
        dates=["2026-11-26"], freq_hz=np.array([np.nan]),
        amplitude=np.array([0.0633]), freq_deviation=np.array([np.nan]))
    m = _merge_schumann_hoy(diario, hoy_nuevo)
    assert m.dates == ["2026-11-24", "2026-11-25", "2026-11-26"]
    assert m.amplitude[-1] == pytest.approx(0.0633)
    assert _merge_schumann_hoy(None, hoy_nuevo) is hoy_nuevo
    assert _merge_schumann_hoy(diario, None) is diario


# ---------------------------------------------------------------------------
# D2 — Trends: "today 3-m" + cola + reintento ante 429
# ---------------------------------------------------------------------------

KEYWORDS_8 = fetchers.TREND_KEYWORDS_FINANCE


class _TrendStub:
    """TrendReq falso: devuelve 93 filas diarias por batch y registra el
    timeframe pedido. `falla` es una lista de excepciones a lanzar en
    `interest_over_time`, en orden (para el test de reintento)."""

    def __init__(self, falla=None):
        self.llamadas = []
        self.falla = list(falla or [])
        self.n_interest = 0

    def build_payload(self, kws, timeframe, geo=""):
        self.llamadas.append((list(kws), timeframe, geo))
        self._batch = list(kws)

    def interest_over_time(self):
        self.n_interest += 1
        if self.falla:
            raise self.falla.pop(0)
        idx = pd.date_range("2026-08-26", periods=93, freq="D")  # ..2026-11-26
        data = {}
        for kw in self._batch:
            j = KEYWORDS_8.index(kw)
            data[kw] = np.arange(93, dtype=float) + j * 100.0
        return pd.DataFrame(data, index=idx)


def _instala_stub(monkeypatch, stub):
    monkeypatch.setattr("pytrends.request.TrendReq", lambda *a, **k: stub)
    monkeypatch.setattr(fetchers.time, "sleep", lambda s: None)


def test_fetch_trends_usa_3m_y_cola(monkeypatch):
    stub = _TrendStub()
    _instala_stub(monkeypatch, stub)
    res = fetchers.fetch_trends(days=14)
    assert res is not None
    # El timeframe pedido es "today 3-m" en los dos batches (nunca
    # "today 14-d", que es el que devuelve 400).
    assert stub.llamadas and all(tf == "today 3-m" for _k, tf, _g in stub.llamadas)
    assert len(stub.llamadas) == 2  # 8 keywords en 2 batches de 5
    # La cola: los últimos 14 días del marco de 93 (2026-11-13..26).
    assert len(res.dates) == 14
    assert res.dates[0] == "2026-11-13" and res.dates[-1] == "2026-11-26"
    # composite_stress = media de los 8 keywords por día: día i → i + 350
    # (media de j*100 para j=0..7). Cola: i=79 → 429; i=92 → 442.
    assert res.composite_stress[0] == pytest.approx(429.0)
    assert res.composite_stress[-1] == pytest.approx(442.0)


class _TooManyRequestsError(Exception):
    pass


class _ResponseError(Exception):
    pass


def test_fetch_trends_429_reintenta(monkeypatch):
    stub = _TrendStub(falla=[_TooManyRequestsError("429"), _TooManyRequestsError("429")])
    _instala_stub(monkeypatch, stub)
    res = fetchers.fetch_trends(days=14)
    assert res is not None
    # Batch 1: 2 fallos 429 + 1 éxito; batch 2: 1 éxito. Total 4 llamadas.
    assert stub.n_interest == 4


def test_fetch_trends_400_no_reintenta(monkeypatch):
    stub = _TrendStub(falla=[_ResponseError("Google returned a response with code 400"),
                             _ResponseError("Google returned a response with code 400")])
    _instala_stub(monkeypatch, stub)
    res = fetchers.fetch_trends(days=14)
    assert res is None
    # El 400 no se reintenta: una llamada por batch, dos en total.
    assert stub.n_interest == 2


# ---------------------------------------------------------------------------
# C-M13 — el cruce tiene camino al entrenamiento
# ---------------------------------------------------------------------------

def test_bot_features_delta_lleva_cross():
    assert "delta_cross_coupling" in BOT_FEATURES["delta"]
    assert len(BOT_FEATURES["delta"]) == 7
