"""
Historical Backcast Pipeline — ONE-TIME initial load.

Loads 32 years of real data (1994-2026) from scientific APIs into SQLite.
Once loaded, this script never runs again (idempotent: checks row count).

Sources:
  - NASA SPDF OMNI2: Bz, solar wind, proton flux, Kp (1994-2026)
  - USGS FDSN: Seismic catalog M4.5+ (1994-2026)
  - Schumann Tomsk: Resonance frequency data (local files if available)
  - CoinGecko: Bitcoin price (2014-2026)

Protocol:
  - ZERO synthetic data. Missing data = NULL.
  - LOCF (ffill) only from existing real records, never from generators.
  - 1-hour resolution grid for all variables.
  - Single atomic transaction per year.
"""

import json
import logging
import os
import sqlite3
import sys
import time
from datetime import datetime
from io import StringIO
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd
import requests

from sentinel_omega.core.shared.geometria_uvg import MATRIZ_UVG_125, nodo_mas_cercano
from sentinel_omega.infrastructure.api._redact import sin_credenciales

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [BACKCAST] %(levelname)s %(message)s",
)
logger = logging.getLogger(__name__)

YEAR_INI = 1994
YEAR_END = 2025
MIN_ROWS_COMPLETE = 250000

BACKCAST_SCHEMA = """
CREATE TABLE IF NOT EXISTS tbl_clima_espacial_raw (
    timestamp_blk    TEXT PRIMARY KEY,
    bz_promedio     REAL,
    bz_derivada     REAL,
    bz_min          REAL,
    bz_max          REAL,
    viento_solar_avg REAL,
    viento_solar_max REAL,
    kp_max          REAL,
    kp_promedio     REAL,
    proton_flux_10mev REAL,
    densidad_protones REAL
);

CREATE TABLE IF NOT EXISTS tbl_astronomia_cinematica (
    timestamp_blk        TEXT PRIMARY KEY,
    lod_ms              REAL DEFAULT 0.0,
    fase_lunar_pct      REAL DEFAULT 0.0,
    distancia_lunar_km  REAL DEFAULT 384400.0,
    es_sicigia          INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS tbl_historico_sismico_raw (
    timestamp_blk    TEXT NOT NULL,
    id_nodo         INTEGER NOT NULL,
    sismo_count     INTEGER DEFAULT 0,
    sismo_max_mag   REAL DEFAULT 0.0,
    PRIMARY KEY (timestamp_blk, id_nodo)
);

CREATE TABLE IF NOT EXISTS tbl_psique_financiera (
    timestamp_blk    TEXT PRIMARY KEY,
    btc_precio_usd  REAL,
    volatilidad_24h REAL DEFAULT 0.0
);

CREATE TABLE IF NOT EXISTS tbl_enjambre_telemetria (
    timestamp_blk    TEXT NOT NULL,
    id_nodo         INTEGER NOT NULL,
    -- sin medir = NULL (retiro del 2026-10-09); el DEFAULT 7.83 fabricaba
    schumann_hz     REAL,
    -- lo único medido en vivo desde el retiro: la ACTIVIDAD (WPC). El
    -- volcado la persiste aquí desde el 2026-10-10.
    schumann_activity REAL,
    en_vivo         INTEGER DEFAULT 1,
    PRIMARY KEY (timestamp_blk, id_nodo)
);

CREATE TABLE IF NOT EXISTS tbl_nodo_estado_dinamico (
    timestamp_blk            TEXT NOT NULL,
    id_nodo                 INTEGER NOT NULL,
    carga_tension_actual    REAL DEFAULT 0.0,
    PRIMARY KEY (timestamp_blk, id_nodo)
);

CREATE TRIGGER IF NOT EXISTS trg_procesar_saturacion
    AFTER UPDATE OF carga_tension_actual ON tbl_nodo_estado_dinamico
    WHEN NEW.carga_tension_actual > 1.0
BEGIN
    UPDATE tbl_nodo_estado_dinamico
    SET carga_tension_actual = 1.0
    WHERE timestamp_blk = NEW.timestamp_blk AND id_nodo = NEW.id_nodo;
END;
"""


