"""Lag de anticipación normalizado: los sondeos se guardan, los agregados son vistas.

Hasta el 2026-12-22 `calcular_lags_anticipacion` (entrenamiento completo)
reprobaba cada firma consolidada con la ventana desplazada atrás, promediaba en
memoria y guardaba solo el resultado: `TBL_FIRMAS.lag_promedio_h`/`lag_n` por
firma y `tbl_lag_anticipacion` por clase (promedio, máximo, mínimo, n). Los
sondeos —el único dato que no se puede volver a calcular sin repetir el
barrido— se perdían, y con ellos cualquier otro corte: por bot, por nodo, el
percentil 95.

Medido el 2026-12-22 sobre producción: el promedio y `n_eventos` de las 11
clases salen exactos de `TBL_FIRMAS` (Σ lag·n / Σ n de las firmas específicas);
el máximo y el mínimo NO (son de sondeos sueltos, no de promedios por firma).

Normalizado (directriz del Capitán, 2026-12-22):
- `calc_lag_corrida` — una fila por corrida del cálculo (append-only).
- `calc_lag_sondeo`  — cada sondeo: firma, tipo (`evento` | `calma`), nodo y
                       horas de anticipación detectadas.
- `view_lag_anticipacion_bot` — por bot y clase, de la última corrida (sin
                       corrida: promedio y n desde `TBL_FIRMAS`, extremos NULL).
- `view_lag_anticipacion`     — por clase, con la forma de la tabla vieja.
  Una firma entra al agregado solo si es ESPECÍFICA: ningún sondeo de calma
  suyo emparejó en esa corrida (la regla de siempre).

Antes de la primera corrida nueva NO hay sondeos: la vista por clase muestra
`tbl_lag_anticipacion` tal cual (su máximo y mínimo no se pueden reconstruir y
no se inventan). En cuanto existe una corrida, manda la corrida. La tabla vieja
no se borra (forward-only) y deja de recibir filas.
"""
from __future__ import annotations

import sqlite3
from typing import Iterable, Optional

TABLA_VIEJA = "tbl_lag_anticipacion"
CORRIDA = "calc_lag_corrida"
SONDEO = "calc_lag_sondeo"
VISTA = "view_lag_anticipacion"
VISTA_BOT = "view_lag_anticipacion_bot"
TIPOS = ("evento", "calma")

DDL = (
    # La tabla vieja hace falta como respaldo de la vista en una base nueva.
    f"CREATE TABLE IF NOT EXISTS {TABLA_VIEJA} ("
    "event_class TEXT PRIMARY KEY, lag_promedio_h REAL, lag_max_h REAL, "
    "lag_min_h REAL, n_eventos INTEGER, updated_at TEXT DEFAULT (datetime('now')))",
    f"CREATE TABLE IF NOT EXISTS {CORRIDA} ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT,"
    " inicio TEXT NOT NULL,"
    " fin TEXT,"
    " firmas_evaluadas INTEGER,"
    " sondeos INTEGER)",
    f"CREATE TABLE IF NOT EXISTS {SONDEO} ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT,"
    f" corrida_id INTEGER NOT NULL REFERENCES {CORRIDA}(id),"
    " firma_id INTEGER NOT NULL,"
    " tipo TEXT NOT NULL CHECK (tipo IN ('evento', 'calma')),"
    " id_nodo INTEGER,"
    " lag_h REAL NOT NULL CHECK (lag_h >= 0))",
    f"CREATE INDEX IF NOT EXISTS idx_{SONDEO}_corrida_firma "
    f"ON {SONDEO} (corrida_id, firma_id, tipo)",
)

# Última corrida TERMINADA (con `fin`): una corrida a medias no se muestra.
_ULTIMA = f"(SELECT MAX(id) FROM {CORRIDA} WHERE fin IS NOT NULL)"

# Sondeos de evento de firmas ESPECÍFICAS (ningún sondeo de calma suyo
# emparejó) en la última corrida terminada, con bot y clase de la firma.
_ESPECIFICOS = (
    f"FROM {SONDEO} s JOIN {CORRIDA} c ON c.id = s.corrida_id "
    "JOIN TBL_FIRMAS f ON f.firma_id = s.firma_id "
    f"WHERE s.corrida_id = {_ULTIMA} AND s.tipo = 'evento' "
    f"AND NOT EXISTS (SELECT 1 FROM {SONDEO} k WHERE k.corrida_id = s.corrida_id "
    "AND k.firma_id = s.firma_id AND k.tipo = 'calma') "
)

