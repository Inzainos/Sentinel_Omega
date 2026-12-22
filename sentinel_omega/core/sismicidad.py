"""
Bloque horario sísmico — definición única y canónica.

Maneja la distinción entre sismos grandes (M≥4.5) y chicos (2.5≤M<4.5),
el recálculo de bloques hora×nodo, y el marcado de duplicados USGS.
"""
import sqlite3
import math
from typing import Dict, List, Tuple
from datetime import datetime, timedelta, timezone

# ─── Constantes de magnitud ──────────────────────────────────────────────
MAG_GRANDE = 4.5
MAG_CHICO_MIN = 2.5

# ─── Desde cuándo está completo el catálogo de chicos en la base ─────────
CHICOS_DESDE = "2013-01-01"

# ─── Constantes para marcado de repetidos ────────────────────────────────
REPETIDO_SEG = 16.0
REPETIDO_KM = 100.0
REPETIDO_DMAG = 0.6

# ─── Redes que se consideran preliminares (centros de aviso de tsunami) ─────
# pt = Pacific Tsunami Warning Center, at = US National Tsunami Warning Center
REDES_PRELIMINARES = {"pt", "at"}

# ─── Tabla materializada (ETL desde el catálogo, 2026-12-22) ─────────────
# `tbl_historico_sismico_raw` era un CÁLCULO con nombre de crudo: el conteo
# por hora y nodo de `tbl_eventos_sismicos_fuente`. Medido el 2026-12-22: se
# reproduce exacto desde el catálogo (412,375 bloques, 0 valores distintos;
# solo sobraban 10 bloques en cero que `refrescar_bloque` dejaba en vez de
# borrar). Ahora la escribe SOLO este ETL —reconstrucción completa o
# refresco por bloque— y se llama por lo que es. La vieja no se borra
# (forward-only) y deja de recibir filas.
TABLA = "mat_sismicidad_hora_nodo"
TABLA_VIEJA = "tbl_historico_sismico_raw"

DDL_TABLA = f"""
    CREATE TABLE IF NOT EXISTS {TABLA} (
        timestamp_blk  TEXT    NOT NULL,
        id_nodo        INTEGER NOT NULL,
        sismo_count    INTEGER NOT NULL,
        chicos_count   INTEGER NOT NULL,
        sismo_max_mag  REAL    NOT NULL,
        PRIMARY KEY (timestamp_blk, id_nodo),
        CHECK (sismo_count > 0 OR chicos_count > 0)
    )
"""

# ─── Fragmento SQL compartido (semántica del bloque) ─────────────────────
# Se usa tanto en refrescar_bloque como en reconstruir_todo.
# NOTA: se construye dinámicamente según las columnas existentes.

# Para INSERT/UPSERT en la tabla materializada
SQL_UPSERT_BLOQUE = f"""
    INSERT INTO {TABLA}
        (timestamp_blk, id_nodo, sismo_count, chicos_count, sismo_max_mag)
    VALUES (?, ?, ?, ?, ?)
    ON CONFLICT(timestamp_blk, id_nodo) DO UPDATE SET
        sismo_count = excluded.sismo_count,
        chicos_count = excluded.chicos_count,
        sismo_max_mag = excluded.sismo_max_mag
"""


def _build_sql_bloque(conn: sqlite3.Connection) -> str:
    """Construye el SQL para consultar el bloque de forma defensiva."""
    filtro = filtro_validos(conn)
    where_extra = ["id_nodo = ?", "time_utc >= ?", "time_utc < ?", "mag IS NOT NULL", "mag >= ?"]
    if filtro != "1=1":
        where_extra.append(filtro)

    where_clause = " AND ".join(where_extra)

    return f"""
        SELECT
            SUM(CASE WHEN mag >= ? THEN 1 ELSE 0 END) AS sismo_count,
            SUM(CASE WHEN mag >= ? AND mag < ? THEN 1 ELSE 0 END) AS chicos_count,
            MAX(mag) AS sismo_max_mag
        FROM tbl_eventos_sismicos_fuente
        WHERE {where_clause}
    """


