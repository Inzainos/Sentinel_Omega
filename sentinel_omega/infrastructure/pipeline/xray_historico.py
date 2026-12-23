"""Histórico horario de rayos X GOES (banda larga 0,1–0,8 nm) — A4, 2026-12-14.

Alfa-2 decide con xray_max/xray_mean, pero sus firmas leían solo
`tbl_xray_vivo`, que existe desde 2026-09-17 (y en banda larga desde
2026-12-02): toda ventana de evento anterior llevaba xray_* en NULL. Este
módulo rellena `tbl_xray_historico` con el dato CIENTÍFICO de NOAA NCEI
(XRS L2 avg1m, GOES-08 a GOES-19, 1995-01-03 → hoy), sin llave.

Reglas:
  * Misma magnitud que el vivo: máximo y media HORARIOS del flujo XRS-B de
    1 min, bloque "YYYY-MM-DD HH:00" UTC.
  * Minuto malo (eclipse, dato malo, interpolado, recuperación térmica) se
    descarta; minuto SATURADO se conserva (es cota inferior de una X — tirarlo
    borraría justo el pico) y se cuenta en `n_saturado`.
  * Una hora sin minutos válidos no se escribe: faltante = NULL.
  * Varios satélites en la misma hora: gana el que tenga MÁS minutos
    válidos; empate → el más nuevo. Queda registrado en `satelite`.
  * Las versiones científicas de GOES 13-15 ya NO llevan el factor 0,7 de
    SWPC: sus valores son ~1,43× los «operacionales» históricos y quedan en la
    misma escala que GOES-R (y que el vivo, que es GOES-R).

Validado contra `tbl_xray_vivo` (278 h en común, 2026-12-02→13): razón de
máximos mediana 1,04; las discrepancias grandes eran el bug de la hora
parcial del vivo (corregido el mismo día en layer_runners).

Uso:
  python -m sentinel_omega.infrastructure.pipeline.xray_historico [--desde 1995] [--hasta 2026]
"""
from __future__ import annotations

import argparse
import logging
import os
import sqlite3
import tempfile
import urllib.request
from datetime import datetime, timezone
from typing import Dict, Iterable, List, Optional, Tuple

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

BANDA = "0.1-0.8nm"
FUENTE = "NCEI_XRS_L2_avg1m_science"

_NCEI = "https://www.ncei.noaa.gov/data/goes-space-environment-monitor/access/science/xrs"
_NGDC_R = "https://data.ngdc.noaa.gov/platforms/solar-space-observing-satellites/goes"

# Archivos de misión completa (GOES clásicos) — (satélite, año_ini, año_fin, url)
ARCHIVOS_MISION: List[Tuple[int, int, int, str]] = [
    (8, 1995, 2003, f"{_NCEI}/goes08/xrsf-l2-avg1m_science/sci_xrsf-l2-avg1m_g08_s19950103_e20030616_v1-0-0.nc"),
    (9, 1996, 1998, f"{_NCEI}/goes09/xrsf-l2-avg1m_science/sci_xrsf-l2-avg1m_g09_s19960401_e19980728_v1-0-0.nc"),
    (10, 1998, 2009, f"{_NCEI}/goes10/xrsf-l2-avg1m_science/sci_xrsf-l2-avg1m_g10_s19980701_e20091201_v1-0-0.nc"),
    (11, 2006, 2008, f"{_NCEI}/goes11/xrsf-l2-avg1m_science/sci_xrsf-l2-avg1m_g11_s20060601_e20080210_v1-0-0.nc"),
    (12, 2003, 2007, f"{_NCEI}/goes12/xrsf-l2-avg1m_science/sci_xrsf-l2-avg1m_g12_s20030110_e20070412_v1-0-0.nc"),
    (13, 2013, 2017, f"{_NCEI}/goes13/xrsf-l2-avg1m_science/sci_xrsf-l2-avg1m_g13_s20130607_e20171214_v2-2-1.nc"),
    (14, 2009, 2020, f"{_NCEI}/goes14/xrsf-l2-avg1m_science/sci_xrsf-l2-avg1m_g14_s20090919_e20200304_v2-2-1.nc"),
]
# Archivos anuales — satélite → (año_ini, año_fin, plantilla)
ARCHIVOS_ANUALES: Dict[int, Tuple[int, int, str]] = {
    15: (2010, 2020, f"{_NCEI}/goes15/xrsf-l2-avg1m_science/sci_xrsf-l2-avg1m_g15_y{{y}}_v2-2-1.nc"),
    16: (2017, 2025, f"{_NGDC_R}/goes16/l2/data/xrsf-l2-avg1m_science/sci_xrsf-l2-avg1m_g16_y{{y}}_v2-2-2.nc"),
    18: (2022, 2099, f"{_NGDC_R}/goes18/l2/data/xrsf-l2-avg1m_science/sci_xrsf-l2-avg1m_g18_y{{y}}_v2-2-2.nc"),
    19: (2024, 2099, f"{_NGDC_R}/goes19/l2/data/xrsf-l2-avg1m_science/sci_xrsf-l2-avg1m_g19_y{{y}}_v2-2-2.nc"),
}

