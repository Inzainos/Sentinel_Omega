"""Focos térmicos satelitales (NASA FIRMS, MODIS 1 km) en la cumbre de cada volcán.

Pedido A4 de «sentinel Omega 2»: memoria térmica larga para Alfa-2, que solo
acumula en vivo desde 2026-07. Dos vías, la MISMA fuente (MODIS Collection 6.1):

* historia: archivo mundial por año, público, sin clave
  (`/data/country/zips/modis_<año>_all_countries.zip`, 2001 en adelante);
* año en curso: API de área con `FIRMS_MAP_KEY`, mundo en bloques de 5 días
  (`MODIS_SP` mientras exista, `MODIS_NRT` después).

Qué significa cada cosa, para no leer de más:
* Solo se guardan días CON foco. Un día sin fila dentro de un período cargado
  (`tbl_firms_log`) es «ningún foco detectado», que incluye «estaba nublado»:
  FIRMS no publica la nubosidad. Un día fuera de los períodos cargados es NULL.
* El conteo NO es comparable con `thermal_anomalies` de `tbl_cobertura_satelital`
  (productos Sentinel-3 por nodo, otra escala). Por eso vive en su propia tabla
  y no se mezcla con ese rasgo.
* El archivo anual se arma por país: un foco sobre el mar puede no venir.
* No entra al vector de ningún bot hasta que `medir_habilidad_firms` lo gane.
"""
from __future__ import annotations

import argparse
import http.client
import io
import json
import logging
import os
import sqlite3
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Dict, Iterable, List, Optional, Tuple

import numpy as np
import pandas as pd

from sentinel_omega.infrastructure.api._redact import sin_credenciales

logger = logging.getLogger(__name__)

RAIZ = "https://firms.modaps.eosdis.nasa.gov"
USER_AGENT = "sentinel-omega-firms"
ANIO_INICIAL = 2001              # primer año completo de MODIS Terra en FIRMS
RADIO_KM = 5.0                   # cumbre; 1 km de píxel + error de geolocalización
DIAS_BLOQUE = 5                  # máximo que acepta la API por consulta
MAX_BLOQUES_POR_CORRIDA = 80     # ~400 días: cubre el año en curso en una corrida
# Cuota medida el 2026-12-15: el mundo cuesta ~36 transacciones por día de datos
# y el tope es 5.000 cada 10 min (~27 bloques). Al pasarse, FIRMS contesta 400
# «Exceeding allowed transaction limit.»: no es un error del pedido.
ESPERA_CUOTA_S = 610
COLUMNAS = ["latitude", "longitude", "acq_date", "confidence", "frp", "daynight"]

# Habilidad
VENTANA_D = 30                   # focos acumulados antes del corte
HORIZONTE_D = 30                 # inicio de erupción después del corte
REPOSO_D = 90                    # sin erupción previa: si no, se mide la erupción
PERMUTACIONES = 2000
SEMILLA = 20261215

Lector = Callable[[str, Optional[str]], bytes]


def leer_http(url: str, destino: Optional[str] = None) -> bytes:
    """GET. Con `destino` escribe a disco (archivos anuales) y devuelve b''."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=180) as r:
        if destino is None:
            return r.read()
        with open(destino, "wb") as fh:
            while trozo := r.read(1 << 20):
                fh.write(trozo)
    return b""


def migrar(conn: sqlite3.Connection) -> None:
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS tbl_firms_volcan_dia (
        volcan TEXT NOT NULL, fecha TEXT NOT NULL, fuente TEXT NOT NULL,
        n_focos INTEGER NOT NULL, n_noche INTEGER NOT NULL,
        frp_max REAL, frp_suma REAL, confianza_media REAL,
        cargado_at TEXT NOT NULL,
        PRIMARY KEY (volcan, fecha, fuente));
    CREATE TABLE IF NOT EXISTS tbl_firms_log (
        fuente TEXT NOT NULL, desde TEXT NOT NULL, hasta TEXT NOT NULL,
        focos_mundo INTEGER NOT NULL, focos_volcan INTEGER NOT NULL,
        n_volcanes INTEGER NOT NULL, cargado_at TEXT NOT NULL,
        PRIMARY KEY (fuente, desde, hasta));
    """)
    conn.commit()


