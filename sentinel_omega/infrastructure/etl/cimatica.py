"""Número 5 — la cimática del ciclo: el patrón GENERAL vigente.

Medido el 2026-12-22: el API (`latest_pat`) y la evidencia cimática de la
MiniApp tomaban «el último patrón» sin mirar el ámbito. Los patrones general y
por nodo del ciclo se escriben en el mismo segundo, así que el desempate era
arbitrario y devolvía uno de NODO: la evidencia salía de la telemetría de un
nodo cualquiera. El Dash sí filtraba `ambito='general'`, pero con un plan que
ordena las 720 mil filas (4.4 s en caché, 76 s en frío).

`v_out_cimatica_ciclo`: el patrón general más reciente. El `+` delante de
`ambito` obliga a usar el índice de `ultima_vez` (12 ms).
"""
from __future__ import annotations

import sqlite3

VISTA = "v_out_cimatica_ciclo"

DDL = (
    f"CREATE VIEW IF NOT EXISTS {VISTA} AS SELECT * FROM tbl_cimatica_patrones "
    "WHERE +ambito = 'general' ORDER BY ultima_vez DESC LIMIT 1"
)


def asegurar(conn: sqlite3.Connection) -> int:
    from sentinel_omega.infrastructure.database.vistas_seguras import crear_si_valida
    return int(crear_si_valida(conn, VISTA, DDL))
