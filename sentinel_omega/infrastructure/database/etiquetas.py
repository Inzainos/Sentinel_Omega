"""Dimensiones de etiqueta: bot y clase de evento (3NF, 2026-12-22).

`bot_name` y `event_class` se repiten como texto libre en una veintena de
tablas. Nada impedía escribir una etiqueta que no existe («Padre», «SISMO_M8»)
y que quedara fuera de toda consulta sin aviso.

- `dim_bot`: un renglón por bot, con su familia (`GeodynamicPadre.FAMILY_MAP`; el
  Padre y los retirados no tienen) y si está activo (`por_modelo`).
- `dim_clase_evento`: un renglón por clase, DERIVADO de los clasificadores de
  `core/clases_evento.py` (la única definición). Los umbrales salen de sondear
  el clasificador: `umbral_min` es el primer valor que cae en la clase y
  `umbral_max` el primero que ya no (exclusivo). La clase más baja de cada
  dominio no tiene piso en el clasificador (todo lo de abajo cae en ella) y su
  `umbral_min` queda NULL; el piso real lo pone la ingesta, no esta tabla.
- `view_etiquetas_sin_dim`: (tabla, columna, valor, filas) de cada etiqueta
  escrita en la base que no está en su dimensión. Vacía = sano.

Los escritores no cambian: SQLite no deja añadir una llave foránea a una tabla
que ya existe sin rehacerla, y eso son 40 M de filas del Juez. La vista es la
comprobación. El código manda: cada `asegurar` actualiza los renglones desde el
código y nunca borra uno (una etiqueta retirada se queda, como jupiter).
"""
from __future__ import annotations

import sqlite3
from typing import Dict, List, Optional, Tuple

from sentinel_omega.infrastructure.database.vistas_seguras import crear_si_valida

DIM_BOT = "dim_bot"
DIM_CLASE = "dim_clase_evento"
VISTA_SIN_DIM = "view_etiquetas_sin_dim"

# Tablas vivas (sin respaldos ni experimentos) que guardan cada etiqueta.
TABLAS_BOT: Tuple[Tuple[str, str], ...] = (
    ("TBL_FIRMAS", "bot_name"), ("TBL_JUEZ_AUDITORIA", "bot_name"),
    ("TBL_PESOS_BOTS", "bot_name"), ("tbl_sesgo_aprendizaje", "bot"),
    ("tbl_firmas_menores", "bot_name"), ("tbl_competencia_historico", "bot_name"),
    ("tbl_peso_sombra", "bot_name"), ("tbl_bandas_lugar_voz", "bot"),
    ("tbl_bandas_lugar_examen", "bot"), ("tbl_bandas_lugar_lectura", "bot"),
)
TABLAS_CLASE: Tuple[Tuple[str, str], ...] = tuple(
    (t, "event_class") for t in (
        "TBL_FIRMAS", "tbl_eventos_no_sismicos", "tbl_patrones_correlacion",
        "tbl_correlaciones_padre", "tbl_correlaciones_omega",
        "tbl_orden_precursores", "tbl_secuencia_nodos", "tbl_firmas_menores",
        "tbl_cimatica_biblioteca", "tbl_cimatica_bib_eventos",
        "tbl_eventos_schumann", "tbl_cimatica_patrones", "tbl_lag_anticipacion",
    ))

_DDL_BOT = f"""
CREATE TABLE IF NOT EXISTS {DIM_BOT} (
    bot_name TEXT PRIMARY KEY,
    familia  TEXT,
    activo   INTEGER NOT NULL CHECK (activo IN (0, 1))
)"""
_DDL_CLASE = f"""
CREATE TABLE IF NOT EXISTS {DIM_CLASE} (
    event_class TEXT PRIMARY KEY,
    dominio     TEXT NOT NULL CHECK (dominio IN ('sismo', 'erupcion', 'tormenta')),
    unidad      TEXT NOT NULL CHECK (unidad IN ('M', 'VEI', 'Kp')),
    umbral_min  REAL,
    umbral_max  REAL,
    prioridad   INTEGER NOT NULL CHECK (prioridad IN (0, 1)),
    rango       INTEGER NOT NULL CHECK (rango >= 0),
    exigible    INTEGER CHECK (exigible IN (0, 1)),
    descripcion TEXT NOT NULL,
    CHECK (umbral_min IS NULL OR umbral_max IS NULL OR umbral_min < umbral_max)
)"""