def _get_db_path() -> str:
    return str(Path(__file__).parent.parent.parent / "data" / "SENTINEL_OMEGA_PRO.db")


# Columnas añadidas DESPUÉS de que la tabla existiera en producción. El
# `CREATE TABLE IF NOT EXISTS` no las añade a una tabla ya creada, y el DDL
# canónico vive comprimido en `database/schema_parts/*.b64`, así que la vía
# forward-only aquí es el mismo patrón que usa `core/schumann_vivo.py`:
# comprobar `PRAGMA table_info` y hacer `ALTER TABLE ADD COLUMN` si falta.
# Regla dura 5: no se borra ninguna, solo se añaden.
_COLUMNAS_NUEVAS = {
    "tbl_clima_espacial_raw": [("densidad_protones", "REAL")],
}


def asegurar_columnas(conn: sqlite3.Connection) -> None:
    """Añade las columnas nuevas a tablas que ya existían. Idempotente."""
    for tabla, columnas in _COLUMNAS_NUEVAS.items():
        try:
            existentes = {r[1] for r in conn.execute(
                f"PRAGMA table_info({tabla})").fetchall()}
        except sqlite3.Error:
            continue
        if not existentes:          # la tabla no existe todavía: el DDL la crea
            continue
        for nombre, tipo in columnas:
            if nombre not in existentes:
                conn.execute(
                    f"ALTER TABLE {tabla} ADD COLUMN {nombre} {tipo}")
                logger.info("Columna añadida: %s.%s %s", tabla, nombre, tipo)


def _init_backcast_tables(conn: sqlite3.Connection):
    conn.executescript(BACKCAST_SCHEMA)
    asegurar_columnas(conn)
    conn.commit()


def verificar_ejecucion_previa(conn: sqlite3.Connection) -> bool:
    """Check if historical data already loaded (>250k 1H blocks = complete)."""
    try:
        cursor = conn.execute(
            "SELECT COUNT(*) FROM tbl_clima_espacial_raw"
        )
        conteo = cursor.fetchone()[0]
        if conteo >= MIN_ROWS_COMPLETE:
            logger.info(
                f"Historical load already complete ({conteo} rows). Skipping."
            )
            return True
        return False
    except sqlite3.OperationalError:
        return False


# Horas máximas que se arrastra una lectura real hacia adelante (LOCF).
# El viento solar y el IMF se decorrelacionan en pocas horas; propagar más
# allá deja de ser "último valor conocido" y pasa a ser invención.
LOCF_MAX_HORAS = 3


