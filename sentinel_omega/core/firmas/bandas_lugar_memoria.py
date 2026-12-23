"""Entrena, guarda y lee las bandas por lugar (`bandas_lugar`).

ENTRENAR. Cada M4.5+ del catálogo se empareja con otra fecha del MISMO nodo sin
sismo en las 190 h siguientes. El recorrido va por años: los pares de un año se
examinan con lo aprendido hasta 14 días antes de ese año, y después se aprenden.
Por eso el acierto que se guarda es de años que el modelo no había visto.

LEER. La lectura en vivo usa `extraer_features_ventana`, la misma función del
entrenamiento, con la hora actual y cada nodo. No hay segunda versión del rasgo.

Un bot solo habla si el extremo bajo de su intervalo supera al azar (0.50).
"""
from __future__ import annotations

import bisect
import collections
import datetime as dt
import logging
import random
import sqlite3
from typing import Dict, List, Optional, Sequence

import numpy as np

from sentinel_omega.core.firmas.bandas import transformar
from sentinel_omega.core.firmas.bandas_lugar import BandasLugar, Disciplina

logger = logging.getLogger(__name__)

MAG_MIN = 4.5
HORIZONTE_CALMA_H = 190
SEPARACION_H = 336           # la calma no comparte ventana con su víspera
MARGEN_S = 14 * 86400.0
PRIMER_ANIO, ANIOS_SIN_EXAMEN = 1996, 2
ANIOS_INFORME = 5            # el acierto publicado sale de los últimos 5 años
CUANTIL_AVISO = 0.90         # avisa quien puntúa más que el 90 % de las calmas
SEMILLA = 20261215
MIN_PARES_EXAMEN = 300
# (paso del castigo, seleccionar) elegido con 2015-2019, antes de ver 2020+.
VARIANTE = {"alfa1": (0.01, False), "beta1": (0.01, False), "beta2": (0.05, True),
            "delta": (0.01, False), "alfa2": (0.0, False), "omega": (0.05, True),
            "loki": (0.05, True), "padre": (0.01, False)}

# Energía sísmica acumulada en el nodo (idea de `obtener_densidad_nodos_bh`, la
# versión de marzo). `sismo_count_72h` era lo más atrás que miraba el sistema.
RASGOS_ENERGIA = ("ener_7d", "ener_30d", "ener_90d", "cuenta_30d", "cuenta_90d",
                  "dias_desde_ultimo", "aceleracion_7_30")
BOTS_CON_ENERGIA = ("beta1", "padre")

DDL = (
    "CREATE TABLE IF NOT EXISTS tbl_bandas_lugar (lado INTEGER NOT NULL, "
    "id_nodo INTEGER NOT NULL, rasgo TEXT NOT NULL, n REAL NOT NULL, media REAL "
    "NOT NULL, m2 REAL NOT NULL, PRIMARY KEY (lado, id_nodo, rasgo)) WITHOUT ROWID",
    "CREATE TABLE IF NOT EXISTS tbl_bandas_lugar_dominio (lado INTEGER NOT NULL, "
    "rasgo TEXT NOT NULL, gn REAL NOT NULL, gmedia REAL NOT NULL, gl REAL NOT NULL, "
    "gm2 REAL NOT NULL, PRIMARY KEY (lado, rasgo)) WITHOUT ROWID",
    "CREATE TABLE IF NOT EXISTS tbl_bandas_lugar_voz (bot TEXT NOT NULL, rasgo TEXT "
    "NOT NULL, voz REAL NOT NULL, PRIMARY KEY (bot, rasgo)) WITHOUT ROWID",
    "CREATE TABLE IF NOT EXISTS tbl_bandas_lugar_examen (bot TEXT PRIMARY KEY, "
    "acierto REAL, ic_bajo REAL, ic_alto REAL, pares INTEGER, desde INTEGER, "
    "umbral REAL, aviso_vispera REAL, aviso_calma REAL, habla INTEGER NOT NULL, "
    "entrenado_at TEXT NOT NULL)",
    # Lecturas en vivo: historia real, NO es memoria aprendida y nunca se vacía.
    "CREATE TABLE IF NOT EXISTS tbl_bandas_lugar_lectura (ts_hora TEXT NOT NULL, "
    "bot TEXT NOT NULL, id_nodo INTEGER NOT NULL, puntaje REAL NOT NULL, umbral REAL "
    "NOT NULL, avisa INTEGER NOT NULL, PRIMARY KEY (ts_hora, bot, id_nodo)) WITHOUT ROWID",
)
TABLAS_APRENDIDAS = ("tbl_bandas_lugar", "tbl_bandas_lugar_dominio",
                     "tbl_bandas_lugar_voz", "tbl_bandas_lugar_examen")
