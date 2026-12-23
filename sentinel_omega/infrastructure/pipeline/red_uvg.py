"""Red UVG — ficha de nodo, estado, intensidad y enlaces (A2, GO del Capitán 2026-12-14).

Documentos fuente: `~/info/uvg.docx` («Mapa de nodos UVG y flujo energético») y
`07_ANALITICA_UVG_BECKER.md` (salto energético a 48 h, matriz de recurrencia).

Qué calcula, y de qué dato real:

* **Coordenada ideal** (`lat_ideal`, `lon_ideal`, `dist_ideal_km`): el punto más
  cercano de la malla geométrica de 62 puntos (triacontaedro rómbico: 12
  vértices del icosaedro + 20 del dodecaedro + 30 puntos medios de arista), con
  orientación DECLARADA `UVG_LON0` (vértice en el polo norte, meridiano de
  Giza 31.134° E, convención Becker-Hagens). La orientación es un parámetro del
  modelo, no un dato medido; queda escrita en `uvg_orientacion`.
  La coordenada operativa ajustada es la `lat/lon` que ya usa el sistema.
* **Relieve** (`relieve_m`): ETOPO1 (opentopodata), una consulta por nodo,
  guardada con su fuente. Sin red → NULL.
* **Clase geográfica**: definición escrita, no umbral afinado:
  polar si |lat| ≥ 66.56° (círculo polar); lacustre si se declara en la
  semilla; abisal si relieve ≤ −3,500 m (llanura abisal); oceánico si < 0;
  continental si ≥ 0; volcánico si hay un volcán del catálogo NASA a
  ≤ 100 km. Relieve NULL → clase NULL (salvo polar/lacustre, que no lo usan).
* **Estado** (sismicidad M≥4.5 del propio nodo, último año contra sus años
  1994→año previo): `apagado_relativo` (0 eventos con mediana histórica > 0),
  `atenuado` (< P25 propio), `activo` (≥ P25), `desplazado` (polos: migración
  medida NOAA 2015→2025), `sin_historial` (nunca tuvo eventos). Sin dato → NULL.
* **Intensidad** (`saturacion` ∈ [0,1]): percentil de la energía liberada por
  el nodo en 30 d (Gutenberg-Richter) contra sus ventanas de 30 d de la
  historia. Reemplaza la columna congelada desde 2026-08-16.
* **Enlaces** (`tbl_enlaces_nodos`): saltos A→B = el sismo M≥4.5 SIGUIENTE en
  el catálogo cae en otro nodo dentro de 48 h. P(B|A) contra el nulo
  marginal P(B); prueba binomial. `fuerte` exige n ≥ 20, lift ≥ 2,
  p < 0.05/Npares (Bonferroni) Y lift ≥ 2 en las DOS mitades de la historia
  (recurrencia). `debil`: p < 0.05 y lift > 1 con n ≥ 5. `fantasma`: lift > 1
  con n < 5 (sin evidencia aún). `inactivo`: el resto. Se guarda la distancia:
  entre nodos vecinos (< 1,000 km) un enlace fuerte puede ser réplica (Omori),
  no transferencia; la columna `vecinos` lo marca.
"""
from __future__ import annotations

import json
import logging
import math
import sqlite3
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Dict, Iterable, List, Optional, Tuple

import numpy as np

from sentinel_omega.core.sismicidad import filtro_validos

logger = logging.getLogger("sentinel_omega.red_uvg")

RADIO_KM = 6371.0
UVG_LON0 = 31.134
MAG_PISO = 4.5
VENTANA_SALTO_H = 48
CIRCULO_POLAR = 66.56
ABISAL_M = -3500.0
RADIO_VOLCAN_KM = 100.0
VECINOS_KM = 1000.0
FUENTE_RELIEVE = "ETOPO1 via api.opentopodata.org"


# ── geometría ──────────────────────────────────────────────────────────

def _a_vec(lat: float, lon: float) -> np.ndarray:
    la, lo = math.radians(lat), math.radians(lon)
    return np.array([math.cos(la) * math.cos(lo), math.cos(la) * math.sin(lo), math.sin(la)])


def _a_latlon(v: np.ndarray) -> Tuple[float, float]:
    v = v / np.linalg.norm(v)
    return math.degrees(math.asin(max(-1.0, min(1.0, v[2])))), math.degrees(math.atan2(v[1], v[0]))