def extraer_nasa_omni_real(year: int) -> pd.DataFrame:
    """Extract real OMNI2 data from NASA SPDF for a given year."""
    url = f"https://spdf.gsfc.nasa.gov/pub/data/omni/low_res_omni/omni2_{year}.dat"
    logger.info(f"  Fetching NASA OMNI2: {year}")
    try:
        r = requests.get(url, timeout=50)
        r.raise_for_status()
        lineas = [ln.split() for ln in r.text.strip().split("\n") if ln.strip()]
        data = [l[:48] for l in lineas if len(l) >= 48]
        if not data:
            return pd.DataFrame()

        df = pd.DataFrame(data).apply(pd.to_numeric, errors="coerce")
        # OMNI2 es HORARIO: col 0 = año, col 1 = día del año, col 2 = HORA.
        # La hora no se incluía, así que las 24 lecturas de un día caían todas
        # sobre la medianoche y el resample las promediaba en un solo bloque:
        # el histórico "horario" era en realidad diario, con el resto de las
        # horas rellenadas por ffill. Eso borra justo la dinámica que importa
        # --- un Bz que gira al sur unas horas es lo que abre una tormenta, y
        # en una media diaria no existe.
        df["fecha"] = pd.to_datetime(
            df[0].astype(int).astype(str)
            + " " + df[1].astype(int).astype(str)
            + " " + df[2].astype(int).astype(str),
            format="%Y %j %H",
            errors="coerce",
        )
        df = df.dropna(subset=["fecha"])

        # ÍNDICES DE COLUMNA (0-based) DEL FORMATO OMNI2 hourly.
        # Verificados empíricamente contra omni2_2024.dat, no asumidos del
        # documento de formato. Cuatro de los cinco estaban corridos y el
        # sistema llevaba años guardando magnitudes que no eran las que
        # decía la columna:
        #
        #   df[16] Bz GSM      rango ±42 nT, 48.8% negativos  <- correcto
        #   df[17] sigma|B|    rango 0..14, 0% negativos      <- se usaba
        #                      como "bz_promedio" (es una desviación típica)
        #   df[24] velocidad   correcta, pero el centinela es 9999.0 exacto
        #                      y el filtro "< 9999.9" lo dejaba pasar
        #   df[38] Kp*10       valores 0..90 (los 28 de la escala)
        #   df[40] DST         rango -406..71, se guardaba como flujo de
        #                      protones (que no puede ser negativo)
        #   df[42..47]         flujos de protones: HOY SON TODO CENTINELA
        #                      en OMNI2; no hay dato que extraer.
        #
        # df[23] DENSIDAD DE PROTONES — añadida el 2026-10-02. El operador
        # recordó que «la densidad de protones la traíamos de una API de la
        # NASA», y la bitácora del 20-sep lo confirma: `fetch_solar_wind()` sí
        # baja `proton_density`, pero `fetch_alfa1_data` solo renombra
        # `proton_speed → plasma_speed` y la densidad nunca se leyó como rasgo.
        # El arreglo de ese día cableó el FLUJO >10 MeV, que es otra magnitud y
        # está muerta en los dos lados; la densidad está viva en los dos.
        #
        # Verificado contra omni2_2024.dat, no contra el manual (regla dura 9):
        #
        #   col 23  min 0,40  max 999,90  MEDIANA 5,80  centinela 2,3 %  neg 0 %
        #   col 24  min 256   max 9999    mediana 387   centinela 2,3 %  neg 0 %
        #
        # Mediana 5,80 n/cc y cero negativos es densidad de viento solar de
        # libro, y comparte el 2,3 % de huecos con la velocidad porque salen
        # del mismo instrumento de plasma. Centinela documentado: 999.9.
        CO_BZ_GSM, CO_VELOCIDAD, CO_KP10, CO_DENSIDAD = 16, 24, 38, 23

        # Centinelas reales observados en el archivo, no del manual.
        df["bz_promed"] = df[CO_BZ_GSM].where(
            df[CO_BZ_GSM].abs() < 999.9, np.nan)
        df["sw_speed"] = df[CO_VELOCIDAD].where(
            df[CO_VELOCIDAD] < 9999.0, np.nan)
        # Kp=90 (9.0) es una tormenta extrema REAL --- 6 horas en 2024, 9 en
        # 2003 (Halloween). El centinela documentado es 99. No recortar a 90.
        df["kp_val"] = (df[CO_KP10] / 10.0).where(df[CO_KP10] < 99, np.nan)
        # Flujo de protones: OMNI2 ya no lo publica (todas sus columnas son
        # centinela). Antes se tomaba DST en su lugar. Cero sintético: queda
        # NULL y lo alimenta GOES por la vía viva (fetch_proton_flux).
        df["p_flux"] = np.nan
        # Densidad: el centinela es 999.9 y los valores reales no pasan de ~100
        # n/cc, así que el corte en 999.0 no puede comerse un dato bueno.
        df["p_density"] = pd.to_numeric(
            df[CO_DENSIDAD], errors="coerce").where(
            lambda s: s < 999.0, np.nan)

        return df[["fecha", "bz_promed", "sw_speed", "p_flux", "kp_val",
                   "p_density"]].dropna(subset=["fecha"])
    except Exception as e:
        logger.error(f"NASA OMNI fetch failed for {year}: {sin_credenciales(e)}")
        return pd.DataFrame()