def volcanes(conn: sqlite3.Connection) -> pd.DataFrame:
    """Los del catálogo de erupciones, con su cumbre."""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                        "AND name='tbl_eventos_volcanicos_fuente'").fetchone():
        return pd.DataFrame(columns=["volcan", "lat", "lon"])
    return pd.read_sql_query(
        "SELECT volcan, AVG(lat) lat, AVG(lon) lon FROM tbl_eventos_volcanicos_fuente "
        "WHERE lat IS NOT NULL AND lon IS NOT NULL GROUP BY volcan ORDER BY volcan", conn)


def focos_en_cumbres(df: pd.DataFrame, volc: pd.DataFrame,
                     radio_km: float = RADIO_KM) -> pd.DataFrame:
    """Cruza focos con cumbres (haversine ≤ radio). Un foco puede contar para
    dos volcanes vecinos: cada cumbre mide lo que tiene cerca."""
    piezas = []
    la, lo = df["latitude"].to_numpy(float), df["longitude"].to_numpy(float)
    orden = np.argsort(la, kind="stable")
    la_o = la[orden]
    margen = radio_km / 110.0
    for v in volc.itertuples(index=False):
        i0, i1 = np.searchsorted(la_o, [v.lat - margen, v.lat + margen])
        if i0 == i1:
            continue
        idx = orden[i0:i1]
        dlon = np.radians((lo[idx] - v.lon + 180.0) % 360.0 - 180.0)
        f1, f2 = np.radians(v.lat), np.radians(la[idx])
        a = (np.sin((f2 - f1) / 2) ** 2
             + np.cos(f1) * np.cos(f2) * np.sin(dlon / 2) ** 2)
        cerca = idx[2 * 6371.0088 * np.arcsin(np.sqrt(a)) <= radio_km]
        if len(cerca):
            p = df.iloc[cerca].copy()
            p["volcan"] = v.volcan
            piezas.append(p)
    if not piezas:
        return df.iloc[0:0].assign(volcan=pd.Series(dtype=str))
    return pd.concat(piezas, ignore_index=True)


def _leer_csv(fh) -> pd.DataFrame:
    df = pd.read_csv(fh, usecols=lambda c: c in COLUMNAS)
    faltan = set(COLUMNAS) - set(df.columns)
    if faltan:
        # La API contesta 200 con un texto de error («Invalid MAP_KEY.»).
        raise ValueError(f"respuesta de FIRMS sin columnas {sorted(faltan)}")
    return df


def guardar_periodo(conn: sqlite3.Connection, fuente: str, desde: str, hasta: str,
                    n_mundo: int, cerca: pd.DataFrame, n_volcanes: int) -> int:
    """Escribe focos y período en UNA transacción: o consta completo o no consta."""
    ahora = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    cerca = cerca[(cerca["acq_date"] >= desde) & (cerca["acq_date"] <= hasta)]
    filas: List[Tuple] = []
    for (v, f), g in cerca.groupby(["volcan", "acq_date"]):
        filas.append((v, f, fuente, len(g), int((g["daynight"] == "N").sum()),
                      _num(g["frp"].max()), _num(g["frp"].sum(min_count=1)),
                      _num(pd.to_numeric(g["confidence"], errors="coerce").mean()), ahora))
    with conn:
        conn.execute("DELETE FROM tbl_firms_volcan_dia WHERE fuente=? AND fecha BETWEEN ? AND ?",
                     (fuente, desde, hasta))
        conn.executemany("INSERT INTO tbl_firms_volcan_dia VALUES (?,?,?,?,?,?,?,?,?)", filas)
        conn.execute("INSERT OR REPLACE INTO tbl_firms_log VALUES (?,?,?,?,?,?,?)",
                     (fuente, desde, hasta, int(n_mundo), int(len(cerca)), n_volcanes, ahora))
    return len(cerca)


def _num(x) -> Optional[float]:
    return None if x is None or pd.isna(x) else round(float(x), 3)


