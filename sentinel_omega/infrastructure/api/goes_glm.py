"""GOES GLM — densidad de rayos por nodo UVG-125 (decisión del Capitán, 2026-12-14).

Fuente: NOAA GOES-R Geostationary Lightning Mapper, producto L2 LCFA, buckets
públicos de NOAA en AWS (`noaa-goes19` = GOES-Este, `noaa-goes18` =
GOES-Oeste). Sin llave. Cada archivo cubre 20 s y pesa ~200–350 KB.

Política de muestreo (decisión del Capitán): UN archivo por ciclo por
satélite — el más reciente publicado. Cubre ~7 % del tiempo; la densidad por
nodo es una MUESTRA, no un conteo total, y así se guarda (n_archivos).

Lo que esto mide y lo que no:
* Mide rayos (flashes ópticos vistos desde órbita): tasa y energía óptica.
* NO detecta Blue Jets, sprites ni elves. Ningún satélite público lo hace en
  tiempo real. Lo que el escáner deriva de aquí es una CONDICIÓN favorable
  (tormenta eléctrica intensa / rayo muy energético), no una observación de
  TLE.

Cobertura: un nodo solo recibe fila si está dentro del campo de visión del
satélite (ángulo central ≤ `FOV_GRADOS` desde el punto subsatélite). Un nodo
visible sin rayos lleva 0 (es una medición); un nodo fuera de visión no lleva
fila (NULL: no se sabe).
"""
from __future__ import annotations

import io
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

import numpy as np
import requests

from sentinel_omega.infrastructure.api._redact import sin_credenciales

logger = logging.getLogger(__name__)

SATELITES = {
    # nombre: (bucket, longitud subsatélite)
    "G19": ("noaa-goes19", -75.2),
    "G18": ("noaa-goes18", -137.0),
}
PRODUCTO = "GLM-L2-LCFA"
FOV_GRADOS = 52.0          # GLM cubre hasta ~±52–54° de ángulo central
SEGUNDOS_ARCHIVO = 20.0
TIMEOUT = (5, 30)
_RE_INICIO = re.compile(r"_s(\d{4})(\d{3})(\d{2})(\d{2})(\d{2})(\d)_")
_RE_KEY = re.compile(r"<Key>([^<]+)</Key>")


def _prefijo(t: datetime) -> str:
    return f"{PRODUCTO}/{t:%Y}/{t:%j}/{t:%H}/"


def ultimo_archivo(bucket: str, ahora: Optional[datetime] = None,
                   session=None) -> Optional[str]:
    """Clave S3 del archivo más reciente (hora actual; si vacía, la anterior)."""
    s = session or requests
    ahora = ahora or datetime.now(timezone.utc)
    for t in (ahora, ahora - timedelta(hours=1)):
        claves: List[str] = []
        token = None
        while True:
            params = {"list-type": "2", "prefix": _prefijo(t)}
            if token:
                params["continuation-token"] = token
            r = s.get(f"https://{bucket}.s3.amazonaws.com/", params=params, timeout=TIMEOUT)
            r.raise_for_status()
            claves.extend(_RE_KEY.findall(r.text))
            m = re.search(r"<NextContinuationToken>([^<]+)</NextContinuationToken>", r.text)
            if not m:
                break
            token = m.group(1)
        if claves:
            return sorted(claves)[-1]
    return None


def inicio_archivo(clave: str) -> Optional[datetime]:
    m = _RE_INICIO.search(clave)
    if not m:
        return None
    y, j, h, mi, se, _ = (int(g) for g in m.groups())
    return datetime(y, 1, 1, h, mi, se, tzinfo=timezone.utc) + timedelta(days=j - 1)


def leer_flashes(contenido: bytes) -> Dict[str, np.ndarray]:
    import h5py

    with h5py.File(io.BytesIO(contenido), "r") as f:
        def _escalado(nombre):
            ds = f[nombre]
            crudo = ds[:]
            # flash_energy viene int16 con `_Unsigned = "true"` (convención
            # netCDF): sin reinterpretar, los valores altos salen negativos.
            uns = ds.attrs.get("_Unsigned")
            if uns is not None and np.ravel(uns)[0] in (b"true", "true") \
                    and np.issubdtype(crudo.dtype, np.signedinteger):
                crudo = crudo.view(crudo.dtype.str.replace("i", "u"))
            fill = ds.attrs.get("_FillValue")
            v = crudo.astype("float64")
            if fill is not None:
                v[crudo == np.ravel(fill)[0].astype(crudo.dtype)] = np.nan
            esc = ds.attrs.get("scale_factor")
            off = ds.attrs.get("add_offset")
            if esc is not None:
                v = v * float(np.ravel(esc)[0])
            if off is not None:
                v = v + float(np.ravel(off)[0])
            return v

        return {
            "lat": _escalado("flash_lat"),
            "lon": _escalado("flash_lon"),
            "energia": _escalado("flash_energy"),
        }