def extraer_sismos_usgs_real(year: int) -> pd.DataFrame:
    """Extract real seismic catalog from USGS FDSN for a given year.

    El CSV de FDSN trae 22 columnas fijas (`time`, `mag`, `latitude`,
    `longitude`, `depth`, `type`, `id`, `magType`, `place`, `status`, …).
    Antes se botaban `depth` y `type` al quedarse solo con 4. Se conservan
    las utiles con los nombres del CSV; el bloque anual sigue escribiendo
    solo conteo/hora en `tbl_historico_sismico_raw` (esa tabla no tiene
    profundidad). Quien necesite el evento completo usa geojson
    (`usgs_catalogo`) o el camino de topologia.
    """
    url = "https://earthquake.usgs.gov/fdsnws/event/1/query"
    params = {
        "format": "csv",
        "starttime": f"{year}-01-01",
        "endtime": f"{year}-12-31T23:59:59",
        "minmagnitude": "4.5",
    }
    logger.info(f"  Fetching USGS seismic catalog: {year}")
    try:
        r = requests.get(url, params=params, timeout=60)
        r.raise_for_status()
        df = pd.read_csv(StringIO(r.text), parse_dates=["time"])
        if df.empty:
            return pd.DataFrame()
        df["time"] = pd.to_datetime(df["time"]).dt.tz_localize(None)
        # Nombres del CSV USGS, no los de geojson (mag≠magnitude, depth≠depth_km).
        cols = [
            "time", "mag", "latitude", "longitude",
            "depth", "type", "id", "magType", "place", "status",
        ]
        faltan = [c for c in ("time", "mag", "latitude", "longitude") if c not in df.columns]
        if faltan:
            raise KeyError(f"CSV USGS sin columnas obligatorias: {faltan}")
        keep = [c for c in cols if c in df.columns]
        return df[keep].copy()
    except Exception as e:
        logger.error(f"USGS seismic fetch failed for {year}: {sin_credenciales(e)}")
        return pd.DataFrame()


def extraer_schumann_real(year: int) -> pd.DataFrame:
    """Load local Schumann data if available. Never generate synthetic."""
    path_local = Path(__file__).parent.parent.parent / "data" / f"schumann_{year}.csv"
    if path_local.exists():
        try:
            df = pd.read_csv(path_local, parse_dates=["timestamp"])
            return df[["timestamp", "frecuencia_fundamental_hz"]]
        except Exception as e:
            logger.warning(f"Schumann local file error for {year}: {sin_credenciales(e)}")
    return pd.DataFrame()


def extraer_psique_financiera(year: int) -> pd.DataFrame:
    """Fetch Bitcoin historical price from CoinGecko (2014+ only)."""
    if year < 2014:
        return pd.DataFrame()

    url = "https://api.coingecko.com/api/v3/coins/bitcoin/market_chart/range"
    start_ts = int(datetime(year, 1, 1).timestamp())
    end_ts = int(datetime(year, 12, 31, 23, 59).timestamp())
    params = {"vs_currency": "usd", "from": start_ts, "to": end_ts}
    logger.info(f"  Fetching CoinGecko BTC: {year}")
    try:
        from sentinel_omega.infrastructure.api.crypto import coingecko_headers
        headers = coingecko_headers()
        r = requests.get(url, params=params, headers=headers, timeout=30)
        r.raise_for_status()
        data = r.json()
        if "prices" in data and data["prices"]:
            df = pd.DataFrame(data["prices"], columns=["time_ms", "precio"])
            df["fecha"] = pd.to_datetime(df["time_ms"], unit="ms")
            return df[["fecha", "precio"]]
    except Exception as e:
        from sentinel_omega.infrastructure.api.crypto import mask_coingecko_key
        logger.error(f"CoinGecko fetch failed for {year}: {mask_coingecko_key(e)}")
    return pd.DataFrame()


