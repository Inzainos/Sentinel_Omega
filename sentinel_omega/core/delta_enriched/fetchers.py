"""
delta_fetchers.py — Real data adapters for the Delta SNT engine
===============================================================
Fetches aligned financial and geophysical time series for the Delta composite
pipeline. All fetchers are *fail-soft*: they return None on any network or
parsing error so the composite signal degrades gracefully instead of crashing.

Data sources (all public):
  Financial  : yfinance — crypto (BTC, ETH, SOL …) + bolsa (SPY, QQQ, VIX,
               IPC/^MXX, sector ETFs) + Gold (GLD).
  Space wx   : NOAA SWPC JSON APIs — Kp index, solar wind (speed, density),
               IMF Bz (southward component), proton flux.
  Schumann   : Tomsk spectrogram WPC (TXT monthly feed is 404 as of 2026-09).
               Fallbacks: live WPC → tbl_schumann_vivo LOCF (non-placeholder).
               Returns None if all unavailable — never invents 7.83/0.
  Trends     : pytrends (Google Trends) — financial stress keywords.

Usage:
    from delta_fetchers import fetch_all
    data = fetch_all(days=14)
    # data is a FetchedData dataclass — pass it to delta_cross or delta_composite
"""
from __future__ import annotations

import logging
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional

import numpy as np

