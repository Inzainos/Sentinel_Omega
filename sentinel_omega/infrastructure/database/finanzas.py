"""Psique financiera en 3NF: hechos por API (histórico y vivo), cálculos y una vista.

Hasta el 2026-12-22 todo vivía en `tbl_psique_financiera`, una fila por
`timestamp_blk` con seis datos de cinco fuentes (medido sobre sus 4,887 filas):
- 4,125 filas DIARIAS (2014-09-17 → 2026-01-01, formato 'YYYY-MM-DD 00:00')
  y 762 HORARIAS en vivo (desde 2026-11-13, 'YYYY-MM-DD HH:00:00');
- `volatilidad_24h` es un cálculo: en lo diario sale EXACTA de los cierres
  (|c_d / c_{d-1} − 1|·100 en 4,124 de 4,125 días; el primero necesita el
  cierre del 2014-09-16, que no está); en vivo usa el cierre previo de Yahoo,
  que nunca se guardó;
- `yield_spread` en vivo es ^TNX − ^IRX de Yahoo (10A − 13 sem) y el
  relleno histórico (`historico.py`, nunca corrido) lo llenaba con FRED
  T10Y2Y (10A − 2A): dos medidas distintas para una sola columna;
- `fetch_flags` (JSON) repite lo que ya dice qué tabla tiene dato.

Directriz del Capitán (2026-12-22): cada API su tabla, histórica y en vivo;
todo normalizado (diseño 3NF documentado: `dim_*` + `fact_*` + `view_*`);
los cálculos sin bot, en vistas o en su tabla histórica (`calc_*`).

Tablas:
- `fact_fin_btc_diario` / `fact_fin_btc_vivo`          — Yahoo BTC-USD.
- `fact_fin_btc_coingecko`                              — CoinGecko (backcast viejo).
- `fact_fin_vix_diario` / `fact_fin_vix_vivo`          — Yahoo ^VIX.
- `fact_fin_fear_greed_diario` / `fact_fin_fear_greed_vivo` — alternative.me.
- `fact_fin_dominancia_vivo`                            — CoinGecko global.
- `fact_fin_tasas_diario` / `fact_fin_tasas_vivo`      — Yahoo ^TNX y ^IRX CRUDOS.
- `fact_fin_t10y2y_diario`                              — FRED T10Y2Y.
- `calc_fin_btc_volatilidad`  — volatilidad que NO sale de lo guardado
                                (la de vivo y el primer día histórico).
- `calc_fin_spread_10y3m`     — diferenciales vivos viejos, guardados sin sus
                                tasas crudas (desde hoy se guardan las tasas).
- `view_psique_financiera`    — misma forma que la tabla vieja (mismas
  cadenas de `timestamp_blk`) + `spread_10y2y` aparte.

`tbl_psique_financiera` NO se borra (forward-only): deja de recibir filas y su
historia se copia una vez, al crear las tablas nuevas.
"""
from __future__ import annotations

import logging
import sqlite3
from typing import Dict, Optional

from sentinel_omega.infrastructure.database import dimensiones

logger = logging.getLogger(__name__)

TABLA_VIEJA = "tbl_psique_financiera"
VISTA = "view_psique_financiera"

# nombre → (clave temporal, columnas de valor NOT NULL)
DIARIAS = {
    "fact_fin_btc_diario": ("cierre_usd",),
    "fact_fin_vix_diario": ("cierre",),
    "fact_fin_fear_greed_diario": ("valor",),
    "fact_fin_tasas_diario": ("tnx_10y", "irx_3m"),
    "fact_fin_t10y2y_diario": ("valor",),
}
VIVAS = {
    "fact_fin_btc_vivo": ("precio_usd",),
    "fact_fin_btc_coingecko": ("precio_usd",),
    "fact_fin_vix_vivo": ("valor",),
    "fact_fin_fear_greed_vivo": ("valor",),
    "fact_fin_dominancia_vivo": ("fraccion_btc",),
    "fact_fin_tasas_vivo": ("tnx_10y", "irx_3m"),
}
CALC_VOL = "calc_fin_btc_volatilidad"
CALC_SPREAD = "calc_fin_spread_10y3m"