def extraer_desgasificacion_volcanica() -> pd.DataFrame:
    """Fetch NASA MSVOLSO2L4 — multi-satellite volcanic SO2 database (1978+).

    One flat TSV covering every satellite-measured volcanic degassing event:
    volcano, lat/lon, date, eruption type, VEI, SO2 mass (kt). This is the
    historical spine for Beta-2 (degassing signatures).
    """
    base = "https://so2.gsfc.nasa.gov"
    headers = {"User-Agent": "Mozilla/5.0 (SentinelOmega research)"}
    logger.info("  Fetching NASA MSVOLSO2L4 volcanic SO2 database...")
    try:
        page = requests.get(f"{base}/measures.html", headers=headers, timeout=30)
        page.raise_for_status()
        import re
        links = re.findall(r'href="(/eruptions/MSVOLSO2L4_\d+\.txt)"', page.text)
        if not links:
            return pd.DataFrame()
        latest = sorted(links)[-1]

        r = requests.get(f"{base}{latest}", headers=headers, timeout=60)
        r.raise_for_status()
        df = pd.read_csv(
            StringIO(r.text), sep="\t", engine="python", on_bad_lines="skip"
        )
        df.columns = [c.strip() for c in df.columns]
        df = df.loc[:, [c for c in df.columns if c]]  # drop trailing-tab cols
        df = df.rename(columns={"so2(kt)": "so2_kt"})
        df = df.dropna(subset=["lat", "lon", "yyyy", "mm", "dd"])
        df["fecha"] = pd.to_datetime(
            dict(year=df["yyyy"], month=df["mm"], day=df["dd"]),
            errors="coerce",
        )
        df = df.dropna(subset=["fecha"])
        logger.info(f"  MSVOLSO2L4: {len(df)} degassing events ({latest})")
        return df[["volcano", "lat", "lon", "fecha", "type", "vei", "so2_kt"]]
    except Exception as e:
        logger.error(f"MSVOLSO2L4 fetch failed: {sin_credenciales(e)}")
        return pd.DataFrame()


def extraer_btc_yahoo(year_ini: int = 2014, year_end: int = YEAR_END) -> pd.DataFrame:
    """Fetch daily BTC-USD history from Yahoo Finance (public, no key).

    Replaces the CoinGecko historical endpoint (which now requires a paid
    key). Computes volatilidad_24h as abs daily % change.
    """
    url = "https://query1.finance.yahoo.com/v8/finance/chart/BTC-USD"
    params = {
        "period1": int(datetime(year_ini, 1, 1).timestamp()),
        "period2": int(datetime(year_end, 12, 31, 23, 59).timestamp()),
        "interval": "1d",
    }
    headers = {"User-Agent": "Mozilla/5.0 (SentinelOmega research)"}
    logger.info(f"  Fetching Yahoo BTC-USD daily: {year_ini}-{year_end}")
    try:
        r = requests.get(url, params=params, headers=headers, timeout=60)
        r.raise_for_status()
        data = r.json()["chart"]["result"][0]
        ts = data["timestamp"]
        closes = data["indicators"]["quote"][0]["close"]
        df = pd.DataFrame({"fecha": pd.to_datetime(ts, unit="s"), "precio": closes})
        df = df.dropna(subset=["precio"])
        df["volatilidad_24h"] = (df["precio"].pct_change().abs() * 100).fillna(0.0)
        logger.info(f"  Yahoo BTC: {len(df)} daily records")
        return df
    except Exception as e:
        logger.error(f"Yahoo BTC fetch failed: {sin_credenciales(e)}")
        return pd.DataFrame()


