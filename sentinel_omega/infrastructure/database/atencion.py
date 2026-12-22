"""Atención pública al clima espacial: una tabla por fuente y una vista por día.

Hasta el 2026-12-22 las dos fuentes compartían `tbl_trends_vivo` con `fecha`
como PRIMARY KEY y una columna `fuente`. Desde que Wikipedia pasó a primaria
(P3, 2026-11-13) Google Trends solo se pedía si Wikipedia fallaba, y aunque se
pidiera, su fila chocaba con la de Wikipedia del mismo día (`INSERT OR IGNORE`
conserva la primera): `trends_mean` de Delta quedó sin dato desde el
2026-11-13. Las escalas no son comparables (Trends 0-100 relativo a la
ventana pedida; Wikipedia, vistas crudas), así que cada una va en SU tabla,
con id y una fila por día, y la vista las junta por fecha sin mezclarlas.
Decisión del Capitán, 2026-12-22; nombres del diseño 3NF documentado
(`fact_*` por fuente, `view_*`, metadatos de la fuente en `dim_fuentes_api`).

`tbl_trends_vivo` NO se borra (migración forward-only): deja de recibir filas
y su historia se copia una vez a las tablas nuevas, al crearlas.
"""
from __future__ import annotations

import logging
import sqlite3
from typing import Iterable, Optional, Tuple

logger = logging.getLogger(__name__)

TABLA_TRENDS = "fact_atencion_trends"
TABLA_WIKI = "fact_atencion_wiki"
VISTA = "view_atencion_diaria"
TABLA_VIEJA = "tbl_trends_vivo"

# fuente → tabla; la clave es el valor que la tabla vieja tenía en `fuente`.
TABLAS = {"trends": TABLA_TRENDS, "wiki": TABLA_WIKI}


def _ddl_tabla(tabla: str) -> str:
    return (f"CREATE TABLE IF NOT EXISTS {tabla} ("
            " id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " fecha TEXT NOT NULL UNIQUE,"
            " solar_interest REAL NOT NULL,"
            " creada_at TEXT DEFAULT (datetime('now')))")


DDL_VISTA = (
    f"CREATE VIEW IF NOT EXISTS {VISTA} AS "
    "SELECT d.fecha AS fecha, t.solar_interest AS trends, "
    "w.solar_interest AS wiki "
    f"FROM (SELECT fecha FROM {TABLA_TRENDS} "
    f"      UNION SELECT fecha FROM {TABLA_WIKI}) d "
    f"LEFT JOIN {TABLA_TRENDS} t ON t.fecha = d.fecha "
    f"LEFT JOIN {TABLA_WIKI} w ON w.fecha = d.fecha"
)


def _existentes(conn: sqlite3.Connection) -> set:
    return {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type IN ('table','view')")}


def asegurar_atencion(conn: sqlite3.Connection) -> dict:
    """Crea las dos tablas y la vista (idempotente). La historia de la tabla
    vieja se copia SOLO al crear cada tabla nueva, así que llamarla en cada
    ciclo cuesta una consulta a `sqlite_master`. Devuelve cuántas filas copió
    por fuente (vacío si ya existían). No hace commit: lo decide quien llama."""
    from sentinel_omega.infrastructure.database import dimensiones
    dimensiones.asegurar_fuentes(conn)   # google_trends y wikipedia_pageviews
    antes = _existentes(conn)
    copiadas = {}
    for fuente, tabla in TABLAS.items():
        conn.execute(_ddl_tabla(tabla))
        if tabla in antes or TABLA_VIEJA not in antes:
            continue
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({TABLA_VIEJA})")}
        # Sin columna `fuente` la tabla vieja era toda de Trends (antes del
        # 2026-10-19); con ella, las filas NULL también lo eran.
        if "fuente" in cols:
            filtro = ("(fuente = 'trends' OR fuente IS NULL)" if fuente == "trends"
                      else "fuente = 'wiki'")
        else:
            filtro = "1" if fuente == "trends" else "0"
        cur = conn.execute(
            f"INSERT INTO {tabla} (fecha, solar_interest) "
            f"SELECT fecha, solar_interest FROM {TABLA_VIEJA} "
            f"WHERE {filtro} AND solar_interest IS NOT NULL ORDER BY fecha "
            "ON CONFLICT DO NOTHING")
        copiadas[fuente] = cur.rowcount
        logger.info("Atención: %d filas '%s' copiadas de %s a %s",
                    cur.rowcount, fuente, TABLA_VIEJA, tabla)
    conn.execute(DDL_VISTA)
    return copiadas


def filas_de(df) -> list:
    """(fecha, valor) de un DataFrame [date, solar_interest]; sin NaN."""
    import pandas as pd

    if df is None or not len(df) or not {"date", "solar_interest"}.issubset(df.columns):
        return []
    return [(pd.Timestamp(r["date"]).strftime("%Y-%m-%d"), float(r["solar_interest"]))
            for _, r in df.iterrows() if pd.notna(r["solar_interest"])]


def sql_guardar(fuente: str) -> str:
    """INSERT de una fuente. `OR IGNORE`: el primer valor del día se conserva,
    igual que hacía la tabla vieja (Trends reescala la ventana en cada consulta
    y reescribir el pasado cambiaría lo que la firma ya aprendió)."""
    return (f"INSERT INTO {TABLAS[fuente]} (fecha, solar_interest) "
            "VALUES (?, ?) ON CONFLICT DO NOTHING")


def guardar(conn: sqlite3.Connection, fuente: str,
            filas: Iterable[Tuple[str, float]]) -> Optional[int]:
    filas = list(filas)
    if not filas:
        return None
    antes = conn.total_changes
    conn.executemany(sql_guardar(fuente), filas)
    return conn.total_changes - antes
