"""
NOAA SWPC API connector — Geodynamic data.
Public API, no authentication required.

Sources:
  - Kp index (planetary magnetic index)
  - GOES X-ray flux (solar flares)
  - Solar wind (plasma speed, density)
"""

import logging
import signal
import threading
from typing import Optional

import numpy as np
import pandas as pd

from sentinel_omega.infrastructure.api._http import get_session
from sentinel_omega.infrastructure.api.circuit_breaker import circuit
from sentinel_omega.infrastructure.api._redact import sin_credenciales

logger = logging.getLogger(__name__)

NOAA_BASE = "https://services.swpc.noaa.gov/json/"
# (connect_timeout, read_timeout) — evita colgarse en conexión establecida sin datos
TIMEOUT = (5, 10)

def _json_tolerante(resp, fuente: str):
    """Primer documento JSON completo del cuerpo; sobrante descartado.

    Fix 2026-12-20 (orden del Capitán): los archivos rodantes de NOAA se
    reescriben cada minuto y a veces el cuerpo llega con datos extra tras
    el documento («Extra data» medido en viento solar 2026-12-20 00:24;
    GOES ya lo toleraba desde 2026-10-20). `resp.json()` tiraba el fetch
    entero; aquí el documento completo se usa y el sobrante se omite con
    UN warning (regla 10: se ve, pero no se paga con el ciclo). Si ni el
    primer documento parsea, la excepción sube al fail-soft del caller.
    """
    import json as _json

    try:
        return resp.json()
    except ValueError:
        # requests lanza JSONDecodeError (subclase de ValueError). Solo
        # entonces se recorta el primer documento del texto crudo; el
        # camino normal sigue siendo resp.json(), que es el contrato que
        # fijan las pruebas de RTSW (2026-12-22).
        data, _consumido = _json.JSONDecoder().raw_decode(resp.text)
        logger.warning(
            "%s: cuerpo con datos extra tras el documento JSON "
            "(%d chars) — documento completo usado, sobrante omitido",
            fuente, len(resp.text))
        return data



@circuit("noaa_kp")
def fetch_kp_index() -> Optional[pd.DataFrame]:
    """Fetch Kp index from NOAA SWPC. ~6 h de ventana, resolución de 1 minuto.

    **El parámetro `days` se retiró el 2026-10-01: era MUERTO.** La firma decía
    `days: int = 30`, el cuerpo nunca lo leía y la URL es fija, así que
    `fetch_kp_index(days=2)` --- como lo llamaba `data_pipeline` para armar las
    filas horarias de `tbl_clima_espacial_raw` --- pedía 48 h y recibía 5 h 57
    min sin que nada lo dijera. Medido ese día: 358 registros, span 05:57.

    Consecuencia, que es la que dolía: toda hora del omni window más antigua que
    esas ~6 h se persistía con `kp_promedio`/`kp_max` en NULL, y el
    `INSERT OR IGNORE` de `_persistir_clima` la dejaba así para siempre. 23
    horas con Bz real y Kp nulo, el 6,6 % del periodo vivo.

    Quien necesite una ventana larga de Kp usa `api.gfz_kp.fetch_kp_history`,
    que devuelve la misma forma a resolución 3-horaria.

    El span real se registra en cada llamada: un endpoint que cambie de ventana
    no puede volver a pasar inadvertido (regla dura 9).

    P2 (2026-11-13): `kp_index` es un ENTERO por bloques de 3 h; el estimado
    decimal a 1 min es `estimated_kp` (verificado contra el JSON vivo
    2026-11-13 06:33 UTC: `kp_index` 0/1 por bloques, `estimated_kp`
    0.00/0.33/0.67/1.00/1.33 por minuto). Se devuelven AMBAS columnas:
    `kp_index` se conserva por compatibilidad (tests + `gfz_kp` documentan
    la misma forma); quien consuma la serie como 1-min DEBE usar
    `estimated_kp`. En vivo ya ningún consumidor de producción usa este
    fetcher (beta1 y el agregado horario usan GFZ, ítem 22): esto es la
    fuente, no el cambio de consumidor.
    """
    url = f"{NOAA_BASE}planetary_k_index_1m.json"
    try:
        resp = get_session().get(url, timeout=TIMEOUT)
        resp.raise_for_status()
        data = _json_tolerante(resp, "Kp")
        df = pd.DataFrame(data)
        if "kp_index" in df.columns and "time_tag" in df.columns:
            df["time_tag"] = pd.to_datetime(df["time_tag"])
            df["kp_index"] = pd.to_numeric(df["kp_index"], errors="coerce")
            cols = ["time_tag", "kp_index"]
            if "estimated_kp" in df.columns:
                df["estimated_kp"] = pd.to_numeric(df["estimated_kp"], errors="coerce")
                cols.append("estimated_kp")
            df = df.dropna(subset=["kp_index"])
            if len(df):
                span_h = (df["time_tag"].max()
                          - df["time_tag"].min()).total_seconds() / 3600.0
                logger.info(
                    "Fetched %d Kp records from NOAA (span real %.1f h)",
                    len(df), span_h,
                )
            return df[cols].sort_values("time_tag")
        # P5: sin las columnas esperadas el fetch caía a `return None` en
        # silencio (una lista vacía -> DataFrame sin columnas). El fallo
        # se ve en el log con el nombre del feed.
        logger.warning(
            "NOAA Kp: columnas esperadas ausentes (time_tag/kp_index); "
            "columnas recibidas=%s — sin dato",
            list(df.columns),
        )
    except Exception as e:
        logger.error(f"NOAA Kp fetch failed: {sin_credenciales(e)}")
    return None