def _ddl() -> list:
    sentencias = []
    for tabla, cols in DIARIAS.items():
        valores = "".join(f" {c} REAL NOT NULL," for c in cols)
        sentencias.append(
            f"CREATE TABLE IF NOT EXISTS {tabla} ("
            " id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " fecha TEXT NOT NULL UNIQUE,"
            f"{valores}"
            " creada_en TEXT NOT NULL DEFAULT (datetime('now')))")
    for tabla, cols in VIVAS.items():
        valores = "".join(f" {c} REAL NOT NULL," for c in cols)
        sentencias.append(
            f"CREATE TABLE IF NOT EXISTS {tabla} ("
            " id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " timestamp_blk TEXT NOT NULL UNIQUE,"
            f"{valores}"
            " creada_en TEXT NOT NULL DEFAULT (datetime('now')))")
    sentencias.append(
        f"CREATE TABLE IF NOT EXISTS {CALC_VOL} ("
        " id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " timestamp_blk TEXT NOT NULL UNIQUE,"
        " volatilidad_24h REAL NOT NULL,"
        " metodo TEXT NOT NULL,"
        " creada_en TEXT NOT NULL DEFAULT (datetime('now')))")
    sentencias.append(
        f"CREATE TABLE IF NOT EXISTS {CALC_SPREAD} ("
        " id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " timestamp_blk TEXT NOT NULL UNIQUE,"
        " spread REAL NOT NULL,"
        " creada_en TEXT NOT NULL DEFAULT (datetime('now')))")
    return sentencias


TABLAS = (*DIARIAS, *VIVAS, CALC_VOL, CALC_SPREAD)


def _ddl_vista() -> str:
    tiempos = " UNION ".join(
        [f"SELECT fecha || ' 00:00' AS timestamp_blk, 'diario' AS gran, fecha FROM {t}"
         for t in DIARIAS]
        + [f"SELECT timestamp_blk, 'vivo', substr(timestamp_blk, 1, 10) FROM {t}"
           for t in (*VIVAS, CALC_SPREAD)]
        # La volatilidad calculada lleva su timestamp tal cual (diario o vivo).
        + [f"SELECT timestamp_blk, CASE WHEN length(timestamp_blk) = 16 THEN 'diario' "
           f"ELSE 'vivo' END, substr(timestamp_blk, 1, 10) FROM {CALC_VOL}"])
    bandera = "json(CASE WHEN {x} THEN 'true' ELSE 'false' END)"
    return (
        f"CREATE VIEW IF NOT EXISTS {VISTA} AS "
        f"WITH t AS ({tiempos}), "
        # Volatilidad diaria: |cierre / cierre del día anterior − 1|·100,
        # la MISMA definición del backcast (pct_change().abs() * 100).
        "btcd AS (SELECT fecha, cierre_usd, ABS(cierre_usd / LAG(cierre_usd) "
        "  OVER (ORDER BY fecha) - 1) * 100.0 AS vol FROM fact_fin_btc_diario) "
        "SELECT t.timestamp_blk AS timestamp_blk, "
        "COALESCE(bv.precio_usd, bd.cierre_usd, cg.precio_usd) AS btc_precio_usd, "
        "COALESCE(cv.volatilidad_24h, bd.vol) AS volatilidad_24h, "
        "COALESCE(vv.valor, vd.cierre) AS vix, "
        "COALESCE(fv.valor, fd.valor) AS fear_greed, "
        "COALESCE(tv.tnx_10y - tv.irx_3m, cs.spread, td.tnx_10y - td.irx_3m) AS yield_spread, "
        "dv.fraccion_btc AS btc_dominance, "
        "CASE WHEN t.gran = 'vivo' THEN json_object("
        f"  'btc', {bandera.format(x='bv.id IS NOT NULL')}, "
        f"  'btc_dominance', {bandera.format(x='dv.id IS NOT NULL')}, "
        f"  'fear_greed', {bandera.format(x='fv.id IS NOT NULL')}, "
        f"  'vix', {bandera.format(x='vv.id IS NOT NULL')}, "
        f"  'yield_spread', {bandera.format(x='(tv.id IS NOT NULL OR cs.id IS NOT NULL)')}) "
        "END AS fetch_flags, "
        "fr.valor AS spread_10y2y "
        "FROM (SELECT DISTINCT timestamp_blk, gran, fecha FROM t) t "
        "LEFT JOIN fact_fin_btc_vivo bv ON t.gran = 'vivo' AND bv.timestamp_blk = t.timestamp_blk "
        "LEFT JOIN fact_fin_btc_coingecko cg ON cg.timestamp_blk = t.timestamp_blk "
        "LEFT JOIN btcd bd ON t.gran = 'diario' AND bd.fecha = t.fecha "
        f"LEFT JOIN {CALC_VOL} cv ON cv.timestamp_blk = t.timestamp_blk "
        "LEFT JOIN fact_fin_vix_vivo vv ON t.gran = 'vivo' AND vv.timestamp_blk = t.timestamp_blk "
        "LEFT JOIN fact_fin_vix_diario vd ON t.gran = 'diario' AND vd.fecha = t.fecha "
        "LEFT JOIN fact_fin_fear_greed_vivo fv ON t.gran = 'vivo' AND fv.timestamp_blk = t.timestamp_blk "
        "LEFT JOIN fact_fin_fear_greed_diario fd ON t.gran = 'diario' AND fd.fecha = t.fecha "
        "LEFT JOIN fact_fin_tasas_vivo tv ON t.gran = 'vivo' AND tv.timestamp_blk = t.timestamp_blk "
        f"LEFT JOIN {CALC_SPREAD} cs ON t.gran = 'vivo' AND cs.timestamp_blk = t.timestamp_blk "
        "LEFT JOIN fact_fin_tasas_diario td ON t.gran = 'diario' AND td.fecha = t.fecha "
        "LEFT JOIN fact_fin_dominancia_vivo dv ON t.gran = 'vivo' AND dv.timestamp_blk = t.timestamp_blk "
        "LEFT JOIN fact_fin_t10y2y_diario fr ON t.gran = 'diario' AND fr.fecha = t.fecha"
    )


