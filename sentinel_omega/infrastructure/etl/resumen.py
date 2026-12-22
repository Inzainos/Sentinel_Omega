"""Número 6 — el resumen por día (ciclos, Fantasma, brechas y alertas).

Medido el 2026-12-22: «alertas» tenía DOS definiciones. `tbl_resumen_diario`
(que guarda los días cuyos ciclos de calma se botan) cuenta los CICLOS con
señal ALERT; el respaldo del reporte periódico sumaba `alerts_dispatched` de
`TBL_CICLOS`, que hasta el arreglo del 2026-12-22 guardaba un total CORRIDO y
no lo del ciclo: 577,276 «alertas» en los 8 días sin resumen, con 0 ciclos en
ALERT. La vista usa la definición del resumen en los dos tramos, calculada de
`geo_signal`, que no depende de esa columna.

`v_out_resumen_dia`: los días resumidos tal cual y, para los demás, el mismo
cálculo sobre los ciclos (`fuente` dice de cuál salió).
"""
from __future__ import annotations

import sqlite3

VISTA = "v_out_resumen_dia"

DDL = (
    f"CREATE VIEW IF NOT EXISTS {VISTA} AS "
    "SELECT dia, n_ciclos, fantasma_max, fantasma_media, breaches, alertas, "
    "senal_dominante, 'tbl_resumen_diario' AS fuente FROM tbl_resumen_diario "
    "UNION ALL "
    "SELECT date(c.timestamp, 'unixepoch') AS dia, COUNT(*) AS n_ciclos, "
    "ROUND(MAX(c.fantasma), 2) AS fantasma_max, ROUND(AVG(c.fantasma), 2) AS fantasma_media, "
    "SUM(c.muro_breach = 1) AS breaches, SUM(c.geo_signal = 'alert') AS alertas, "
    "(SELECT c2.geo_signal FROM TBL_CICLOS c2 "
    " WHERE date(c2.timestamp, 'unixepoch') = date(c.timestamp, 'unixepoch') "
    " GROUP BY c2.geo_signal ORDER BY COUNT(*) DESC LIMIT 1) AS senal_dominante, "
    "'TBL_CICLOS' AS fuente FROM TBL_CICLOS c "
    "WHERE date(c.timestamp, 'unixepoch') NOT IN (SELECT dia FROM tbl_resumen_diario) "
    "GROUP BY date(c.timestamp, 'unixepoch')"
)


def asegurar(conn: sqlite3.Connection) -> int:
    from sentinel_omega.infrastructure.database.vistas_seguras import crear_si_valida
    return int(crear_si_valida(conn, VISTA, DDL))
