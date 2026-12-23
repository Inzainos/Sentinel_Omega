"""Astronomía horaria normalizada: LOD de IERS por día + Luna calculada + vista.

`tbl_astronomia_cinematica` (288,887 horas desde 1994) juntaba en una fila:
- `lod_ms`: medición del IERS, UN valor por día repetido en las 24 horas
  (medido el 2026-12-22: 12,042 días, ninguno con dos valores ni a medias);
- `fase_lunar_pct`, `distancia_lunar_km`, `es_sicigia`: un CÁLCULO de
  efemérides (PyEphem), no una API. La sicigia no se deriva de la fase: usa
  la hora exacta de la luna nueva o llena (±1 día).

Normalizado (directriz del Capitán, 2026-12-22):
- `fact_iers_lod_diario`  — LOD medido, una fila por día.
- `calc_luna_hora`        — fase, distancia y sicigia por hora (cálculo que no
                            cabe en SQL: su tabla histórica, con método).
- `view_astronomia_cinematica` — la forma de la tabla vieja (LOD unido por día).

`tbl_astronomia_cinematica` NO se borra (forward-only): deja de recibir filas y
su historia se copia una vez, al crear las tablas nuevas.
"""
from __future__ import annotations

import logging
import sqlite3
from typing import Dict, Iterable

from sentinel_omega.infrastructure.database import dimensiones

logger = logging.getLogger(__name__)

TABLA_VIEJA = "tbl_astronomia_cinematica"
LOD = "fact_iers_lod_diario"
LUNA = "calc_luna_hora"
VISTA = "view_astronomia_cinematica"
METODO_LUNA = "pyephem_sicigia_1d"

DDL = (
    f"CREATE TABLE IF NOT EXISTS {LOD} ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT,"
    " fecha TEXT NOT NULL UNIQUE,"
    " lod_ms REAL NOT NULL,"
    " creada_en TEXT NOT NULL DEFAULT (datetime('now')))",
    f"CREATE TABLE IF NOT EXISTS {LUNA} ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT,"
    " timestamp_blk TEXT NOT NULL UNIQUE,"
    " fase_lunar_pct REAL NOT NULL,"
    " distancia_lunar_km REAL NOT NULL,"
    " es_sicigia INTEGER NOT NULL CHECK (es_sicigia IN (0, 1)),"
    " metodo TEXT NOT NULL,"
    " creada_en TEXT NOT NULL DEFAULT (datetime('now')))",
)
TABLAS = (LOD, LUNA)

DDL_VISTA = (
    f"CREATE VIEW IF NOT EXISTS {VISTA} AS "
    "SELECT l.timestamp_blk AS timestamp_blk, d.lod_ms AS lod_ms, "
    "l.fase_lunar_pct AS fase_lunar_pct, l.distancia_lunar_km AS distancia_lunar_km, "
    "l.es_sicigia AS es_sicigia "
    f"FROM {LUNA} l LEFT JOIN {LOD} d ON d.fecha = substr(l.timestamp_blk, 1, 10)"
)


def _existentes(conn: sqlite3.Connection) -> set:
    return {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type IN ('table','view')")}


def asegurar(conn: sqlite3.Connection) -> Dict[str, int]:
    """Crea tablas y vista (idempotente); copia la historia la primera vez.
    No hace commit."""
    antes = _existentes(conn)
    dimensiones.asegurar_fuentes(conn)
    for ddl in DDL:
        conn.execute(ddl)
    n: Dict[str, int] = {}
    if TABLA_VIEJA in antes and not any(t in antes for t in TABLAS):
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({TABLA_VIEJA})")}
        if "lod_ms" in cols:
            n[LOD] = conn.execute(
                f"INSERT INTO {LOD} (fecha, lod_ms) "
                f"SELECT substr(timestamp_blk, 1, 10), MIN(lod_ms) FROM {TABLA_VIEJA} "
                "WHERE lod_ms IS NOT NULL GROUP BY 1 HAVING COUNT(DISTINCT lod_ms) = 1 "
                "ON CONFLICT DO NOTHING"
            ).rowcount
            # Un día con dos LOD distintos no es una medición diaria: se nombra.
            n["dias_lod_ambiguos"] = conn.execute(
                f"SELECT COUNT(*) FROM (SELECT 1 FROM {TABLA_VIEJA} WHERE lod_ms IS NOT NULL "
                "GROUP BY substr(timestamp_blk, 1, 10) HAVING COUNT(DISTINCT lod_ms) > 1)"
            ).fetchone()[0]
        n[LUNA] = conn.execute(
            f"INSERT INTO {LUNA} (timestamp_blk, fase_lunar_pct, "
            "distancia_lunar_km, es_sicigia, metodo) "
            f"SELECT timestamp_blk, fase_lunar_pct, distancia_lunar_km, es_sicigia, "
            f"'{METODO_LUNA}' FROM {TABLA_VIEJA} WHERE fase_lunar_pct IS NOT NULL "
            "AND distancia_lunar_km IS NOT NULL AND es_sicigia IS NOT NULL "
            "ORDER BY timestamp_blk ON CONFLICT DO NOTHING"
        ).rowcount
        # Horas sin Luna calculada: eran filas-marcador; no son dato.
        n["horas_sin_luna"] = conn.execute(
            f"SELECT COUNT(*) FROM {TABLA_VIEJA} WHERE fase_lunar_pct IS NULL "
            "OR distancia_lunar_km IS NULL OR es_sicigia IS NULL").fetchone()[0]
        logger.info("Astronomía: historia copiada de %s → %s", TABLA_VIEJA, n)
    conn.execute(DDL_VISTA)
    return n


def guardar_luna(conn: sqlite3.Connection,
                 lunares: Iterable[tuple]) -> int:
    """`lunares`: (fase, sicigia, distancia_km, ts) — el formato de
    `astronomia_extension.calcular_lunares`. No reescribe horas ya calculadas."""
    antes = conn.total_changes
    conn.executemany(
        f"INSERT INTO {LUNA} (fase_lunar_pct, es_sicigia, "
        f"distancia_lunar_km, timestamp_blk, metodo) VALUES (?, ?, ?, ?, '{METODO_LUNA}') "
        "ON CONFLICT DO NOTHING",
        list(lunares))
    return conn.total_changes - antes


def guardar_lod(conn: sqlite3.Connection, por_dia: Dict[str, float]) -> int:
    """LOD medido del IERS por día. No reescribe un día ya medido."""
    antes = conn.total_changes
    conn.executemany(
        f"INSERT INTO {LOD} (fecha, lod_ms) VALUES (?, ?) ON CONFLICT DO NOTHING",
        [(d, float(v)) for d, v in sorted(por_dia.items()) if v is not None and v == v])
    return conn.total_changes - antes
