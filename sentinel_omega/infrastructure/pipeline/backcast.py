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
import re
import sqlite3
import sys
import time
from datetime import datetime
from io import StringIO
from pathlib import Path
from typing import Dict, Optional

import numpy as np
import pandas as pd
import requests

from sentinel_omega.core.errores_sql import falta_esquema
from sentinel_omega.core.shared.geometria_uvg import MATRIZ_UVG_125, nodo_mas_cercano
from sentinel_omega.infrastructure.api._redact import sin_credenciales
from sentinel_omega.infrastructure.database.schema import ESPERA_CANDADO_S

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
    chicos_count    INTEGER,  -- sin DEFAULT 0: NULL = no medido
    sismo_max_mag   REAL DEFAULT 0.0,
    PRIMARY KEY (timestamp_blk, id_nodo)
);

CREATE TABLE IF NOT EXISTS tbl_psique_financiera (
    timestamp_blk    TEXT PRIMARY KEY,
    btc_precio_usd  REAL,
    -- sin medir = NULL (D6, H-FETCH 2026-12-10); el DEFAULT 0.0 fabricaba
    -- una "volatilidad cero medida" en cada INSERT que omitía la columna
    -- (backcast.py:666, antes del fix). Mismo retiro que schumann_hz 7.83.
    volatilidad_24h REAL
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
    # Psique, clima y astronomía normalizados (2026-12-22): tablas por API +
    # vistas con la forma de las tablas viejas. Copian la historia la primera vez.
    from sentinel_omega.infrastructure.database import (
        astronomia, clima_espacial, finanzas,
    )
    finanzas.asegurar(conn)
    clima_espacial.asegurar(conn)
    astronomia.asegurar(conn)
    conn.commit()
    # Sismos (2026-12-22): el catálogo es el hecho y la materializada por hora
    # y nodo sale de él (ETL). El DDL del catálogo hace commit por su cuenta.
    from sentinel_omega.core import sismicidad
    from sentinel_omega.infrastructure.pipeline import usgs_catalogo
    from sentinel_omega.infrastructure.pipeline.topologia_cascada import crear_tablas_fuente
    crear_tablas_fuente(conn, dry_run=False)
    usgs_catalogo.asegurar_columnas(conn)
    sismicidad.asegurar_columnas(conn)
    conn.commit()


def migrar_psique_sin_default_volatilidad(conn: sqlite3.Connection) -> bool:
    """D6 (H-FETCH, 2026-12-10; corrección D-FIX-AUD-1, 2026-12-11):
    quita el DEFAULT 0.0 de `tbl_psique_financiera.volatilidad_24h` en
    una DB ya creada, preservando TODAS las columnas de la tabla.

    SQLite no tiene ALTER COLUMN DROP DEFAULT: la vía forward-only es la
    reconstrucción de tabla en 12 pasos (renombrar, crear sin DEFAULT,
    copiar, borrar la vieja). La tabla viva tiene 8 columnas (base de
    backcast.py + PSIQUE_EXTRA_COLS de historico.py vía ensure_schema),
    así que el CREATE nuevo se deriva del DDL guardado en sqlite_master
    quitando SOLO el `DEFAULT 0.0` de volatilidad_24h: cualquier columna
    que la tabla tenga (hoy o mañana) sobrevive. La versión anterior
    recreaba la tabla con las 3 columnas base y destruía las otras 5
    con sus datos (hallazgo GRAVE del Auditor, D-FIX-AUD-1).

    Idempotente: si la columna ya no tiene DEFAULT, no hace nada y
    devuelve False. Preserva los datos tal cual (incluido un 0.0 ya
    fabricado: la migración no reescribe historia, solo quita la trampa
    para el próximo escritor). No hay índices, triggers ni FKs sobre
    esta tabla en el DDL (verificado contra el DDL central), así que la
    reconstrucción no pierde objetos dependientes. NO se corre sola: la
    aplica el aplicador con el launcher parado y respaldo previo
    (bundle MIGRACION_D6_QUITAR_DEFAULT_VOLATILIDAD.sql, mismo
    procedimiento). Devuelve True si migró.
    """
    info = conn.execute(
        "PRAGMA table_info(tbl_psique_financiera)"
    ).fetchall()
    cols = {r[1]: r[4] for r in info}
    if "volatilidad_24h" not in cols:
        logger.warning(
            "D6: tbl_psique_financiera.volatilidad_24h no existe; nada que migrar"
        )
        return False
    if cols["volatilidad_24h"] is None:
        return False
    fila_ddl = conn.execute(
        "SELECT sql FROM sqlite_master"
        " WHERE type = 'table' AND name = 'tbl_psique_financiera'"
    ).fetchone()
    if not fila_ddl or not fila_ddl[0]:
        raise RuntimeError(
            "D6: no se encontró el DDL de tbl_psique_financiera en "
            "sqlite_master; migración abortada sin tocar la tabla"
        )
    ddl_viejo = fila_ddl[0]
    # Quitar SOLO el DEFAULT de volatilidad_24h; el resto del DDL (todas
    # las columnas, tipos, PK) se conserva tal cual está guardado.
    ddl_nuevo, n = re.subn(
        r"(volatilidad_24h\s+REAL)\s+DEFAULT\s+0(?:\.0+)?\b",
        r"\1",
        ddl_viejo,
        flags=re.IGNORECASE,
    )
    if n != 1:
        raise RuntimeError(
            "D6: no se localizó 'volatilidad_24h REAL DEFAULT 0.0' en el "
            f"DDL guardado ({ddl_viejo!r}); migración abortada sin tocar "
            "la tabla"
        )
    nombres = [r[1] for r in info]
    lista = ", ".join(nombres)
    conn.execute("PRAGMA foreign_keys=OFF")
    try:
        conn.execute("BEGIN TRANSACTION")
        conn.execute(
            "ALTER TABLE tbl_psique_financiera "
            "RENAME TO tbl_psique_financiera_old"
        )
        conn.execute(ddl_nuevo)
        conn.execute(
            f"INSERT INTO tbl_psique_financiera ({lista})"
            f" SELECT {lista} FROM tbl_psique_financiera_old"
        )
        conn.execute("DROP TABLE tbl_psique_financiera_old")
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.execute("PRAGMA foreign_keys=ON")
    logger.info(
        "D6: tbl_psique_financiera reconstruida sin DEFAULT 0.0 "
        "(%d columnas preservadas)",
        len(nombres),
    )
    return True


def verificar_ejecucion_previa(conn: sqlite3.Connection) -> bool:
    """Check if historical data already loaded (>250k 1H blocks = complete)."""
    try:
        cursor = conn.execute(
            "SELECT COUNT(*) FROM view_clima_espacial"
        )
        conteo = cursor.fetchone()[0]
        if conteo >= MIN_ROWS_COMPLETE:
            logger.info(
                f"Historical load already complete ({conteo} rows). Skipping."
            )
            return True
        return False
    except sqlite3.OperationalError as e:
        if not falta_esquema(e):
            raise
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


def ingerir_desgasificacion(conn: sqlite3.Connection, df_so2: pd.DataFrame) -> Dict:
    """Ingesta idempotente del catálogo NASA MSVOLSO2L4.

    Extraída de `run_backfill_secundario` (2026-12-14) para que el barrido
    diario la reuse: antes solo corría en el backcast manual y la cascada
    `--refetch` (que además purga firmas, así que no se programa).
    INSERT OR IGNORE en `tbl_desgasificacion_raw` y en
    `tbl_eventos_volcanicos_fuente`; los duplicados con SO2 distinto van a
    `tbl_desgasificacion_conflictos` (P3, ninguna medición se descarta).
    """
    from sentinel_omega.infrastructure.pipeline.topologia_cascada import (
        calcular_version_topologia,
    )

    version = calcular_version_topologia()
    con_fuente = bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' "
        "AND name='tbl_eventos_volcanicos_fuente'"
    ).fetchone())
    if not con_fuente:
        logger.warning("Ingesta desgasificación: falta tbl_eventos_volcanicos_fuente "
                       "— solo se escribe raw")
    if df_so2 is None or df_so2.empty:
        logger.warning("Ingesta desgasificación: catálogo NASA vacío — nada que insertar")
        return {"claves": 0, "dedup_exactos": 0, "conflictos": 0, "nuevas": 0}
    antes = conn.execute("SELECT COUNT(*) FROM tbl_desgasificacion_raw").fetchone()[0]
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
        # La tabla fuente de la cascada también la lleva: si una fila existe
        # en raw y no en fuente, la reconstrucción por cambio de topología la
        # borraría (hallazgo 2026-12-14: 26 filas en esa situación).
        lat, lon = _safe_float(row.get("lat")), _safe_float(row.get("lon"))
        if con_fuente and lat is not None and lon is not None:
            conn.execute(
                "INSERT OR IGNORE INTO tbl_eventos_volcanicos_fuente "
                "(evento_id, volcan, fecha, lat, lon, tipo_erupcion, vei, so2_kt, "
                " id_nodo, topologia_version) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (f"{volcan}_{blk[:10]}", volcan, blk[:10], lat, lon,
                 str(row.get("type", "")),
                 vei if vei is not None and vei >= 0 else None,
                 _safe_float(row.get("so2_kt")), id_nodo, version),
            )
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
        "Ingesta desgasificación: %d claves, %d duplicados exactos, %d conflictos",
        n_so2, dedup_exactos, conflictos,
    )
    despues = conn.execute("SELECT COUNT(*) FROM tbl_desgasificacion_raw").fetchone()[0]
    return {"claves": n_so2, "dedup_exactos": dedup_exactos,
            "conflictos": conflictos, "nuevas": despues - antes}