# Significados de bandera que invalidan el minuto. «saturation» NO está:
# se conserva como cota inferior.
_MALOS = {
    "eclipse", "eclipsed_by_earth", "bad_data", "bad_missing_data",
    "temperature_recovery", "interpolated",
}

DDL = (
    "CREATE TABLE IF NOT EXISTS tbl_xray_historico ("
    " timestamp_blk TEXT PRIMARY KEY,"
    " flux_max REAL NOT NULL, flux_avg REAL NOT NULL,"
    " n_min INTEGER NOT NULL, n_saturado INTEGER NOT NULL DEFAULT 0,"
    " satelite INTEGER NOT NULL, banda TEXT NOT NULL,"
    " fuente TEXT NOT NULL, archivo TEXT NOT NULL,"
    " cargado_at TEXT NOT NULL)"
)


def migrar(conn: sqlite3.Connection) -> None:
    conn.execute(DDL)
    conn.commit()


def _txt(v) -> str:
    if isinstance(v, (bytes, np.bytes_)):
        return v.decode()
    if isinstance(v, np.ndarray) and v.size == 1:
        return _txt(v.item())
    return str(v)


def _bits(var) -> Tuple[int, int]:
    """(bits_malos, bit_saturación) desde flag_meanings/flag_values."""
    significados = _txt(var.attrs.get("flag_meanings", b"")).split()
    valores = [int(x) for x in np.atleast_1d(var.attrs.get("flag_values", []))]
    malos = sat = 0
    for s, v in zip(significados, valores):
        if s in _MALOS:
            malos |= v
        elif s == "saturation":
            sat |= v
    if not significados:
        raise ValueError("variable de bandera sin flag_meanings")
    return malos, sat


def _tiempo(var) -> pd.DatetimeIndex:
    unidades = _txt(var.attrs["units"])  # «seconds since 2000-01-01 12:00:00 UTC»
    origen = unidades.split("since", 1)[1].strip().replace(" UTC", "")
    return pd.to_datetime(var[:], unit="s", origin=pd.Timestamp(origen))


def horas_de_archivo(ruta: str, satelite: int) -> pd.DataFrame:
    """Agrega un archivo NetCDF a horas. Columnas: flux_max, flux_avg,
    n_min, n_saturado, satelite. Solo horas con ≥1 minuto válido."""
    import h5py

    with h5py.File(ruta, "r") as f:
        t = _tiempo(f["time"])
        flux = f["xrsb_flux"][:].astype("float64")
        nom_flag = "xrsb_flag" if "xrsb_flag" in f else "xrsb_flags"
        flag = f[nom_flag][:].astype("int64")
        malos, sat = _bits(f[nom_flag])
    valido = (flux > 0) & np.isfinite(flux) & ((flag & malos) == 0) & (flag != 255)
    df = pd.DataFrame({
        "flux": np.where(valido, flux, np.nan),
        "sat": valido & ((flag & sat) != 0) if sat else np.zeros(len(flux), bool),
    }, index=t)
    g = df.resample("1h")
    out = pd.DataFrame({
        "flux_max": g["flux"].max(),
        "flux_avg": g["flux"].mean(),
        "n_min": g["flux"].count(),
        "n_saturado": g["sat"].sum(),
    })
    out = out[out["n_min"] > 0].copy()
    out["satelite"] = satelite
    out.index = out.index.strftime("%Y-%m-%d %H:00")
    return out


def elegir_por_hora(partes: Iterable[pd.DataFrame]) -> pd.DataFrame:
    """Una fila por hora: más minutos válidos; empate → satélite más nuevo."""
    todo = pd.concat([p for p in partes if p is not None and len(p)])
    if todo.empty:
        return todo
    todo = todo.rename_axis("timestamp_blk").reset_index()
    todo = todo.sort_values(["timestamp_blk", "n_min", "satelite"],
                            ascending=[True, False, False])
    return todo.drop_duplicates("timestamp_blk", keep="first").set_index("timestamp_blk")


