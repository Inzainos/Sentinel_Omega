"""Tablas por modelo, vistas primero (camino B del inventario, 2026-12-22).

Directriz del Capitán: «los cálculos o cosas que sean de cada modelo, tiene que
tener cada modelo su propia tabla». Siete tablas guardan a todos los bots
juntos, con una columna `bot_name` o `bot`. Partirlas en tablas físicas toca
unos 100 sitios de lectura, el entrenamiento en paralelo y el rebuild; el
camino B (recomendado y elegido) va en dos pasos:

1. **Ahora:** una vista por tabla con todos los bots (`view_firmas`, …) y una
   por bot (`view_firmas_padre`, …). TODOS los lectores pasan a las vistas;
   los escritores siguen en la tabla base.
2. **Después, bot por bot:** la tabla física de cada bot sustituye a su vista
   por bot, y la vista de todos pasa a ser la unión de las tablas por bot. Los
   lectores ya no se tocan.

`TBL_JUEZ_AUDITORIA` es la tabla del JUEZ (que audita a todos), no de un bot:
se queda ENTERA y físicamente no se parte (decisión del Capitán, 2026-12-22).
Tiene sus vistas por bot (`view_juez_auditoria_<bot>`) como las demás.

Una vista solo se crea si su tabla base ya existe y la vista es válida
(`vistas_seguras.crear_si_valida`): una vista rota tumba cualquier `ALTER TABLE
… RENAME/DROP COLUMN` de la base. Las tablas que se crean al vuelo vuelven a
pedir sus vistas a `asegurar` al crearse.
"""
from __future__ import annotations

import sqlite3
from typing import Dict, Optional, Tuple

BOTS_ACTIVOS: Tuple[str, ...] = ("alfa1", "alfa2", "beta1", "beta2", "delta",
                                 "omega", "loki", "padre")
# Retirado el 2026-10-18; su historia se conserva (peso en sombra, competencia).
BOTS_RETIRADOS: Tuple[str, ...] = ("jupiter",)
BOTS: Tuple[str, ...] = BOTS_ACTIVOS + BOTS_RETIRADOS

# nombre lógico → (tabla base, columna del bot)
TABLAS: Dict[str, Tuple[str, str]] = {
    "firmas": ("TBL_FIRMAS", "bot_name"),
    "pesos_bots": ("TBL_PESOS_BOTS", "bot_name"),
    "sesgo_aprendizaje": ("tbl_sesgo_aprendizaje", "bot"),
    "peso_sombra": ("tbl_peso_sombra", "bot_name"),
    "competencia": ("tbl_competencia_historico", "bot_name"),
    "bandas_lugar_lectura": ("tbl_bandas_lugar_lectura", "bot"),
    # Del Juez: se queda ENTERA (decisión del Capitán, 2026-12-22) y se lee por
    # bot con vistas. Sus escritores y lectores siguen en la tabla base; la fase
    # viva la protegen los triggers de `juez_guardas`.
    "juez_auditoria": ("TBL_JUEZ_AUDITORIA", "bot_name"),
}
# Hija de TBL_FIRMAS: el bot es el de su firma.
EVENTOS = "firma_eventos"


def vista(nombre: str, bot: Optional[str] = None) -> str:
    """Nombre validado de la vista (de todos, o de un bot). Nunca se arma un
    nombre de tabla con un texto que no esté en la lista."""
    if nombre not in TABLAS and nombre != EVENTOS:
        raise ValueError(f"tabla por modelo desconocida: {nombre!r}")
    if bot is None:
        return f"view_{nombre}"
    if bot not in BOTS:
        raise ValueError(f"bot desconocido: {bot!r}")
    return f"view_{nombre}_{bot}"


def ddl() -> list:
    """(nombre de la vista, CREATE VIEW) de todas las vistas por modelo."""
    sentencias = []
    for nombre, (tabla, col) in TABLAS.items():
        v = vista(nombre)
        sentencias.append((v, f"CREATE VIEW IF NOT EXISTS {v} AS SELECT * FROM {tabla}"))
        for bot in BOTS:
            v = vista(nombre, bot)
            sentencias.append((v, f"CREATE VIEW IF NOT EXISTS {v} AS "
                                  f"SELECT * FROM {tabla} WHERE {col} = '{bot}'"))
    v = vista(EVENTOS)
    sentencias.append((v, f"CREATE VIEW IF NOT EXISTS {v} AS SELECT * FROM tbl_firma_eventos"))
    for bot in BOTS:
        v = vista(EVENTOS, bot)
        sentencias.append((v, f"CREATE VIEW IF NOT EXISTS {v} AS "
                              "SELECT e.* FROM tbl_firma_eventos e "
                              "JOIN TBL_FIRMAS f ON f.firma_id = e.firma_id "
                              f"WHERE f.bot_name = '{bot}'"))
    return sentencias


def asegurar(conn: sqlite3.Connection) -> int:
    """Crea las vistas cuya tabla base ya existe (idempotente) y devuelve
    cuántas quedaron. Las de tablas que se crean al vuelo las vuelve a pedir
    su creador. No hace commit."""
    from sentinel_omega.infrastructure.database.vistas_seguras import crear_si_valida
    return sum(crear_si_valida(conn, v, s) for v, s in ddl())


def bots_sin_vista(conn: sqlite3.Connection) -> Dict[str, list]:
    """Bots que aparecen en una tabla compartida y no tienen vista propia: sus
    filas solo se verían en la vista de todos. Medido el 2026-12-22: ninguno."""
    fuera: Dict[str, list] = {}
    existentes = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    for nombre, (tabla, col) in TABLAS.items():
        if tabla not in existentes:
            continue
        otros = [r[0] for r in conn.execute(
            f"SELECT DISTINCT {col} FROM {tabla} WHERE {col} NOT IN "
            f"({', '.join('?' for _ in BOTS)}) OR {col} IS NULL", BOTS)]
        if otros:
            fuera[nombre] = otros
    return fuera
