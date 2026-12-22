"""Capa ETL de salidas (2026-12-22, directriz del Capitán).

Un número publicado = una definición, aquí. Dash, API, MiniApp, Telegram y
reportes lo leen de esta capa y no lo recalculan cada quien. Cada número va
como vista `v_out_*` cuando es barato y como tabla `out_*` refrescada por el
ciclo cuando es caro. Las vistas son SQL puro para que el Dash, que corre sin
el paquete en el path, las lea igual que todos.

`asegurar(conn)` crea todas las vistas válidas (idempotente, sin commit).
"""
from __future__ import annotations

import sqlite3


def asegurar(conn: sqlite3.Connection) -> int:
    from sentinel_omega.infrastructure.etl import cimatica, muro, resumen, sismos, vara
    return (vara.asegurar(conn) + sismos.asegurar(conn) + muro.asegurar(conn)
            + resumen.asegurar(conn) + cimatica.asegurar(conn))