@circuit("noaa_xray")
def fetch_goes_xray() -> Optional[pd.DataFrame]:
    """Fetch GOES X-ray flux (7-day, 0.1-0.8nm band) for solar flare analysis."""
    url = "https://services.swpc.noaa.gov/json/goes/primary/xrays-7-day.json"
    # E-G3 (2026-11-26): guard de hilo principal, portado de nasa_neo.py
    # (T2-2, 2026-11-10) — signal.signal / signal.alarm solo funcionan en
    # el hilo principal. El launcher corre el ciclo en un worker thread
    # ("cycle-worker"): sin este guard, signal.signal elevaba ValueError 1x
    # por ciclo ANTES del try, el "GOES X-ray fetch failed" nunca se
    # registraba y el caller lo tragaba fail-soft — 16 días sin dato GOES
    # (tbl_xray_vivo última 2026-11-10 20:00). En otro hilo no se arma
    # alarma y el timeout lo pone requests: timeout=(3, 8).
    is_main_thread = threading.current_thread() is threading.main_thread()
    if is_main_thread:
        signal.signal(signal.SIGALRM, lambda s, f: (_ for _ in ()).throw(Exception("GOES X-ray timeout")))
        signal.alarm(8)
    try:
        resp = get_session().get(url, timeout=(3, 8))
        resp.raise_for_status()
        # Parse defensivo (2026-10-20): este archivo RODANTE lo reescribe
        # NOAA cada minuto, y ocasionalmente el cuerpo llega con datos
        # extra tras el documento — medido a las 12:53: «Extra data: line 1
        # column 4591209» costó DOS CICLOS de GOES completos porque
        # `resp.json()` tira el fetch entero. `raw_decode` toma el primer
        # documento JSON completo; el sobrante se descarta con UN log
        # (regla 10: el fallo se ve, pero no se paga con el ciclo).
        import json as _json
        try:
            data = _json.loads(resp.text)
        except _json.JSONDecodeError:
            try:
                data, _consumido = _json.JSONDecoder().raw_decode(resp.text)
                logger.warning(
                    "GOES: cuerpo con datos extra tras el documento JSON "
                    "(%d chars) — documento completo usado, sobrante descartado",
                    len(resp.text))
            except _json.JSONDecodeError as e:
                logger.error("GOES X-ray fetch: JSON ilegible: %s", sin_credenciales(e))
                return None
        df = pd.DataFrame(data)
        if {"time_tag", "flux", "energy"}.issubset(df.columns):
            # Las clases NOAA M/X y sus umbrales físicos solo aplican a la
            # banda larga 0.1–0.8 nm. El feed puede incluir 0.05–0.4 nm:
            # mezclarlas permitía que la banda corta emitiera votos M/X con
            # una escala incompatible. Las filas incompatibles se conservan
            # fuera del contrato del conector, nunca se convierten en ceros.
            banda_objetivo = "0.1-0.8nm"
            antes = len(df)
            df = df[df["energy"].astype(str).str.strip() == banda_objetivo].copy()
            descartadas = antes - len(df)
            if descartadas:
                logger.info(
                    "GOES: %d registros fuera de la banda %s excluidos",
                    descartadas, banda_objetivo,
                )
            if df.empty:
                logger.warning("GOES X-ray: sin mediciones en banda %s", banda_objetivo)
            df["time_tag"] = pd.to_datetime(df["time_tag"])
            df["flux"] = pd.to_numeric(df["flux"], errors="coerce")
            # Plausibilidad (ítem 3, 2026-10-20) EN BLOQUE: el filtro por
            # valor reventaba el log — 28 WARNING por ciclo por los 0.0 de
            # lecturas electron-contaminadas (medido). NULL por lectura
            # inválida (regla 7/8), UN log resumen por fetch.
            from sentinel_omega.core.plausibilidad import RANGOS
            _lo, _hi, _ = RANGOS["goes_flux"]
            _antes = int(df["flux"].notna().sum())
            df["flux"] = df["flux"].where((df["flux"] >= _lo) & (df["flux"] <= _hi))
            _nulos = _antes - int(df["flux"].notna().sum())
            if _nulos:
                logger.info(
                    "GOES: %d registros con flux implausible (0.0/piso "
                    "sensor/electrón-contaminado) → NULL", _nulos)
            logger.info(f"Fetched {len(df)} GOES X-ray records")
            return df[["time_tag", "flux", "energy"]].sort_values("time_tag")
        # P5: sin las columnas esperadas el fetch caía a `return None` en
        # silencio (una lista vacía -> DataFrame sin columnas). El fallo
        # se ve en el log con el nombre del feed.
        logger.warning(
            "GOES X-ray: columnas esperadas ausentes (time_tag/flux/energy); "
            "columnas recibidas=%s — sin dato (P5)",
            list(df.columns),
        )
    except Exception as e:
        logger.error(f"GOES X-ray fetch failed: {sin_credenciales(e)}")
        return None
    finally:
        if is_main_thread:
            signal.alarm(0)


