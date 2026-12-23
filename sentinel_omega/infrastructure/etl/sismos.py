"""Número 3 — sismos vigentes (vivos y del catálogo), con UN solo filtro.

Hasta el 2026-12-22 cada superficie filtraba a su manera: el Dash con
`duplicado_de IS NULL OR duplicado_de = ''` y la MiniApp, el digesto y el
enriquecimiento de alertas con `sismicidad.filtro_validos` (que además deja
fuera lo que no es sismo: voladuras, explosiones). Medido ese día, en la tabla
viva dan lo mismo (no hay marcas vacías ni columna de tipo), pero son dos
reglas para un mismo número: la siguiente columna nueva las separa.

- `v_out_sismos_vivos`: `TBL_HISTORICO_SISMICO` sin repetidos ni retirados.
- `v_out_sismos_catalogo`: `tbl_eventos_sismicos_fuente` igual (y sin no-sismos).

Cada superficie pone encima su magnitud, su ventana y su límite.
"""
from __future__ import annotations

import sqlite3

VIVOS = "v_out_sismos_vivos"
CATALOGO = "v_out_sismos_catalogo"


def _ddl(conn: sqlite3.Connection) -> dict:
    from sentinel_omega.core.sismicidad import filtro_validos
    return {
        VIVOS: (f"CREATE VIEW IF NOT EXISTS {VIVOS} AS SELECT * FROM TBL_HISTORICO_SISMICO "
                f"WHERE {filtro_validos(conn, tabla='TBL_HISTORICO_SISMICO')}"),
        CATALOGO: (f"CREATE VIEW IF NOT EXISTS {CATALOGO} AS SELECT * FROM tbl_eventos_sismicos_fuente "
                   f"WHERE {filtro_validos(conn)}"),
    }


def asegurar(conn: sqlite3.Connection) -> int:
    """Solo si la tabla base existe (el filtro se arma con sus columnas)."""
    from sentinel_omega.infrastructure.database.vistas_seguras import crear_si_valida
    existentes = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    base = {VIVOS: "TBL_HISTORICO_SISMICO", CATALOGO: "tbl_eventos_sismicos_fuente"}
    return sum(crear_si_valida(conn, v, d) for v, d in _ddl(conn).items()
               if base[v] in existentes)