def cargar_anio(conn: sqlite3.Connection, anio: int, volc: pd.DataFrame,
                lector: Lector = leer_http) -> Dict[str, int]:
    """Un archivo anual mundial. Lanza HTTPError 404 si aún no se publica."""
    with tempfile.TemporaryDirectory(prefix="firms_") as d:
        ruta = os.path.join(d, "a.zip")
        contenido = lector(f"{RAIZ}/data/country/zips/modis_{anio}_all_countries.zip", ruta)
        if contenido:
            with open(ruta, "wb") as fh:
                fh.write(contenido)
        n_mundo, piezas = 0, []
        with zipfile.ZipFile(ruta) as z:
            for nombre in z.namelist():
                if not nombre.lower().endswith(".csv"):
                    continue
                with z.open(nombre) as fh:
                    df = _leer_csv(fh)
                n_mundo += len(df)
                p = focos_en_cumbres(df, volc)
                if len(p):
                    piezas.append(p)
    if n_mundo == 0:
        raise ValueError(f"archivo MODIS {anio} sin focos")
    cerca = (pd.concat(piezas, ignore_index=True) if piezas
             else pd.DataFrame(columns=COLUMNAS + ["volcan"]))
    # Islas y fronteras pueden venir en el archivo de dos países.
    cerca = cerca.drop_duplicates()
    n = guardar_periodo(conn, "MODIS_SP", f"{anio}-01-01", f"{anio}-12-31",
                        n_mundo, cerca, len(volc))
    return {"anio": anio, "focos_mundo": n_mundo, "focos_volcan": n}


def _dias_cargados(conn: sqlite3.Connection, fuente: str) -> set:
    dias = set()
    for a, b in conn.execute("SELECT desde, hasta FROM tbl_firms_log WHERE fuente=?", (fuente,)):
        d, fin = date.fromisoformat(a), date.fromisoformat(b)
        while d <= fin:
            dias.add(d)
            d += timedelta(days=1)
    return dias


def _bloques(dias: Iterable[date]) -> List[Tuple[date, int]]:
    """Agrupa días faltantes en bloques contiguos de hasta DIAS_BLOQUE."""
    out: List[Tuple[date, int]] = []
    for d in sorted(dias):
        if out and out[-1][1] < DIAS_BLOQUE and d == out[-1][0] + timedelta(days=out[-1][1]):
            out[-1] = (out[-1][0], out[-1][1] + 1)
        else:
            out.append((d, 1))
    return out


def _es_cuota(e: urllib.error.HTTPError) -> bool:
    try:
        return e.code in (400, 429) and b"transaction limit" in e.read(500).lower()
    except (OSError, ValueError, AttributeError):
        return False


