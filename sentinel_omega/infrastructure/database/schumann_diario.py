"""Corte diario de Schumann en 3NF: hechos por API, hijas, intentos y una vista.

Hasta el 2026-12-22 todo vivía en `tbl_schumann_diario` (fecha PRIMARY KEY +
columna `fuente`). Defectos medidos sobre sus 59 filas:
- Tomsk (WPC, %) y ResonanceOne (índice, escala NO comparable) compartían la
  columna `actividad`, y solo cabía una por día;
- los INTENTOS fallidos (`tomsk_fallido`, `sin_dato_historico`, 10 filas)
  ocupaban la fila del día como si fueran medición, con `actividad` NULL;
- las 43 filas del corte de Tomsk repetían constantes de la FUENTE
  (calidad 'live', confianza 100, sesgo 0, escala 'wpc_tomsk_pct');
- `atraso_segundos` se guardaba aunque sale de `tomado_en − fuente_timestamp`;
- 4 filas de ResonanceOne guardaban `frecuencia_hz = 7.83`, el nominal que
  el fallback dejó de devolver el 2026-11-13 por no ser medición.

Modelo normalizado (diseño documentado v6.0: `dim_*` + `fact_*` + `view_*`;
directriz del Capitán 2026-12-22):
- `dim_fuentes_api`                        — escala/unidad/endpoint por fuente.
- `fact_schumann_tomsk`                    — Tomsk: (fecha, via, actividad).
- `fact_schumann_tomsk_archivo`            — procedencia de las filas de archivo.
- `fact_schumann_resonanceone`             — ResonanceOne, con lo que su API da
                                             POR medición (calidad, confianza,
                                             sesgo, escala de calibración).
- `fact_schumann_resonanceone_archivo`     — procedencia de archivo.
- `fact_schumann_{tomsk,resonanceone}_cuarentena` — anotación, no medición.
- `fact_schumann_intentos`                 — días sin dato (bitácora).
- `view_schumann_diario`                   — una fila por día con la forma de
  la tabla vieja (Tomsk primero, luego ResonanceOne, luego el intento),
  `atraso_segundos` calculado y `actividad_tomsk`/`actividad_resonanceone`.

`tbl_schumann_diario` NO se borra (forward-only): deja de recibir filas y su
historia se copia una vez, al crear las tablas nuevas. El 7.83 no se copia.
"""
from __future__ import annotations

import logging
import sqlite3
from typing import Any, Dict, Optional

from sentinel_omega.infrastructure.database import dimensiones

logger = logging.getLogger(__name__)

TOMSK = "fact_schumann_tomsk"
TOMSK_ARCHIVO = "fact_schumann_tomsk_archivo"
TOMSK_CUARENTENA = "fact_schumann_tomsk_cuarentena"
R1 = "fact_schumann_resonanceone"
R1_ARCHIVO = "fact_schumann_resonanceone_archivo"
R1_CUARENTENA = "fact_schumann_resonanceone_cuarentena"
INTENTOS = "fact_schumann_intentos"
VISTA = "view_schumann_diario"
TABLA_VIEJA = "tbl_schumann_diario"

RESULTADOS_INTENTO = ("tomsk_fallido", "sin_dato_historico")
VIAS_TOMSK = ("corte_diario", "archivo")
VIAS_R1 = ("live", "backup", "archivo")
# Lo que el corte en vivo de Tomsk asigna POR MÉTODO (no lo da la API):
# calidad, confianza y sesgo. Va una vez por versión del método, con la fecha
# desde la que se registra. Las 6 filas del corte anteriores (2026-10-26 a
# 11-01) se guardaron sin esos datos: quedan NULL, no se rellenan.
METODO = "dim_schumann_tomsk_metodo"
METODOS_TOMSK = (("corte_diario", "2026-11-14", "live", 100.0, 0.0),)


def _lista(valores) -> str:
    return ", ".join(repr(v) for v in valores)


