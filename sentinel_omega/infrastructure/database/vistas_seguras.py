"""Una vista solo existe si es válida (2026-12-22).

SQLite deja crear una vista sobre una tabla o columna que aún no existe y solo
falla al leerla. Pero `ALTER TABLE … RENAME` y `… DROP COLUMN` revisan TODAS
las vistas de la base: una sola vista rota tumba cualquier migración que
recree una tabla (medido: `view_lag_anticipacion_bot` en una base nueva, sin
`TBL_FIRMAS.lag_medido_at`, rompió el `DROP COLUMN` de otra tabla).

`crear_si_valida` crea la vista, la prueba y, si no sirve, la quita. Una vista
que quedó rota de antes también se quita, y se vuelve a crear cuando su tabla
exista.
"""
from __future__ import annotations

import logging
import sqlite3

logger = logging.getLogger(__name__)


def crear_si_valida(conn: sqlite3.Connection, nombre: str, ddl: str) -> bool:
    """`ddl` es un `CREATE VIEW IF NOT EXISTS {nombre} …`. Devuelve si la vista
    quedó creada y válida. No hace commit."""
    conn.execute(ddl)
    try:
        conn.execute(f"SELECT * FROM {nombre} LIMIT 0")
        return True
    except sqlite3.OperationalError as exc:
        conn.execute(f"DROP VIEW IF EXISTS {nombre}")
        logger.debug("vista %s no se crea todavía: %s", nombre, exc)
        return False