def run_backfill_secundario(db_path: Optional[str] = None):
    """Backfill Beta-2 (volcanic SO2) and Delta (BTC) historical tables.

    Idempotent (INSERT OR IGNORE). Run after the main backcast.
    """
    if db_path is None:
        db_path = _get_db_path()
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL")
    _init_backcast_tables(conn)
    conn.executescript(
        """CREATE TABLE IF NOT EXISTS tbl_desgasificacion_raw (
            timestamp_blk TEXT NOT NULL,
            id_nodo INTEGER NOT NULL,
            volcan TEXT NOT NULL DEFAULT '',
            tipo_erupcion TEXT DEFAULT '',
            vei REAL,
            so2_kt REAL DEFAULT NULL,
            PRIMARY KEY (timestamp_blk, id_nodo, volcan)
        );"""
    )
    conn.executescript(
        """CREATE TABLE IF NOT EXISTS tbl_desgasificacion_conflictos (
            timestamp_blk TEXT NOT NULL,
            id_nodo INTEGER NOT NULL,
            volcan TEXT NOT NULL,
            observaciones_json TEXT NOT NULL,
            motivo TEXT NOT NULL,
            creada_at TEXT DEFAULT (datetime('now')),
            PRIMARY KEY (timestamp_blk, id_nodo, volcan)
        );"""
    )

    df_so2 = extraer_desgasificacion_volcanica()
    grupos = {}
    for _, row in df_so2.iterrows():
        nodo = nodo_mas_cercano(float(row["lat"]), float(row["lon"]))
        blk = row["fecha"].strftime("%Y-%m-%d %H:%M")
        clave = (blk, nodo["id"], str(row["volcano"]))
        grupos.setdefault(clave, []).append(row)

    n_so2 = 0
    dedup_exactos = 0
    conflictos = 0
    for (blk, id_nodo, volcan), filas in grupos.items():
        row = filas[0]
        vei = _safe_float(row.get("vei"))
        conn.execute(
            "INSERT OR IGNORE INTO tbl_desgasificacion_raw "
            "(timestamp_blk, id_nodo, volcan, tipo_erupcion, vei, so2_kt) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (blk, id_nodo, volcan, str(row.get("type", "")),
             vei if vei is not None and vei >= 0 else None,
             _safe_float(row.get("so2_kt"))),
        )
        n_so2 += 1
        if len(filas) == 1:
            continue
        valores = [_safe_float(fila.get("so2_kt")) for fila in filas]
        if all(valor == valores[0] for valor in valores[1:]):
            dedup_exactos += 1
            continue
        # La PK no admite dos observaciones del mismo volcán/día/nodo. La
        # primera queda en la tabla principal; TODAS quedan en el registro de
        # conflicto para que ninguna medición desaparezca en INSERT OR IGNORE.
        observaciones = [
            {
                "type": str(fila.get("type", "")),
                "vei": _safe_float(fila.get("vei")),
                "so2_kt": _safe_float(fila.get("so2_kt")),
            }
            for fila in filas
        ]
        conn.execute(
            "INSERT OR REPLACE INTO tbl_desgasificacion_conflictos "
            "(timestamp_blk, id_nodo, volcan, observaciones_json, motivo) "
            "VALUES (?,?,?,?,?)",
            (blk, id_nodo, volcan, json.dumps(observaciones),
             "valores_so2_distintos"),
        )
        conflictos += 1
        logger.warning(
            "Conflicto NASA %s %s: SO2=%s conservado en tbl_desgasificacion_conflictos",
            blk, volcan, valores,
        )
    conn.commit()
    logger.info(
        "Backfill desgasificación: %d claves, %d duplicados exactos, %d conflictos",
        n_so2, dedup_exactos, conflictos,
    )

    df_btc = extraer_btc_yahoo()
    n_btc = 0
    for _, row in df_btc.iterrows():
        blk = row["fecha"].strftime("%Y-%m-%d %H:%M")
        conn.execute(
            "INSERT OR IGNORE INTO tbl_psique_financiera "
            "(timestamp_blk, btc_precio_usd, volatilidad_24h) VALUES (?, ?, ?)",
            (blk, float(row["precio"]), float(row["volatilidad_24h"])),
        )
        n_btc += 1
    conn.commit()
    logger.info(f"Backfill BTC: {n_btc} días insertados")
    conn.close()
    return {
        "so2_eventos": n_so2,
        "btc_dias": n_btc,
        "dedup_exactos": dedup_exactos,
        "conflictos": conflictos,
    }