def actualizar_firms(conn: sqlite3.Connection, lector: Lector = leer_http,
                     hoy: Optional[date] = None, clave: Optional[str] = None,
                     historia: bool = False, pausa_s: float = 1.0,
                     espera_cuota_s: float = 0.0) -> Dict[str, object]:
    """Trae lo que falte. `historia=True` añade los archivos anuales (una vez);
    el barrido diario solo pide días nuevos. Error de red = no consta nada.

    Cuota agotada: con `espera_cuota_s` espera y repite UNA vez por bloque; sin
    ella corta y deja el resto para la corrida siguiente."""
    volc = volcanes(conn)
    if volc.empty:
        return {"omitido": "sin catálogo volcánico"}
    migrar(conn)
    hoy = hoy or datetime.now(timezone.utc).date()
    clave = os.environ.get("FIRMS_MAP_KEY", "") if clave is None else clave
    stats: Dict[str, object] = {"volcanes": len(volc), "anios": 0, "bloques": 0,
                                "focos_volcan": 0, "errores": 0}
    if historia:
        for anio in range(ANIO_INICIAL, hoy.year):
            if conn.execute("SELECT 1 FROM tbl_firms_log WHERE fuente='MODIS_SP' AND desde=? "
                            "AND hasta=?", (f"{anio}-01-01", f"{anio}-12-31")).fetchone():
                continue
            try:
                r = cargar_anio(conn, anio, volc, lector)
            except (http.client.HTTPException, OSError, ValueError, zipfile.BadZipFile) as e:
                stats["errores"] += 1
                logger.warning("FIRMS %d no cargado: %s", anio, sin_credenciales(e))
                continue
            stats["anios"] += 1
            stats["focos_volcan"] += r["focos_volcan"]
            logger.info("FIRMS %s", r)
    if not clave:
        stats["omitido_api"] = "sin FIRMS_MAP_KEY"
        return stats

    try:
        disp = pd.read_csv(io.BytesIO(lector(
            f"{RAIZ}/api/data_availability/csv/{clave}/all", None))).set_index("data_id")
        rangos = {f: (date.fromisoformat(disp.loc[f, "min_date"]),
                      date.fromisoformat(disp.loc[f, "max_date"]))
                  for f in ("MODIS_SP", "MODIS_NRT")}
    except (http.client.HTTPException, OSError, ValueError, KeyError) as e:
        stats["errores"] += 1
        logger.warning("FIRMS sin disponibilidad: %s", sin_credenciales(e))
        return stats

    ene1 = date(hoy.year, 1, 1)
    sp = _dias_cargados(conn, "MODIS_SP")
    nrt = _dias_cargados(conn, "MODIS_NRT")
    pend: List[Tuple[str, date, int]] = []
    for fuente, ya in (("MODIS_SP", sp), ("MODIS_NRT", nrt)):
        a, b = rangos[fuente]
        # Hoy (UTC) está a medias: se pide mañana, ya completo.
        a, b = max(a, ene1), min(b, hoy - timedelta(days=1))
        dias = [a + timedelta(days=i) for i in range((b - a).days + 1)]
        pend += [(fuente, d, n) for d, n in _bloques(x for x in dias if x not in ya)]
    vistos = 0
    for fuente, d, n in pend[:MAX_BLOQUES_POR_CORRIDA]:
        hasta = d + timedelta(days=n - 1)
        url = f"{RAIZ}/api/area/csv/{clave}/{fuente}/world/{n}/{d.isoformat()}"
        try:
            try:
                crudo = lector(url, None)
            except urllib.error.HTTPError as e:
                if not _es_cuota(e):
                    raise
                if not espera_cuota_s:
                    stats["cuota_agotada"] = True
                    logger.info("FIRMS: cuota agotada; %d bloques para la próxima corrida",
                                len(pend) - vistos)
                    break
                logger.info("FIRMS: cuota agotada; espero %.0f s", espera_cuota_s)
                time.sleep(espera_cuota_s)
                crudo = lector(url, None)
            df = _leer_csv(io.BytesIO(crudo))
            if df.empty:
                raise ValueError("mundo sin focos: respuesta vacía, no es un dato")
        except (http.client.HTTPException, OSError, ValueError) as e:
            vistos += 1
            stats["errores"] += 1
            logger.warning("FIRMS %s %s+%d no cargado: %s", fuente, d, n, sin_credenciales(e))
            continue
        vistos += 1
        stats["bloques"] += 1
        stats["focos_volcan"] += guardar_periodo(
            conn, fuente, d.isoformat(), hasta.isoformat(), len(df),
            focos_en_cumbres(df, volc), len(volc))
        time.sleep(pausa_s)
    stats["bloques_pendientes"] = len(pend) - vistos
    return stats


def _auc_por_volcan(x: np.ndarray, y: np.ndarray, grupos: List[np.ndarray]) -> Optional[float]:
    """AUC contando SOLO pares del mismo volcán: mide CUÁNDO, no CUÁL."""
    from scipy.stats import rankdata
    gana = pares = 0.0
    for g in grupos:
        yy = y[g]
        p = int(yy.sum())
        q = len(g) - p
        if p == 0 or q == 0:
            continue
        gana += rankdata(x[g])[yy == 1].sum() - p * (p + 1) / 2
        pares += p * q
    return None if pares == 0 else float(gana / pares)