DDL = (
    f"CREATE TABLE IF NOT EXISTS {TOMSK} ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT,"
    " fecha TEXT NOT NULL UNIQUE,"
    f" via TEXT NOT NULL CHECK (via IN ({_lista(VIAS_TOMSK)})),"
    " actividad REAL NOT NULL,"
    " fuente_timestamp TEXT,"
    " tomado_en TEXT NOT NULL DEFAULT (datetime('now')))",
    f"CREATE TABLE IF NOT EXISTS {TOMSK_ARCHIVO} ("
    f" id_tomsk INTEGER PRIMARY KEY REFERENCES {TOMSK}(id),"
    " actividad_raw REAL,"
    " calidad TEXT,"
    " confianza REAL,"
    " archivo_url TEXT NOT NULL,"
    " archivo_sha256 TEXT NOT NULL,"
    " evidencia_sha256 TEXT NOT NULL)",
    f"CREATE TABLE IF NOT EXISTS {TOMSK_CUARENTENA} ("
    f" id_tomsk INTEGER PRIMARY KEY REFERENCES {TOMSK}(id),"
    " motivo TEXT NOT NULL,"
    " en TEXT NOT NULL)",
    f"CREATE TABLE IF NOT EXISTS {R1} ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT,"
    " fecha TEXT NOT NULL UNIQUE,"
    f" via TEXT NOT NULL CHECK (via IN ({_lista(VIAS_R1)})),"
    " actividad REAL NOT NULL,"
    " actividad_raw REAL,"
    " calidad TEXT,"
    " confianza REAL,"
    " sesgo_aplicado REAL,"
    " escala TEXT NOT NULL,"
    " fuente_timestamp TEXT,"
    " tomado_en TEXT NOT NULL DEFAULT (datetime('now')))",
    f"CREATE TABLE IF NOT EXISTS {R1_ARCHIVO} ("
    f" id_resonanceone INTEGER PRIMARY KEY REFERENCES {R1}(id),"
    " archivo_url TEXT NOT NULL,"
    " archivo_sha256 TEXT NOT NULL,"
    " evidencia_sha256 TEXT NOT NULL)",
    f"CREATE TABLE IF NOT EXISTS {R1_CUARENTENA} ("
    f" id_resonanceone INTEGER PRIMARY KEY REFERENCES {R1}(id),"
    " motivo TEXT NOT NULL,"
    " en TEXT NOT NULL)",
    f"CREATE TABLE IF NOT EXISTS {INTENTOS} ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT,"
    " fecha TEXT NOT NULL,"
    f" resultado TEXT NOT NULL CHECK (resultado IN ({_lista(RESULTADOS_INTENTO)})),"
    " intentado_en TEXT NOT NULL DEFAULT (datetime('now')))",
    f"CREATE INDEX IF NOT EXISTS ix_{INTENTOS}_fecha ON {INTENTOS}(fecha)",
    f"CREATE TABLE IF NOT EXISTS {METODO} ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT,"
    f" via TEXT NOT NULL CHECK (via IN ({_lista(VIAS_TOMSK)})),"
    " desde_fecha TEXT NOT NULL,"
    " calidad TEXT,"
    " confianza REAL,"
    " sesgo_aplicado REAL,"
    " UNIQUE (via, desde_fecha))",
)
TABLAS = (TOMSK, TOMSK_ARCHIVO, TOMSK_CUARENTENA, R1, R1_ARCHIVO, R1_CUARENTENA, INTENTOS)

# Segundos entre la publicación de la fuente y la toma: se CALCULA.
_ATRASO = ("CASE WHEN {a}.fuente_timestamp IS NULL THEN NULL ELSE "
           "ROUND((julianday({a}.tomado_en) - julianday({a}.fuente_timestamp)) * 86400.0, 3) END")

