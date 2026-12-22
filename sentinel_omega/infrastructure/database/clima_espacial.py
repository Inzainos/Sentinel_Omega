"""Clima espacial horario normalizado: legado honesto + una tabla por API viva.

Hasta el 2026-12-22 todo vivía en `tbl_clima_espacial_raw` (288 mil horas
desde 1994), escrita por 7 escritores que se rellenaban huecos unos a otros
con COALESCE (backcast OMNI2, ciclo vivo NOAA/GFZ/GOES, relleno GFZ de Kp,
gapfill NOAA 2026, relleno de densidad OMNI2, reparación OMNI2, derivada de
Bz). La tabla nunca guardó de qué fuente salió cada valor: solo el relleno
GFZ dejó auditoría (46 valores). Medido el 2026-12-22: en jul-sep de 2026 hay
744 horas con Kp y 645 con Bz en el mismo mes; la procedencia por valor NO
se puede reconstruir, y no se inventa.

Decisión del Capitán (2026-12-22, opción A; la B —rehacer la historia desde
OMNI2 y GFZ— queda como fase aparte):
- `fact_clima_legado`         — la historia tal cual, sin cambiar un número,
                                etiquetada como procedencia mezclada.
- `fact_noaa_rtsw_mag_hora`   — Bz por hora (media, mín, máx de 1 min).
- `fact_noaa_rtsw_viento_hora`— viento (media, máx) y densidad de protones.
- `fact_gfz_kp_bloque`        — Kp de GFZ por bloque de 3 h, UNA vez (antes se
                                repetía en las 3 horas, como kp_max y kp_promedio).
- `fact_goes_protones_hora`   — flujo de protones >10 MeV (máx. por hora).
- `fact_omni2_hora`           — OMNI2 (backcast / reparación), su propia tabla.
- `calc_clima_bz_derivada`    — derivada de Bz de las horas vivas (cálculo).
- `view_clima_espacial`       — misma forma que la tabla vieja. Prioridad por
  columna: legado → API viva → OMNI2 (el legado nunca se pisa, como el COALESCE
  de antes). Dos ramas UNION ALL (horas del legado / horas solo vivas) para que
  el filtro por fecha de los lectores use índices.

`tbl_clima_espacial_raw` NO se borra (forward-only): deja de recibir filas.
"""
from __future__ import annotations

import logging
import sqlite3
from typing import Dict, Iterable, Optional

from sentinel_omega.infrastructure.database import dimensiones

logger = logging.getLogger(__name__)

TABLA_VIEJA = "tbl_clima_espacial_raw"
LEGADO = "fact_clima_legado"
MAG = "fact_noaa_rtsw_mag_hora"
VIENTO = "fact_noaa_rtsw_viento_hora"
GFZ = "fact_gfz_kp_bloque"
GOES = "fact_goes_protones_hora"
OMNI2 = "fact_omni2_hora"
DERIVADA = "calc_clima_bz_derivada"
VISTA = "view_clima_espacial"

COLUMNAS = ("bz_promedio", "bz_derivada", "bz_min", "bz_max",
            "viento_solar_avg", "viento_solar_max", "kp_max", "kp_promedio",
            "proton_flux_10mev", "densidad_protones")
_SIN_DERIVADA = tuple(c for c in COLUMNAS if c != "bz_derivada")

