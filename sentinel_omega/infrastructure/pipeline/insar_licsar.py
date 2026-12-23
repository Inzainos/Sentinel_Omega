"""Deformación volcánica InSAR real (A3, GO del Capitán 2026-12-14).

Diseño (Drive, «sentinel Omega 2»): la prioridad satelital es «deformación,
luego térmica, después gases»; Beta-2 debe tener memoria satelital de
Sentinel-1. Prueba con datos reales: `estado/A3_A4_PRUEBA_SATELITAL_2026-12-14.md`
(Campi Flegrei, par anual 2024-06→2025-06: +124 mm LOS en Pozzuoli; pares de
6–12 días = ruido troposférico, σ 10,3 mm).

Fuente: COMET-LiCSAR (Sentinel-1, interferogramas geocodificados), espejo
público sin llave:
    https://gws-access.jasmin.ac.uk/public/nceo_geohazards/LiCSAR_products.public/
El árbol sin `.public` trae enlaces rotos (medido). El índice global de frames
(polígono + id) está en `shared/frames/frames.csv`.

Qué se guarda, de qué dato:
* `tbl_insar_frames`: los 2.538 frames con su polígono (refresco mensual).
* `tbl_deformacion_insar`: por (volcán, frame, par) el desplazamiento LOS en mm
  en la cumbre: mediana de la fase desenvuelta en un disco de `R_CENTRO_KM`
  menos la mediana de un anillo de referencia `R_REF_KM` (fuera del edificio),
  LOS = −fase·λ/4π (+ = hacia el satélite, convención LiCSAR). Píxel con
  coherencia < `COH_MIN` o fase 0 (sin dato) → fuera. Si no quedan
  `MIN_PIX_CENTRO` / `MIN_PIX_REF` píxeles, la fila queda con `los_mm` NULL y su
  motivo: dato faltante = NULL, nunca un valor plausible.
* Solo pares de ~1 año (`DIAS_PAR`): la prueba midió que los pares cortos son
  atmósfera. Por (volcán, frame) se forma una cadena de pares disjuntos hacia
  atrás desde el más reciente.

Qué NO hace: no entra al vector de ningún bot. LiCSAR lleva ~5 meses de rezago
(último interferograma de Campi Flegrei: 2026-07-14), así que es ESTADO LENTO
de deformación por volcán, no precursor de 72 h. `medir_habilidad_insar` mide si
el levantamiento precede erupciones contra el nulo de la tasa base del volcán;
entra al vector solo si esa habilidad se mide (regla 8/11 del repo).

Lectura por rango: el `geo.unw.tif` de LiCSAR es float32 SIN compresión, una
fila por tira (48 MB por par). Se piden por HTTP solo las filas alrededor del
volcán (~7 MB). Si el archivo viene comprimido o en otra disposición, se baja
completo (la coherencia `geo.cc.tif` viene comprimida: ~4,6 MB).
"""
from __future__ import annotations

import csv
import http.client
import io
import json
import logging
import math
import re
import sqlite3
import struct
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np

logger = logging.getLogger("sentinel_omega.insar_licsar")

RAIZ = "https://gws-access.jasmin.ac.uk/public/nceo_geohazards"
PRODUCTOS = f"{RAIZ}/LiCSAR_products.public"
FRAMES_CSV = f"{RAIZ}/shared/frames/frames.csv"
FUENTE = "COMET-LiCSAR (Sentinel-1) LiCSAR_products.public"
USER_AGENT = "sentinel-omega-insar"

LAMBDA_MM = 55.465763          # Sentinel-1 banda C
COH_MIN = 0.3
R_CENTRO_KM = 2.0
R_REF_KM = (15.0, 25.0)
MIN_PIX_CENTRO = 20
MIN_PIX_REF = 1000
DIAS_PAR = (300, 430)
DESDE_ERUPCIONES = "2014-10-01"   # Sentinel-1A operativo
CADENCIA_DIAS = 7
REFRESCO_FRAMES_DIAS = 30
MAX_PARES_POR_CORRIDA = 40
INTENTOS_POR_FRAME = 3
HORIZONTE_HABILIDAD_D = 180

Lector = Callable[[str, Optional[Tuple[int, int]]], bytes]


# ─── Red ──────────────────────────────────────────────────────────────────────