_F = "%Y-%m-%d %H:%M"


def _t(s: str) -> dt.datetime:
    return dt.datetime.strptime(s[:16].replace("T", " "), _F)


def _seg(x: dt.datetime) -> float:
    return x.replace(tzinfo=dt.timezone.utc).timestamp()


def asegurar_tablas(conn: sqlite3.Connection) -> None:
    for s in DDL:
        conn.execute(s)
    from sentinel_omega.infrastructure.database import por_modelo as _pm
    _pm.asegurar(conn)   # vistas por modelo (2026-12-22)


def claves() -> List[str]:
    from sentinel_omega.core.firmas.signature_engine import FEATURE_KEYS
    return list(FEATURE_KEYS) + list(RASGOS_ENERGIA)


def rasgos_por_bot(ks: Sequence[str]) -> Dict[str, np.ndarray]:
    from sentinel_omega.infrastructure.pipeline.entrenamiento import BOT_FEATURES
    ix = {k: i for i, k in enumerate(ks)}
    base = [k for k in ks if k not in RASGOS_ENERGIA]
    return {b: np.array([ix[k] for k in (v or base) if k in ix]
                        + ([ix[k] for k in RASGOS_ENERGIA] if b in BOTS_CON_ENERGIA else []))
            for b, v in BOT_FEATURES.items()}


class Sismicidad:
    """Sismos M4.5+ por nodo; contesta solo con lo ANTERIOR a la fecha pedida."""

    def __init__(self, conn: sqlite3.Connection, desde: Optional[str] = None) -> None:
        por = collections.defaultdict(list)
        for s, n, m in conn.execute(
                "SELECT timestamp_blk, id_nodo, sismo_max_mag FROM mat_sismicidad_hora_nodo "
                "WHERE sismo_max_mag >= ? AND timestamp_blk >= ? ORDER BY timestamp_blk, id_nodo",
                (MAG_MIN, desde or "")):
            por[int(n)].append((_seg(_t(s)), float(m)))
        self.t = {n: [x[0] for x in v] for n, v in por.items()}
        self.e = {n: np.r_[0.0, np.cumsum([10 ** (1.5 * x[1] + 4.8) for x in v])]
                  for n, v in por.items()}
        self.eventos = sorted((s, n, m) for n, v in por.items() for s, m in v)

    def hay(self, nodo: int, a: float, b: float) -> bool:
        ts = self.t.get(nodo, [])
        return bisect.bisect_right(ts, b) > bisect.bisect_left(ts, a)

    def rasgos(self, nodo: int, x: float) -> np.ndarray:
        ts = self.t.get(nodo)
        if not ts:
            return np.full(len(RASGOS_ENERGIA), np.nan)      # nodo sin historia: no hay dato
        fin = bisect.bisect_left(ts, x)
        ini = {d: bisect.bisect_left(ts, x - d * 86400.0) for d in (7, 30, 90)}
        c = {d: fin - i for d, i in ini.items()}
        e = {d: (self.e[nodo][fin] - self.e[nodo][i]) if fin > i else 0.0 for d, i in ini.items()}
        return np.array([np.log10(1 + e[7]), np.log10(1 + e[30]), np.log10(1 + e[90]),
                         np.log1p(c[30]), np.log1p(c[90]),
                         np.log1p((x - ts[fin - 1]) / 86400.0) if fin else np.nan,
                         np.log((c[7] + .5) / (c[30] * 7 / 30 + .5))])