def archivos_para(anio_desde: int, anio_hasta: int) -> List[Tuple[int, str]]:
    out: List[Tuple[int, str]] = []
    for sat, a0, a1, url in ARCHIVOS_MISION:
        if a1 >= anio_desde and a0 <= anio_hasta:
            out.append((sat, url))
    for sat, (a0, a1, plantilla) in ARCHIVOS_ANUALES.items():
        for y in range(max(a0, anio_desde), min(a1, anio_hasta) + 1):
            out.append((sat, plantilla.format(y=y)))
    return out


def _bajar(url: str, carpeta: str) -> Optional[str]:
    destino = os.path.join(carpeta, url.rsplit("/", 1)[1])
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "sentinel-omega-xray"})
        with urllib.request.urlopen(req, timeout=600) as r, open(destino, "wb") as w:
            while True:
                bloque = r.read(1 << 20)
                if not bloque:
                    break
                w.write(bloque)
        return destino
    except Exception as e:  # noqa: BLE001 — un año ausente no tumba el resto
        logger.warning("xray_historico: no se pudo bajar %s: %s", url, e)
        return None


def escribir(conn: sqlite3.Connection, horas: pd.DataFrame, archivos: Dict[int, str]) -> int:
    """UPSERT: una hora se reescribe solo si la nueva trae más minutos."""
    ahora = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    filas = [
        (ts, float(r.flux_max), float(r.flux_avg), int(r.n_min), int(r.n_saturado),
         int(r.satelite), BANDA, FUENTE, archivos.get(int(r.satelite), ""), ahora)
        for ts, r in horas.iterrows()
    ]
    conn.executemany(
        "INSERT INTO tbl_xray_historico (timestamp_blk, flux_max, flux_avg, n_min,"
        " n_saturado, satelite, banda, fuente, archivo, cargado_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?)"
        " ON CONFLICT(timestamp_blk) DO UPDATE SET"
        "  flux_max=excluded.flux_max, flux_avg=excluded.flux_avg,"
        "  n_min=excluded.n_min, n_saturado=excluded.n_saturado,"
        "  satelite=excluded.satelite, archivo=excluded.archivo,"
        "  cargado_at=excluded.cargado_at"
        " WHERE excluded.n_min > tbl_xray_historico.n_min",
        filas,
    )
    conn.commit()
    return len(filas)


def cargar(conn: sqlite3.Connection, anio_desde: int, anio_hasta: int,
           carpeta: Optional[str] = None) -> Dict[str, int]:
    """Baja, agrega y escribe. Devuelve estadísticas trazables."""
    migrar(conn)
    stats = {"archivos": 0, "archivos_fallidos": 0, "horas_escritas": 0}
    with tempfile.TemporaryDirectory(dir=carpeta) as tmp:
        # Por año para acotar memoria; el archivo de misión se baja una vez.
        cache: Dict[str, Optional[str]] = {}
        for anio in range(anio_desde, anio_hasta + 1):
            partes, usados = [], {}
            for sat, url in archivos_para(anio, anio):
                if url not in cache:
                    cache[url] = _bajar(url, tmp)
                    stats["archivos" if cache[url] else "archivos_fallidos"] += 1
                ruta = cache[url]
                if not ruta:
                    continue
                h = horas_de_archivo(ruta, sat)
                h = h[h.index.str.startswith(str(anio))]
                if len(h):
                    partes.append(h)
                    usados[sat] = url.rsplit("/", 1)[1]
            if not partes:
                logger.info("xray_historico %d: sin datos", anio)
                continue
            n = escribir(conn, elegir_por_hora(partes), usados)
            stats["horas_escritas"] += n
            logger.info("xray_historico %d: %d horas (satélites %s)",
                        anio, n, sorted(usados))
            # el archivo de misión se reutiliza; los anuales ya no hacen falta
            for url in [u for u in cache if "_y" in u.rsplit("/", 1)[1]]:
                if cache[url] and os.path.exists(cache[url]):
                    os.remove(cache[url])
                cache[url] = None
    return stats


def main(argv: Optional[List[str]] = None) -> int:
    from sentinel_omega.infrastructure.database.ruta_db import ruta_db_canonica

    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--desde", type=int, default=1995)
    ap.add_argument("--hasta", type=int, default=datetime.now(timezone.utc).year)
    ap.add_argument("--db", default=None)
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    conn = sqlite3.connect(a.db or ruta_db_canonica(), timeout=120)
    stats = cargar(conn, a.desde, a.hasta)
    logger.info("xray_historico terminado: %s", stats)
    return 0 if stats["horas_escritas"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
