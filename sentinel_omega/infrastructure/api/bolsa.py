"""
Stock market data connectors.
Yahoo Finance (public) for OHLCV, indices, and VIX.
"""

import logging
import time as _time
from typing import Dict, List, Optional

import pandas as pd
from sentinel_omega.infrastructure.api._http import get_session
from sentinel_omega.infrastructure.api._redact import sin_credenciales
from sentinel_omega.infrastructure.api.circuit_breaker import circuit

logger = logging.getLogger(__name__)

TIMEOUT = 15


@circuit("bolsa")
def fetch_yahoo_quote(
    symbol: str,
    days: int = 365,
    interval: str = "1d",
) -> Optional[pd.DataFrame]:
    """Fetch OHLCV from Yahoo Finance for stocks/indices/ETFs."""
    now = int(_time.time())
    start = now - (days * 86400)

    url = (
        f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
        f"?period1={start}&period2={now}&interval={interval}"
    )
    try:
        resp = get_session().get(url, timeout=TIMEOUT, headers={"User-Agent": "SentinelOmega/2.0"})
        resp.raise_for_status()
        data = resp.json()

        result = data.get("chart", {}).get("result", [])
        if not result:
            return None

        timestamps = result[0].get("timestamp", [])
        quote = result[0].get("indicators", {}).get("quote", [{}])[0]

        df = pd.DataFrame({
            "timestamp": pd.to_datetime(timestamps, unit="s"),
            "open": quote.get("open"),
            "high": quote.get("high"),
            "low": quote.get("low"),
            "close": quote.get("close"),
            "volume": quote.get("volume"),
        })
        df = df.dropna(subset=["close"])
        logger.info(f"Yahoo: {symbol} — {len(df)} records")
        return df
    except Exception as e:
        logger.error(f"Yahoo fetch failed for {symbol}: {sin_credenciales(e)}")
    return None


def fetch_vix() -> Optional[pd.DataFrame]:
    """Fetch VIX (CBOE Volatility Index)."""
    return fetch_yahoo_quote("^VIX", days=365)


def fetch_sector_etfs(
    etfs: List[str] = None,
    days: int = 90,
) -> Dict[str, pd.DataFrame]:
    """Fetch sector ETF data for N-Body matrix analysis."""
    if etfs is None:
        etfs = ["XLK", "XLV", "XLF", "XLY", "XLE", "XLI", "XLB", "XLU", "XLRE", "XLC"]

    results = {}
    for etf in etfs:
        df = fetch_yahoo_quote(etf, days=days)
        if df is not None and len(df) > 10:
            results[etf] = df
    return results


def fetch_tasas_yahoo() -> Optional[dict]:
    """Rendimientos CRUDOS de Yahoo: ^TNX (10 años) y ^IRX (13 semanas).

    Desde el 2026-12-22 se guardan los dos (tabla `fact_fin_tasas_vivo`) y el
    diferencial 10A−3M lo calcula la vista: guardar solo la resta perdía las
    dos mediciones. None si falta cualquiera de las dos."""
    tnx = fetch_yahoo_quote("^TNX", days=5)
    irx = fetch_yahoo_quote("^IRX", days=5)
    if tnx is None or irx is None:
        return None
    try:
        return {"tnx_10y": float(tnx["close"].iloc[-1]),
                "irx_3m": float(irx["close"].iloc[-1])}
    except (IndexError, KeyError):
        return None


def fetch_yield_spread() -> Optional[float]:
    """Fetch 10Y-3M Treasury yield spread (proxy via Yahoo Finance)."""
    tasas = fetch_tasas_yahoo()
    if tasas is None:
        return None
    spread = tasas["tnx_10y"] - tasas["irx_3m"]
    logger.info(f"Yield spread (10Y-3M): {spread:.2f}")
    return float(spread)