@circuit("noaa_electron")
def fetch_electron_flux() -> Optional[pd.DataFrame]:
    """Fetch GOES integral electron flux (relativistic electrons, 6-hour).

    High electron flux marks magnetospheric energization — a charge-loading
    signal complementary to proton flux in the risk composite.
    """
    url = "https://services.swpc.noaa.gov/json/goes/primary/integral-electrons-6-hour.json"
    try:
        resp = get_session().get(url, timeout=TIMEOUT)
        resp.raise_for_status()
        data = _json_tolerante(resp, "electron_flux")
        df = pd.DataFrame(data)
        if "time_tag" in df.columns and "flux" in df.columns:
            df["time_tag"] = pd.to_datetime(df["time_tag"])
            df["flux"] = pd.to_numeric(df["flux"], errors="coerce")
            df = df.dropna(subset=["flux"])
            logger.info(f"Fetched {len(df)} GOES electron flux records")
            return df[["time_tag", "flux"]].sort_values("time_tag")
        # P5: ver fetch_goes_xray — mismo silencio ante columnas ausentes.
        logger.warning(
            "GOES electron flux: columnas esperadas ausentes (time_tag/flux); "
            "columnas recibidas=%s — sin dato (P5)",
            list(df.columns),
        )
    except Exception as e:
        logger.error(f"GOES electron flux fetch failed: {sin_credenciales(e)}")
    return None


@circuit("noaa_proton")
def fetch_proton_flux(energy: str = ">=10 MeV") -> Optional[pd.DataFrame]:
    """Fetch GOES integral proton flux for one energy channel.

    El canal por defecto (>=10 MeV) es el mismo que el histórico
    `tbl_clima_espacial_raw.proton_flux_10mev`, para que el dato vivo y el
    entrenado sean comparables. Alimenta TBL_PRECURSORES_COSMICOS.protones.
    """
    url = "https://services.swpc.noaa.gov/json/goes/primary/integral-protons-6-hour.json"
    try:
        resp = get_session().get(url, timeout=TIMEOUT)
        resp.raise_for_status()
        df = pd.DataFrame(_json_tolerante(resp, "proton_flux"))
        if {"time_tag", "flux", "energy"}.issubset(df.columns):
            df = df[df["energy"] == energy].copy()
            df["time_tag"] = pd.to_datetime(df["time_tag"])
            df["flux"] = pd.to_numeric(df["flux"], errors="coerce")
            df = df.dropna(subset=["flux"])
            if not df.empty:
                logger.info(f"Fetched {len(df)} GOES proton flux records ({energy})")
                return df[["time_tag", "flux"]].sort_values("time_tag")
            # P5: el canal pedido no trae filas — antes era None en silencio.
            logger.warning(
                "GOES proton flux: sin filas para el canal %s — sin dato (P5)",
                energy,
            )
        else:
            # P5: ver fetch_goes_xray — mismo silencio ante columnas ausentes.
            logger.warning(
                "GOES proton flux: columnas esperadas ausentes "
                "(time_tag/flux/energy); columnas recibidas=%s — sin dato (P5)",
                list(df.columns),
            )
    except Exception as e:
        logger.error(f"GOES proton flux fetch failed: {sin_credenciales(e)}")
    return None