from sentinel_omega.core.delta_enriched.market_mapping import (
    CRYPTO_TICKERS,
    EQUITY_TICKERS,
    ALL_TICKERS,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Result containers
# ---------------------------------------------------------------------------

@dataclass
class PriceSeries:
    """Aligned daily close prices for a list of tickers."""
    tickers: List[str]
    dates: List[str]                    # ISO date strings YYYY-MM-DD
    closes: Dict[str, np.ndarray]       # ticker → 1-D close array


@dataclass
class SpaceWeather:
    """Daily aggregated space-weather indices."""
    dates: List[str]
    kp_max: np.ndarray          # daily max Kp (0–9)
    kp_mean: np.ndarray         # daily mean Kp
    bz_min: np.ndarray          # daily min IMF Bz (most southward, nT)
    bz_mean: np.ndarray         # daily mean IMF Bz
    solar_wind_speed: np.ndarray  # daily mean solar wind speed (km/s)
    solar_wind_density: np.ndarray  # daily mean proton density (p/cm³)
    proton_flux: np.ndarray     # daily max >10 MeV proton flux (pfu)


@dataclass
class SchumannData:
    """Daily Schumann resonance fundamental (SR1)."""
    dates: List[str]
    freq_hz: np.ndarray         # frequency of SR1 (baseline ~7.83 Hz)
    amplitude: np.ndarray       # relative amplitude (normalised to 1.0 baseline)
    freq_deviation: np.ndarray  # freq_hz − 7.83
    # True when the series comes from the DB LOCF (old stored readings): it is
    # history, never "the current reading".
    es_locf: bool = False


@dataclass
class TrendsData:
    """Google Trends interest-over-time for financial stress keywords."""
    dates: List[str]
    keywords: List[str]
    interest: Dict[str, np.ndarray]  # keyword → 0-100 interest array
    composite_stress: np.ndarray     # mean across keywords (fear proxy)


@dataclass
class FetchedData:
    """All fetched inputs for one analysis window."""
    window_days: int
    fetched_at: str                     # ISO UTC timestamp
    prices: Optional[PriceSeries] = None
    space_weather: Optional[SpaceWeather] = None
    schumann: Optional[SchumannData] = None
    trends: Optional[TrendsData] = None


def fetch_prices(days: int = 30) -> Optional[PriceSeries]:
    """Fetch daily closes via the project Yahoo HTTP client (no yfinance)."""
    from sentinel_omega.infrastructure.api.bolsa import fetch_yahoo_quote

    closes: Dict[str, np.ndarray] = {}
    dates: List[str] = []
    for ticker in ALL_TICKERS:
        try:
            df = fetch_yahoo_quote(ticker, days=days + 5)
        except Exception as exc:
            logger.warning("yahoo %s failed: %s", ticker, exc)
            continue
        if df is None or df.empty or "close" not in df.columns:
            continue
        tail = df.dropna(subset=["close"]).tail(days)
        if tail.empty:
            continue
        if not dates:
            ts = tail["timestamp"] if "timestamp" in tail.columns else tail.index
            dates = [str(getattr(d, "date", lambda: d)() if hasattr(d, "date") else d)[:10] for d in ts]
        arr = tail["close"].values.astype(float)
        if np.any(np.isfinite(arr)):
            closes[ticker] = arr
    if not closes:
        return None
    n = min(len(v) for v in closes.values())
    closes = {k: v[-n:] for k, v in closes.items()}
    dates = dates[-n:] if dates else [""] * n
    return PriceSeries(tickers=list(closes.keys()), dates=dates, closes=closes)


# ---------------------------------------------------------------------------
# Space weather — NOAA SWPC
# ---------------------------------------------------------------------------

def _parse_ts(ts: str):
    """Parse NOAA/Tomsk timestamps into timezone-aware UTC datetimes."""
    if not ts:
        return None
    s = str(ts).strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        # e.g. "2026-09-10 18:25:00"
        try:
            dt = datetime.strptime(str(ts)[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


_SWPC_KP_URL = (
    "https://services.swpc.noaa.gov/json/planetary_k_index_1m.json"
)
_SWPC_SOLAR_WIND_URL = (
    "https://services.swpc.noaa.gov/json/rtsw/rtsw_wind_1m.json"
)
_SWPC_MAG_URL = (
    "https://services.swpc.noaa.gov/json/rtsw/rtsw_mag_1m.json"
)
_SWPC_PROTON_URLS = (
    "https://services.swpc.noaa.gov/json/goes/primary/integral-protons-plot-6-hour.json",
    "https://services.swpc.noaa.gov/json/goes/primary/integral-protons-1-day.json",
)


def _rtsw_valida(row) -> bool:
    """Fila RTSW utilizable: nave activa y overall_quality == 0 (ver noaa._rtsw_validas)."""
    return (
        isinstance(row, dict)
        and row.get("active") is True
        and row.get("overall_quality") == 0
    )


def _get_json(url: str, timeout: int = 30):
    import urllib.request, json
    req = urllib.request.Request(url, headers={"User-Agent": "SentinelOmega/2.5"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


def fetch_space_weather(days: int = 30) -> Optional[SpaceWeather]:
    """Fetch and aggregate Kp, solar wind, IMF Bz, and proton flux from NOAA SWPC.

    2026-09-10 fixes:
      - Parse naive NOAA timestamps as UTC (was TypeError → silent empty).
      - Bz comes from rtsw_mag_1m (not wind).
      - Proton JSON is list[dict] with flux/energy keys (not [ts,val] pairs).
    """
    from collections import defaultdict

    cutoff = datetime.now(timezone.utc) - timedelta(days=days)

    kp_by_day: Dict[str, list] = defaultdict(list)
    try:
        kp_data = _get_json(_SWPC_KP_URL)
        for row in kp_data:
            ts = row.get("time_tag", "")
            val = row.get("kp_index", row.get("estimated_kp", row.get("kp")))
            dt = _parse_ts(ts)
            if dt is None or dt < cutoff or val is None:
                continue
            try:
                # kp may be "0Z" string — prefer numeric fields
                if isinstance(val, str):
                    val = "".join(ch for ch in val if ch.isdigit() or ch == ".") or val
                kp_by_day[dt.strftime("%Y-%m-%d")].append(float(val))
            except (TypeError, ValueError):
                pass
    except Exception as exc:
        logger.warning("NOAA Kp fetch failed: %s", exc)

    wind_speed_by_day: Dict[str, list] = defaultdict(list)
    wind_density_by_day: Dict[str, list] = defaultdict(list)
    try:
        wind_data = _get_json(_SWPC_SOLAR_WIND_URL)
        for row in wind_data:
            if not _rtsw_valida(row):
                continue
            dt = _parse_ts(row.get("time_tag", ""))
            if dt is None or dt < cutoff:
                continue
            day = dt.strftime("%Y-%m-%d")
            speed = row.get("proton_speed")
            density = row.get("proton_density")
            if speed is not None:
                try:
                    wind_speed_by_day[day].append(float(speed))
                except (TypeError, ValueError):
                    pass
            if density is not None:
                try:
                    wind_density_by_day[day].append(float(density))
                except (TypeError, ValueError):
                    pass
    except Exception as exc:
        logger.warning("NOAA solar wind fetch failed: %s", exc)

    bz_by_day: Dict[str, list] = defaultdict(list)
    try:
        mag_data = _get_json(_SWPC_MAG_URL)
        for row in mag_data:
            if not _rtsw_valida(row):
                continue
            dt = _parse_ts(row.get("time_tag", ""))
            if dt is None or dt < cutoff:
                continue
            bz = row.get("bz_gsm", row.get("bz"))
            if bz is None:
                continue
            try:
                bz_by_day[dt.strftime("%Y-%m-%d")].append(float(bz))
            except (TypeError, ValueError):
                pass
    except Exception as exc:
        logger.warning("NOAA MAG/Bz fetch failed: %s", exc)

    # products/solar-wind/{plasma,mag}-7-day.json: 404 desde 2026-09-10 (toda
    # la familia, también 1-day). Sin sustituto de 7 días; las ventanas largas
    # salen de view_clima_espacial (_space_weather_from_db).

    proton_by_day: Dict[str, list] = defaultdict(list)
    for url in _SWPC_PROTON_URLS:
        try:
            proton_data = _get_json(url)
            for row in proton_data:
                if isinstance(row, dict):
                    ts = row.get("time_tag", "")
                    energy = str(row.get("energy", ""))
                    # Prefer >=10 MeV channel when present
                    if energy and "10" not in energy and ">=" in energy and "1 MeV" in energy:
                        # keep 1 MeV as fallback only if no 10 MeV later
                        pass
                    val = row.get("flux", row.get("value"))
                    if energy and ">=10" not in energy.replace(" ", "") and "10 MeV" not in energy:
                        # skip non-10MeV when energy annotated
                        if "MeV" in energy and "10" not in energy:
                            continue
                elif isinstance(row, (list, tuple)) and len(row) > 1:
                    ts, val = row[0], row[1]
                else:
                    continue
                dt = _parse_ts(str(ts))
                if dt is None or dt < cutoff or val is None:
                    continue
                try:
                    proton_by_day[dt.strftime("%Y-%m-%d")].append(float(val))
                except (TypeError, ValueError):
                    pass
            if proton_by_day:
                break
        except Exception as exc:
            logger.warning("NOAA proton flux fetch failed (%s): %s", url, exc)

    all_days = sorted(
        set(kp_by_day) | set(wind_speed_by_day) | set(bz_by_day) | set(proton_by_day)
    )
    if not all_days:
        logger.warning("NOAA space weather: no days after parse (check timezone handling)")
        return None

    def day_arr(by_day, days_list, agg="mean"):
        out = []
        for d in days_list:
            vals = by_day.get(d, [])
            vals = [v for v in vals if np.isfinite(v)]
            if not vals:
                out.append(np.nan)
            elif agg == "mean":
                out.append(float(np.mean(vals)))
            elif agg == "max":
                out.append(float(np.max(vals)))
            elif agg == "min":
                out.append(float(np.min(vals)))
        return np.array(out, dtype=float)

    return SpaceWeather(
        dates=all_days,
        kp_max=day_arr(kp_by_day, all_days, "max"),
        kp_mean=day_arr(kp_by_day, all_days, "mean"),
        bz_min=day_arr(bz_by_day, all_days, "min"),
        bz_mean=day_arr(bz_by_day, all_days, "mean"),
        solar_wind_speed=day_arr(wind_speed_by_day, all_days, "mean"),
        solar_wind_density=day_arr(wind_density_by_day, all_days, "mean"),
        proton_flux=day_arr(proton_by_day, all_days, "max"),
    )


# ---------------------------------------------------------------------------
# Schumann resonance — Tomsk State University
# ---------------------------------------------------------------------------

_TOMSK_BASE = "http://sosrff.tsu.ru/new/shf.txt"
_SR1_BASELINE_HZ = 7.83


def _amplitud_de_actividad(act) -> float:
    """Actividad Schumann de Tomsk (% WPC) → amplitud relativa (fracción).

    Sin piso (2026-12-22). Las cuatro rutas tomaban el mayor entre 0.05 y
    act/100; el 0.05 venía de la escala fabricada (>30 %), pero la actividad real va de
    ~1.7 a ~8 %, así que el piso aplanaba casi todos los días: en la ventana
    viva de 14 días la serie salía constante en 0.05, Pearson daba NaN y el
    acoplamiento Schumann→mercado no se calculaba. Sin dato = NaN, no 0.
    """
    if act is None:
        return float("nan")
    return float(act) / 100.0


def _schumann_from_wpc(db_path: Optional[Path] = None) -> Optional[SchumannData]:
    """Single-day series from live Tomsk spectrogram WPC (TXT feed is 404).
    
    Args:
        db_path: Optional database path. Defaults to production DB.
                 Use in-memory DB for testing.
    """
    if db_path is None:
        db_path = Path(__file__).resolve().parents[2] / "data" / "SENTINEL_OMEGA_PRO.db"
    
    # Respetar corte diario: si hoy ya hay registro, no descargar de nuevo
    try:
        if db_path.exists():
            day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            conn = sqlite3.connect(str(db_path), timeout=5)
            cols = {r[1] for r in conn.execute(
                "PRAGMA table_info(view_schumann_diario)"
            )}
            filtros = ["fecha = ?"]
            if "escala" in cols:
                filtros.append(
                    "(escala = 'wpc_tomsk_pct' OR "
                    "(escala IS NULL AND fuente = 'tomsk_wpc_corte_diario'))"
                )
            if "cuarentena_motivo" in cols:
                filtros.append("cuarentena_motivo IS NULL")
            fila = conn.execute(
                "SELECT actividad, actividad_raw, frecuencia_hz, fuente, "
                "calidad, confianza, sesgo_aplicado "
                f"FROM view_schumann_diario WHERE {' AND '.join(filtros)}",
                (day,),
            ).fetchone()
            conn.close()
            if fila:
                actividad, actividad_raw, frecuencia_hz, fuente, calidad, confianza, sesgo = fila
                if actividad is not None:
                    # Usar valor del corte diario calibrado, evitar fetch
                    act = float(actividad)
                    amp = _amplitud_de_actividad(act)
                    # frecuencia_hz puede ser None (Tomsk no mide Hz desde 2026-10-09):
                    # freq = None explicito — NO se fabrica 7.83 (T-2, 2026-11-10).
                    # La desviacion viaja NaN y los pares se filtran solos en cross
                    # (igual que ya hace _schumann_from_db con AVG NULL).
                    freq = float(frecuencia_hz) if frecuencia_hz is not None else None
                    return SchumannData(
                        dates=[day],
                        freq_hz=np.array([freq if freq is not None else np.nan], dtype=float),
                        amplitude=np.array([amp], dtype=float),
                        freq_deviation=np.array(
                            [np.nan if freq is None else freq - _SR1_BASELINE_HZ],
                            dtype=float,
                        ),
                    )
                # Si el día está marcado como fallido, no reintentar
                if fuente == "tomsk_fallido":
                    logger.info("Schumann diario hoy fallido (tomsk_fallido), se omite fetch WPC")
                    return None
    except Exception as e:
        logger.debug("Schumann diario check falló: %s", e)

    try:
        from sentinel_omega.infrastructure.api.schumann import fetch_schumann_resonance
    except Exception:
        try:
            from infrastructure.api.schumann import fetch_schumann_resonance
        except Exception as exc:
            logger.warning("Schumann WPC import failed: %s", exc)
            return None
    try:
        result = fetch_schumann_resonance(cleanup=True)
    except Exception as exc:
        logger.warning("Schumann WPC fetch failed: %s", exc)
        return None
    if not result:
        return None
    hz, act = result
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    amp = _amplitud_de_actividad(act)
    # T-2 (2026-11-10): freq = None si Tomsk no da Hz — no fabricar 7.83.
    freq = float(hz) if hz is not None else None
    return SchumannData(
        dates=[day],
        freq_hz=np.array([freq if freq is not None else np.nan], dtype=float),
        amplitude=np.array([amp], dtype=float),
        freq_deviation=np.array(
            [np.nan if freq is None else freq - _SR1_BASELINE_HZ], dtype=float
        ),
    )


def _filtro_en_vivo_sch(con) -> str:
    try:
        from sentinel_omega.core.schumann_vivo import filtro_en_vivo
        return filtro_en_vivo(con)
    except Exception:  # noqa: BLE001
        return ""


def _schumann_from_db(days: int, db_path=None) -> Optional[SchumannData]:
    """LOCF from tbl_schumann_vivo excluding historical 7.83/0 placeholders.

    Marked ``es_locf=True``: old stored readings, never the current reading."""
    import sqlite3
    from pathlib import Path as _P
    candidates = [_P(db_path)] if db_path else [
        _P("/home/deamon/Sentinel_Omega/sentinel_omega/data/SENTINEL_OMEGA_PRO.db"),
        _P(__file__).resolve().parents[2] / "data" / "SENTINEL_OMEGA_PRO.db",
    ]
    db = next((p for p in candidates if p.exists()), None)
    if db is None:
        return None
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        rows = con.execute(
            "SELECT substr(timestamp_blk,1,10) AS d, AVG(schumann_hz), AVG(schumann_activity) "
            "FROM tbl_schumann_vivo "
            "WHERE substr(timestamp_blk,1,10) >= ? "
            "  AND NOT (ABS(schumann_hz-7.83)<1e-9 AND schumann_activity=0) "
            + _filtro_en_vivo_sch(con) +
            " GROUP BY d ORDER BY d",
            (cutoff,),
        ).fetchall()
        con.close()
    except Exception as exc:
        logger.warning("Schumann DB LOCF failed: %s", exc)
        return None
    if not rows:
        return None
    dates = [r[0] for r in rows]
    # El hz es NULL desde el retiro del 2026-10-09 (de un conteo de pixeles no
    # sale una frecuencia): AVG(schumann_hz) por día sale NULL y el
    # float(None) de aquí reventaba cada ciclo --- caía al warning fail-soft
    # «Schumann DB LOCF failed» y nadie lo miraba. La frecuencia viaja NaN
    # (sin dato, se propaga y los pares de acoplamiento se filtran solos); la
    # AMPLITUD sí es real (viene de la actividad).
    freqs = np.array(
        [np.nan if r[1] is None else float(r[1]) for r in rows], dtype=float)
    amps = np.array(
        [_amplitud_de_actividad(r[2]) for r in rows],
        dtype=float)
    return SchumannData(
        dates=dates,
        freq_hz=freqs,
        amplitude=amps,
        freq_deviation=freqs - _SR1_BASELINE_HZ,
        es_locf=True,
    )


def _schumann_from_diario(days: int, db_path=None) -> Optional[SchumannData]:
    """Serie multi-día desde view_schumann_diario (corte diario WPC).

    H20 (2026-11-26): `_schumann_from_wpc` devuelve UN SOLO DÍA (la fila
    de hoy del corte diario) y `fetch_schumann` lo devolvía tal cual — una
    serie de n=1 que `cross._pearson` descarta (MIN_POINTS=7) y dejaba
    `schumann_coupling` en NaN ciclo tras ciclo. La historia diaria SÍ
    existe: `view_schumann_diario` lleva `actividad` por día (14 días
    medidos 2026-11-13..26; frecuencia_hz NULL salvo 2026-11-13). Cada fila
    es la medición de SU día (corte diario), no un LOCF: es_locf=False.
    La amplitud usa el mismo mapeo que WPC/DB (`_amplitud_de_actividad`); la
    frecuencia viaja NaN donde es NULL (sin Hz desde 2026-10-09, no se
    fabrica 7.83 — regla T-2). `frecuencia_hz` no existe en todas las
    variantes del esquema (algunas DB de pruebas crean la tabla sin ella):
    se lee el esquema y se trata como NULL si falta.
    """
    import sqlite3
    from pathlib import Path as _P
    candidates = [_P(db_path)] if db_path else [
        _P("/home/deamon/Sentinel_Omega/sentinel_omega/data/SENTINEL_OMEGA_PRO.db"),
        _P(__file__).resolve().parents[2] / "data" / "SENTINEL_OMEGA_PRO.db",
    ]
    db = next((p for p in candidates if p.exists()), None)
    if db is None:
        return None
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        cols = {r[1] for r in con.execute("PRAGMA table_info(view_schumann_diario)")}
        sel = "fecha, actividad, frecuencia_hz" if "frecuencia_hz" in cols else "fecha, actividad, NULL"
        filtros = ["fecha >= ?"]
        if "escala" in cols:
            filtros.append(
                "(escala = 'wpc_tomsk_pct' OR "
                "(escala IS NULL AND fuente = 'tomsk_wpc_corte_diario'))"
            )
        if "cuarentena_motivo" in cols:
            filtros.append("cuarentena_motivo IS NULL")
        rows = con.execute(
            f"SELECT {sel} FROM view_schumann_diario "
            f"WHERE {' AND '.join(filtros)} ORDER BY fecha",
            (cutoff,),
        ).fetchall()
        con.close()
    except Exception as exc:
        logger.warning("Schumann diario failed: %s", exc)
        return None
    if not rows:
        return None
    dates = [r[0] for r in rows]
    freqs = np.array(
        [np.nan if r[2] is None else float(r[2]) for r in rows], dtype=float)
    amps = np.array(
        [_amplitud_de_actividad(r[1]) for r in rows],
        dtype=float)
    return SchumannData(
        dates=dates,
        freq_hz=freqs,
        amplitude=amps,
        freq_deviation=freqs - _SR1_BASELINE_HZ,
        es_locf=False,
    )


def _merge_schumann_hoy(
    diario: Optional[SchumannData], hoy: Optional[SchumannData]
) -> Optional[SchumannData]:
    """Añade el punto WPC de hoy a la serie del diario si es un día nuevo.

    El diario ya trae hoy si el corte diario corrió; el WPC solo aporta
    cuando el corte aún no corrió. Sin duplicar fechas. Devuelve la serie
    resultante (o la de entrada si no hay nada que añadir).
    """
    if diario is None:
        return hoy
    if hoy is None or not hoy.dates:
        return diario
    if hoy.dates[0] in diario.dates:
        return diario
    return SchumannData(
        dates=diario.dates + list(hoy.dates),
        freq_hz=np.concatenate([diario.freq_hz, hoy.freq_hz]),
        amplitude=np.concatenate([diario.amplitude, hoy.amplitude]),
        freq_deviation=np.concatenate([diario.freq_deviation, hoy.freq_deviation]),
        es_locf=diario.es_locf,
    )


def fetch_schumann(days: int = 30) -> Optional[SchumannData]:
    """
    Fetch Schumann resonance SR1 data.
    Order: Tomsk monthly TXT (legacy) → diario multi-día
    (view_schumann_diario) + punto WPC de hoy si es nuevo → DB vivo LOCF.
    Returns None on total failure (never invents 7.83/0 series).

    H20 (2026-11-26): el orden viejo era TXT → WPC (1 día) → DB LOCF, y
    el WPC devolvía una serie de n=1 que el cruce descarta (MIN_POINTS=7):
    la amplitud nunca tenía pares. El diario es la historia canónica (el
    corte diario la escribe); el WPC solo aporta el punto de hoy si el
    corte aún no corrió; el LOCF queda como último recurso. Si la serie
    final tiene < 7 días se devuelve igual (el cruce la descarta y lo
    registra) — no se inventa nada.
    """
    # Fix 2026-12-19 (orden del Capitán: fixear): el TXT de Tomsk es
    # legacy y está caído (404 desde 2026-09); probarlo primero costaba
    # hasta 12 intentos x 10 s en serie dentro de cada ciclo — medido en
    # vivo 19.41 s en schumann, y con el host en blackhole era el cuelgue
    # que mataba el ciclo. El diario es la historia canónica (H20): va
    # primero con el punto WPC de hoy; el TXT queda como último recurso
    # con timeout corto, antes del LOCF.
    diario = _schumann_from_diario(days)
    wpc = _schumann_from_wpc()
    serie = _merge_schumann_hoy(diario, wpc)
    if serie is not None:
        if len(serie.dates) < 7:
            logger.warning(
                "Schumann: serie corta (%d días, <7) — el cruce no tendrá "
                "pares de schumann_amplitude", len(serie.dates))
        return serie

    import urllib.request

    end = datetime.now(timezone.utc)
    months_to_try = set()
    for delta_days in range(days + 31):
        d = end - timedelta(days=delta_days)
        months_to_try.add(d.strftime("%Y%m"))   # 202609
        months_to_try.add(d.strftime("%y%m"))   # 2609

    raw_rows: List[tuple] = []
    for ym in sorted(months_to_try):
        for scheme in ("http", "https"):
            url = f"{scheme}://sosrff.tsu.ru/new/shf{ym}.txt"
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "SentinelOmega/2.5"})
                with urllib.request.urlopen(req, timeout=3) as resp:
                    for line in resp.read().decode("utf-8", errors="replace").splitlines():
                        parts = line.split()
                        if len(parts) >= 6:
                            try:
                                yr, mo, dy = int(parts[0]), int(parts[1]), int(parts[2])
                                freq = float(parts[4])
                                amp = float(parts[5])
                                raw_rows.append((f"{yr:04d}-{mo:02d}-{dy:02d}", freq, amp))
                            except (ValueError, IndexError):
                                continue
                if raw_rows:
                    break
            except Exception:
                continue
        if raw_rows:
            break

    if raw_rows:
        from collections import defaultdict
        freq_by_day: Dict[str, list] = defaultdict(list)
        amp_by_day: Dict[str, list] = defaultdict(list)
        cutoff_str = (end - timedelta(days=days)).strftime("%Y-%m-%d")
        for day, freq, amp in raw_rows:
            if day >= cutoff_str and np.isfinite(freq) and np.isfinite(amp):
                freq_by_day[day].append(freq)
                amp_by_day[day].append(amp)
        sorted_days = sorted(freq_by_day.keys())
        if sorted_days:
            freq_arr = np.array([np.mean(freq_by_day[d]) for d in sorted_days])
            amp_arr = np.array([np.mean(amp_by_day[d]) for d in sorted_days])
            amp_norm = amp_arr / amp_arr[0] if amp_arr[0] != 0 else amp_arr
            return SchumannData(
                dates=sorted_days,
                freq_hz=freq_arr,
                amplitude=amp_norm,
                freq_deviation=freq_arr - _SR1_BASELINE_HZ,
            )

    logger.warning("Schumann: diario/WPC/TXT sin serie — DB LOCF")
    return _schumann_from_db(days)


# ---------------------------------------------------------------------------
# Google Trends — pytrends
# ---------------------------------------------------------------------------

TREND_KEYWORDS_FINANCE = [
    "stock market crash",
    "bitcoin price",
    "recession",
    "inflation",
    "market volatility",
    "gold price",
    "interest rates",
    "crypto crash",
]


def _trends_batch_con_reintento(pt, batch, timeframe, geo, intentos: int = 3):
    """Un batch de pytrends con reintento solo ante 429 (rate limit).

    H20 (2026-11-26): el 400 es error de formato (no reintentable) y el
    429 es rate limit transitorio (reintentable con backoff 5 s / 15 s).
    Se distingue por el código en el mensaje o el nombre de la clase, sin
    importar `pytrends.exceptions` (la importación varía entre versiones).
    Devuelve el DataFrame o None si agota los intentos o el error no es 429.
    """
    ultimo_exc = None
    for intento in range(intentos):
        try:
            pt.build_payload(batch, timeframe=timeframe, geo=geo)
            return pt.interest_over_time()
        except Exception as exc:  # noqa: BLE001 — fail-soft por diseño
            ultimo_exc = exc
            es_429 = (
                type(exc).__name__ == "TooManyRequestsError"
                or "429" in str(exc)
            )
            if not es_429 or intento == intentos - 1:
                break
            espera = 5.0 if intento == 0 else 15.0
            logger.warning(
                "Google Trends 429 (batch %s, intento %d/%d): reintento en %.0f s",
                batch[0], intento + 1, intentos, espera)
            time.sleep(espera)
    logger.warning("Google Trends batch fallido: %s", ultimo_exc)
    return None


def fetch_trends(
    days: int = 30,
    keywords: Optional[List[str]] = None,
    geo: str = "",
) -> Optional[TrendsData]:
    """
    Fetch Google Trends interest-over-time for financial stress keywords.
    geo: ISO country code ('' = worldwide, 'US', 'MX', etc.)
    """
    try:
        from pytrends.request import TrendReq
    except ImportError:
        logger.warning("pytrends not installed — skipping trends fetch")
        return None

    kws = keywords or TREND_KEYWORDS_FINANCE
    # H20 (2026-11-26): `today {days}-d` devuelve 400 SIEMPRE (medido:
    # 7-d, 14-d, 30-d y 90-d → 400 en vivo y en diagnóstico; "today 3-m"
    # → 200 con 93 filas diarias). El formato "today N-d" no es un
    # timeframe válido de pytrends/Google para resolución diaria; el válido
    # es "today 3-m". Se piden 3 meses y se recorta la cola a `days` días.
    timeframe = "today 3-m"

    try:
        pt = TrendReq(hl="en-US", tz=360, timeout=(10, 25))
        # pytrends max 5 keywords per request
        all_interest: Dict[str, np.ndarray] = {}
        all_dates: Optional[List[str]] = None

        for i in range(0, len(kws), 5):
            batch = kws[i:i + 5]
            time.sleep(1.0)  # be polite to avoid 429
            df = _trends_batch_con_reintento(pt, batch, timeframe, geo)
            if df is None or df.empty:
                continue
            if all_dates is None:
                all_dates = [str(d.date()) for d in df.index]
            for kw in batch:
                if kw in df.columns:
                    all_interest[kw] = df[kw].values.astype(float)

        if not all_interest or all_dates is None:
            return None

        # H20: recortar la COLA (los `days` días más recientes), no la
        # cabeza. Con "today 3-m" el marco trae ~93 filas diarias; el
        # cruce usa la ventana de `days`.
        n = min(days, min(len(v) for v in all_interest.values()))
        aligned = {k: v[-n:] for k, v in all_interest.items()}
        dates_aligned = all_dates[-n:]

        composite = np.nanmean(np.vstack(list(aligned.values())), axis=0)

        return TrendsData(
            dates=dates_aligned,
            keywords=list(aligned.keys()),
            interest=aligned,
            composite_stress=composite,
        )

    except Exception as exc:
        logger.warning("Google Trends fetch failed: %s", exc)
        return None


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def _space_weather_from_db(days: int) -> Optional[SpaceWeather]:
    """Drivers geofísicos desde view_clima_espacial (agregado diario).

    NOAA descontinuó products/solar-wind/{mag,plasma}-7-day.json (404 toda la
    familia) y los rtsw solo cubren ~24 h, insuficiente para la ventana de 14
    días. El sistema ya guarda este histórico por hora, así que se usa como
    fuente en vez de depender de una API muerta. Mismo patrón que
    _schumann_from_db. `solar_wind_density` no existe en esa tabla: se deja
    como NaN, nunca un cero inventado.
    """
    import sqlite3
    from pathlib import Path as _P
    candidates = [
        _P("/home/deamon/Sentinel_Omega/sentinel_omega/data/SENTINEL_OMEGA_PRO.db"),
        _P(__file__).resolve().parents[2] / "data" / "SENTINEL_OMEGA_PRO.db",
    ]
    db = next((p for p in candidates if p.exists()), None)
    if db is None:
        return None
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        rows = con.execute(
            "SELECT substr(timestamp_blk,1,10) AS d, "
            "       MAX(kp_max), AVG(kp_promedio), MIN(bz_min), AVG(bz_promedio), "
            "       AVG(viento_solar_avg), MAX(proton_flux_10mev) "
            "FROM view_clima_espacial "
            "WHERE substr(timestamp_blk,1,10) >= ? "
            "GROUP BY d ORDER BY d",
            (cutoff,),
        ).fetchall()
        con.close()
    except Exception as exc:
        logger.warning("Space-weather DB fallback failed: %s", exc)
        return None
    if not rows:
        return None

    def col(i):
        return np.array([np.nan if r[i] is None else float(r[i]) for r in rows], dtype=float)

    dates = [r[0] for r in rows]
    logger.info("Space weather desde DB: %d días (%s … %s)", len(dates), dates[0], dates[-1])
    return SpaceWeather(
        dates=dates,
        kp_max=col(1),
        kp_mean=col(2),
        bz_min=col(3),
        bz_mean=col(4),
        solar_wind_speed=col(5),
        solar_wind_density=np.full(len(rows), np.nan),  # no está en la tabla
        proton_flux=col(6),
    )


def _mejor_space_weather(days: int) -> Optional[SpaceWeather]:
    """La fuente con más cobertura: API si alcanza, si no la DB."""
    api = None
    try:
        api = fetch_space_weather(days)
    except Exception as exc:
        logger.warning("fetch_space_weather falló: %s", exc)
    n_api = len(api.dates) if api is not None else 0
    # con menos de la mitad de la ventana no hay con qué correlacionar
    if n_api >= max(2, days // 2):
        return api
    db = _space_weather_from_db(days)
    n_db = len(db.dates) if db is not None else 0
    if n_db > n_api:
        logger.info("Space weather: usando DB (%d días) en vez de API (%d)", n_db, n_api)
        return db
    return api


def fetch_all(days: int = 30, trends_geo: str = "") -> FetchedData:
    """
    Fetch all data sources for a `days`-day window.
    Each sub-fetch is isolated — one failure does not abort the others.
    """
    logger.info("Fetching Delta data for the last %d days …", days)
    # Fix 2026-12-19: las 4 fuentes son independientes; en serie sumaban
    # sus timeouts y colgaban la etapa fetch_delta (32 s y >45 s medidos
    # en vivo). En paralelo, la etapa tarda lo que la fuente más lenta.
    from concurrent.futures import ThreadPoolExecutor

    tareas = {
        "prices": lambda: fetch_prices(days),
        "space_weather": lambda: _mejor_space_weather(days),
        "schumann": lambda: fetch_schumann(days),
        "trends": lambda: fetch_trends(days, geo=trends_geo),
    }
    datos = {}
    _t0 = time.monotonic()
    with ThreadPoolExecutor(max_workers=len(tareas),
                            thread_name_prefix="delta-enriched") as pool:
        futuros = {n: pool.submit(fn) for n, fn in tareas.items()}
        for nombre, futuro in futuros.items():
            try:
                datos[nombre] = futuro.result()
                logger.info("Delta enriched %s %.2fs", nombre,
                            time.monotonic() - _t0)
            except Exception as exc:
                logger.warning("Delta enriched %s failed: %s", nombre, exc)
                datos[nombre] = None
    return FetchedData(
        window_days=days,
        fetched_at=datetime.now(timezone.utc).isoformat(),
        prices=datos["prices"],
        space_weather=datos["space_weather"],
        schumann=datos["schumann"],
        trends=datos["trends"],
    )