DDL = (
    f"CREATE TABLE IF NOT EXISTS {LEGADO} ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT,"
    " timestamp_blk TEXT NOT NULL UNIQUE,"
    + "".join(f" {c} REAL," for c in COLUMNAS)
    + " procedencia TEXT NOT NULL DEFAULT 'mezcla_sin_rastro_por_valor')",
    f"CREATE TABLE IF NOT EXISTS {MAG} ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT,"
    " timestamp_blk TEXT NOT NULL UNIQUE,"
    " bz_promedio REAL NOT NULL, bz_min REAL NOT NULL, bz_max REAL NOT NULL,"
    " creada_en TEXT NOT NULL DEFAULT (datetime('now')))",
    f"CREATE TABLE IF NOT EXISTS {VIENTO} ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT,"
    " timestamp_blk TEXT NOT NULL UNIQUE,"
    " viento_solar_avg REAL, viento_solar_max REAL, densidad_protones REAL,"
    " creada_en TEXT NOT NULL DEFAULT (datetime('now')),"
    " CHECK (COALESCE(viento_solar_avg, viento_solar_max, densidad_protones) IS NOT NULL))",
    f"CREATE TABLE IF NOT EXISTS {GFZ} ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT,"
    " bloque_inicio TEXT NOT NULL UNIQUE,"
    " kp REAL NOT NULL,"
    " creada_en TEXT NOT NULL DEFAULT (datetime('now')))",
    f"CREATE TABLE IF NOT EXISTS {GOES} ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT,"
    " timestamp_blk TEXT NOT NULL UNIQUE,"
    " proton_flux_10mev REAL NOT NULL,"
    " creada_en TEXT NOT NULL DEFAULT (datetime('now')))",
    f"CREATE TABLE IF NOT EXISTS {OMNI2} ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT,"
    " timestamp_blk TEXT NOT NULL UNIQUE,"
    + "".join(f" {c} REAL," for c in _SIN_DERIVADA)
    + " creada_en TEXT NOT NULL DEFAULT (datetime('now')))",
    f"CREATE TABLE IF NOT EXISTS {DERIVADA} ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT,"
    " timestamp_blk TEXT NOT NULL UNIQUE,"
    " bz_derivada REAL NOT NULL,"
    " metodo TEXT NOT NULL,"
    " creada_en TEXT NOT NULL DEFAULT (datetime('now')))",
)
TABLAS = (LEGADO, MAG, VIENTO, GFZ, GOES, OMNI2, DERIVADA)

# Bloque de GFZ (00, 03, …, 21 UTC) de una hora 'YYYY-MM-DD HH:00'.
_BLOQUE = ("substr({t}, 1, 11) || printf('%02d', (CAST(substr({t}, 12, 2) AS INTEGER) / 3) * 3)"
           " || ':00'")


def _columnas_vista(base: Optional[str]) -> str:
    """Prioridad: legado → API viva → OMNI2."""
    def c(*fuentes):
        return "COALESCE(" + ", ".join(fuentes) + ")"
    l = (lambda col: f"{base}.{col}") if base else (lambda col: None)

    def pri(col, vivos):
        partes = [p for p in (l(col), *vivos, f"o.{col}") if p]
        return c(*partes) if len(partes) > 1 else partes[0]
    return ", ".join([
        f"{pri('bz_promedio', ['m.bz_promedio'])} AS bz_promedio",
        f"{c(*[p for p in (l('bz_derivada'), 'd.bz_derivada') if p])} AS bz_derivada"
        if base else "d.bz_derivada AS bz_derivada",
        f"{pri('bz_min', ['m.bz_min'])} AS bz_min",
        f"{pri('bz_max', ['m.bz_max'])} AS bz_max",
        f"{pri('viento_solar_avg', ['v.viento_solar_avg'])} AS viento_solar_avg",
        f"{pri('viento_solar_max', ['v.viento_solar_max'])} AS viento_solar_max",
        f"{pri('kp_max', ['g.kp'])} AS kp_max",
        f"{pri('kp_promedio', ['g.kp'])} AS kp_promedio",
        f"{pri('proton_flux_10mev', ['p.proton_flux_10mev'])} AS proton_flux_10mev",
        f"{pri('densidad_protones', ['v.densidad_protones'])} AS densidad_protones",
    ])


def _uniones(t: str) -> str:
    return (f"LEFT JOIN {MAG} m ON m.timestamp_blk = {t} "
            f"LEFT JOIN {VIENTO} v ON v.timestamp_blk = {t} "
            f"LEFT JOIN {GOES} p ON p.timestamp_blk = {t} "
            f"LEFT JOIN {GFZ} g ON g.bloque_inicio = {_BLOQUE.format(t=t)} "
            f"LEFT JOIN {OMNI2} o ON o.timestamp_blk = {t} "
            f"LEFT JOIN {DERIVADA} d ON d.timestamp_blk = {t} ")