def lectura(conn, sis: Sismicidad, cuando: dt.datetime, nodo: int) -> Optional[np.ndarray]:
    from sentinel_omega.core.firmas.signature_engine import _vector, extraer_features_ventana
    f = extraer_features_ventana(conn, cuando.strftime(_F), nodo)
    if not f:
        return None
    return np.r_[transformar(_vector(f).astype(float)), sis.rasgos(nodo, _seg(cuando))]


def armar_pares(conn, sis: Sismicidad):
    """(segundos víspera, segundos calma, nodo, rasgos víspera, rasgos calma)."""
    h = 3600.0
    ini = _seg(dt.datetime(PRIMER_ANIO, 1, 1))
    if not sis.eventos:
        return None
    fin = sis.eventos[-1][0] - (HORIZONTE_CALMA_H + 10) * h
    r, filas, sin_calma, sin_datos = random.Random(SEMILLA), [], 0, 0
    de = lambda s: dt.datetime.fromtimestamp(s, dt.timezone.utc).replace(tzinfo=None)
    for i, (t, n, _m) in enumerate(sis.eventos):
        if i and i % 20000 == 0:
            logger.info("  Bandas por lugar: %d/%d eventos, %d pares", i, len(sis.eventos), len(filas))
        if t < ini:
            continue
        for _ in range(60):
            u = t + r.randint(-8760, 8760) * h
            if (ini <= u <= fin and abs(u - t) >= SEPARACION_H * h
                    and not sis.hay(n, u, u + HORIZONTE_CALMA_H * h)):
                break
        else:
            sin_calma += 1
            continue
        a, b = lectura(conn, sis, de(t), n), lectura(conn, sis, de(u), n)
        if a is None or b is None:
            sin_datos += 1
            continue
        filas.append((t, u, n, a.astype("f4"), b.astype("f4")))
    logger.info("Bandas por lugar: %d pares (%d sin fecha de calma, %d sin datos)",
                len(filas), sin_calma, sin_datos)
    if not filas:
        return None
    t, u, n, a, b = zip(*filas)
    return np.array(t), np.array(u), np.array(n), np.array(a), np.array(b)


