"""Persistencia y calibración de la densidad de rayos GOES GLM (2026-12-14).

Tablas (nuevas, forward-only):
* `tbl_rayos_glm_archivos` — un renglón por archivo GLM procesado (evita
  contar dos veces el mismo archivo si el ciclo se repite).
* `tbl_rayos_glm_hora` — agregado por (hora, satélite, nodo): cuántos
  archivos de 20 s se muestrearon, cuántos rayos y su energía. La densidad es
  `n_flashes / (n_archivos × 20 s)`; un nodo fuera de la vista del satélite
  no tiene renglón (NULL, no 0).

Calibración (regla 8 — un umbral sin calibrar es numerología): el umbral de
cada condición es el percentil 99 de las horas-nodo medidas. Hasta reunir
`MIN_HORAS_NODO` horas-nodo en `MIN_DIAS` días distintos NO hay umbral y los
detectores no disparan; lo dicen en el log.
"""
from __future__ import annotations

import logging
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

SEGUNDOS_ARCHIVO = 20.0
MIN_DIAS = 7
MIN_HORAS_NODO = 2000
MIN_ARCHIVOS_HORA = 3
PERCENTIL = 0.99
VENTANA_RECIENTE_H = 2
_CACHE_TTL_S = 3600.0
_cache: Dict = {"t": 0.0, "valor": None}


def asegurar_tablas(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS tbl_rayos_glm_archivos ("
        " archivo TEXT PRIMARY KEY, satelite TEXT NOT NULL,"
        " ts_inicio TEXT NOT NULL, n_flashes INTEGER NOT NULL,"
        " procesado_at TEXT DEFAULT (datetime('now')))"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS tbl_rayos_glm_hora ("
        " ts_hora TEXT NOT NULL, satelite TEXT NOT NULL, id_nodo INTEGER NOT NULL,"
        " n_archivos INTEGER NOT NULL, n_flashes INTEGER NOT NULL,"
        " energia_max REAL, energia_sum REAL,"
        " PRIMARY KEY (ts_hora, satelite, id_nodo))"
    )


def persistir(conn: sqlite3.Connection, resultados: List[Dict]) -> int:
    """Guarda los archivos nuevos; devuelve cuántos se agregaron."""
    asegurar_tablas(conn)
    nuevos = 0
    for r in resultados:
        cur = conn.execute(
            "INSERT OR IGNORE INTO tbl_rayos_glm_archivos "
            "(archivo, satelite, ts_inicio, n_flashes) VALUES (?,?,?,?)",
            (r["archivo"], r["satelite"], r["ts_inicio"], r["n_flashes"]),
        )
        if cur.rowcount == 0:
            continue  # ya contado en un ciclo anterior
        nuevos += 1
        ts_hora = r["ts_inicio"][:13] + ":00"
        conn.executemany(
            "INSERT INTO tbl_rayos_glm_hora "
            "(ts_hora, satelite, id_nodo, n_archivos, n_flashes, energia_max, energia_sum) "
            "VALUES (?,?,?,1,?,?,?) "
            "ON CONFLICT(ts_hora, satelite, id_nodo) DO UPDATE SET "
            " n_archivos = n_archivos + 1,"
            " n_flashes = n_flashes + excluded.n_flashes,"
            " energia_max = CASE WHEN energia_max IS NULL THEN excluded.energia_max"
            "   WHEN excluded.energia_max IS NULL THEN energia_max"
            "   ELSE max(energia_max, excluded.energia_max) END,"
            " energia_sum = energia_sum + excluded.energia_sum",
            [(ts_hora, r["satelite"], int(nodo), d["n_flashes"], d["energia_max"],
              d["energia_sum"]) for nodo, d in r["por_nodo"].items()],
        )
    return nuevos


def densidad_reciente(conn: sqlite3.Connection, ahora: Optional[datetime] = None,
                      horas: int = VENTANA_RECIENTE_H) -> Dict[int, Dict]:
    """{nodo: {densidad (rayos/s), energia_max (J), n_archivos}} de las últimas horas.

    Si dos satélites ven el nodo se toma el de mayor densidad (ven los mismos
    rayos; sumarlos los contaría dos veces).
    """
    ahora = ahora or datetime.now(timezone.utc)
    desde = (ahora - timedelta(hours=horas)).strftime("%Y-%m-%d %H:00")
    filas = conn.execute(
        "SELECT id_nodo, satelite, SUM(n_archivos), SUM(n_flashes), MAX(energia_max) "
        "FROM tbl_rayos_glm_hora WHERE ts_hora >= ? GROUP BY id_nodo, satelite",
        (desde,),
    ).fetchall()
    salida: Dict[int, Dict] = {}
    for nodo, _sat, n_arch, n_fl, e_max in filas:
        if not n_arch:
            continue
        dens = n_fl / (n_arch * SEGUNDOS_ARCHIVO)
        previo = salida.get(nodo)
        if previo is None or dens > previo["densidad"]:
            salida[nodo] = {"densidad": dens, "energia_max": e_max, "n_archivos": n_arch}
    return salida


def _percentil(conn, expr: str, where: str, q: float) -> Optional[float]:
    n = conn.execute(f"SELECT COUNT(*) FROM tbl_rayos_glm_hora WHERE {where}").fetchone()[0]
    if not n:
        return None
    k = min(n - 1, int(q * n))
    fila = conn.execute(
        f"SELECT {expr} AS v FROM tbl_rayos_glm_hora WHERE {where} ORDER BY v LIMIT 1 OFFSET ?",
        (k,),
    ).fetchone()
    return float(fila[0]) if fila and fila[0] is not None else None


def umbrales(conn: sqlite3.Connection, usar_cache: bool = True) -> Dict:
    """Umbrales P99 de densidad y energía, o `calibrado=False` con el motivo."""
    if usar_cache and _cache["valor"] is not None and time.time() - _cache["t"] < _CACHE_TTL_S:
        return _cache["valor"]
    asegurar_tablas(conn)
    base = f"n_archivos >= {MIN_ARCHIVOS_HORA}"
    n, dias = conn.execute(
        f"SELECT COUNT(*), COUNT(DISTINCT substr(ts_hora,1,10)) FROM tbl_rayos_glm_hora WHERE {base}"
    ).fetchone()
    if n < MIN_HORAS_NODO or dias < MIN_DIAS:
        valor = {"calibrado": False, "horas_nodo": n, "dias": dias,
                 "motivo": f"faltan datos: {n}/{MIN_HORAS_NODO} horas-nodo, {dias}/{MIN_DIAS} días"}
    else:
        valor = {
            "calibrado": True, "horas_nodo": n, "dias": dias,
            "umbral_densidad": _percentil(
                conn, f"CAST(n_flashes AS REAL) / (n_archivos * {SEGUNDOS_ARCHIVO})", base, PERCENTIL),
            "umbral_energia": _percentil(
                conn, "energia_max", base + " AND energia_max IS NOT NULL", PERCENTIL),
        }
        # Un P99 de 0 (la mayoría de horas sin rayos) no discrimina nada:
        # que no dispare con densidad 0.
        if not valor["umbral_densidad"]:
            valor["umbral_densidad"] = None
    _cache.update(t=time.time(), valor=valor)
    return valor
