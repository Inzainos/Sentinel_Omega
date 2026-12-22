"""Extensión de la astronomía horaria (hallazgo 2026-12-14; normalizada 2026-12-22:
`calc_luna_hora` + `fact_iers_lod_diario`, leídas por `view_astronomia_cinematica`).

La tabla la sembraba solo `backcast.py` hasta `YEAR_END = 2025`; nadie la
extendía, y los eventos de 2026 quedaron sin rasgos astronómicos. Este paso,
llamado desde el barrido diario de mantenimiento:

1. Inserta las horas que faltan desde la última fila hasta la hora actual con
   NULL explícito (no los DEFAULT benignos `lod_ms 0.0` / `distancia 384400`).
2. Calcula fase lunar, sicigia y distancia (PyEphem: hecho astronómico, no
   estimación) para toda fila con `fase_lunar_pct` NULL.
3. Rellena `lod_ms` NULL solo con mediciones del IERS (filas de predicción
   traen LOD vacío y el parser las salta). Sin medición: queda NULL.

Mismo algoritmo y escalas que `scripts/db_backfill_astronomia.py`.
"""
from __future__ import annotations

import bisect
import logging
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, Iterable, List, Optional, Tuple

logger = logging.getLogger(__name__)

AU_KM = 149_597_870.7
SICIGIA_DIAS = 1.0
FMT = "%Y-%m-%d %H:%M"
TABLA = "view_astronomia_cinematica"   # lectura (normalizada 2026-12-22)


def calcular_lunares(timestamps: Iterable[str]) -> List[Tuple[float, int, float, str]]:
    """(fase 0-1, sicigia, distancia_km, ts) para cada timestamp calculable."""
    import ephem

    ts_lista = sorted(timestamps)
    if not ts_lista:
        return []
    ini = datetime.strptime(ts_lista[0], FMT)
    fin = datetime.strptime(ts_lista[-1], FMT)
    d0 = ephem.Date(ini)
    nuevas = [float(ephem.previous_new_moon(d0))]
    llenas = [float(ephem.previous_full_moon(d0))]
    limite = ephem.Date(fin)
    d = d0
    while d < limite or len(nuevas) < 2:
        d = ephem.next_new_moon(d)
        nuevas.append(float(d))
    d = d0
    while d < limite or len(llenas) < 2:
        d = ephem.next_full_moon(d)
        llenas.append(float(d))

    salida = []
    for ts in ts_lista:
        t = datetime.strptime(ts, FMT)
        td = float(ephem.Date(t))
        i = bisect.bisect_right(nuevas, td) - 1
        if i < 0 or i + 1 >= len(nuevas):
            continue
        prev_n, next_n = nuevas[i], nuevas[i + 1]
        ciclo = next_n - prev_n
        if ciclo <= 0:
            continue
        frac = (td - prev_n) / ciclo
        j = bisect.bisect_right(llenas, td) - 1
        cerca_llena = min(
            (abs(td - llenas[k]) for k in (j, j + 1) if 0 <= k < len(llenas)),
            default=99.0,
        )
        cerca_nueva = min(abs(td - prev_n), abs(next_n - td))
        sicigia = int(min(cerca_nueva, cerca_llena) <= SICIGIA_DIAS)
        dist_km = float(ephem.Moon(t).earth_distance) * AU_KM
        salida.append((round(frac, 4), sicigia, round(dist_km, 1), ts))
    return salida


def _lod_iers() -> Dict[str, float]:
    from sentinel_omega.infrastructure.api.geophysical import fetch_lod_series

    df = fetch_lod_series(days=120, historico=False)
    if df is None or not len(df):
        return {}
    return {
        d.strftime("%Y-%m-%d"): float(v)
        for d, v in zip(df["date"], df["lod_ms"])
        if v is not None and v == v
    }


def extender_astronomia(
    db_path: str,
    dry_run: bool = False,
    ahora: Optional[datetime] = None,
    fuente_lod: Callable[[], Dict[str, float]] = _lod_iers,
) -> Dict:
    """Extiende la astronomía normalizada (2026-12-22) hasta la hora actual.

    - La Luna (fase, distancia, sicigia) es un cálculo de efemérides: se
      calcula para cada hora que falte en `calc_luna_hora`, desde la última
      calculada. No se siembran filas vacías: una hora sin cálculo no existe.
    - El LOD es medición del IERS por día: va a `fact_iers_lod_diario`, sin
      reescribir un día ya medido. Sin IERS, nada (la vista da NULL).
    La forma de siempre se lee en `view_astronomia_cinematica`.
    """
    from sentinel_omega.infrastructure.database import astronomia

    stats: Dict = {"insertadas": 0, "lunares": 0, "lod": 0, "lod_pendiente": 0}
    con = sqlite3.connect(db_path, timeout=60)
    try:
        con.execute("PRAGMA busy_timeout=60000")
        tablas = {r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('table','view')")}
        if astronomia.LUNA not in tablas and astronomia.TABLA_VIEJA not in tablas:
            logger.info("extender_astronomia: falta la astronomía — se omite")
            stats["omitido"] = "sin tabla"
            return stats
        if not dry_run:
            astronomia.asegurar(con)
            con.commit()
        origen = astronomia.LUNA if astronomia.LUNA in {
            r[0] for r in con.execute("SELECT name FROM sqlite_master")} else astronomia.TABLA_VIEJA
        ult = con.execute(f"SELECT max(timestamp_blk) FROM {origen}").fetchone()[0]
        ahora = (ahora or datetime.now(timezone.utc)).replace(
            tzinfo=None, minute=0, second=0, microsecond=0
        )
        nuevas: List[str] = []
        if ult:
            t = datetime.strptime(ult, FMT) + timedelta(hours=1)
            while t <= ahora:
                nuevas.append(t.strftime(FMT))
                t += timedelta(hours=1)
        stats["insertadas"] = len(nuevas)
        lunares = calcular_lunares(nuevas) if nuevas else []
        stats["lunares"] = len(lunares)

        try:
            lod = fuente_lod()
        except Exception as e:  # noqa: BLE001 — sin IERS el LOD queda NULL
            logger.warning("extender_astronomia: IERS no disponible: %s", type(e).__name__)
            lod = {}

        if dry_run:
            return stats

        astronomia.guardar_luna(con, lunares)
        stats["lod"] = astronomia.guardar_lod(con, lod)
        stats["lod_pendiente"] = con.execute(
            f"SELECT COUNT(DISTINCT substr(timestamp_blk, 1, 10)) FROM {astronomia.VISTA} "
            "WHERE lod_ms IS NULL").fetchone()[0]
        con.commit()
        logger.info("extender_astronomia: %s", stats)
        return stats
    finally:
        con.close()