# (dominio, unidad, clasificador, tope del sondeo). Paso 0.01: los cortes del
# código están en décimas.
def _dominios():
    from sentinel_omega.core import clases_evento as ce
    return (("sismo", "M", ce._event_class, 12.0),
            ("erupcion", "VEI", ce._event_class_volcanico, 8.0),
            ("tormenta", "Kp", ce._event_class_solar, 9.0))


def filas_bot() -> List[Tuple[str, Optional[str], int]]:
    from sentinel_omega.infrastructure.database import por_modelo
    from sentinel_omega.layers.geodynamic.padre.agent import GeodynamicPadre
    fam = GeodynamicPadre.FAMILY_MAP
    return ([(b, fam.get(b), 1) for b in por_modelo.BOTS_ACTIVOS]
            + [(b, fam.get(b), 0) for b in por_modelo.BOTS_RETIRADOS])


def filas_clase() -> List[tuple]:
    from sentinel_omega.core import clases_evento as ce
    from sentinel_omega.infrastructure.messaging import lenguaje_claro as lc
    filas = []
    for dominio, unidad, clasificar, tope in _dominios():
        primero: Dict[str, float] = {}
        orden: List[str] = []
        for i in range(int(tope * 100) + 1):
            v = i / 100
            c = clasificar(v)
            if c not in primero:
                primero[c] = v
                orden.append(c)
        for k, c in enumerate(orden):
            vmin = None if k == 0 else primero[c]
            vmax = primero[orden[k + 1]] if k + 1 < len(orden) else None
            exig = lc.evento_exigible(c)
            desc = lc.evento_txt(c)
            if desc == c:
                raise ValueError(f"{c} no tiene texto en lenguaje_claro")
            filas.append((c, dominio, unidad, vmin, vmax,
                          int(ce.es_prioridad(c)), ce.rango_clase(c),
                          None if exig is None else int(exig), desc))
    return filas


def _columnas(conn: sqlite3.Connection, tabla: str) -> set:
    return {r[1] for r in conn.execute(f'PRAGMA table_info("{tabla}")')}


def _sql_sin_dim(conn: sqlite3.Connection) -> Optional[str]:
    partes = []
    for pares, dim, llave in ((TABLAS_BOT, DIM_BOT, "bot_name"),
                              (TABLAS_CLASE, DIM_CLASE, "event_class")):
        for tabla, col in pares:
            if col not in _columnas(conn, tabla):
                continue
            partes.append(
                f"SELECT '{tabla}' AS tabla, '{col}' AS columna, {col} AS valor, "
                f"COUNT(*) AS filas FROM \"{tabla}\" WHERE {col} IS NOT NULL "
                f"AND {col} NOT IN (SELECT {llave} FROM {dim}) GROUP BY {col}")
    return " UNION ALL ".join(partes) if partes else None


def asegurar(conn: sqlite3.Connection) -> None:
    """Crea y sincroniza las dos dimensiones y rehace la vista de control.
    No hace commit."""
    conn.execute(_DDL_BOT)
    conn.execute(_DDL_CLASE)
    conn.executemany(
        f"INSERT INTO {DIM_BOT} (bot_name, familia, activo) VALUES (?,?,?) "
        "ON CONFLICT(bot_name) DO UPDATE SET familia=excluded.familia, "
        "activo=excluded.activo", filas_bot())
    conn.executemany(
        f"INSERT INTO {DIM_CLASE} (event_class, dominio, unidad, umbral_min, "
        "umbral_max, prioridad, rango, exigible, descripcion) "
        "VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(event_class) DO UPDATE SET "
        "dominio=excluded.dominio, unidad=excluded.unidad, "
        "umbral_min=excluded.umbral_min, umbral_max=excluded.umbral_max, "
        "prioridad=excluded.prioridad, rango=excluded.rango, "
        "exigible=excluded.exigible, descripcion=excluded.descripcion",
        filas_clase())
    # La lista de tablas presentes cambia con la base: la vista se rehace.
    conn.execute(f"DROP VIEW IF EXISTS {VISTA_SIN_DIM}")
    sql = _sql_sin_dim(conn)
    if sql:
        crear_si_valida(conn, VISTA_SIN_DIM,
                        f"CREATE VIEW IF NOT EXISTS {VISTA_SIN_DIM} AS {sql}")


def sin_dimension(conn: sqlite3.Connection) -> List[tuple]:
    """Etiquetas escritas que no están en su dimensión (vacío = sano). Sin la
    vista lanza: «no se pudo revisar» no es «está sano»."""
    return conn.execute(f"SELECT * FROM {VISTA_SIN_DIM}").fetchall()