def leer_http(url: str, rango: Optional[Tuple[int, int]] = None, timeout: int = 120) -> bytes:
    """Bytes de `url` (rango inclusivo opcional). Lanza en error de red."""
    cab = {"User-Agent": USER_AGENT}
    if rango is not None:
        cab["Range"] = f"bytes={rango[0]}-{rango[1]}"
    req = urllib.request.Request(url, headers=cab)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        datos = r.read()
        if rango is not None and r.status != 206:
            # El servidor ignoró el rango: devolvió el archivo entero.
            return datos[rango[0]:rango[1] + 1]
        return datos


# ─── Esquema (forward-only) ──────────────────────────────────────────────────

def migrar(conn: sqlite3.Connection) -> None:
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS tbl_insar_frames (
            frame TEXT PRIMARY KEY,
            direccion TEXT,
            poligono_wkt TEXT NOT NULL,
            descargado_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS tbl_deformacion_insar (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            volcan TEXT NOT NULL,
            id_nodo INTEGER,
            lat REAL NOT NULL,
            lon REAL NOT NULL,
            frame TEXT NOT NULL,
            par TEXT NOT NULL,
            fecha_ini TEXT NOT NULL,
            fecha_fin TEXT NOT NULL,
            dias INTEGER NOT NULL,
            los_mm REAL,
            n_centro INTEGER,
            n_ref INTEGER,
            motivo TEXT,
            fuente TEXT NOT NULL,
            calculado_at TEXT NOT NULL,
            UNIQUE (volcan, frame, par)
        );
        CREATE INDEX IF NOT EXISTS idx_deformacion_insar_volcan
            ON tbl_deformacion_insar (volcan, fecha_fin);
        CREATE TABLE IF NOT EXISTS tbl_insar_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ejecutado_at TEXT NOT NULL,
            stats_json TEXT
        );
    """)
    conn.commit()


def _ahora() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


# ─── Frames ──────────────────────────────────────────────────────────────────

def refrescar_frames(conn: sqlite3.Connection, lector: Lector = leer_http,
                     forzar: bool = False) -> Dict[str, object]:
    """Carga el índice global de frames si falta o tiene más de un mes."""
    import shapely.wkb

    fila = conn.execute("SELECT COUNT(*), MAX(descargado_at) FROM tbl_insar_frames").fetchone()
    if not forzar and fila[0] and fila[1]:
        edad = datetime.now(timezone.utc) - datetime.strptime(
            fila[1], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        if edad < timedelta(days=REFRESCO_FRAMES_DIAS):
            return {"frames": fila[0], "refrescado": False}
    texto = lector(FRAMES_CSV, None).decode("utf-8", errors="replace")
    csv.field_size_limit(10 ** 8)
    filas = []
    descartados = 0
    for r in csv.DictReader(io.StringIO(texto)):
        try:
            geom = shapely.wkb.loads(bytes.fromhex(r["the_geom"]))
        except (ValueError, KeyError, TypeError) as e:
            descartados += 1
            logger.warning("frame sin polígono legible (%s): %s", r.get("frame"), e)
            continue
        filas.append((r["frame"], r.get("direction"), geom.wkt, _ahora()))
    if not filas:
        raise RuntimeError("frames.csv sin frames legibles: no se reemplaza el índice")
    conn.executemany(
        "INSERT INTO tbl_insar_frames (frame, direccion, poligono_wkt, descargado_at) "
        "VALUES (?,?,?,?) ON CONFLICT(frame) DO UPDATE SET direccion=excluded.direccion, "
        "poligono_wkt=excluded.poligono_wkt, descargado_at=excluded.descargado_at", filas)
    conn.commit()
    return {"frames": len(filas), "refrescado": True, "descartados": descartados}


def frames_que_cubren(conn: sqlite3.Connection, lat: float, lon: float) -> List[str]:
    import shapely.wkt
    from shapely.geometry import Point

    p = Point(lon, lat)
    return [f for f, wkt in conn.execute(
        "SELECT frame, poligono_wkt FROM tbl_insar_frames ORDER BY frame")
        if shapely.wkt.loads(wkt).contains(p)]


# ─── Volcanes objetivo ───────────────────────────────────────────────────────

def volcanes_objetivo(conn: sqlite3.Connection,
                      desde: str = DESDE_ERUPCIONES) -> List[Dict[str, object]]:
    """Volcanes con erupción en el catálogo desde Sentinel-1, del más reciente."""
    filas = conn.execute(
        "SELECT volcan, AVG(lat), AVG(lon), MAX(fecha), "
        " (SELECT id_nodo FROM tbl_eventos_volcanicos_fuente e2 "
        "   WHERE e2.volcan = e.volcan ORDER BY fecha DESC LIMIT 1) "
        "FROM tbl_eventos_volcanicos_fuente e "
        "WHERE fecha >= ? AND lat IS NOT NULL AND lon IS NOT NULL "
        "GROUP BY volcan ORDER BY MAX(fecha) DESC", (desde,)).fetchall()
    return [{"volcan": v, "lat": float(la), "lon": float(lo), "ultima": u,
             "id_nodo": nd} for v, la, lo, u, nd in filas]


# ─── Pares ───────────────────────────────────────────────────────────────────

def _fecha(s: str) -> date:
    return datetime.strptime(s, "%Y%m%d").date()


def pares_del_frame(frame: str, lector: Lector = leer_http) -> List[str]:
    """Nombres `AAAAMMDD_AAAAMMDD` de los interferogramas publicados del frame."""
    track = str(int(frame[:3]))
    html = lector(f"{PRODUCTOS}/{track}/{frame}/interferograms/", None).decode(
        "utf-8", errors="replace")
    return sorted(set(re.findall(r'href="(\d{8}_\d{8})/"', html)))


def cadena_anual(pares: List[str], dias: Tuple[int, int] = DIAS_PAR) -> List[str]:
    """Pares de ~1 año DISJUNTOS, del más reciente hacia atrás: cada par termina
    en o antes de que empiece el anterior elegido (sin traslape: cada metro de
    deformación se cuenta una vez)."""
    validos = []
    for p in pares:
        a, b = p.split("_")
        d = (_fecha(b) - _fecha(a)).days
        if dias[0] <= d <= dias[1]:
            validos.append((_fecha(b), _fecha(a), p))
    validos.sort(reverse=True)
    cadena: List[str] = []
    limite: Optional[date] = None
    for fin, ini, p in validos:
        if limite is None or fin <= limite:
            cadena.append(p)
            limite = ini
    return cadena


# ─── GeoTIFF por ventana ─────────────────────────────────────────────────────

_TAM_TIPO = {1: 1, 2: 1, 3: 2, 4: 4, 11: 4, 12: 8, 16: 8}
_FMT_TIPO = {1: "B", 2: "c", 3: "H", 4: "I", 11: "f", 12: "d", 16: "Q"}


class _Remoto:
    """Lectura perezosa de un archivo remoto por rangos, con la cabecera en caché."""

    def __init__(self, url: str, lector: Lector, cabeza: int = 65536):
        self.url, self.lector = url, lector
        self.buf = lector(url, (0, cabeza - 1))

    def bytes(self, off: int, n: int) -> bytes:
        if off + n <= len(self.buf):
            return self.buf[off:off + n]
        return self.lector(self.url, (off, off + n - 1))


def _tags_tiff(rem: _Remoto) -> Optional[Tuple[str, Dict[int, tuple]]]:
    orden = rem.bytes(0, 2)
    if orden not in (b"II", b"MM"):
        return None
    e = "<" if orden == b"II" else ">"
    if struct.unpack(e + "H", rem.bytes(2, 2))[0] != 42:
        return None                       # BigTIFF u otra cosa: ruta completa
    ifd = struct.unpack(e + "I", rem.bytes(4, 4))[0]
    n = struct.unpack(e + "H", rem.bytes(ifd, 2))[0]
    tags: Dict[int, tuple] = {}
    entradas = rem.bytes(ifd + 2, 12 * n)
    for i in range(n):
        tag, tipo, cuenta = struct.unpack(e + "HHI", entradas[12 * i:12 * i + 8])
        if tipo not in _TAM_TIPO:
            continue
        tam = _TAM_TIPO[tipo] * cuenta
        crudo = (entradas[12 * i + 8:12 * i + 8 + tam] if tam <= 4 else
                 rem.bytes(struct.unpack(e + "I", entradas[12 * i + 8:12 * i + 12])[0], tam))
        if tipo == 2:
            continue
        tags[tag] = struct.unpack(e + _FMT_TIPO[tipo] * cuenta, crudo)
    return e, tags


def _limites(tie, sc, ancho, alto, lat, lon, radio_km):
    fila = (tie[4] - lat) / sc[1]
    col = (lon - tie[3]) / sc[0]
    dr = radio_km / (abs(sc[1]) * 111.0)
    dc = radio_km / (abs(sc[0]) * 111.0 * max(math.cos(math.radians(lat)), 1e-6))
    r0, r1 = max(int(math.floor(fila - dr)), 0), min(int(math.ceil(fila + dr)), alto - 1)
    c0, c1 = max(int(math.floor(col - dc)), 0), min(int(math.ceil(col + dc)), ancho - 1)
    return r0, r1, c0, c1, fila, col


def ventana_tif(url: str, lat: float, lon: float, radio_km: float,
                lector: Lector = leer_http):
    """(arr, fila_centro, col_centro, escala) de la ventana del GeoTIFF alrededor
    de (lat, lon); None si el punto cae fuera del ráster."""
    rem = _Remoto(url, lector)
    meta = _tags_tiff(rem)
    if meta is not None:
        e, t = meta
        ancho, alto = t[256][0], t[257][0]
        comp = t.get(259, (1,))[0]
        bits = t.get(258, (8,))[0]
        fmt = t.get(339, (1,))[0]
        rps = t.get(278, (alto,))[0]
        offs, cnts = t.get(273), t.get(279)
        tie, sc = t.get(33922), t.get(33550)
        if tie is None or sc is None:
            return None
        r0, r1, c0, c1, fila, col = _limites(tie, sc, ancho, alto, lat, lon, radio_km)
        if not (0 <= fila < alto and 0 <= col < ancho):
            return None
        s0, s1 = r0 // rps, r1 // rps
        contiguo = offs is not None and cnts is not None and all(
            offs[s + 1] == offs[s] + cnts[s] for s in range(s0, s1))
        dt = {(32, 3): "f4", (64, 3): "f8", (8, 1): "u1", (16, 1): "u2"}.get((bits, fmt))
        if comp == 1 and contiguo and dt is not None:
            # Sin compresión las filas son contiguas: se piden solo r0..r1,
            # aunque la tira tenga muchas filas.
            fila_b = ancho * np.dtype(dt).itemsize
            ini = offs[s0] + (r0 - s0 * rps) * fila_b
            fin = offs[s1] + (r1 - s1 * rps + 1) * fila_b
            crudo = rem.bytes(ini, fin - ini)
            filas = np.frombuffer(crudo, dtype=np.dtype(dt).newbyteorder(e))
            arr = filas.reshape(-1, ancho)[:, c0:c1 + 1].astype(np.float64)
            return arr, fila - r0, col - c0, sc
    # Ruta completa: comprimido, por mosaicos o sin cabecera clásica.
    from PIL import Image
    im = Image.open(io.BytesIO(lector(url, None)))
    tie, sc = im.tag_v2.get(33922), im.tag_v2.get(33550)
    if tie is None or sc is None:
        return None
    ancho, alto = im.size
    r0, r1, c0, c1, fila, col = _limites(tie, sc, ancho, alto, lat, lon, radio_km)
    if not (0 <= fila < alto and 0 <= col < ancho):
        return None
    arr = np.array(im, dtype=np.float64)[r0:r1 + 1, c0:c1 + 1]
    return arr, fila - r0, col - c0, sc


# ─── Desplazamiento en la cumbre ─────────────────────────────────────────────

def los_en_cumbre(unw: np.ndarray, coh: np.ndarray, fila: float, col: float,
                  sc, lat: float) -> Tuple[Optional[float], int, int, Optional[str]]:
    """(los_mm, n_centro, n_ref, motivo). `coh` en 0–1. Sin píxeles → NULL."""
    if unw.shape != coh.shape:
        return None, 0, 0, f"rejillas distintas unw{unw.shape} cc{coh.shape}"
    u = unw.copy()
    u[(u == 0) | ~np.isfinite(u) | (coh < COH_MIN)] = np.nan
    yy, xx = np.indices(u.shape)
    dy = (yy - fila) * abs(sc[1]) * 111.0
    dx = (xx - col) * abs(sc[0]) * 111.0 * math.cos(math.radians(lat))
    d = np.hypot(dy, dx)
    centro = u[d < R_CENTRO_KM]
    ref = u[(d >= R_REF_KM[0]) & (d < R_REF_KM[1])]
    nc, nr = int(np.isfinite(centro).sum()), int(np.isfinite(ref).sum())
    if nc < MIN_PIX_CENTRO or nr < MIN_PIX_REF:
        return None, nc, nr, f"coherencia insuficiente (centro {nc}, ref {nr})"
    fase = float(np.nanmedian(centro) - np.nanmedian(ref))
    return round(-fase * LAMBDA_MM / (4 * math.pi), 2), nc, nr, None


def medir_par(frame: str, par: str, lat: float, lon: float,
              lector: Lector = leer_http) -> Tuple[Optional[float], int, int, Optional[str]]:
    track = str(int(frame[:3]))
    base = f"{PRODUCTOS}/{track}/{frame}/interferograms/{par}/{par}"
    radio = R_REF_KM[1] + 1.0
    vu = ventana_tif(base + ".geo.unw.tif", lat, lon, radio, lector)
    if vu is None:
        return None, 0, 0, "volcán fuera del ráster del par"
    vc = ventana_tif(base + ".geo.cc.tif", lat, lon, radio, lector)
    if vc is None:
        return None, 0, 0, "coherencia fuera del ráster del par"
    unw, fila, col, sc = vu
    cc, fila_c, col_c, sc_c = vc
    alineado = _alinear(unw, fila, col, sc, cc, fila_c, col_c, sc_c)
    if isinstance(alineado, str):
        return None, 0, 0, alineado
    unw, cc, fila, col = alineado
    # LiCSAR guarda la coherencia como byte 0–255.
    coh = cc / 255.0 if np.nanmax(cc) > 1.0 else cc
    return los_en_cumbre(unw, coh, fila, col, sc, lat)


def _alinear(unw, fu, cu, su, cc, fc, ccol, scc):
    """Recorta fase y coherencia a la MISMA rejilla alrededor del volcán.

    Los dos GeoTIFF de un par pueden diferir en uno o dos píxeles de extensión
    (medido: Mayon 134D, unw 471×483 contra cc 470×484). Se alinean por el
    píxel del volcán; solo si las rejillas comparten paso y fase. Si no, se
    devuelve el motivo (NULL honesto), nunca una mezcla de píxeles distintos."""
    if not (np.isclose(su[0], scc[0], rtol=1e-6) and np.isclose(su[1], scc[1], rtol=1e-6)):
        return f"rejillas con paso distinto unw{tuple(su[:2])} cc{tuple(scc[:2])}"
    ru, ku, rc, kc = int(round(fu)), int(round(cu)), int(round(fc)), int(round(ccol))
    if abs((fu - ru) - (fc - rc)) > 0.25 or abs((cu - ku) - (ccol - kc)) > 0.25:
        return "rejillas desalineadas (fase de píxel distinta)"
    arriba, izq = min(ru, rc), min(ku, kc)
    abajo = min(unw.shape[0] - ru, cc.shape[0] - rc)
    der = min(unw.shape[1] - ku, cc.shape[1] - kc)
    u = unw[ru - arriba:ru + abajo, ku - izq:ku + der]
    c = cc[rc - arriba:rc + abajo, kc - izq:kc + der]
    return u, c, fu - (ru - arriba), cu - (ku - izq)


# ─── Corrida ─────────────────────────────────────────────────────────────────

def _ya_medidos(conn, volcan: str, frame: str) -> set:
    return {p for (p,) in conn.execute(
        "SELECT par FROM tbl_deformacion_insar WHERE volcan=? AND frame=?",
        (volcan, frame))}


def actualizar_insar(conn: sqlite3.Connection, lector: Lector = leer_http,
                     forzar: bool = False,
                     max_pares: int = MAX_PARES_POR_CORRIDA,
                     solo_volcanes: Optional[List[str]] = None) -> Dict[str, object]:
    """Refresca la deformación InSAR. Cadencia semanal salvo `forzar`.

    Prioridad: volcanes con erupción más reciente primero; por cada (volcán,
    frame) se mide el par más reciente aún no medido de su cadena anual. Un
    fallo de red no escribe fila (se reintenta la próxima corrida); un par sin
    coherencia SÍ escribe fila con NULL y motivo (no se reintenta en vano).
    """
    migrar(conn)
    if not forzar:
        u = conn.execute("SELECT MAX(ejecutado_at) FROM tbl_insar_log").fetchone()[0]
        if u:
            edad = datetime.now(timezone.utc) - datetime.strptime(
                u, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
            if edad < timedelta(days=CADENCIA_DIAS):
                logger.info("InSAR: última corrida hace %s; cadencia %d d — se omite",
                            edad, CADENCIA_DIAS)
                return {"omitido": "cadencia", "ultima": u}
    # Primero los volcanes: sin catálogo no se sale a la red para nada.
    try:
        volcanes = volcanes_objetivo(conn)
    except sqlite3.OperationalError as e:
        logger.info("InSAR: sin catálogo volcánico (%s) — se omite", e)
        return {"omitido": "sin catálogo volcánico"}
    if solo_volcanes:
        volcanes = [v for v in volcanes if v["volcan"] in set(solo_volcanes)]
    if not volcanes:
        logger.info("InSAR: ningún volcán con erupción desde %s — se omite", DESDE_ERUPCIONES)
        return {"omitido": "sin volcanes objetivo"}
    stats: Dict[str, object] = {"frames": refrescar_frames(conn, lector)}
    medidos = nulos = errores_red = sin_frame = sin_pares = no_publicados = 0
    for v in volcanes:
        if medidos + nulos >= max_pares:
            break
        frames = frames_que_cubren(conn, v["lat"], v["lon"])
        if not frames:
            sin_frame += 1
            logger.info("InSAR: %s sin frame LiCSAR que lo cubra", v["volcan"])
            continue
        for fr in frames:
            if medidos + nulos >= max_pares:
                break
            try:
                cadena = cadena_anual(pares_del_frame(fr, lector))
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    logger.info("InSAR: %s/%s sin productos públicos", v["volcan"], fr)
                    continue
                errores_red += 1
                logger.warning("InSAR: %s listado falló: %s", fr, e)
                continue
            except (http.client.HTTPException, OSError) as e:
                errores_red += 1
                logger.warning("InSAR: %s listado falló: %s", fr, e)
                continue
            hechos = _ya_medidos(conn, v["volcan"], fr)
            pendientes = [p for p in cadena if p not in hechos]
            if not pendientes:
                sin_pares += 1
                continue
            resultado = None
            for par in pendientes[:INTENTOS_POR_FRAME]:
                try:
                    resultado = medir_par(fr, par, v["lat"], v["lon"], lector)
                    break
                except urllib.error.HTTPError as e:
                    if e.code in (403, 404):
                        # Listado pero aún no publicado (medido: 403 en pares
                        # recientes). No es caída de red ni dato: se pasa al
                        # siguiente par de la cadena, sin escribir fila.
                        no_publicados += 1
                        logger.info("InSAR: %s %s %s no publicado (HTTP %d); "
                                    "siguiente par", v["volcan"], fr, par, e.code)
                        continue
                    errores_red += 1
                    logger.warning("InSAR: %s %s %s falló la descarga: %s",
                                   v["volcan"], fr, par, e)
                    break
                except (http.client.HTTPException, OSError) as e:
                    errores_red += 1
                    logger.warning("InSAR: %s %s %s falló la descarga: %s",
                                   v["volcan"], fr, par, e)
                    break
            if resultado is None:
                continue
            los, nc, nr, motivo = resultado
            a, b = par.split("_")
            conn.execute(
                "INSERT OR IGNORE INTO tbl_deformacion_insar (volcan, id_nodo, lat, lon, "
                "frame, par, fecha_ini, fecha_fin, dias, los_mm, n_centro, n_ref, motivo, "
                "fuente, calculado_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (v["volcan"], v["id_nodo"], v["lat"], v["lon"], fr, par,
                 _fecha(a).isoformat(), _fecha(b).isoformat(),
                 (_fecha(b) - _fecha(a)).days, los, nc, nr, motivo, FUENTE, _ahora()))
            conn.commit()
            if los is None:
                nulos += 1
                logger.info("InSAR: %s %s %s → NULL (%s)", v["volcan"], fr, par, motivo)
            else:
                medidos += 1
                logger.info("InSAR: %s %s %s → %+.1f mm LOS (centro %d px, ref %d px)",
                            v["volcan"], fr, par, los, nc, nr)
    stats.update(volcanes=len(volcanes), medidos=medidos, nulos=nulos,
                 errores_red=errores_red, no_publicados=no_publicados, sin_frame=sin_frame,
                 frames_al_dia=sin_pares,
                 filas_total=conn.execute(
                     "SELECT COUNT(*) FROM tbl_deformacion_insar").fetchone()[0])
    stats["habilidad"] = medir_habilidad_insar(conn)
    conn.execute("INSERT INTO tbl_insar_log (ejecutado_at, stats_json) VALUES (?,?)",
                 (_ahora(), json.dumps(stats, default=str)))
    conn.commit()
    logger.info("InSAR: %s", stats)
    return stats


# ─── Habilidad medida (antes de entrar a cualquier vector) ───────────────────

def _auc(puntaje: np.ndarray, y: np.ndarray) -> Optional[float]:
    pos, neg = puntaje[y == 1], puntaje[y == 0]
    if len(pos) < 5 or len(neg) < 5:
        return None
    from scipy.stats import rankdata
    r = rankdata(np.concatenate([pos, neg]))
    return float((r[:len(pos)].sum() - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg)))


def medir_habilidad_insar(conn: sqlite3.Connection,
                          horizonte_d: int = HORIZONTE_HABILIDAD_D) -> Dict[str, object]:
    """¿El levantamiento (LOS > 0) precede erupciones del mismo volcán dentro de
    `horizonte_d` días tras el fin del par? AUC del LOS contra el nulo de la
    tasa base del volcán (fracción de sus pares seguidos de erupción). Solo
    pares cuyo horizonte ya terminó dentro del catálogo (sin futuro inventado).
    """
    fin_cat = conn.execute("SELECT MAX(fecha) FROM tbl_eventos_volcanicos_fuente").fetchone()[0]
    if not fin_cat:
        return {"n": 0, "motivo": "catálogo volcánico vacío"}
    filas = conn.execute(
        "SELECT d.volcan, d.los_mm, EXISTS(SELECT 1 FROM tbl_eventos_volcanicos_fuente e "
        "  WHERE e.volcan = d.volcan AND e.fecha > d.fecha_fin "
        "  AND e.fecha <= date(d.fecha_fin, ?)) "
        "FROM tbl_deformacion_insar d "
        "WHERE d.los_mm IS NOT NULL AND date(d.fecha_fin, ?) <= ?",
        (f"+{int(horizonte_d)} days", f"+{int(horizonte_d)} days", fin_cat[:10])).fetchall()
    n = len(filas)
    out: Dict[str, object] = {"n": n, "horizonte_d": horizonte_d, "n_pos": 0,
                              "auc": None, "auc_nulo_volcan": None, "ganancia": None}
    if n == 0:
        return out
    volc = np.array([f[0] for f in filas])
    los = np.array([float(f[1]) for f in filas])
    y = np.array([int(f[2]) for f in filas])
    out["n_pos"] = int(y.sum())
    base = {v: float(y[volc == v].mean()) for v in set(volc)}
    nulo = np.array([base[v] for v in volc])
    auc, auc_nulo = _auc(los, y), _auc(nulo, y)
    out.update(auc=None if auc is None else round(auc, 4),
               auc_nulo_volcan=None if auc_nulo is None else round(auc_nulo, 4))
    if auc is not None and auc_nulo is not None:
        out["ganancia"] = round(auc - auc_nulo, 4)
    return out


def main(argv: Optional[List[str]] = None) -> int:
    import argparse

    from sentinel_omega.infrastructure.database.ruta_db import ruta_db_canonica

    ap = argparse.ArgumentParser(description="Deformación volcánica InSAR (COMET-LiCSAR)")
    ap.add_argument("--db-path", default=None)
    ap.add_argument("--forzar", action="store_true", help="ignora la cadencia semanal")
    ap.add_argument("--max-pares", type=int, default=MAX_PARES_POR_CORRIDA)
    ap.add_argument("--volcan", action="append", help="limitar a estos volcanes")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [INSAR] %(message)s")
    conn = sqlite3.connect(a.db_path or str(ruta_db_canonica()), timeout=60)
    try:
        print(json.dumps(actualizar_insar(conn, forzar=a.forzar, max_pares=a.max_pares,
                                          solo_volcanes=a.volcan), indent=2, default=str))
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