DDL_VISTA_BOT = (
    f"CREATE VIEW IF NOT EXISTS {VISTA_BOT} AS "
    "SELECT f.bot_name AS bot_name, f.event_class AS event_class, "
    "AVG(s.lag_h) AS lag_promedio_h, MAX(s.lag_h) AS lag_max_h, "
    "MIN(s.lag_h) AS lag_min_h, COUNT(*) AS n_eventos, "
    "COUNT(DISTINCT s.firma_id) AS n_firmas, c.fin AS updated_at "
    + _ESPECIFICOS +
    "GROUP BY f.bot_name, f.event_class "
    # Sin corrida guardada todavía: promedio y n por firma desde TBL_FIRMAS
    # (exactos, medido); máximo y mínimo NO se pueden reconstruir → NULL.
    "UNION ALL "
    "SELECT bot_name, event_class, SUM(lag_promedio_h * lag_n) / SUM(lag_n), "
    "NULL, NULL, SUM(lag_n), COUNT(*), MAX(lag_medido_at) FROM TBL_FIRMAS "
    f"WHERE {_ULTIMA} IS NULL AND lag_n > 0 AND lag_calma_n = 0 "
    "AND lag_promedio_h IS NOT NULL GROUP BY bot_name, event_class"
)

# Por clase: directo de los sondeos (no de la vista por bot, cuyo respaldo
# recorre TBL_FIRMAS entera: 0.98 s medido). Sin corrida: la tabla vieja.
DDL_VISTA = (
    f"CREATE VIEW IF NOT EXISTS {VISTA} AS "
    "SELECT f.event_class AS event_class, AVG(s.lag_h) AS lag_promedio_h, "
    "MAX(s.lag_h) AS lag_max_h, MIN(s.lag_h) AS lag_min_h, "
    "COUNT(*) AS n_eventos, c.fin AS updated_at "
    + _ESPECIFICOS +
    "GROUP BY f.event_class "
    "UNION ALL "
    "SELECT event_class, lag_promedio_h, lag_max_h, lag_min_h, n_eventos, updated_at "
    f"FROM {TABLA_VIEJA} WHERE {_ULTIMA} IS NULL"
)


# Columnas de lag de TBL_FIRMAS que leen las vistas. El entrenamiento las añade
# al medir; aquí también, para que la vista no nazca rota en una base nueva.
COLUMNAS_FIRMAS = (("lag_promedio_h", "REAL"), ("lag_n", "INTEGER DEFAULT 0"),
                   ("lag_medido_at", "TEXT"), ("lag_calma_h", "REAL"),
                   ("lag_calma_n", "INTEGER"))


def asegurar(conn: sqlite3.Connection) -> None:
    """Crea tablas y vistas (idempotente). No hace commit. Las vistas solo se
    crean si son válidas (sin TBL_FIRMAS, no hay vistas de lag)."""
    from sentinel_omega.infrastructure.database.vistas_seguras import crear_si_valida
    for ddl in DDL:
        conn.execute(ddl)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(TBL_FIRMAS)")}
    if cols:
        for nombre, tipo in COLUMNAS_FIRMAS:
            if nombre not in cols:
                conn.execute(f"ALTER TABLE TBL_FIRMAS ADD COLUMN {nombre} {tipo}")
    crear_si_valida(conn, VISTA_BOT, DDL_VISTA_BOT)
    crear_si_valida(conn, VISTA, DDL_VISTA)


def abrir_corrida(conn: sqlite3.Connection) -> int:
    asegurar(conn)
    return conn.execute(
        f"INSERT INTO {CORRIDA} (inicio) VALUES (datetime('now'))").lastrowid


def guardar_sondeos(conn: sqlite3.Connection, corrida_id: int,
                    sondeos: Iterable[tuple]) -> int:
    """`sondeos`: (firma_id, tipo, id_nodo, lag_h). Un valor inválido truena."""
    filas = [(corrida_id, int(f), t, n, float(l)) for f, t, n, l in sondeos]
    conn.executemany(
        f"INSERT INTO {SONDEO} (corrida_id, firma_id, tipo, id_nodo, lag_h) "
        "VALUES (?, ?, ?, ?, ?)", filas)
    return len(filas)


def cerrar_corrida(conn: sqlite3.Connection, corrida_id: int,
                   firmas_evaluadas: int, sondeos: int) -> None:
    conn.execute(
        f"UPDATE {CORRIDA} SET fin = datetime('now'), firmas_evaluadas = ?, "
        "sondeos = ? WHERE id = ?", (firmas_evaluadas, sondeos, corrida_id))


def ultima_corrida(conn: sqlite3.Connection) -> Optional[int]:
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (CORRIDA,)).fetchone():
        return None
    return conn.execute(_ULTIMA[1:-1]).fetchone()[0]