def _existentes(conn: sqlite3.Connection) -> set:
    return {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type IN ('table','view')")}


def _migrar(conn: sqlite3.Connection) -> Dict[str, int]:
    v = TABLA_VIEJA
    cols = {r[1] for r in conn.execute(f"PRAGMA table_info({v})")}
    c = {k: (k if k in cols else "NULL") for k in (
        "btc_precio_usd", "volatilidad_24h", "vix", "fear_greed",
        "yield_spread", "btc_dominance")}
    diaria, viva = "length(timestamp_blk) = 16", "length(timestamp_blk) = 19"
    n: Dict[str, int] = {}

    def ins(tabla, cols_dest, select, donde):
        n[tabla] = n.get(tabla, 0) + conn.execute(
            f"INSERT INTO {tabla} ({cols_dest}) SELECT {select} FROM {v} "
            f"WHERE {donde} ORDER BY timestamp_blk ON CONFLICT DO NOTHING").rowcount

    ins("fact_fin_btc_diario", "fecha, cierre_usd",
        f"substr(timestamp_blk, 1, 10), {c['btc_precio_usd']}",
        f"{diaria} AND {c['btc_precio_usd']} IS NOT NULL")
    ins("fact_fin_vix_diario", "fecha, cierre",
        f"substr(timestamp_blk, 1, 10), {c['vix']}", f"{diaria} AND {c['vix']} IS NOT NULL")
    ins("fact_fin_fear_greed_diario", "fecha, valor",
        f"substr(timestamp_blk, 1, 10), {c['fear_greed']}",
        f"{diaria} AND {c['fear_greed']} IS NOT NULL")
    ins("fact_fin_btc_vivo", "timestamp_blk, precio_usd",
        f"timestamp_blk, {c['btc_precio_usd']}", f"{viva} AND {c['btc_precio_usd']} IS NOT NULL")
    ins("fact_fin_vix_vivo", "timestamp_blk, valor",
        f"timestamp_blk, {c['vix']}", f"{viva} AND {c['vix']} IS NOT NULL")
    ins("fact_fin_fear_greed_vivo", "timestamp_blk, valor",
        f"timestamp_blk, {c['fear_greed']}", f"{viva} AND {c['fear_greed']} IS NOT NULL")
    ins("fact_fin_dominancia_vivo", "timestamp_blk, fraccion_btc",
        f"timestamp_blk, {c['btc_dominance']}", f"{viva} AND {c['btc_dominance']} IS NOT NULL")
    ins(CALC_SPREAD, "timestamp_blk, spread",
        f"timestamp_blk, {c['yield_spread']}", f"{viva} AND {c['yield_spread']} IS NOT NULL")
    ins(CALC_VOL, "timestamp_blk, volatilidad_24h, metodo",
        f"timestamp_blk, {c['volatilidad_24h']}, 'yahoo_cierre_previo_vivo'",
        f"{viva} AND {c['volatilidad_24h']} IS NOT NULL")
    # Volatilidad diaria: solo la que la vista NO puede reproducir con los
    # cierres guardados (sin cierre previo en la tabla, o distinta).
    n[CALC_VOL] += conn.execute(
        f"INSERT INTO {CALC_VOL} (timestamp_blk, volatilidad_24h, metodo) "
        "SELECT v.timestamp_blk, v.vol, 'yahoo_cierre_diario_backcast' FROM ("
        f"  SELECT timestamp_blk, {c['volatilidad_24h']} AS vol, "
        f"  ABS({c['btc_precio_usd']} / LAG({c['btc_precio_usd']}) OVER (ORDER BY timestamp_blk) - 1) "
        f"  * 100.0 AS derivada FROM {v} WHERE {diaria} AND {c['btc_precio_usd']} IS NOT NULL) v "
        "WHERE v.vol IS NOT NULL AND (v.derivada IS NULL OR ABS(v.derivada - v.vol) > 1e-9) "
        "ON CONFLICT DO NOTHING"
    ).rowcount
    # Lo que no tiene tabla de destino se NOMBRA (no se pierde en silencio).
    sin_destino = conn.execute(
        f"SELECT COUNT(*) FROM {v} WHERE ({diaria} AND ({c['yield_spread']} IS NOT NULL "
        f"OR {c['btc_dominance']} IS NOT NULL)) OR NOT ({diaria} OR {viva}) "
        f"OR ({diaria} AND {c['btc_precio_usd']} IS NULL AND {c['volatilidad_24h']} IS NOT NULL)"
    ).fetchone()[0]
    # Horas en que TODAS las fuentes fallaron: no son medición (el fallo ya
    # queda en tbl_delta_fetch_log por fuente); no dejan fila de hechos.
    n["horas_sin_ningun_dato"] = conn.execute(
        f"SELECT COUNT(*) FROM {v} WHERE " + " AND ".join(
            f"{c[k]} IS NULL" for k in c)).fetchone()[0]
    if sin_destino:
        logger.warning("Psique: %d filas viejas con datos sin tabla de destino (NO copiados)",
                       sin_destino)
        n["sin_destino"] = sin_destino
    logger.info("Psique: historia copiada de %s → %s", v, n)
    return n


def asegurar(conn: sqlite3.Connection) -> Dict[str, int]:
    """Crea dimensión, hechos, cálculos y vista (idempotente). Copia la historia
    de la tabla vieja SOLO la primera vez. No hace commit."""
    antes = _existentes(conn)
    dimensiones.asegurar_fuentes(conn)
    for ddl in _ddl():
        conn.execute(ddl)
    copiadas: Dict[str, int] = {}
    if TABLA_VIEJA in antes and not any(t in antes for t in TABLAS):
        copiadas = _migrar(conn)
    conn.execute(_ddl_vista())
    return copiadas


def guardar_vivo(conn: sqlite3.Connection, timestamp_blk: str, *,
                 btc_precio_usd: Optional[float] = None,
                 volatilidad_24h: Optional[float] = None,
                 vix: Optional[float] = None,
                 fear_greed: Optional[float] = None,
                 btc_dominance: Optional[float] = None,
                 tnx_10y: Optional[float] = None,
                 irx_3m: Optional[float] = None) -> Dict[str, int]:
    """Una lectura viva: cada valor medido a la tabla de SU API. Lo que no se
    midió no deja fila (NULL en la vista). Reescribe la hora si se repite,
    como hacía la tabla vieja (INSERT OR REPLACE por hora)."""
    escritas: Dict[str, int] = {}

    def put(tabla, cols, vals):
        if any(x is None for x in vals):
            return
        escritas[tabla] = conn.execute(
            f"INSERT INTO {tabla} (timestamp_blk, {', '.join(cols)}) "
            f"VALUES (?, {', '.join('?' for _ in cols)}) "
            f"ON CONFLICT(timestamp_blk) DO UPDATE SET "
            + ", ".join(f"{k}=excluded.{k}" for k in cols),
            (timestamp_blk, *vals)).rowcount

    put("fact_fin_btc_vivo", ("precio_usd",), (btc_precio_usd,))
    put("fact_fin_vix_vivo", ("valor",), (vix,))
    put("fact_fin_fear_greed_vivo", ("valor",), (fear_greed,))
    put("fact_fin_dominancia_vivo", ("fraccion_btc",), (btc_dominance,))
    put("fact_fin_tasas_vivo", ("tnx_10y", "irx_3m"), (tnx_10y, irx_3m))
    if volatilidad_24h is not None:
        escritas[CALC_VOL] = conn.execute(
            f"INSERT INTO {CALC_VOL} (timestamp_blk, volatilidad_24h, metodo) "
            "VALUES (?, ?, 'yahoo_cierre_previo_vivo') ON CONFLICT(timestamp_blk) "
            "DO UPDATE SET volatilidad_24h=excluded.volatilidad_24h",
            (timestamp_blk, volatilidad_24h)).rowcount
    return escritas


def guardar_diario(conn: sqlite3.Connection, tabla: str, fecha: str,
                   **valores: float) -> int:
    """Un valor diario histórico de una API (no reescribe)."""
    if tabla not in DIARIAS:
        raise ValueError(f"tabla diaria desconocida: {tabla}")
    cols = DIARIAS[tabla]
    if set(valores) != set(cols) or any(valores[k] is None for k in cols):
        raise ValueError(f"{tabla} exige {cols} (sin dato = sin fila)")
    return conn.execute(
        f"INSERT INTO {tabla} (fecha, {', '.join(cols)}) "
        f"VALUES (?, {', '.join('?' for _ in cols)}) ON CONFLICT DO NOTHING",
        (fecha, *(valores[k] for k in cols))).rowcount