def medir_habilidad_firms(conn: sqlite3.Connection, ventana_d: int = VENTANA_D,
                          horizonte_d: int = HORIZONTE_D, reposo_d: int = REPOSO_D,
                          permutaciones: int = PERMUTACIONES) -> Dict[str, object]:
    """¿Más focos en los `ventana_d` días previos anuncian el INICIO de una
    erupción en los `horizonte_d` siguientes, en el mismo volcán?

    Cortes cada `horizonte_d` días. Se descartan los cortes con erupción en los
    `reposo_d` días previos (catálogo: una fila por día de emisión): ahí el calor
    ES la erupción, no su aviso. Nulo: rotación circular de las etiquetas dentro
    de cada volcán, que conserva su tasa base y su agrupamiento.
    """
    out: Dict[str, object] = {"n": 0, "n_pos": 0, "volcanes_con_inicio": 0, "auc": None,
                              "p": None, "ventana_d": ventana_d, "horizonte_d": horizonte_d,
                              "reposo_d": reposo_d}
    dias = sorted(_dias_cargados(conn, "MODIS_SP") | _dias_cargados(conn, "MODIS_NRT"))
    fin = conn.execute("SELECT MAX(fecha) FROM tbl_eventos_volcanicos_fuente").fetchone()[0]
    if not dias or not fin:
        return out
    cero = dias[0]
    n_d = (dias[-1] - cero).days + 1
    cargado = np.zeros(n_d + 1, int)
    cargado[[(d - cero).days + 1 for d in dias]] = 1
    cargado = cargado.cumsum()
    tope = (date.fromisoformat(fin[:10]) - cero).days
    focos: Dict[str, np.ndarray] = {}
    # SP manda; NRT solo donde no hay SP.
    for v, f, n in conn.execute(
            "SELECT volcan, fecha, COALESCE(MAX(CASE WHEN fuente='MODIS_SP' THEN n_focos END),"
            " MAX(n_focos)) FROM tbl_firms_volcan_dia GROUP BY volcan, fecha"):
        i = (date.fromisoformat(f) - cero).days
        if 0 <= i < n_d:
            focos.setdefault(v, np.zeros(n_d + 1))[i + 1] = n
    erup: Dict[str, List[int]] = {}
    for v, f in conn.execute("SELECT DISTINCT volcan, substr(fecha,1,10) "
                             "FROM tbl_eventos_volcanicos_fuente ORDER BY 2"):
        erup.setdefault(v, []).append((date.fromisoformat(f) - cero).days)
    xs, ys, gs = [], [], []
    for v, dd in erup.items():
        e = np.array(dd)
        ac = focos.get(v, np.zeros(n_d + 1)).cumsum()
        ini = len(xs)
        for t in range(max(ventana_d, reposo_d), min(n_d, tope - horizonte_d) + 1, horizonte_d):
            # La ventana [t-ventana, t) tiene que estar cargada entera.
            if cargado[t] - cargado[t - ventana_d] != ventana_d:
                continue
            if ((e >= t - reposo_d) & (e < t)).any():
                continue
            xs.append(ac[t] - ac[t - ventana_d])
            ys.append(int(((e >= t) & (e < t + horizonte_d)).any()))
        if len(xs) > ini:
            gs.append(np.arange(ini, len(xs)))
    x, y = np.array(xs, float), np.array(ys, int)
    out["n"], out["n_pos"] = len(x), int(y.sum())
    out["volcanes_con_inicio"] = sum(1 for g in gs if y[g].any())
    if not len(x):
        return out
    auc = _auc_por_volcan(x, y, gs)
    if auc is None:
        return out
    rng = np.random.default_rng(SEMILLA)
    utiles = [g for g in gs if 0 < y[g].sum() < len(g)]
    peor = 0
    for _ in range(permutaciones):
        yp = y.copy()
        for g in utiles:
            yp[g] = np.roll(y[g], rng.integers(len(g)))
        peor += _auc_por_volcan(x, yp, utiles) >= auc
    pos, neg = x[y == 1], x[y == 0]
    out.update(auc=round(auc, 4), p=round((peor + 1) / (permutaciones + 1), 4),
               con_foco_antes_de_inicio=round(float((pos > 0).mean()), 4),
               con_foco_sin_inicio=round(float((neg > 0).mean()), 4))
    return out


def main(argv: Optional[List[str]] = None) -> int:
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [FIRMS] %(levelname)s %(message)s")
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--db-path", required=True)
    ap.add_argument("--historia", action="store_true", help="cargar los archivos anuales")
    ap.add_argument("--solo-habilidad", action="store_true")
    args = ap.parse_args(argv)
    conn = sqlite3.connect(args.db_path, timeout=120)
    try:
        r = {} if args.solo_habilidad else actualizar_firms(
            conn, historia=args.historia, espera_cuota_s=ESPERA_CUOTA_S if args.historia else 0)
        r["habilidad"] = medir_habilidad_firms(conn)
    finally:
        conn.close()
    print(json.dumps(r, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