def _intervalo(g: np.ndarray, t: np.ndarray):
    """IC 99,8 % remuestreando MESES: un enjambre no cuenta como muchas pruebas."""
    r = np.random.default_rng(1)
    _, inv = np.unique((t // (30 * 86400)).astype(int), return_inverse=True)
    s, n = np.bincount(inv, g), np.bincount(inv)
    j = r.integers(0, len(n), (2000, len(n)))
    return np.percentile(s[j].sum(1) / n[j].sum(1), (0.1, 99.9))


def entrenar_pares(pares, por_bot: Dict[str, np.ndarray], d: int):
    """Recorre los años. Devuelve (bandas, disciplinas, examen por bot)."""
    t, u, nodo, A, B = pares
    bandas = BandasLugar(d, np.unique(nodo))
    disc = {b: Disciplina(len(i), *VARIANTE.get(b, (0.01, False))) for b, i in por_bot.items()}
    anio = np.array([dt.datetime.fromtimestamp(x, dt.timezone.utc).year for x in np.minimum(t, u)])
    disp = np.maximum(t, u)                       # un par se conoce al cerrar su fecha tardía
    cola, p = np.argsort(disp, kind="stable"), 0
    hist = {b: [] for b in por_bot}               # (año, t, acierto, puntaje víspera, calma)
    for y in range(int(anio.min()), int(anio.max()) + 1):
        lim = _seg(dt.datetime(y, 1, 1)) - MARGEN_S
        while p < len(cola) and disp[cola[p]] < lim:
            bandas.aprender(nodo[cola[p]], A[cola[p]], B[cola[p]])
            p += 1
        if y < anio.min() + ANIOS_SIN_EXAMEN:
            continue
        js = np.where(anio == y)[0]
        for j in js[np.argsort(disp[js], kind="stable")]:
            va, vb = bandas.votos(nodo[j], A[j], B[j])
            for b, i in por_bot.items():
                pv, pc = disc[b].puntaje(va[i]), disc[b].puntaje(vb[i])
                hist[b].append((y, t[j], disc[b].corregir(va[i], vb[i]), pv, pc))
        for x in disc.values():
            x.cerrar()
    while p < len(cola):
        bandas.aprender(nodo[cola[p]], A[cola[p]], B[cola[p]])
        p += 1
    return bandas, disc, {b: _examinar(np.array(v, float)) for b, v in hist.items() if v}


def _examinar(h: np.ndarray) -> Dict[str, float]:
    corte = h[:, 0].max() - ANIOS_INFORME + 1
    nuevo, previo = h[h[:, 0] >= corte], h[(h[:, 0] < corte) & (h[:, 0] >= corte - 10)]
    bajo, alto = _intervalo(nuevo[:, 2], nuevo[:, 1])
    # La tasa de avisos se mide con el umbral de ANTES; el que queda en uso es el reciente.
    um = np.quantile(previo[:, 4], CUANTIL_AVISO) if len(previo) else np.nan
    return {"acierto": float(nuevo[:, 2].mean()), "ic_bajo": float(bajo), "ic_alto": float(alto),
            "pares": len(nuevo), "desde": int(corte),
            "umbral": float(np.quantile(nuevo[:, 4], CUANTIL_AVISO)),
            "aviso_vispera": float((nuevo[:, 3] > um).mean()) if len(previo) else None,
            "aviso_calma": float((nuevo[:, 4] > um).mean()) if len(previo) else None,
            "habla": int(len(nuevo) >= MIN_PARES_EXAMEN and bajo > 0.5)}


def guardar(conn, ks: Sequence[str], bandas: BandasLugar, disc, por_bot, examen) -> None:
    asegurar_tablas(conn)
    ahora = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    conn.commit()
    try:
        conn.execute("BEGIN IMMEDIATE")
        for tabla in TABLAS_APRENDIDAS:
            conn.execute(f"DELETE FROM {tabla}")
        conn.executemany("INSERT INTO tbl_bandas_lugar VALUES (?,?,?,?,?,?)", (
            (l, n, k, float(bandas.n[l, i, j]), float(bandas.media[l, i, j]), float(bandas.m2[l, i, j]))
            for l in (0, 1) for n, i in bandas.idx.items() for j, k in enumerate(ks)
            if bandas.n[l, i, j] > 0))
        conn.executemany("INSERT INTO tbl_bandas_lugar_dominio VALUES (?,?,?,?,?,?)", (
            (l, k, *(float(x[l, j]) for x in (bandas.gn, bandas.gmedia, bandas.gl, bandas.gm2)))
            for l in (0, 1) for j, k in enumerate(ks)))
        conn.executemany("INSERT INTO tbl_bandas_lugar_voz VALUES (?,?,?)", (
            (b, ks[i], float(v)) for b, d in disc.items() for i, v in zip(por_bot[b], d.firme)))
        conn.executemany(
            "INSERT INTO tbl_bandas_lugar_examen VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            ((b, e["acierto"], e["ic_bajo"], e["ic_alto"], e["pares"], e["desde"], e["umbral"],
              e["aviso_vispera"], e["aviso_calma"], e["habla"], ahora) for b, e in examen.items()))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def entrenar_bandas_lugar(db_path: str) -> Dict[str, Dict]:
    conn = sqlite3.connect(str(db_path), timeout=120)
    try:
        ks, sis = claves(), Sismicidad(conn)
        por_bot = rasgos_por_bot(ks)
        pares = armar_pares(conn, sis)
        if pares is None:
            raise RuntimeError("bandas por lugar: no hay pares víspera/calma que aprender")
        bandas, disc, examen = entrenar_pares(pares, por_bot, len(ks))
        guardar(conn, ks, bandas, disc, por_bot, examen)
    finally:
        conn.close()
    for b, e in examen.items():
        logger.info("Bandas por lugar %-6s acierta %.3f [%.3f, %.3f] en %d pares desde %d -> %s", b,
                    e["acierto"], e["ic_bajo"], e["ic_alto"], e["pares"], e["desde"],
                    "HABLA" if e["habla"] else "calla (no supera el azar)")
    return examen