def malla_rtc62(lon0: float = UVG_LON0) -> List[Tuple[float, float]]:
    """62 puntos: icosaedro (12) + centros de cara (20) + puntos medios (30)."""
    lat_anillo = math.degrees(math.atan(0.5))
    ico = [_a_vec(90, 0), _a_vec(-90, 0)]
    ico += [_a_vec(lat_anillo, lon0 + 72 * k) for k in range(5)]
    ico += [_a_vec(-lat_anillo, lon0 + 36 + 72 * k) for k in range(5)]
    ico = np.array(ico)
    d = ico @ ico.T
    vecino = d.max(where=~np.eye(12, dtype=bool), initial=-2)
    adj = np.isclose(d, vecino) & ~np.eye(12, dtype=bool)
    aristas = [(i, j) for i in range(12) for j in range(i + 1, 12) if adj[i, j]]
    caras = [(i, j, k) for i, j in aristas for k in range(j + 1, 12) if adj[i, k] and adj[j, k]]
    puntos = [_a_latlon(v) for v in ico]
    puntos += [_a_latlon(ico[i] + ico[j] + ico[k]) for i, j, k in caras]
    puntos += [_a_latlon(ico[i] + ico[j]) for i, j in aristas]
    assert len(aristas) == 30 and len(caras) == 20 and len(puntos) == 62
    return puntos


def haversine_km(lat1, lon1, lat2, lon2):
    lat1, lon1, lat2, lon2 = map(np.radians, (lat1, lon1, lat2, lon2))
    h = (np.sin((lat2 - lat1) / 2) ** 2
         + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2)
    return 2 * RADIO_KM * np.arcsin(np.sqrt(np.clip(h, 0, 1)))


def ideal_mas_cercano(lat: float, lon: float, malla=None) -> Tuple[float, float, float]:
    malla = malla or malla_rtc62()
    m = np.array(malla)
    d = haversine_km(lat, lon, m[:, 0], m[:, 1])
    i = int(np.argmin(d))
    return float(m[i, 0]), float(m[i, 1]), float(d[i])


# ── migración (forward-only, idempotente) ─────────────────────────────

COLUMNAS_NODO = {
    "lat_ideal": "REAL", "lon_ideal": "REAL", "dist_ideal_km": "REAL",
    "uvg_orientacion": "TEXT", "relieve_m": "REAL", "relieve_fuente": "TEXT",
    "clase_geografica": "TEXT", "estado_nodo": "TEXT", "estado_detalle": "TEXT",
    "estado_at": "TEXT", "intensidad_at": "TEXT", "origen_coord": "TEXT",
}