DDL_VISTA = (
    f"CREATE VIEW IF NOT EXISTS {VISTA} AS "
    f"WITH dias AS (SELECT fecha FROM {TOMSK} UNION SELECT fecha FROM {R1} "
    f"  UNION SELECT fecha FROM {INTENTOS}), "
    f"ultimo_intento AS (SELECT i.fecha, i.resultado, i.intentado_en FROM {INTENTOS} i "
    f"  WHERE i.id = (SELECT MAX(j.id) FROM {INTENTOS} j WHERE j.fecha = i.fecha)), "
    "tomsk AS (SELECT t.*, a.actividad_raw, a.calidad AS calidad_archivo, "
    "  a.confianza AS confianza_archivo, a.archivo_url, a.archivo_sha256, "
    "  a.evidencia_sha256, c.motivo AS cuarentena_motivo, c.en AS cuarentena_en, "
    "  m.calidad AS calidad_metodo, m.confianza AS confianza_metodo, "
    "  m.sesgo_aplicado AS sesgo_metodo, "
    f"  f.escala FROM {TOMSK} t "
    f"  LEFT JOIN {METODO} m ON m.id = (SELECT m2.id FROM {METODO} m2 "
    "    WHERE m2.via = t.via AND m2.desde_fecha <= t.fecha "
    "    ORDER BY m2.desde_fecha DESC LIMIT 1) "
    f"  LEFT JOIN {TOMSK_ARCHIVO} a ON a.id_tomsk = t.id "
    f"  LEFT JOIN {TOMSK_CUARENTENA} c ON c.id_tomsk = t.id "
    f"  LEFT JOIN {dimensiones.DIM_FUENTES} f ON f.clave = 'tomsk_wpc'), "
    "r1 AS (SELECT r.*, a.archivo_url, a.archivo_sha256, a.evidencia_sha256, "
    "  c.motivo AS cuarentena_motivo, c.en AS cuarentena_en "
    f"  FROM {R1} r LEFT JOIN {R1_ARCHIVO} a ON a.id_resonanceone = r.id "
    f"  LEFT JOIN {R1_CUARENTENA} c ON c.id_resonanceone = r.id) "
    "SELECT d.fecha AS fecha, "
    "COALESCE(t.actividad, r.actividad) AS actividad, "
    "CASE WHEN t.id IS NOT NULL THEN "
    "  CASE t.via WHEN 'archivo' THEN 'archive' ELSE 'tomsk_wpc_corte_diario' END "
    "WHEN r.id IS NOT NULL THEN "
    "  CASE r.via WHEN 'archivo' THEN 'archive' ELSE 'resonanceone_' || r.via END "
    "ELSE u.resultado END AS fuente, "
    "COALESCE(t.tomado_en, r.tomado_en, u.intentado_en) AS tomado_en, "
    "CASE WHEN t.id IS NOT NULL THEN t.actividad_raw ELSE r.actividad_raw END AS actividad_raw, "
    "NULL AS frecuencia_hz, "
    "CASE WHEN t.id IS NOT NULL THEN COALESCE(t.calidad_archivo, t.calidad_metodo) "
    "  ELSE r.calidad END AS calidad, "
    "CASE WHEN t.id IS NOT NULL THEN COALESCE(t.confianza_archivo, t.confianza_metodo) "
    "  ELSE r.confianza END AS confianza, "
    "CASE WHEN t.id IS NOT NULL THEN t.sesgo_metodo ELSE r.sesgo_aplicado END AS sesgo_aplicado, "
    "CASE WHEN t.id IS NOT NULL THEN t.escala ELSE r.escala END AS escala, "
    "CASE WHEN t.id IS NOT NULL THEN t.fuente_timestamp ELSE r.fuente_timestamp END AS fuente_timestamp, "
    f"CASE WHEN t.id IS NOT NULL THEN {_ATRASO.format(a='t')} ELSE {_ATRASO.format(a='r')} END "
    "  AS atraso_segundos, "
    "CASE WHEN t.id IS NOT NULL THEN t.cuarentena_motivo ELSE r.cuarentena_motivo END AS cuarentena_motivo, "
    "CASE WHEN t.id IS NOT NULL THEN t.cuarentena_en ELSE r.cuarentena_en END AS cuarentena_en, "
    "CASE WHEN t.id IS NOT NULL THEN t.archivo_url ELSE r.archivo_url END AS archivo_url, "
    "CASE WHEN t.id IS NOT NULL THEN t.archivo_sha256 ELSE r.archivo_sha256 END AS archivo_sha256, "
    "CASE WHEN t.id IS NOT NULL THEN t.evidencia_sha256 ELSE r.evidencia_sha256 END AS evidencia_sha256, "
    "t.actividad AS actividad_tomsk, "
    "r.actividad AS actividad_resonanceone "
    "FROM dias d "
    "LEFT JOIN tomsk t ON t.fecha = d.fecha "
    "LEFT JOIN r1 r ON r.fecha = d.fecha "
    "LEFT JOIN ultimo_intento u ON u.fecha = d.fecha"
)