def ejecutar_bloque_anual(
    conn: sqlite3.Connection,
    year: int,
    df_omni: pd.DataFrame,
    df_sismos: pd.DataFrame,
    df_schumann: pd.DataFrame,
    df_btc: pd.DataFrame,
):
    """Transform and persist one year of data at 1H resolution."""
    logger.info(f"  Transforming year {year}...")

    base_tiempo = pd.date_range(
        start=f"{year}-01-01 00:00",
        end=f"{year}-12-31 23:00",   # eran las 18:00: se perdían 5 h de cada año
        freq="1h",
    )
    master_df = pd.DataFrame({"fecha": base_tiempo})
    master_df["timestamp_blk"] = master_df["fecha"].dt.strftime("%Y-%m-%d %H:%M")

    if not df_omni.empty:
        df_omni = df_omni.copy()
        df_omni = df_omni.set_index("fecha").sort_index()
        agg_omni = df_omni.resample("1h").agg(
            bz_promedio=("bz_promed", "mean"),
            bz_min=("bz_promed", "min"),
            bz_max=("bz_promed", "max"),
            viento_solar_avg=("sw_speed", "mean"),
            viento_solar_max=("sw_speed", "max"),
            kp_max=("kp_val", "max"),
            kp_promedio=("kp_val", "mean"),
            proton_flux_10mev=("p_flux", "max"),
            densidad_protones=("p_density", "mean"),
        ).reset_index()
        agg_omni.rename(columns={"fecha": "fecha"}, inplace=True)
        # Sin fillna(0.0): la derivada de la primera hora, o la que sigue a un
        # hueco, NO es "cero cambio" --- es desconocida. Un 0.0 ahí es un dato
        # inventado que el entrenamiento consume como si fuera medición.
        agg_omni["bz_derivada"] = agg_omni["bz_promedio"].diff()
        master_df = pd.merge(
            master_df, agg_omni, left_on="fecha", right_on="fecha", how="left"
        )
        # ffill ACOTADO. Sin límite, un hueco de meses se rellenaba arrastrando
        # la última lectura real hora tras hora, y eso es sintético aunque su
        # origen fuera real. El clima espacial tiene autocorrelación de pocas
        # horas; más allá, falta de dato = NULL.
        master_df = master_df.ffill(limit=LOCF_MAX_HORAS)
    else:
        for col in [
            "bz_promedio", "bz_derivada", "bz_min", "bz_max",
            "viento_solar_avg", "viento_solar_max",
            "kp_max", "kp_promedio", "proton_flux_10mev",
            "densidad_protones",
        ]:
            master_df[col] = None

    cursor = conn.cursor()
    cursor.execute("BEGIN TRANSACTION")

    try:
        for _, row in master_df.iterrows():
            cursor.execute(
                # UPSERT que RELLENA, no `INSERT OR IGNORE`: el mismo arreglo
                # que `layer_runners._persist_clima` (2026-10-01). Sin esto, un
                # re-backcast sobre filas existentes --- que es justo lo que
                # hace falta para poblar `densidad_protones` en 32 años de
                # historia ya cargada --- se descartaría entero por tener la
                # clave. `COALESCE` no pisa ningún valor ya medido.
                """INSERT INTO tbl_clima_espacial_raw
                   (timestamp_blk, bz_promedio, bz_derivada, bz_min, bz_max,
                    viento_solar_avg, viento_solar_max, kp_max, kp_promedio,
                    proton_flux_10mev, densidad_protones)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(timestamp_blk) DO UPDATE SET
                     bz_promedio      = COALESCE(bz_promedio, excluded.bz_promedio),
                     bz_derivada      = COALESCE(bz_derivada, excluded.bz_derivada),
                     bz_min           = COALESCE(bz_min, excluded.bz_min),
                     bz_max           = COALESCE(bz_max, excluded.bz_max),
                     viento_solar_avg = COALESCE(viento_solar_avg, excluded.viento_solar_avg),
                     viento_solar_max = COALESCE(viento_solar_max, excluded.viento_solar_max),
                     kp_max           = COALESCE(kp_max, excluded.kp_max),
                     kp_promedio      = COALESCE(kp_promedio, excluded.kp_promedio),
                     proton_flux_10mev = COALESCE(proton_flux_10mev, excluded.proton_flux_10mev),
                     densidad_protones = COALESCE(densidad_protones, excluded.densidad_protones)""",
                (
                    row["timestamp_blk"],
                    _safe_float(row.get("bz_promedio")),
                    _safe_float(row.get("bz_derivada")),
                    _safe_float(row.get("bz_min")),
                    _safe_float(row.get("bz_max")),
                    _safe_float(row.get("viento_solar_avg")),
                    _safe_float(row.get("viento_solar_max")),
                    _safe_float(row.get("kp_max")),
                    _safe_float(row.get("kp_promedio")),
                    _safe_float(row.get("proton_flux_10mev")),
                    _safe_float(row.get("densidad_protones")),
                ),
            )

        # OJO: aquí solo se siembra el timestamp. Las columnas astronómicas
        # (fase_lunar_pct, es_sicigia, distancia_lunar_km) las rellena
        # `scripts/db_backfill_astronomia.py` — CÓRRELO DESPUÉS DE UN BACKCAST
        # o quedarán muertas y omega entrenará con fase lunar en cero (bug
        # detectado el 2026-09-20). `lod_ms` es medición del IERS: no derivable.
        cursor.execute(
            """INSERT OR IGNORE INTO tbl_astronomia_cinematica
               (timestamp_blk) VALUES (?)""",
            (master_df["timestamp_blk"].iloc[0],),
        )
        for _, row in master_df.iterrows():
            cursor.execute(
                """INSERT OR IGNORE INTO tbl_astronomia_cinematica
                   (timestamp_blk) VALUES (?)""",
                (row["timestamp_blk"],),
            )

        if not df_sismos.empty:
            df_sismos = df_sismos.copy()
            df_sismos["timestamp_blk"] = df_sismos["time"].dt.floor("1h").dt.strftime(
                "%Y-%m-%d %H:%M"
            )
            for _, row in df_sismos.iterrows():
                nodo = nodo_mas_cercano(row["latitude"], row["longitude"])
                cursor.execute(
                    """INSERT INTO tbl_historico_sismico_raw
                       (timestamp_blk, id_nodo, sismo_count, sismo_max_mag)
                       VALUES (?, ?, 1, ?)
                       ON CONFLICT(timestamp_blk, id_nodo) DO UPDATE SET
                       sismo_count = sismo_count + 1,
                       sismo_max_mag = MAX(sismo_max_mag, excluded.sismo_max_mag)""",
                    (row["timestamp_blk"], nodo["id"], float(row["mag"])),
                )

        if year >= 2014 and not df_btc.empty:
            df_btc = df_btc.copy()
            df_btc["timestamp_blk"] = df_btc["fecha"].dt.floor("1h").dt.strftime(
                "%Y-%m-%d %H:%M"
            )
            agg_btc = df_btc.groupby("timestamp_blk")["precio"].mean().reset_index()
            for _, row in agg_btc.iterrows():
                cursor.execute(
                    """INSERT OR IGNORE INTO tbl_psique_financiera
                       (timestamp_blk, btc_precio_usd)
                       VALUES (?, ?)""",
                    (row["timestamp_blk"], float(row["precio"])),
                )

        if year >= 2014 and not df_schumann.empty:
            df_schumann = df_schumann.copy()
            df_schumann["timestamp_blk"] = (
                df_schumann["timestamp"].dt.floor("1h").dt.strftime("%Y-%m-%d %H:%M")
            )
            agg_sch = (
                df_schumann.groupby("timestamp_blk")["frecuencia_fundamental_hz"]
                .mean()
                .reset_index()
            )
            for _, row in agg_sch.iterrows():
                cursor.execute(
                    """INSERT OR IGNORE INTO tbl_enjambre_telemetria
                       (timestamp_blk, id_nodo, schumann_hz)
                       VALUES (?, 0, ?)""",
                    (row["timestamp_blk"], float(row["frecuencia_fundamental_hz"])),
                )

        conn.commit()
        logger.info(f"  Year {year} committed successfully.")
    except Exception as e:
        conn.rollback()
        logger.error(f"  Transaction aborted for {year}: {sin_credenciales(e)}")


def _safe_float(val) -> Optional[float]:
    """Convert to float or None (NULL in SQLite). Never generate synthetic."""
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def run_backcast(db_path: Optional[str] = None):
    """Execute the full historical backcast. Idempotent."""
    if db_path is None:
        db_path = _get_db_path()

    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL")

    _init_backcast_tables(conn)

    if verificar_ejecucion_previa(conn):
        conn.close()
        return

    logger.info(f"=== BACKCAST HISTÓRICO: {YEAR_INI}-{YEAR_END} ===")
    logger.info("Protocol: ZERO synthetic data. Missing = NULL. LOCF from real only.")

    for year in range(YEAR_INI, YEAR_END + 1):
        logger.info(f"--- Processing year {year} ---")

        omni_df = extraer_nasa_omni_real(year)
        sismos_df = extraer_sismos_usgs_real(year)
        schumann_df = extraer_schumann_real(year)
        btc_df = extraer_psique_financiera(year)

        ejecutar_bloque_anual(conn, year, omni_df, sismos_df, schumann_df, btc_df)
        time.sleep(1)

    logger.info("=== BACKCAST COMPLETE ===")
    conn.close()


if __name__ == "__main__":
    run_backcast()