def migrar(conn: sqlite3.Connection) -> None:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(TBL_NODOS_TOPOLOGIA)")}
    for c, t in COLUMNAS_NODO.items():
        if c not in cols:
            conn.execute(f"ALTER TABLE TBL_NODOS_TOPOLOGIA ADD COLUMN {c} {t}")
    conn.execute("""CREATE TABLE IF NOT EXISTS tbl_enlaces_nodos (
        nodo_a INTEGER NOT NULL, nodo_b INTEGER NOT NULL,
        dist_km REAL, vecinos INTEGER,
        n_saltos INTEGER NOT NULL, n_salidas INTEGER NOT NULL,
        p_cond REAL, p_base REAL, lift REAL, p_valor REAL,
        lift_mitad1 REAL, lift_mitad2 REAL,
        clase TEXT NOT NULL CHECK(clase IN ('fuerte','debil','fantasma','inactivo')),
        ventana_h INTEGER NOT NULL, mag_piso REAL NOT NULL,
        calculado_at TEXT NOT NULL,
        PRIMARY KEY (nodo_a, nodo_b))""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_enlaces_clase ON tbl_enlaces_nodos(clase)")
    conn.commit()


# ── relieve y clase ────────────────────────────────────────────────────

def consultar_relieve(puntos: List[Tuple[float, float]], timeout=40) -> List[Optional[float]]:
    out: List[Optional[float]] = []
    for i in range(0, len(puntos), 100):
        lote = puntos[i:i + 100]
        loc = "|".join(f"{la:.5f},{lo:.5f}" for la, lo in lote)
        url = f"https://api.opentopodata.org/v1/etopo1?locations={loc}"
        try:
            with urllib.request.urlopen(url, timeout=timeout) as r:
                res = json.load(r).get("results", [])
            out += [x.get("elevation") for x in res] if len(res) == len(lote) else [None] * len(lote)
        except Exception as e:  # sin red → NULL, nunca un relieve inventado
            logger.warning("relieve ETOPO1 no disponible: %s", type(e).__name__)
            out += [None] * len(lote)
        if i + 100 < len(puntos):
            import time
            time.sleep(1.1)  # límite público: 1 consulta/s
    return out


def clase_geografica(lat: float, relieve: Optional[float], lacustre: bool,
                     dist_volcan_km: Optional[float]) -> Optional[str]:
    if abs(lat) >= CIRCULO_POLAR:
        return "polar"
    if lacustre:
        return "lacustre"
    if dist_volcan_km is not None and dist_volcan_km <= RADIO_VOLCAN_KM:
        return "volcanico"
    if relieve is None:
        return None
    if relieve <= ABISAL_M:
        return "abisal"
    return "oceanico" if relieve < 0 else "continental"


# ── estado e intensidad ───────────────────────────────────────────────

def energia_j(m):
    return np.power(10.0, 1.5 * np.asarray(m, dtype=float) + 4.8)


def estado_por_actividad(conteos_anuales: List[int], ultimo_anio: Optional[int]) -> Tuple[Optional[str], str]:
    if ultimo_anio is None:
        return None, "sin dato del último año"
    hist = np.asarray(conteos_anuales, dtype=float)
    if hist.size == 0 or hist.sum() == 0:
        return ("sin_historial", "0 eventos M≥4.5 en toda la historia") if ultimo_anio == 0 \
            else ("activo", f"{ultimo_anio} eventos sin historial previo")
    med, p25 = float(np.median(hist)), float(np.percentile(hist, 25))
    det = f"último año {ultimo_anio}; mediana histórica {med:g}, P25 {p25:g} ({hist.size} años)"
    if ultimo_anio == 0 and med > 0:
        return "apagado_relativo", det
    if ultimo_anio < p25:
        return "atenuado", det
    return "activo", det


def percentil_intensidad(diaria: np.ndarray, ventana: int = 30) -> Optional[float]:
    """diaria: energía por día del nodo (0 = sin eventos). Percentil de la última ventana."""
    if diaria.size < ventana * 2:
        return None
    acum = np.convolve(diaria, np.ones(ventana), mode="valid")
    if not np.any(acum > 0):
        return None  # nodo sin liberación en toda la historia: no hay escala, no hay percentil
    actual = acum[-1]
    # rango medio: con empates (muchas ventanas en 0) el percentil no se infla a 1.0
    return float((acum < actual).mean() + 0.5 * (acum == actual).mean())


# ── enlaces (saltos a 48 h) ───────────────────────────────────────────

def saltos(ts_s: np.ndarray, nodos: np.ndarray, ventana_h: int = VENTANA_SALTO_H) -> Tuple[np.ndarray, np.ndarray]:
    """Pares (origen, destino) de eventos consecutivos en distinto nodo dentro de la ventana."""
    orden = np.argsort(ts_s, kind="stable")
    t, n = ts_s[orden], nodos[orden]
    dt = np.diff(t)
    ok = (dt <= ventana_h * 3600) & (n[1:] != n[:-1])
    return n[:-1][ok], n[1:][ok]


def _lift_matriz(a: np.ndarray, b: np.ndarray, ids: np.ndarray):
    pos = {v: i for i, v in enumerate(ids)}
    k = len(ids)
    m = np.zeros((k, k))
    for x, y in zip(a, b):
        m[pos[x], pos[y]] += 1
    filas = m.sum(1, keepdims=True)
    base = m.sum(0) / max(m.sum(), 1)
    with np.errstate(divide="ignore", invalid="ignore"):
        cond = np.where(filas > 0, m / filas, np.nan)
        lift = cond / base
    return m, filas[:, 0], cond, base, lift


def clasificar_enlaces(ts_s, nodos, coords: Dict[int, Tuple[float, float]],
                       ventana_h: int = VENTANA_SALTO_H) -> List[Dict]:
    from scipy.stats import binom
    ids = np.array(sorted(coords))
    a, b = saltos(ts_s, nodos, ventana_h)
    m, filas, cond, base, lift = _lift_matriz(a, b, ids)
    mitad = np.median(ts_s)
    orden = np.argsort(ts_s, kind="stable")
    t_ord = ts_s[orden]
    corte = np.searchsorted(t_ord, mitad)
    a1, b1 = saltos(t_ord[:corte], nodos[orden][:corte], ventana_h)
    a2, b2 = saltos(t_ord[corte:], nodos[orden][corte:], ventana_h)
    _, _, _, _, lift1 = _lift_matriz(a1, b1, ids)
    _, _, _, _, lift2 = _lift_matriz(a2, b2, ids)
    pares = [(i, j) for i in range(len(ids)) for j in range(len(ids)) if i != j and m[i, j] > 0]
    alfa_bonf = 0.05 / max(len(ids) * (len(ids) - 1), 1)
    ahora = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    out = []
    for i, j in pares:
        n_ij, n_i = int(m[i, j]), int(filas[i])
        p = float(binom.sf(n_ij - 1, n_i, base[j]))
        lf = float(lift[i, j])
        l1 = float(lift1[i, j]) if np.isfinite(lift1[i, j]) else None
        l2 = float(lift2[i, j]) if np.isfinite(lift2[i, j]) else None
        if n_ij >= 20 and lf >= 2 and p < alfa_bonf and (l1 or 0) >= 2 and (l2 or 0) >= 2:
            clase = "fuerte"
        elif n_ij >= 5 and lf > 1 and p < 0.05:
            clase = "debil"
        elif n_ij < 5 and lf > 1:
            clase = "fantasma"
        else:
            clase = "inactivo"
        la, lo = coords[int(ids[i])]
        lb, lob = coords[int(ids[j])]
        dist = float(haversine_km(la, lo, lb, lob))
        out.append({"nodo_a": int(ids[i]), "nodo_b": int(ids[j]), "dist_km": round(dist, 1),
                    "vecinos": int(dist < VECINOS_KM), "n_saltos": n_ij, "n_salidas": n_i,
                    "p_cond": float(cond[i, j]), "p_base": float(base[j]), "lift": lf,
                    "p_valor": p, "lift_mitad1": l1, "lift_mitad2": l2, "clase": clase,
                    "ventana_h": ventana_h, "mag_piso": MAG_PISO, "calculado_at": ahora})
    return out


# ── orquestación ──────────────────────────────────────────────────────

def _eventos(conn, piso=MAG_PISO):
    filas = conn.execute(
        "SELECT CAST(strftime('%s', substr(time_utc,1,19)) AS REAL), id_nodo, mag "
        "FROM tbl_eventos_sismicos_fuente WHERE mag >= ? "
        f"AND {filtro_validos(conn)}", (piso,)).fetchall()
    if not filas:
        return np.array([]), np.array([], dtype=int), np.array([])
    arr = np.array(filas, dtype=float)
    return arr[:, 0], arr[:, 1].astype(int), arr[:, 2]


def actualizar_red(conn: sqlite3.Connection, con_red: bool = True,
                   ahora: Optional[datetime] = None, con_enlaces: bool = True) -> Dict:
    """Paso diario/manual: ficha + estado + intensidad (+ enlaces). Devuelve stats."""
    from sentinel_omega.infrastructure.database.seed_nodos import (
        MIGRACION_POLOS_KM_10A, NODOS_LACUSTRES)
    migrar(conn)
    ahora = ahora or datetime.now(timezone.utc)
    nodos = conn.execute(
        "SELECT node_id, lat, lon, relieve_m FROM TBL_NODOS_TOPOLOGIA ORDER BY node_id").fetchall()
    malla = malla_rtc62()
    stats = {"nodos": len(nodos), "relieve_nuevo": 0, "enlaces": None}

    faltan = [(nid, la, lo) for nid, la, lo, rel in nodos if rel is None]
    if faltan and con_red:
        rel = consultar_relieve([(la, lo) for _, la, lo in faltan])
        for (nid, _, _), r in zip(faltan, rel):
            if r is not None:
                conn.execute("UPDATE TBL_NODOS_TOPOLOGIA SET relieve_m=?, relieve_fuente=? WHERE node_id=?",
                             (float(r), FUENTE_RELIEVE, nid))
                stats["relieve_nuevo"] += 1

    volc = conn.execute("SELECT lat, lon FROM tbl_eventos_volcanicos_fuente "
                        "WHERE lat IS NOT NULL AND lon IS NOT NULL").fetchall() \
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name='tbl_eventos_volcanicos_fuente'").fetchone() else []
    volc = np.array(volc, dtype=float) if volc else np.zeros((0, 2))

    ts, nid_ev, mag = _eventos(conn)
    fin_s = ahora.timestamp()
    anio_s = 365.25 * 86400
    for nid, la, lo, _ in conn.execute(
            "SELECT node_id, lat, lon, relieve_m FROM TBL_NODOS_TOPOLOGIA").fetchall():
        lai, loi, di = ideal_mas_cercano(la, lo, malla)
        rel = conn.execute("SELECT relieve_m FROM TBL_NODOS_TOPOLOGIA WHERE node_id=?", (nid,)).fetchone()[0]
        dv = float(haversine_km(la, lo, volc[:, 0], volc[:, 1]).min()) if len(volc) else None
        clase = clase_geografica(la, rel, nid in NODOS_LACUSTRES, dv)
        sel = nid_ev == nid
        t_n, m_n = ts[sel], mag[sel]
        if ts.size:
            ultimo = int(((t_n > fin_s - anio_s) & (t_n <= fin_s)).sum())
            inicio = ts.min()
            n_anios = int((fin_s - anio_s - inicio) // anio_s)
            conteos = [int(((t_n > fin_s - anio_s * (k + 2)) & (t_n <= fin_s - anio_s * (k + 1))).sum())
                       for k in range(n_anios)]
            estado, det = estado_por_actividad(conteos, ultimo)
            dias = int((fin_s - inicio) // 86400) + 1
            diaria = np.zeros(dias)
            idx = ((t_n - inicio) // 86400).astype(int)
            dentro = (idx >= 0) & (idx < dias)
            np.add.at(diaria, idx[dentro], energia_j(m_n[dentro]))
            sat = percentil_intensidad(diaria)
            e30 = float(diaria[-30:].sum())
        else:
            estado, det, sat, e30 = None, "sin catálogo", None, None
        if nid in MIGRACION_POLOS_KM_10A:
            estado = "desplazado"
            det = (f"migración medida NOAA 2015→2025: {MIGRACION_POLOS_KM_10A[nid]} km; "
                   f"actividad: {det}")
        conn.execute(
            """UPDATE TBL_NODOS_TOPOLOGIA SET lat_ideal=?, lon_ideal=?, dist_ideal_km=?,
               uvg_orientacion=?, clase_geografica=?, estado_at=?,
               estado_nodo=?, estado_detalle=?
               WHERE node_id=?""",
            (round(lai, 4), round(loi, 4), round(di, 1),
             f"RTC-62 icosaedro polo N, lon0={UVG_LON0}E (Becker-Hagens declarado)",
             clase, ahora.strftime("%Y-%m-%d %H:%M:%S"), estado, det, nid))
        conn.execute("UPDATE TBL_NODOS_TOPOLOGIA SET saturacion=?, energia_acumulada=?, "
                     "intensidad_at=?, updated_at=datetime('now') WHERE node_id=?",
                     (round(sat, 4) if sat is not None else None, e30,
                      ahora.strftime("%Y-%m-%d %H:%M:%S"), nid))
    conn.commit()

    if con_enlaces and ts.size:
        coords = {r[0]: (r[1], r[2]) for r in conn.execute(
            "SELECT node_id, lat, lon FROM TBL_NODOS_TOPOLOGIA")}
        valid = np.isin(nid_ev, list(coords))
        filas = clasificar_enlaces(ts[valid], nid_ev[valid], coords)
        conn.execute("DELETE FROM tbl_enlaces_nodos")  # tabla derivada, se recalcula entera
        conn.executemany(
            """INSERT INTO tbl_enlaces_nodos VALUES (:nodo_a,:nodo_b,:dist_km,:vecinos,:n_saltos,
               :n_salidas,:p_cond,:p_base,:lift,:p_valor,:lift_mitad1,:lift_mitad2,:clase,
               :ventana_h,:mag_piso,:calculado_at)""", filas)
        conn.commit()
        cont = {}
        for f in filas:
            cont[f["clase"]] = cont.get(f["clase"], 0) + 1
        stats["enlaces"] = cont
    est = dict(conn.execute("SELECT COALESCE(estado_nodo,'NULL'), COUNT(*) FROM TBL_NODOS_TOPOLOGIA GROUP BY 1").fetchall())
    stats["estados"] = est
    logger.info("Red UVG actualizada: %s", stats)
    return stats