def _rtsw_validas(df: pd.DataFrame) -> pd.DataFrame:
    """Solo las filas RTSW utilizables: ``active is True`` y ``overall_quality == 0``.

    rtsw_*_1m.json trae una fila por minuto POR NAVE (SOLAR1, ACE, IMAP...) y
    solo una está activa. Las inactivas no son intercambiables: ACE reporta
    densidades de ~0.05 p/cm³ con overall_quality 0. Antes se mezclaban las
    tres y el ``duplicated(keep="last")`` de la tubería elegía nave al azar.
    Si faltan las columnas no se puede validar la fila y se descarta. Los
    minutos sin fila válida quedan como hueco: no se interpola.
    """
    if "active" not in df.columns or "overall_quality" not in df.columns:
        return df.iloc[0:0]
    activa = df["active"].map(lambda v: isinstance(v, (bool, np.bool_)) and bool(v))
    calidad = pd.to_numeric(df["overall_quality"], errors="coerce") == 0
    return df[activa & calidad]


@circuit("noaa_wind")
def fetch_solar_wind() -> Optional[pd.DataFrame]:
    """Fetch real-time solar wind data (Bz, speed, density)."""
    url = f"{NOAA_BASE}rtsw/rtsw_wind_1m.json"
    try:
        resp = get_session().get(url, timeout=TIMEOUT)
        resp.raise_for_status()
        data = _json_tolerante(resp, "solar_wind")
        df = _rtsw_validas(pd.DataFrame(data))
        if df.empty:
            logger.warning("Solar wind: sin filas RTSW activas con overall_quality==0 — sin dato")
            return None
        cols = ["time_tag", "proton_speed", "proton_density"]
        available = [c for c in cols if c in df.columns]
        if available:
            # time_tag de RTSW es UTC sin 'Z': se fija UTC explícito.
            df["time_tag"] = pd.to_datetime(df["time_tag"], utc=True)
            for c in available[1:]:
                df[c] = pd.to_numeric(df[c], errors="coerce")
            logger.info(f"Fetched {len(df)} solar wind records")
            return df[available].sort_values("time_tag")
        # P5: filas RTSW válidas pero sin ninguna columna esperada — antes
        # era None en silencio.
        logger.warning(
            "Solar wind: columnas esperadas ausentes "
            "(time_tag/proton_speed/proton_density); columnas recibidas=%s "
            "— sin dato (P5)",
            list(df.columns),
        )
    except Exception as e:
        logger.error(f"Solar wind fetch failed: {sin_credenciales(e)}")
    return None


@circuit("noaa_mag")
def fetch_mag_field() -> Optional[pd.DataFrame]:
    """Fetch real-time magnetometer data (Bz GSM component)."""
    url = f"{NOAA_BASE}rtsw/rtsw_mag_1m.json"
    try:
        resp = get_session().get(url, timeout=TIMEOUT)
        resp.raise_for_status()
        data = _json_tolerante(resp, "mag_field")
        df = _rtsw_validas(pd.DataFrame(data))
        if df.empty:
            logger.warning("Magnetometer: sin filas RTSW activas con overall_quality==0 — sin dato")
            return None
        if "time_tag" in df.columns and "bz_gsm" in df.columns:
            # time_tag de RTSW es UTC sin 'Z': se fija UTC explícito.
            df["time_tag"] = pd.to_datetime(df["time_tag"], utc=True)
            df["bz_gsm"] = pd.to_numeric(df["bz_gsm"], errors="coerce")
            logger.info(f"Fetched {len(df)} Bz records")
            return df[["time_tag", "bz_gsm"]].sort_values("time_tag")
        # P5: ver fetch_goes_xray — mismo silencio ante columnas ausentes.
        logger.warning(
            "Magnetometer: columnas esperadas ausentes (time_tag/bz_gsm); "
            "columnas recibidas=%s — sin dato (P5)",
            list(df.columns),
        )
    except Exception as e:
        logger.error(f"Magnetometer fetch failed: {sin_credenciales(e)}")
    return None