def _build_sql_reconstruir(conn: sqlite3.Connection) -> str:
    """Construye el SQL para reconstruir todo de forma defensiva."""
    filtro = filtro_validos(conn)
    where_extra = ["mag IS NOT NULL", "mag >= ?"]
    if filtro != "1=1":
        where_extra.append(filtro)

    where_clause = " AND ".join(where_extra)

    return f"""
        SELECT
            strftime('%Y-%m-%d %H:00', time_utc) AS timestamp_blk,
            id_nodo,
            SUM(CASE WHEN mag >= ? THEN 1 ELSE 0 END) AS sismo_count,
            SUM(CASE WHEN mag >= ? AND mag < ? THEN 1 ELSE 0 END) AS chicos_count,
            MAX(mag) AS sismo_max_mag
        FROM tbl_eventos_sismicos_fuente
        WHERE {where_clause}
        GROUP BY timestamp_blk, id_nodo
        HAVING sismo_count > 0 OR chicos_count > 0
    """


def _tiene_columna(conn: sqlite3.Connection, tabla: str, columna: str) -> bool:
    """Verifica si una tabla tiene una columna (PRAGMA table_info)."""
    try:
        filas = conn.execute(f"PRAGMA table_info({tabla})").fetchall()
        return any(r[1] == columna for r in filas)
    except sqlite3.Error:
        return False


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Distancia en km entre dos puntos (fórmula haversine)."""
    R = 6371.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * R * math.asin(min(1.0, math.sqrt(a)))


def red_de(usgs_id: str) -> str:
    """
    Extrae la red de un usgs_id.

    La red son las letras iniciales del id:
    - 'us7000u5rr' → 'us'
    - 'aka2026ymx' → 'aka'
    - 'ssnmx:...' → 'ssnmx'
    Si el id no empieza con letras, sus dos primeros caracteres.
    """
    if not usgs_id:
        return ""
    # Tomar letras iniciales
    i = 0
    while i < len(usgs_id) and usgs_id[i].isalpha():
        i += 1
    if i > 0:
        return usgs_id[:i].lower()
    # Si no empieza con letras, primeros dos caracteres
    return usgs_id[:2].lower()


def _parse_time_utc(t: str) -> float:
    """
    Convierte time_utc (YYYY-MM-DD HH:MM:SS.ffffff) a timestamp UTC (float).

    Acepta con y sin microsegundos usando datetime.fromisoformat.
    """
    # fromisoformat acepta ambos formatos: con y sin microsegundos
    dt = datetime.fromisoformat(t)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def refrescar_bloque(conn: sqlite3.Connection, blk: str, id_nodo: int) -> None:
    """
    Recalcula UN bloque (hora, nodo) desde la fuente con UPSERT.

    blk: 'YYYY-MM-DD HH:00' (inicio de la hora UTC)
    """
    # Asegurar que las columnas necesarias existan (idempotente)
    asegurar_columnas(conn)

    blk_dt = datetime.strptime(blk, "%Y-%m-%d %H:%M")
    blk_dt = blk_dt.replace(tzinfo=timezone.utc)
    blk_inicio = blk_dt.strftime("%Y-%m-%d %H:%M:%S.%f")
    blk_fin = (blk_dt + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S.%f")

    sql = _build_sql_bloque(conn)
    fila = conn.execute(
        sql,
        (MAG_GRANDE, MAG_CHICO_MIN, MAG_GRANDE, id_nodo, blk_inicio, blk_fin, MAG_CHICO_MIN),
    ).fetchone()

    # Determinar conteos
    if not fila or (fila[0] is None and fila[1] is None and fila[2] is None):
        sismo_count = 0
        chicos_count = 0
        sismo_max_mag = None
    else:
        sismo_count = int(fila[0] or 0)
        chicos_count = int(fila[1] or 0)
        sismo_max_mag = float(fila[2]) if fila[2] is not None else None

    # Solo hay fila si al menos un sismo cuenta (grande o chico)
    if sismo_count > 0 or chicos_count > 0:
        conn.execute(
            SQL_UPSERT_BLOQUE,
            (blk, id_nodo, sismo_count, chicos_count, sismo_max_mag),
        )
    else:
        # Bloque que se quedó sin sismos (repetido marcado, retiro de USGS):
        # se BORRA, igual que no existe en una reconstrucción. Antes quedaba
        # una fila en ceros que la reconstrucción no produce.
        conn.execute(
            f"DELETE FROM {TABLA} WHERE timestamp_blk = ? AND id_nodo = ?",
            (blk, id_nodo),
        )


def reconstruir_todo(conn: sqlite3.Connection) -> int:
    """
    Rehace la tabla completa desde la fuente (DELETE + INSERT SELECT en la misma
    transacción, sin commit propio; el que llama hace commit).

    Devuelve el número de filas insertadas.
    """
    conn.execute(DDL_TABLA)
    conn.execute(f"DELETE FROM {TABLA}")

    cursor = conn.execute(
        f"INSERT INTO {TABLA} "
        "(timestamp_blk, id_nodo, sismo_count, chicos_count, sismo_max_mag) "
        + _build_sql_reconstruir(conn),
        (MAG_GRANDE, MAG_CHICO_MIN, MAG_GRANDE, MAG_CHICO_MIN))
    return cursor.rowcount


def marcar_repetidos(conn: sqlite3.Connection, usgs_id: str) -> List[Tuple[str, str, int]]:
    """
    Dado un usgs_id recién insertado, busca otros sismos NO marcados que sean
    duplicados (|Δt| <= REPETIDO_SEG, distancia < REPETIDO_KM, |Δmag| <= REPETIDO_DMAG)
    y les pone duplicado_de = usgs_id (gana el recién llegado).

    Reglas (calibradas contra catálogo oficial 2013-2026):
    - Filtra por rango de time_utc (± REPETIDO_SEG) en el SQL, no por id_nodo.
    - Las REDES deben ser DISTINTAS (red_de): misma red = réplicas reales, no duplicados.
      Sin esta condición se confundían 1,745 pares reales; con ella, 169, y se hallan 1,927 repetidos.
    - Excepción: si el recién llegado es 'ssnmx', gana el que ya estaba: se marca
      el 'ssnmx' con duplicado_de = id del otro.
    - Si el recién llegado trae magnitud NULL, no marca nada.

    Devuelve lista de (usgs_id_marcado, time_utc, id_nodo).
    """
    # Obtener datos del sismo recién insertado
    fila_nuevo = conn.execute(
        "SELECT time_utc, lat, lon, mag, id_nodo FROM tbl_eventos_sismicos_fuente WHERE usgs_id = ?",
        (usgs_id,),
    ).fetchone()

    if not fila_nuevo:
        return []

    t_nuevo_str, lat_nuevo, lon_nuevo, mag_nuevo, id_nodo_nuevo = fila_nuevo

    # Si el recién llegado trae magnitud NULL, no marca nada
    if mag_nuevo is None:
        return []

    t_nuevo = _parse_time_utc(t_nuevo_str)
    red_nueva = red_de(usgs_id)

    # Buscar candidatos por rango de tiempo (± REPETIDO_SEG), no por id_nodo
    t_min = datetime.fromtimestamp(t_nuevo - REPETIDO_SEG, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")
    t_max = datetime.fromtimestamp(t_nuevo + REPETIDO_SEG, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")

    filtro = filtro_validos(conn)
    where_extra = [
        "usgs_id != ?",
        "mag IS NOT NULL",
        "time_utc >= ?",
        "time_utc <= ?",
    ]
    if filtro != "1=1":
        where_extra.append(filtro)

    where_clause = " AND ".join(where_extra)

    candidatos = conn.execute(
        f"""
        SELECT usgs_id, time_utc, lat, lon, mag, id_nodo
        FROM tbl_eventos_sismicos_fuente
        WHERE {where_clause}
        """,
        (usgs_id, t_min, t_max),
    ).fetchall()

    marcados = []
    for usgs_id_cand, t_cand_str, lat_cand, lon_cand, mag_cand, id_nodo_cand in candidatos:
        # Red distinta: misma red = réplicas reales, no duplicados
        red_cand = red_de(usgs_id_cand)
        if red_cand == red_nueva:
            continue

        t_cand = _parse_time_utc(t_cand_str)
        dt = abs(t_nuevo - t_cand)
        if dt > REPETIDO_SEG:
            continue
        dmag = abs(mag_nuevo - mag_cand)
        if dmag > REPETIDO_DMAG:
            continue
        dist = _haversine_km(lat_nuevo, lon_nuevo, lat_cand, lon_cand)
        if dist >= REPETIDO_KM:
            continue

        # Es duplicado: marcar
        # Excepción: si el recién llegado es 'ssnmx', gana el que ya estaba
        if red_nueva == "ssnmx":
            # Marcar el ssnmx (recién llegado) como duplicado del candidato
            conn.execute(
                "UPDATE tbl_eventos_sismicos_fuente SET duplicado_de = ? WHERE usgs_id = ?",
                (usgs_id_cand, usgs_id),
            )
            marcados.append((usgs_id, t_nuevo_str, id_nodo_nuevo))
        else:
            # Normal: gana el recién llegado
            conn.execute(
                "UPDATE tbl_eventos_sismicos_fuente SET duplicado_de = ? WHERE usgs_id = ?",
                (usgs_id, usgs_id_cand),
            )
            marcados.append((usgs_id_cand, t_cand_str, id_nodo_cand))

    return marcados


def filtro_validos(conn: sqlite3.Connection, alias: str = "",
                   tabla: str = "tbl_eventos_sismicos_fuente") -> str:
    """Condición SQL que deja solo sismos vigentes: ni repetidos ni no-sismos.

    Sirve para la fuente y para `TBL_HISTORICO_SISMICO`. Solo menciona columnas
    que existan (una base vieja puede no tenerlas); si no hay ninguna, '1=1'.
    """
    cols = {r[1] for r in conn.execute(f"PRAGMA table_info({tabla})")}
    pref = f"{alias}." if alias else ""
    condiciones = []
    if "duplicado_de" in cols:
        condiciones.append(f"{pref}duplicado_de IS NULL")
    if "event_type" in cols:
        condiciones.append(
            f"({pref}event_type IS NULL OR {pref}event_type = 'earthquake')")
    return " AND ".join(condiciones) if condiciones else "1=1"


def asegurar_tabla(conn: sqlite3.Connection) -> int:
    """Crea la tabla materializada y sus índices (idempotente). Si no existía
    y el catálogo sí, la llena desde el catálogo. Devuelve las filas
    materializadas (0 si ya existía). No hace commit."""
    existia = _tiene_columna(conn, TABLA, "timestamp_blk")
    conn.execute(DDL_TABLA)
    # Las dos búsquedas del entrenamiento (por nodo y ventana; por magnitud).
    conn.execute(f"CREATE INDEX IF NOT EXISTS idx_{TABLA}_nodo_blk ON {TABLA} "
                 "(id_nodo, timestamp_blk, sismo_count, sismo_max_mag, chicos_count)")
    conn.execute(f"CREATE INDEX IF NOT EXISTS idx_{TABLA}_mag ON {TABLA} (sismo_max_mag)")
    if existia or not _tiene_columna(conn, "tbl_eventos_sismicos_fuente", "usgs_id"):
        return 0
    return reconstruir_todo(conn)


def asegurar_columnas(conn: sqlite3.Connection) -> None:
    """
    Añade columnas necesarias si faltan (idempotente).
    - chicos_count INTEGER en tbl_historico_sismico_raw (SIN DEFAULT 0: NULL = no medido)
    - duplicado_de TEXT en tbl_eventos_sismicos_fuente y TBL_HISTORICO_SISMICO
    El índice idx_eventos_sismicos_fuente_time ya existe en el esquema canónico (schema_topologia_cascada.sql).
    Si una tabla no existe, no hace nada con ella.
    """
    # tbl_historico_sismico_raw (vieja) → chicos_count (SIN DEFAULT 0)
    if _tiene_columna(conn, "tbl_historico_sismico_raw", "timestamp_blk"):
        if not _tiene_columna(conn, "tbl_historico_sismico_raw", "chicos_count"):
            conn.execute(
                "ALTER TABLE tbl_historico_sismico_raw ADD COLUMN chicos_count INTEGER"
            )

    # tbl_eventos_sismicos_fuente → duplicado_de
    if _tiene_columna(conn, "tbl_eventos_sismicos_fuente", "usgs_id"):
        if not _tiene_columna(conn, "tbl_eventos_sismicos_fuente", "duplicado_de"):
            conn.execute(
                "ALTER TABLE tbl_eventos_sismicos_fuente ADD COLUMN duplicado_de TEXT"
            )

    # TBL_HISTORICO_SISMICO → duplicado_de (la lee el Juez)
    if _tiene_columna(conn, "TBL_HISTORICO_SISMICO", "event_id"):
        if not _tiene_columna(conn, "TBL_HISTORICO_SISMICO", "duplicado_de"):
            conn.execute(
                "ALTER TABLE TBL_HISTORICO_SISMICO ADD COLUMN duplicado_de TEXT"
            )

    # La materializada (2026-12-22): se crea y, la primera vez, se llena desde
    # el catálogo — al final, cuando `duplicado_de` ya existe para el filtro.
    asegurar_tabla(conn)


def asegurar_indices(conn: sqlite3.Connection) -> None:
    """Índices de las dos búsquedas que el entrenamiento repite por evento.

    Medido el 2026-12-16 con 502,768 sismos: bloque de 14 días 0,07 → 0,01 ms;
    395 días de la fuente 1,04 → 0,38 ms.
    """
    asegurar_tabla(conn)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_fuente_nodo_tiempo_mag ON "
        "tbl_eventos_sismicos_fuente"
        "(id_nodo, time_utc, mag, event_type, duplicado_de)")


# Marcas de tiempo, en días antes del evento, de cada ventana de conteo.
_DIAS_RECIENTE, _DIAS_MES, _DIAS_FONDO = 7, 30, 395


def rasgos_por_tamano(conn: sqlite3.Connection, ts_evento: str,
                      id_nodo: int) -> Dict[str, float]:
    """El ritmo del nodo antes de `ts_evento`, con grandes y chicos por separado.

    Para `grandes` (M≥4.5) y `chicos` (2.5≤M<4.5): conteo y máximo de 7 y 30
    días, lo normal del nodo (`anual`: los 365 días previos a esos 30), cuánto
    se sale de lo normal (`z7`, `z30`) y si se acelera (`acel`: 7 días contra
    los 23 anteriores). De los chicos, además, 336 h y 72 h.

    Cero sismos es una medición y va como 0; el máximo de cero sismos no existe
    y se omite. Antes de que el catálogo chico cubra los 395 días, los
    `chicos_*` se omiten y `chicos_medidos` vale 0: ahí no hubo calma, no hubo
    quien mirara. El sismo que se predice no entra (`time_utc < ts_evento`).
    """
    if not _tiene_columna(conn, "tbl_eventos_sismicos_fuente", "time_utc"):
        return {}
    fin = datetime.fromisoformat(str(ts_evento)).replace(tzinfo=None)

    def hace(**lapso) -> str:
        return (fin - timedelta(**lapso)).strftime("%Y-%m-%d %H:%M:%S")

    filas = conn.execute(
        "SELECT time_utc, mag FROM tbl_eventos_sismicos_fuente "
        "WHERE id_nodo = ? AND time_utc >= ? AND time_utc < ? AND mag >= ? "
        f"AND {filtro_validos(conn)}",
        (id_nodo, hace(days=_DIAS_FONDO), hace(), MAG_CHICO_MIN)).fetchall()

    def ventana(sismos, **lapso):
        corte = hace(**lapso)
        mags = [m for t, m in sismos if t >= corte]
        return len(mags), (max(mags) if mags else None)

    medidos = fin >= datetime.fromisoformat(CHICOS_DESDE) + timedelta(
        days=_DIAS_FONDO)
    out: Dict[str, float] = {"chicos_medidos": float(medidos)}
    grupos = {"grandes": [f for f in filas if f[1] >= MAG_GRANDE]}
    if medidos:
        grupos["chicos"] = [f for f in filas if f[1] < MAG_GRANDE]
    for g, sismos in grupos.items():
        n7, max7 = ventana(sismos, days=_DIAS_RECIENTE)
        n30, max30 = ventana(sismos, days=_DIAS_MES)
        anual = len(sismos) - n30
        out.update({f"{g}_n7": float(n7), f"{g}_n30": float(n30),
                    f"{g}_anual": float(anual)})
        if max7 is not None:
            out[f"{g}_max7"] = float(max7)
        if max30 is not None:
            out[f"{g}_max30"] = float(max30)
        for n, dias in ((n7, _DIAS_RECIENTE), (n30, _DIAS_MES)):
            normal = anual * dias / 365.0
            out[f"{g}_z{dias}"] = (n - normal) / math.sqrt(normal + 1.0)
        out[f"{g}_acel"] = (
            math.log((n7 + 0.5) / _DIAS_RECIENTE)
            - math.log((n30 - n7 + 0.5) / (_DIAS_MES - _DIAS_RECIENTE)))
    if medidos:
        n336, max336 = ventana(grupos["chicos"], hours=336)
        out["chicos_n336h"] = float(n336)
        if max336 is not None:
            out["chicos_max336h"] = float(max336)
        out["chicos_n72h"] = float(ventana(grupos["chicos"], hours=72)[0])
    return out