def cargar(conn):
    """(claves, bandas, {bot: (índices, voz, umbral)}) de los bots que hablan; None sin memoria."""
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND "
                    "name='tbl_bandas_lugar_examen'").fetchone() is None:
        return None
    hablan = dict(conn.execute("SELECT bot, umbral FROM tbl_bandas_lugar_examen WHERE habla = 1"))
    if not hablan:
        return None
    ks = claves()
    ix = {k: i for i, k in enumerate(ks)}
    nodos = [r[0] for r in conn.execute("SELECT DISTINCT id_nodo FROM tbl_bandas_lugar")]
    b = BandasLugar(len(ks), nodos)
    for l, n, k, c, m, m2 in conn.execute("SELECT lado, id_nodo, rasgo, n, media, m2 FROM tbl_bandas_lugar"):
        if k in ix:
            p = (l, b.idx[n], ix[k])
            b.n[p], b.media[p], b.m2[p] = c, m, m2
    for l, k, gn, gme, gl, gm2 in conn.execute(
            "SELECT lado, rasgo, gn, gmedia, gl, gm2 FROM tbl_bandas_lugar_dominio"):
        if k in ix:
            p = (l, ix[k])
            b.gn[p], b.gmedia[p], b.gl[p], b.gm2[p] = gn, gme, gl, gm2
    voces = {}
    for bot, um in hablan.items():
        v = [(ix[k], x) for k, x in conn.execute(
            "SELECT rasgo, voz FROM tbl_bandas_lugar_voz WHERE bot = ?", (bot,)) if k in ix]
        voces[bot] = (np.array([x[0] for x in v]), np.array([x[1] for x in v]), um)
    return ks, b, voces


def leer_ahora(conn, cuando: Optional[dt.datetime] = None) -> List[Dict]:
    """Una lectura por hora, bot y nodo. Guarda todas (avisen o no) y devuelve las que avisan."""
    memoria = cargar(conn)
    if memoria is None:
        return []
    cuando = (cuando or dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)).replace(
        minute=0, second=0, microsecond=0)
    asegurar_tablas(conn)
    ya = conn.execute("SELECT bot, id_nodo, puntaje, umbral FROM view_bandas_lugar_lectura "
                      "WHERE ts_hora = ? AND avisa = 1", (cuando.strftime(_F),)).fetchall()
    if ya or conn.execute("SELECT 1 FROM view_bandas_lugar_lectura WHERE ts_hora = ? LIMIT 1",
                          (cuando.strftime(_F),)).fetchone():
        return _ordenar(ya)
    _, bandas, voces = memoria
    sis = Sismicidad(conn, (cuando - dt.timedelta(days=3650)).strftime(_F))
    filas = []
    for nodo in bandas.idx:
        x = lectura(conn, sis, cuando, nodo)
        if x is None:
            continue
        v = np.nan_to_num(bandas.votos(nodo, x)[0])
        for bot, (i, voz, um) in voces.items():
            s = float(v[i] @ voz)
            filas.append((cuando.strftime(_F), bot, nodo, s, um, int(s > um)))
    conn.executemany("INSERT OR IGNORE INTO tbl_bandas_lugar_lectura VALUES (?,?,?,?,?,?)", filas)
    conn.commit()
    return _ordenar([(f[1], f[2], f[3], f[4]) for f in filas if f[5]])


def _ordenar(avisos) -> List[Dict]:
    return sorted(({"bot": b, "id_nodo": n, "puntaje": round(s, 3), "umbral": round(u, 3)}
                   for b, n, s, u in avisos), key=lambda f: f["umbral"] - f["puntaje"])