def _nodos():
    from sentinel_omega.core.shared.geometria_uvg import MATRIZ_UVG_125

    ids = np.array([int(n["id"]) for n in MATRIZ_UVG_125])
    lat = np.radians([float(n["lat"]) for n in MATRIZ_UVG_125])
    lon = np.radians([float(n["lon"]) for n in MATRIZ_UVG_125])
    return ids, lat, lon


def _angulo_central(lat1, lon1, lat2, lon2):
    """Ángulo central en grados (haversine), con broadcasting."""
    dlat = lat2 - lat1
    dlon = lon2 - lon1
    a = np.sin(dlat / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin(dlon / 2) ** 2
    return np.degrees(2 * np.arcsin(np.sqrt(np.clip(a, 0.0, 1.0))))


def nodos_visibles(lon_subsatelite: float) -> List[int]:
    ids, lat, lon = _nodos()
    ang = _angulo_central(0.0, np.radians(lon_subsatelite), lat, lon)
    return [int(i) for i in ids[ang <= FOV_GRADOS]]


def agregar_por_nodo(flashes: Dict[str, np.ndarray], visibles: List[int]) -> Dict[int, Dict]:
    """{id_nodo: {n_flashes, energia_max, energia_sum}} para cada nodo visible.

    Cada rayo va a su nodo más cercano; los que caen en un nodo no visible
    (borde del disco) se descartan y se cuentan en el log.
    """
    ids, nlat, nlon = _nodos()
    salida = {int(v): {"n_flashes": 0, "energia_max": None, "energia_sum": 0.0}
              for v in visibles}
    lat, lon, en = flashes["lat"], flashes["lon"], flashes["energia"]
    ok = np.isfinite(lat) & np.isfinite(lon)
    if not ok.any():
        return salida
    flat = np.radians(lat[ok])[:, None]
    flon = np.radians(lon[ok])[:, None]
    cerca = ids[np.argmin(_angulo_central(flat, flon, nlat[None, :], nlon[None, :]), axis=1)]
    energias = en[ok]
    fuera = 0
    for nodo, e in zip(cerca, energias):
        d = salida.get(int(nodo))
        if d is None:
            fuera += 1
            continue
        d["n_flashes"] += 1
        if np.isfinite(e):
            d["energia_sum"] += float(e)
            d["energia_max"] = float(e) if d["energia_max"] is None else max(d["energia_max"], float(e))
    if fuera:
        logger.debug("GLM: %d rayos en nodos fuera de visión — descartados", fuera)
    return salida


def fetch_glm(ahora: Optional[datetime] = None, session=None) -> List[Dict]:
    """Un archivo (el último) por satélite, agregado por nodo.

    Fail-soft por satélite: si uno falla se registra y se sigue con el otro.
    """
    s = session or requests.Session()
    resultados = []
    for sat, (bucket, lon_sub) in SATELITES.items():
        try:
            clave = ultimo_archivo(bucket, ahora, s)
            if not clave:
                logger.warning("GLM %s: sin archivos en la hora actual ni la anterior", sat)
                continue
            r = s.get(f"https://{bucket}.s3.amazonaws.com/{clave}", timeout=TIMEOUT)
            r.raise_for_status()
            flashes = leer_flashes(r.content)
            inicio = inicio_archivo(clave)
            if inicio is None:
                logger.warning("GLM %s: nombre sin marca de inicio, se omite: %s", sat, clave)
                continue
            resultados.append({
                "satelite": sat,
                "archivo": clave.rsplit("/", 1)[-1],
                "ts_inicio": inicio.strftime("%Y-%m-%d %H:%M:%S"),
                "n_flashes": int(len(flashes["lat"])),
                "por_nodo": agregar_por_nodo(flashes, nodos_visibles(lon_sub)),
            })
        except Exception as e:  # noqa: BLE001 — fail-soft por satélite
            logger.warning("GLM %s falló (non-blocking): %s", sat, sin_credenciales(e))
    return resultados