def _existentes(conn: sqlite3.Connection) -> set:
    return {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type IN ('table','view')")}


def _migrar(conn: sqlite3.Connection) -> Dict[str, int]:
    """Copia la historia de la tabla vieja (una sola vez, al crear)."""
    cols = {r[1] for r in conn.execute(f"PRAGMA table_info({TABLA_VIEJA})")}

    def c(nombre: str) -> str:
        return nombre if nombre in cols else "NULL"

    n: Dict[str, int] = {}
    # Un registro de archivo va a la API de su escala.
    def reglas(p: str = "") -> tuple:
        esc = f"{p}escala" if "escala" in cols else "NULL"
        tomsk = (f"({p}fuente = 'tomsk_wpc_corte_diario' OR ({p}fuente = 'archive' AND "
                 f"COALESCE({esc}, 'wpc_tomsk_pct') = 'wpc_tomsk_pct'))")
        r1 = (f"({p}fuente IN ('resonanceone_live', 'resonanceone_backup') OR "
              f"({p}fuente = 'archive' AND {esc} = 'resonanceone_index'))")
        return tomsk, r1

    es_tomsk, es_r1 = reglas()
    es_tomsk_v, es_r1_v = reglas("v.")

    n[TOMSK] = conn.execute(
        f"INSERT INTO {TOMSK} (fecha, via, actividad, fuente_timestamp, tomado_en) "
        f"SELECT fecha, CASE fuente WHEN 'archive' THEN 'archivo' ELSE 'corte_diario' END, "
        f"actividad, {c('fuente_timestamp')}, COALESCE({c('tomado_en')}, datetime('now')) "
        f"FROM {TABLA_VIEJA} WHERE {es_tomsk} AND actividad IS NOT NULL ORDER BY fecha"
    ).rowcount
    n[TOMSK_ARCHIVO] = conn.execute(
        f"INSERT INTO {TOMSK_ARCHIVO} (id_tomsk, actividad_raw, calidad, confianza, "
        "archivo_url, archivo_sha256, evidencia_sha256) "
        f"SELECT t.id, v.{c('actividad_raw')}, v.{c('calidad')}, v.{c('confianza')}, "
        f"v.archivo_url, v.archivo_sha256, v.evidencia_sha256 FROM {TABLA_VIEJA} v "
        f"JOIN {TOMSK} t ON t.fecha = v.fecha AND t.via = 'archivo' "
        "WHERE v.archivo_url IS NOT NULL"
    ).rowcount if "archivo_url" in cols else 0
    n[R1] = conn.execute(
        f"INSERT INTO {R1} (fecha, via, actividad, actividad_raw, calidad, confianza, "
        "sesgo_aplicado, escala, fuente_timestamp, tomado_en) "
        "SELECT fecha, CASE fuente WHEN 'archive' THEN 'archivo' ELSE substr(fuente, 14) END, "
        f"actividad, {c('actividad_raw')}, {c('calidad')}, {c('confianza')}, "
        # Sin escala, el sesgo 0.07 identifica la calibración vieja (misma
        # regla que scripts/cuarentena_schumann.py).
        f"{c('sesgo_aplicado')}, COALESCE({c('escala')}, CASE WHEN {c('sesgo_aplicado')} = 0.07 "
        "THEN 'wpc_estimado_factor_0_07_no_calibrado' ELSE 'resonanceone_index' END), "
        f"{c('fuente_timestamp')}, COALESCE({c('tomado_en')}, datetime('now')) "
        f"FROM {TABLA_VIEJA} WHERE {es_r1} AND actividad IS NOT NULL ORDER BY fecha"
    ).rowcount
    n[R1_ARCHIVO] = conn.execute(
        f"INSERT INTO {R1_ARCHIVO} (id_resonanceone, archivo_url, archivo_sha256, evidencia_sha256) "
        f"SELECT r.id, v.archivo_url, v.archivo_sha256, v.evidencia_sha256 FROM {TABLA_VIEJA} v "
        f"JOIN {R1} r ON r.fecha = v.fecha AND r.via = 'archivo' WHERE v.archivo_url IS NOT NULL"
    ).rowcount if "archivo_url" in cols else 0
    if "cuarentena_motivo" in cols:
        n[TOMSK_CUARENTENA] = conn.execute(
            f"INSERT INTO {TOMSK_CUARENTENA} (id_tomsk, motivo, en) "
            f"SELECT t.id, v.cuarentena_motivo, COALESCE(v.cuarentena_en, v.{c('tomado_en')}) "
            f"FROM {TABLA_VIEJA} v JOIN {TOMSK} t ON t.fecha = v.fecha "
            f"WHERE v.cuarentena_motivo IS NOT NULL AND {es_tomsk_v}"
        ).rowcount
        n[R1_CUARENTENA] = conn.execute(
            f"INSERT INTO {R1_CUARENTENA} (id_resonanceone, motivo, en) "
            f"SELECT r.id, v.cuarentena_motivo, COALESCE(v.cuarentena_en, v.{c('tomado_en')}) "
            f"FROM {TABLA_VIEJA} v JOIN {R1} r ON r.fecha = v.fecha "
            f"WHERE v.cuarentena_motivo IS NOT NULL AND {es_r1_v}"
        ).rowcount
    n[INTENTOS] = conn.execute(
        f"INSERT INTO {INTENTOS} (fecha, resultado, intentado_en) "
        f"SELECT fecha, fuente, COALESCE({c('tomado_en')}, datetime('now')) FROM {TABLA_VIEJA} "
        f"WHERE actividad IS NULL AND fuente IN ({_lista(RESULTADOS_INTENTO)}) ORDER BY fecha"
    ).rowcount
    # Lo que no encaja en ninguna regla se NOMBRA, no se pierde en silencio.
    sin_clase = conn.execute(
        f"SELECT fuente, COUNT(*) FROM {TABLA_VIEJA} WHERE NOT ("
        f"(actividad IS NOT NULL AND ({es_tomsk} OR {es_r1})) OR "
        f"(actividad IS NULL AND fuente IN ({_lista(RESULTADOS_INTENTO)}))) GROUP BY fuente"
    ).fetchall()
    if sin_clase:
        logger.warning("Schumann diario: filas viejas sin clasificar, NO copiadas: %s", sin_clase)
        n["sin_clasificar"] = sum(k for _, k in sin_clase)
    if "frecuencia_hz" in cols:
        n["frecuencia_nominal_no_copiada"] = conn.execute(
            f"SELECT COUNT(*) FROM {TABLA_VIEJA} WHERE frecuencia_hz IS NOT NULL").fetchone()[0]
    logger.info("Schumann diario: historia copiada de %s → %s", TABLA_VIEJA, n)
    return n


def asegurar(conn: sqlite3.Connection) -> Dict[str, int]:
    """Crea dimensión, hechos, hijas, intentos y vista (idempotente). La
    historia de la tabla vieja se copia SOLO la primera vez (cuando ninguna
    tabla de hechos existía). No hace commit."""
    antes = _existentes(conn)
    dimensiones.asegurar_fuentes(conn)
    for ddl in DDL:
        conn.execute(ddl)
    conn.executemany(
        f"INSERT INTO {METODO} (via, desde_fecha, calidad, confianza, "
        "sesgo_aplicado) VALUES (?,?,?,?,?) ON CONFLICT DO NOTHING", METODOS_TOMSK)
    copiadas: Dict[str, int] = {}
    if TABLA_VIEJA in antes and not any(t in antes for t in TABLAS):
        copiadas = _migrar(conn)
    conn.execute(DDL_VISTA)
    return copiadas


def guardar_tomsk(conn: sqlite3.Connection, fecha: str, via: str, actividad: float,
                  fuente_timestamp: Optional[str] = None,
                  archivo: Optional[Dict[str, Any]] = None,
                  tomado_en: Optional[str] = None) -> Optional[int]:
    """Una medición de Tomsk. No reescribe: si el día ya tiene medición de
    Tomsk devuelve None. `archivo` (solo via='archivo'): actividad_raw,
    calidad, confianza, archivo_url, archivo_sha256, evidencia_sha256."""
    if via not in VIAS_TOMSK:
        raise ValueError(f"via '{via}' no válida para Tomsk")
    if actividad is None:
        raise ValueError("actividad es obligatoria (sin dato = registrar_intento)")
    if (via == "archivo") != (archivo is not None):
        raise ValueError("la procedencia de archivo va con via='archivo' y solo con ella")
    cur = conn.execute(
        f"INSERT INTO {TOMSK} (fecha, via, actividad, fuente_timestamp, "
        "tomado_en) VALUES (?,?,?,?,COALESCE(?, datetime('now'))) ON CONFLICT DO NOTHING",
        (fecha, via, float(actividad), fuente_timestamp, tomado_en))
    if cur.rowcount != 1:
        return None
    nuevo = int(cur.lastrowid)
    if archivo is not None:
        conn.execute(
            f"INSERT INTO {TOMSK_ARCHIVO} (id_tomsk, actividad_raw, calidad, confianza, "
            "archivo_url, archivo_sha256, evidencia_sha256) VALUES (?,?,?,?,?,?,?)",
            (nuevo, archivo.get("actividad_raw"), archivo.get("calidad"),
             archivo.get("confianza"), archivo["archivo_url"],
             archivo["archivo_sha256"], archivo["evidencia_sha256"]))
    return nuevo


def guardar_resonanceone(conn: sqlite3.Connection, fecha: str, via: str,
                         actividad: float, escala: str, *,
                         actividad_raw: Optional[float] = None,
                         calidad: Optional[str] = None,
                         confianza: Optional[float] = None,
                         sesgo_aplicado: Optional[float] = None,
                         fuente_timestamp: Optional[str] = None,
                         archivo: Optional[Dict[str, Any]] = None,
                         tomado_en: Optional[str] = None) -> Optional[int]:
    """Una medición de ResonanceOne con lo que su API da por medición. La
    frecuencia NO se guarda: el 7.83 de ResonanceOne es nominal (P1 2026-11-13)."""
    if via not in VIAS_R1:
        raise ValueError(f"via '{via}' no válida para ResonanceOne")
    if actividad is None:
        raise ValueError("actividad es obligatoria (sin dato = registrar_intento)")
    if not escala:
        raise ValueError("escala es obligatoria: ResonanceOne tiene calibraciones distintas")
    if (via == "archivo") != (archivo is not None):
        raise ValueError("la procedencia de archivo va con via='archivo' y solo con ella")
    cur = conn.execute(
        f"INSERT INTO {R1} (fecha, via, actividad, actividad_raw, calidad, "
        "confianza, sesgo_aplicado, escala, fuente_timestamp, tomado_en) "
        "VALUES (?,?,?,?,?,?,?,?,?,COALESCE(?, datetime('now'))) ON CONFLICT DO NOTHING",
        (fecha, via, float(actividad), actividad_raw, calidad, confianza,
         sesgo_aplicado, escala, fuente_timestamp, tomado_en))
    if cur.rowcount != 1:
        return None
    nuevo = int(cur.lastrowid)
    if archivo is not None:
        conn.execute(
            f"INSERT INTO {R1_ARCHIVO} (id_resonanceone, archivo_url, archivo_sha256, "
            "evidencia_sha256) VALUES (?,?,?,?)",
            (nuevo, archivo["archivo_url"], archivo["archivo_sha256"],
             archivo["evidencia_sha256"]))
    return nuevo


def poner_cuarentena(conn: sqlite3.Connection, fuente: str, fecha: str,
                     motivo: str, en: str) -> int:
    """Anota (no borra ni cambia) la medición de ese día de esa fuente.
    Devuelve 1 si la anotó, 0 si no hay medición o ya estaba en cuarentena."""
    tabla, hija, fk = {"tomsk": (TOMSK, TOMSK_CUARENTENA, "id_tomsk"),
                       "resonanceone": (R1, R1_CUARENTENA, "id_resonanceone")}[fuente]
    return conn.execute(
        f"INSERT INTO {hija} ({fk}, motivo, en) "
        f"SELECT id, ?, ? FROM {tabla} WHERE fecha = ? ON CONFLICT DO NOTHING",
        (motivo, en, fecha)).rowcount


def registrar_intento(conn: sqlite3.Connection, fecha: str, resultado: str,
                      intentado_en: Optional[str] = None) -> None:
    if resultado not in RESULTADOS_INTENTO:
        raise ValueError(f"resultado desconocido: {resultado}")
    conn.execute(f"INSERT INTO {INTENTOS} (fecha, resultado, intentado_en) "
                 "VALUES (?, ?, COALESCE(?, datetime('now')))",
                 (fecha, resultado, intentado_en))


def dia(conn: sqlite3.Connection, fecha: str) -> Optional[Dict[str, Any]]:
    """La fila del día en la vista (o None si el día no tiene nada)."""
    cur = conn.execute(f"SELECT * FROM {VISTA} WHERE fecha = ?", (fecha,))
    fila = cur.fetchone()
    if fila is None:
        return None
    return dict(zip([d[0] for d in cur.description], fila))
