"""Número 4 — el estado del muro: el último registro y sus frentes activos.

Medido el 2026-12-22: hoy no divergen (`walls_active` = suma de los 4 frentes
en los 24,953 registros; ordenar por id o por timestamp da el mismo último),
pero cada superficie lo leía con su propia consulta. El desempate es `rowid` (= `id`, INTEGER PRIMARY KEY, en la tabla viva).
`frentes_activos` cuenta
los CUATRO frentes vigentes; el financiero se retiró el 2026-11-12 y su
columna no entra.
"""
from __future__ import annotations

import sqlite3

VISTA = "v_out_muro_ultimo"

DDL = (
    f"CREATE VIEW IF NOT EXISTS {VISTA} AS SELECT m.*, "
    "COALESCE(m.wall_geofisico, 0) + COALESCE(m.wall_atmosferico, 0) + "
    "COALESCE(m.wall_oceanico, 0) + COALESCE(m.wall_solar, 0) AS frentes_activos "
    "FROM TBL_MURO_EVENTOS m ORDER BY m.timestamp DESC, m.rowid DESC LIMIT 1"
)


def asegurar(conn: sqlite3.Connection) -> int:
    from sentinel_omega.infrastructure.database.vistas_seguras import crear_si_valida
    return int(crear_si_valida(conn, VISTA, DDL))