DDL_VISTA = (
    f"CREATE VIEW IF NOT EXISTS {VISTA} AS "
    f"SELECT l.timestamp_blk AS timestamp_blk, {_columnas_vista('l')} "
    f"FROM {LEGADO} l {_uniones('l.timestamp_blk')}"
    "UNION ALL "
    # Horas que el legado no tiene: las de las APIs de horas (mag, viento,
    # OMNI2). Kp y protones se unen a esas horas, como en el armado vivo de
    # antes (no había horas solo-Kp ni solo-protones).
    f"SELECT h.timestamp_blk AS timestamp_blk, {_columnas_vista(None)} "
    f"FROM (SELECT timestamp_blk FROM {MAG} UNION SELECT timestamp_blk FROM {VIENTO} "
    f"      UNION SELECT timestamp_blk FROM {OMNI2}) h "
    f"{_uniones('h.timestamp_blk')}"
    f"WHERE NOT EXISTS (SELECT 1 FROM {LEGADO} x WHERE x.timestamp_blk = h.timestamp_blk)"
)


def _existentes(conn: sqlite3.Connection) -> set:
    return {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type IN ('table','view')")}


def asegurar(conn: sqlite3.Connection) -> Dict[str, int]:
    """Crea tablas y vista (idempotente). La primera vez copia la tabla vieja
    ENTERA al legado, sin tocar un valor. No hace commit."""
    antes = _existentes(conn)
    dimensiones.asegurar_fuentes(conn)
    for ddl in DDL:
        conn.execute(ddl)
    copiadas: Dict[str, int] = {}
    if TABLA_VIEJA in antes and not any(t in antes for t in TABLAS):
        cols_viejas = {r[1] for r in conn.execute(f"PRAGMA table_info({TABLA_VIEJA})")}
        sel = ", ".join(c if c in cols_viejas else "NULL" for c in COLUMNAS)
        copiadas[LEGADO] = conn.execute(
            f"INSERT INTO {LEGADO} (timestamp_blk, {', '.join(COLUMNAS)}) "
            f"SELECT timestamp_blk, {sel} FROM {TABLA_VIEJA} ORDER BY timestamp_blk"
        ).rowcount
        logger.info("Clima espacial: %d horas copiadas al legado", copiadas[LEGADO])
    conn.execute(DDL_VISTA)
    return copiadas


def _upsert_relleno(conn, tabla: str, clave: str, cols: tuple,
                    filas: Iterable[tuple]) -> int:
    """UPSERT que RELLENA sin pisar (la regla del 2026-10-01): un valor ya
    medido nunca se reemplaza; un NULL que llega después no borra nada."""
    filas = list(filas)
    if not filas:
        return 0
    antes = conn.total_changes
    conn.executemany(
        f"INSERT INTO {tabla} ({clave}, {', '.join(cols)}) "
        f"VALUES ({', '.join('?' for _ in range(len(cols) + 1))}) "
        f"ON CONFLICT({clave}) DO UPDATE SET "
        + ", ".join(f"{c} = COALESCE({c}, excluded.{c})" for c in cols),
        filas)
    return conn.total_changes - antes


def guardar_por_api(conn: sqlite3.Connection, por_api: Dict[str, list]) -> Dict[str, int]:
    """Escribe las filas vivas de cada API en su tabla (sin commit).

    `por_api`: 'mag' → (ts, bz_promedio, bz_min, bz_max);
    'viento' → (ts, avg, max, densidad); 'gfz' → (bloque_inicio, kp);
    'goes' → (ts, flujo); 'bz_derivada' → (ts, derivada)."""
    n = {}
    n[MAG] = _upsert_relleno(conn, MAG, "timestamp_blk",
                             ("bz_promedio", "bz_min", "bz_max"), por_api.get("mag", []))
    n[VIENTO] = _upsert_relleno(
        conn, VIENTO, "timestamp_blk",
        ("viento_solar_avg", "viento_solar_max", "densidad_protones"),
        [f for f in por_api.get("viento", []) if any(x is not None for x in f[1:])])
    n[GFZ] = _upsert_relleno(conn, GFZ, "bloque_inicio", ("kp",), por_api.get("gfz", []))
    n[GOES] = _upsert_relleno(conn, GOES, "timestamp_blk", ("proton_flux_10mev",),
                              por_api.get("goes", []))
    deriv = list(por_api.get("bz_derivada", []))
    if deriv:
        antes = conn.total_changes
        conn.executemany(
            f"INSERT INTO {DERIVADA} (timestamp_blk, bz_derivada, metodo) "
            "VALUES (?, ?, 'diferencia_hora_previa_noaa_mag') ON CONFLICT DO NOTHING", deriv)
        n[DERIVADA] = conn.total_changes - antes
    return n


def guardar_omni2(conn: sqlite3.Connection, filas: Iterable[tuple]) -> int:
    """Filas OMNI2 (ts + columnas sin derivada, en el orden de COLUMNAS)."""
    return _upsert_relleno(conn, OMNI2, "timestamp_blk", _SIN_DERIVADA, filas)


def bloque_gfz(ts: str) -> str:
    """Inicio del bloque GFZ de 3 h de una hora 'YYYY-MM-DD HH:00'."""
    return f"{ts[:11]}{(int(ts[11:13]) // 3) * 3:02d}:00"


def dividir_filas(filas: Iterable[list]) -> Dict[str, list]:
    """Parte las filas horarias combinadas del ciclo (ts + las 10 COLUMNAS,
    el formato de `GeodynamicPipeline._filas_clima_horarias`) por API.

    El Kp de GFZ se guarda una vez por bloque: las horas de un bloque traen el
    mismo valor (el armado lo repite con ffill). Si dos horas del mismo bloque
    trajeran valores distintos, eso no es un bloque GFZ y se registra."""
    por_api: Dict[str, list] = {"mag": [], "viento": [], "gfz": [], "goes": [],
                                "bz_derivada": []}
    bloques: Dict[str, float] = {}
    for fila in filas:
        ts = fila[0]
        v = dict(zip(COLUMNAS, fila[1:]))
        if None not in (v["bz_promedio"], v["bz_min"], v["bz_max"]):
            por_api["mag"].append((ts, v["bz_promedio"], v["bz_min"], v["bz_max"]))
        if any(v[c] is not None for c in ("viento_solar_avg", "viento_solar_max",
                                          "densidad_protones")):
            por_api["viento"].append((ts, v["viento_solar_avg"], v["viento_solar_max"],
                                      v["densidad_protones"]))
        if v["proton_flux_10mev"] is not None:
            por_api["goes"].append((ts, v["proton_flux_10mev"]))
        if v["bz_derivada"] is not None:
            por_api["bz_derivada"].append((ts, v["bz_derivada"]))
        if (v["kp_max"] is not None and v["kp_promedio"] is not None
                and v["kp_max"] != v["kp_promedio"]):
            # Un bloque GFZ tiene UN valor: máx ≠ media en la misma hora no es
            # GFZ. No se guarda un Kp ambiguo; el fallo se ve.
            logger.warning("Kp con máx %s ≠ media %s en %s: no es un bloque GFZ, "
                           "no se guarda", v["kp_max"], v["kp_promedio"], ts)
            kp = None
        else:
            kp = v["kp_max"] if v["kp_max"] is not None else v["kp_promedio"]
        if kp is not None:
            b = bloque_gfz(ts)
            if b in bloques and bloques[b] != kp:
                logger.warning("Kp distinto dentro del bloque GFZ %s: %s vs %s (se "
                               "conserva el primero)", b, bloques[b], kp)
                continue
            bloques[b] = kp
    por_api["gfz"] = sorted(bloques.items())
    return por_api