def run_backfill_secundario(db_path: Optional[str] = None):
    """Backfill Beta-2 (volcanic SO2) and Delta (BTC) historical tables.

    Idempotent (INSERT OR IGNORE). Run after the main backcast.
    """
    if db_path is None:
        db_path = _get_db_path()
    conn = sqlite3.connect(db_path, timeout=ESPERA_CANDADO_S)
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

    so2 = ingerir_desgasificacion(conn, extraer_desgasificacion_volcanica())

    # Normalizado (2026-12-22): el cierre diario va a fact_fin_btc_diario;
    # la volatilidad la calcula view_psique_financiera con los cierres. Solo
    # se guarda (calc_fin_btc_volatilidad) la que no se puede reproducir:
    # la del primer día, cuyo cierre previo no está en la tabla.
    from sentinel_omega.infrastructure.database import finanzas
    finanzas.asegurar(conn)
    df_btc = extraer_btc_yahoo()
    n_btc = 0
    for _, row in df_btc.iterrows():
        fecha = row["fecha"].strftime("%Y-%m-%d")
        if finanzas.guardar_diario(conn, "fact_fin_btc_diario", fecha,
                                   cierre_usd=float(row["precio"])):
            n_btc += 1
        previo = conn.execute(
            "SELECT 1 FROM fact_fin_btc_diario WHERE fecha < ? LIMIT 1", (fecha,)
        ).fetchone()
        if previo is None and row["volatilidad_24h"] == row["volatilidad_24h"]:
            conn.execute(
                f"INSERT OR IGNORE INTO {finanzas.CALC_VOL} "
                "(timestamp_blk, volatilidad_24h, metodo) VALUES (?, ?, ?)",
                (f"{fecha} 00:00", float(row["volatilidad_24h"]),
                 "yahoo_cierre_diario_backcast"))
    conn.commit()
    logger.info(f"Backfill BTC: {n_btc} días insertados")
    conn.close()
    return {
        "so2_eventos": so2["claves"],
        "btc_dias": n_btc,
        "dedup_exactos": so2["dedup_exactos"],
        "conflictos": so2["conflictos"],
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
    from sentinel_omega.infrastructure.database import finanzas as _finanzas
    _finanzas.asegurar(conn)   # tablas por API de la psique (2026-12-22)
    from sentinel_omega.infrastructure.database import clima_espacial as _clima
    _clima.asegurar(conn)      # clima espacial por API (2026-12-22)
    if conn.in_transaction:      # la siembra de la dimensión abre una
        conn.commit()            # transacción implícita; BEGIN la exige cerrada
    cursor.execute("BEGIN TRANSACTION")

    try:
        for _, row in master_df.iterrows():
            # Normalizado (2026-12-22): OMNI2 va a SU tabla (fact_omni2_hora),
            # con el mismo UPSERT que RELLENA sin pisar (arreglo 2026-10-01).
            # La derivada de Bz es un cálculo: a calc_clima_bz_derivada.
            _clima.guardar_omni2(conn, [(
                row["timestamp_blk"],
                *(_safe_float(row.get(c)) for c in _clima._SIN_DERIVADA),
            )])
            _d = _safe_float(row.get("bz_derivada"))
            if _d is not None:
                cursor.execute(
                    f"INSERT OR IGNORE INTO {_clima.DERIVADA} "
                    "(timestamp_blk, bz_derivada, metodo) VALUES (?, ?, "
                    "'diferencia_hora_previa_omni2')", (row["timestamp_blk"], _d))

        # OJO: aquí solo se siembra el timestamp. Las columnas astronómicas
        # (fase_lunar_pct, es_sicigia, distancia_lunar_km) las rellena
        # `scripts/db_backfill_astronomia.py` — CÓRRELO DESPUÉS DE UN BACKCAST
        # o quedarán muertas y omega entrenará con fase lunar en cero (bug
        # detectado el 2026-09-20). `lod_ms` es medición del IERS: no derivable.
        # Normalizado (2026-12-22): ya NO se siembran filas vacías de
        # astronomía. La Luna se calcula por hora (calc_luna_hora) con
        # `scripts/db_backfill_astronomia.py` sobre las horas del clima, y el
        # LOD va por día (fact_iers_lod_diario) con `scripts/db_backfill_lod.py`.

        if not df_sismos.empty:
            # Normalizado (2026-12-22): cada sismo va al CATÁLOGO
            # (`tbl_eventos_sismicos_fuente`, el hecho) y el conteo por hora y
            # nodo lo materializa el ETL (`sismicidad.refrescar_bloque` →
            # `mat_sismicidad_hora_nodo`). Antes se sumaba a mano en
            # `tbl_historico_sismico_raw`: contaba doble si el año se repetía,
            # contaba explosiones y voladuras, y dejaba bloques que ningún
            # sismo del catálogo respaldaba.
            # El catálogo y la materializada los crea `_init_backcast_tables`
            # (aquí ya corre la transacción del año y el DDL del catálogo
            # hace commit).
            from sentinel_omega.core import sismicidad
            from sentinel_omega.infrastructure.pipeline import usgs_catalogo
            from sentinel_omega.infrastructure.pipeline.topologia_cascada import (
                calcular_version_topologia,
            )
            version = calcular_version_topologia()
            bloques = set()
            for _, row in df_sismos.iterrows():
                fila = usgs_catalogo.fila_de_csv(row)
                if fila is None:
                    continue
                nodo = int(nodo_mas_cercano(fila["lat"], fila["lon"])["id"])
                usgs_catalogo.upsert_fila(conn, fila, nodo, version)
                bloques.add((fila["time_utc"][:13] + ":00", nodo))
            for blk, nodo in sorted(bloques):
                sismicidad.refrescar_bloque(conn, blk, nodo)

        if year >= 2014 and not df_btc.empty:
            df_btc = df_btc.copy()
            df_btc["timestamp_blk"] = df_btc["fecha"].dt.floor("1h").dt.strftime(
                "%Y-%m-%d %H:%M"
            )
            agg_btc = df_btc.groupby("timestamp_blk")["precio"].mean().reset_index()
            for _, row in agg_btc.iterrows():
                # D6 (H-FETCH, 2026-12-10): la volatilidad se pasa explícita
                # como NULL. Este dataframe (CoinGecko, extraer_psique_
                # financiera) NO trae volatilidad_24h — solo fecha/precio —,
                # así que no hay valor real que pasar (la volatilidad
                # medida vive en el backfill Yahoo de :510). Omitir la
                # columna disparaba el DDL DEFAULT 0.0 y fabricaba una
                # "volatilidad cero medida" en cada fila. Falta de dato =
                # NULL (regla 7 del repo).
                # Normalizado (2026-12-22): CoinGecko es otra API → su
                # tabla. Sin volatilidad (este dataframe no la trae).
                cursor.execute(
                    "INSERT OR IGNORE INTO fact_fin_btc_coingecko "
                    "(timestamp_blk, precio_usd) VALUES (?, ?)",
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
    conn = sqlite3.connect(db_path, timeout=ESPERA_CANDADO_S)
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
