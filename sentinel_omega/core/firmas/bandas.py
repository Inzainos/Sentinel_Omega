"""Bandas por firma y por dominio (diseño del Capitán, 2026-12-14).

«Si a cada rasgo le ponemos su banda … no todos los eventos tienen que
concordar, sino tienen que pasar cierto límite.» — «por eso está el
preentrenamiento, para que vayan viendo o analizando cuáles son sus firmas. Y
ya después el entrenamiento, que es cuando ya se les castiga.»

Qué cambia respecto a la similitud por penalización relativa
------------------------------------------------------------
Antes: `|a-b| / media(|a|,|b|)` por rasgo, PROMEDIADA, umbral fijo. Una sola
tolerancia relativa para todos los rasgos (1e-7 vs 2e-7 de rayos X = «muy
distintos» aunque los dos sean Sol quieto) y un promedio que compensa.

Ahora, en el PREENTRENAMIENTO (Fase 1) cada firma aprende su banda:
  * Centro y variación por rasgo con Welford (n, media, M2), en la escala
    natural del rasgo (log para los de cola pesada, ver abajo).
  * Banda efectiva con encogimiento hacia el DOMINIO:
        b² = (M2 + K0·σ²_dominio) / (n − 1 + K0)
    Una firma vista una vez (n=1, M2=0) usa la variación natural del rasgo en
    su bot (σ_dominio); conforme se repite, manda su propia variación. K0 = 3
    pseudo-observaciones: el mínimo para que una varianza propia tenga 2
    grados de libertad antes de pesar tanto como el dominio.
  * σ_dominio es la varianza DENTRO de firma del bot, agrupada (Σ M2 / Σ g.l.
    de todas sus firmas), aprendida EN LÍNEA de las recurrencias del mismo
    preentrenamiento y persistida en `tbl_bandas_dominio` para servir en
    vivo. No es la varianza total del bot (ver `MIN_GL_DOMINIO`).
  * Coincidencia = QUÓRUM: fracción (ponderada por discriminación si hay
    pesos) de rasgos comparables cuya distancia al centro cae dentro de
    Z_BANDA·b. No todos tienen que concordar: el mínimo para «es el mismo
    patrón» sale del binomial de Z (`quorum_minimo`); el de AVISO lo calibra
    el entrenamiento por bot (`UMBRAL_QUORUM`).

Luego la Fase 2 castiga: una firma que aprendió una banda tan ancha que
empareja con todo falla en disciplina y no se vuelve exigible.

Escala log, decidida con el dato (2026-12-14, 48.861 firmas): va en log todo
rasgo no negativo con p99/p50 ≥ 10 (una década de cola). Medidos: conteos
sísmicos ×11–×57, felt_sum ×282, SO₂ ×24–×280, erupciones ×13–×25, térmico y
pases satelitales, rayos X ×14 (media) y ×53 (máximo). Los flujos (rayos X)
van en log10 porque viven en 1e-9…1e-3; los conteos en log1p porque tienen
ceros medidos.

`BANDAS_ACTIVAS` arranca en False: la memoria vigente se entrenó con la
similitud anterior y entrenar y servir no pueden separarse. Se enciende junto
con el reentrenamiento completo que la usa.
"""
from __future__ import annotations

import json
import logging
import math
import sqlite3
from functools import lru_cache
from typing import Dict, Iterable, List, Optional, Tuple

import numpy as np

from sentinel_omega.core.errores_sql import falta_esquema
logger = logging.getLogger(__name__)

BANDAS_ACTIVAS = False
Z_BANDA = 2.0
K0_DOMINIO = 3.0
TABLA_DOMINIO = "tbl_bandas_dominio"

RASGOS_LOG10 = frozenset({"xray_mean", "xray_max"})
PISO_LOG10 = 1e-12
RASGOS_LOG1P = frozenset({
    "sismo_count_win", "sismo_count_72h", "sismo_corteza_win",
    "sismo_profundo_win", "sismo_mag_mw_win", "sismo_mag_otro_win",
    "sismo_eq_win", "sismo_otro_tipo_win", "sismo_tsunami_win",
    "sismo_felt_sum_win", "so2_kt_win", "so2_kt_90d", "erupciones_win",
    "erupciones_90d", "satellite_thermal_anomalies", "satellite_clear_passes",
})


def _claves() -> List[str]:
    from sentinel_omega.core.firmas.signature_engine import FEATURE_KEYS
    return FEATURE_KEYS


_IDX_LOG10: Optional[np.ndarray] = None
_IDX_LOG1P: Optional[np.ndarray] = None


def _indices() -> Tuple[np.ndarray, np.ndarray]:
    global _IDX_LOG10, _IDX_LOG1P
    if _IDX_LOG10 is None:
        k = _claves()
        _IDX_LOG10 = np.array([i for i, n in enumerate(k) if n in RASGOS_LOG10], dtype=int)
        _IDX_LOG1P = np.array([i for i, n in enumerate(k) if n in RASGOS_LOG1P], dtype=int)
    return _IDX_LOG10, _IDX_LOG1P


def transformar(v: np.ndarray) -> np.ndarray:
    """Vector en orden FEATURE_KEYS → escala natural. NaN se conserva.
    Un negativo en un rasgo log (imposible físicamente) queda NaN: no se
    inventa un valor."""
    t = np.array(v, dtype=float, copy=True)
    i10, i1p = _indices()
    with np.errstate(invalid="ignore", divide="ignore"):
        if i10.size:
            x = t[..., i10]
            t[..., i10] = np.where(x >= 0, np.log10(np.maximum(x, PISO_LOG10)), np.nan)
        if i1p.size:
            x = t[..., i1p]
            t[..., i1p] = np.where(x >= 0, np.log1p(np.maximum(x, 0.0)), np.nan)
    return t


# ─── Dominio por bot: la varianza DENTRO de firma, agrupada ────────────────
#
# El dominio NO es la varianza total del bot. Esa mezcla nodos, regímenes y
# clases: una firma recién nacida con esa banda aceptaría casi cualquier
# avistamiento y toda la clase colapsaría en una firma. El dominio es la
# anchura TÍPICA de un patrón en ese bot: la varianza dentro de firma,
# agrupada sobre todas sus firmas (Σ M2 / Σ grados de libertad), aprendida en
# el preentrenamiento a partir de las recurrencias. Es exactamente «la banda
# por dominio»: cuánto varía un patrón de ese bot cuando se repite.
#
# Se usa solo con al menos `MIN_GL_DOMINIO` grados de libertad por rasgo: el
# error relativo de una σ estimada con ν g.l. es ≈ 1/√(2ν); con 30 queda en
# 13 %. Antes de eso el rasgo no tiene banda y la firma se compara con el
# criterio relativo vigente (arranque): así el preentrenamiento descubre las
# primeras recurrencias con la vara que ya existía y de ellas aprende la banda.
MIN_GL_DOMINIO = 30


class DominioBot:
    __slots__ = ("gl", "m2")

    def __init__(self, d: int) -> None:
        self.gl = np.zeros(d)
        self.m2 = np.zeros(d)

    def acumular(self, gl: np.ndarray, m2: np.ndarray) -> None:
        self.gl += gl
        self.m2 += m2

    def sigma2(self) -> np.ndarray:
        out = np.full(self.gl.shape, np.nan)
        ok = self.gl >= MIN_GL_DOMINIO
        out[ok] = self.m2[ok] / self.gl[ok]
        return out


_DOMINIOS: Dict[str, DominioBot] = {}
_CARGADO = False


def dominio(bot: str) -> DominioBot:
    d = _DOMINIOS.get(bot)
    if d is None:
        d = DominioBot(len(_claves()))
        _DOMINIOS[bot] = d
    return d


def sigma2_de(bots: Iterable[str]) -> np.ndarray:
    """σ² del dominio por fila (n_filas × d), para comparar firmas de varios bots."""
    cache: Dict[str, np.ndarray] = {}
    filas = []
    for b in bots:
        if b not in cache:
            cache[b] = dominio(b).sigma2()
        filas.append(cache[b])
    return np.vstack(filas) if filas else np.zeros((0, len(_claves())))


def reiniciar_dominios() -> None:
    """El preentrenamiento aprende el dominio desde cero (reproducible). Marca
    el estado como cargado: lo que se aprende no debe pisarse con lo guardado."""
    global _CARGADO, _CARGADO_AT
    import time as _t
    _DOMINIOS.clear()
    UMBRAL_QUORUM.clear()
    _CARGADO = True
    _CARGADO_AT = _t.monotonic()


def guardar_dominios(conn: sqlite3.Connection) -> int:
    conn.execute(
        f"CREATE TABLE IF NOT EXISTS {TABLA_DOMINIO} ("
        " bot TEXT NOT NULL, rasgo TEXT NOT NULL, gl REAL NOT NULL,"
        " m2 REAL NOT NULL, actualizado_at TEXT NOT NULL,"
        " PRIMARY KEY (bot, rasgo))")
    claves = _claves()
    filas = []
    for bot, d in _DOMINIOS.items():
        for i, k in enumerate(claves):
            if d.gl[i] > 0:
                filas.append((bot, k, float(d.gl[i]), float(d.m2[i])))
    conn.executemany(
        f"INSERT INTO {TABLA_DOMINIO} (bot, rasgo, gl, m2, actualizado_at) "
        "VALUES (?,?,?,?,datetime('now')) ON CONFLICT(bot, rasgo) DO UPDATE SET "
        "gl=excluded.gl, m2=excluded.m2, actualizado_at=excluded.actualizado_at",
        filas)
    conn.commit()
    logger.info("bandas: dominio guardado (%d bots, %d rasgos-bot)", len(_DOMINIOS), len(filas))
    return len(filas)


def recalcular_dominios(conn: sqlite3.Connection) -> int:
    """El dominio es una FUNCIÓN de la memoria: Σ M2 y Σ (n − 1) de las bandas
    de todas las firmas de cada bot. Es exactamente lo que acumula
    `actualizar_banda` en línea, así que serie, paralelo (cada proceso aprende
    el de su bot y la unión lo recompone), incremental y vivo dan lo mismo sin
    una segunda fuente de verdad. Sobre una memoria vacía (rebuild) es el
    reinicio. Devuelve cuántas firmas aportaron."""
    global _CARGADO, _CARGADO_AT
    import time as _t
    # Se lee ANTES de vaciar: si la base falla, quedan los dominios anteriores
    # y la recarga se reintenta, en vez de darse por hecha con todo en cero.
    try:
        filas = conn.execute(
            "SELECT bot_name, bandas_json FROM view_firmas "
            "WHERE bandas_json IS NOT NULL").fetchall()
    except sqlite3.OperationalError as e:
        if not falta_esquema(e):
            raise
        filas = []
    _DOMINIOS.clear()
    _CARGADO = True
    _CARGADO_AT = _t.monotonic()
    idx = {k: i for i, k in enumerate(_claves())}
    aportan = 0
    for bot, bj in filas:
        b = banda_desde_json(bj)
        if not b:
            continue
        d = dominio(bot)
        hubo = False
        for k, t in b.items():
            i = idx.get(k)
            if i is None or not t or t[0] < 2:
                continue
            d.gl[i] += t[0] - 1.0
            d.m2[i] += t[2]
            hubo = True
        aportan += int(hubo)
    cargar_umbrales_quorum(conn)
    logger.info("bandas: dominio recalculado de %d firmas con varianza (%d bots)",
                aportan, len(_DOMINIOS))
    return aportan


def cargar_dominios(conn: sqlite3.Connection) -> int:
    """Lee la FOTO guardada en `tbl_bandas_dominio` (auditoría/tablero). El
    servicio usa `recalcular_dominios`, que no puede desincronizarse."""
    global _CARGADO
    try:
        filas = conn.execute(f"SELECT bot, rasgo, gl, m2 FROM {TABLA_DOMINIO}").fetchall()
    except sqlite3.OperationalError as e:
        if not falta_esquema(e):
            raise
        filas = []
    _DOMINIOS.clear()
    _CARGADO = True
    idx = {k: i for i, k in enumerate(_claves())}
    for bot, rasgo, gl, m2 in filas:
        i = idx.get(rasgo)
        if i is None:
            continue
        d = dominio(bot)
        d.gl[i], d.m2[i] = gl, m2
    return len(filas)


RECARGA_S = 3600.0
_CARGADO_AT = 0.0


def cargar_si_hace_falta(conn: sqlite3.Connection) -> None:
    """El dominio sale de la memoria de firmas: se calcula la primera vez y se
    refresca cada `RECARGA_S` (el servicio vive días y el incremental nocturno
    mueve la memoria). Refrescar a mitad de un entrenamiento da lo mismo que
    lo acumulado en línea, porque ES la misma suma."""
    import time as _t
    if not _CARGADO or (_t.monotonic() - _CARGADO_AT) > RECARGA_S:
        recalcular_dominios(conn)


# ─── Quórum: cuántos rasgos dentro hacen «el mismo patrón» ──────────────────
#
# Con Z_BANDA = 2, un avistamiento del MISMO patrón cae dentro de la banda en
# cada rasgo con p = erf(2/√2) = 0,9545. Con d rasgos comparables el número
# dentro es Binomial(d, p). El quórum de EMPAREJAMIENTO es el menor k tal que
# un avistamiento del mismo patrón lo alcanza con probabilidad ≥ 95 %: no es
# un número a mano, sale de Z. (d=4 → 3/4; d=10 → 8/10; d=48 → 43/48.)
P_DENTRO = float(math.erf(Z_BANDA / math.sqrt(2.0)))
CONFIANZA_QUORUM = 0.95


@lru_cache(maxsize=256)
def quorum_minimo(d: int) -> float:
    if d <= 0:
        return float("inf")
    acum = 0.0
    # P(X ≥ k) decrece con k: el mayor k con P(X ≥ k) ≥ CONFIANZA_QUORUM.
    for k in range(d, -1, -1):
        acum += math.comb(d, k) * P_DENTRO ** k * (1 - P_DENTRO) ** (d - k)
        if acum >= CONFIANZA_QUORUM:
            return k / d
    return 0.0


# ─── Quórum SUAVE (variante B, 2026-12-14) ──────────────────────────────────
#
# Medido sobre la copia: el quórum DURO (dentro/fuera) pierde la magnitud y
# con ella la señal donde la hay (beta1 lift 2,87× relativa → 0,85× bandas;
# padre 1,96× → 1,13×). El SUAVE conserva cuánto se aleja cada rasgo, igual
# que la vara relativa, pero medido en anchos de SU banda:
#     pen_i = min(|z_i| / Z, 2)        sim = 1 − media_w(pen) / 2
# Dentro de la banda cuesta ≤ 0,5; muy fuera satura en 2, como la relativa.
# El mínimo de EMPAREJAMIENTO sale, igual que el duro, de lo que un
# avistamiento del MISMO patrón (|z| semi-normal) alcanza con 95 %:
# media de pen = E|z|/Z, desviación σ(|z|)/Z/√d, cota normal unilateral.
MODO_QUORUM = "duro"          # "duro" | "suave"
_E_ABS_Z = math.sqrt(2.0 / math.pi)              # 0,7979
_SD_ABS_Z = math.sqrt(1.0 - 2.0 / math.pi)       # 0,6028


@lru_cache(maxsize=256)
def _minimo_suave(d: int) -> float:
    if d <= 0:
        return float("inf")
    pen = _E_ABS_Z / Z_BANDA + 1.6449 * (_SD_ABS_Z / Z_BANDA) / math.sqrt(d)
    return max(0.0, 1.0 - min(pen, 2.0) / 2.0)


def minimo_emparejamiento(d: int) -> float:
    return _minimo_suave(d) if MODO_QUORUM == "suave" else quorum_minimo(d)


# Umbral de AVISO por bot en la escala de quórum. Lo calibra el entrenamiento
# después del preentrenamiento (`calibrar_umbral_quorum`, mismo criterio que
# A.13: mayor lift con pe ≥ 1 %). Sin calibrar, el aviso exige el quórum de
# emparejamiento — «es este patrón» — que es la definición, no una perilla.
UMBRAL_QUORUM: Dict[str, float] = {}
TABLA_UMBRAL = "tbl_umbral_quorum"


def guardar_umbral_quorum(conn: sqlite3.Connection, bot: str, umbral: float,
                          lift: Optional[float], pe: Optional[float],
                          pc: Optional[float], n_ev: int, n_ca: int) -> None:
    conn.execute(
        f"CREATE TABLE IF NOT EXISTS {TABLA_UMBRAL} ("
        " bot TEXT PRIMARY KEY, umbral REAL NOT NULL, lift REAL, pe REAL,"
        " pc REAL, n_evento INTEGER, n_calma INTEGER, medido_at TEXT NOT NULL)")
    conn.execute(
        f"INSERT INTO {TABLA_UMBRAL} VALUES (?,?,?,?,?,?,?,datetime('now')) "
        "ON CONFLICT(bot) DO UPDATE SET umbral=excluded.umbral, lift=excluded.lift,"
        " pe=excluded.pe, pc=excluded.pc, n_evento=excluded.n_evento,"
        " n_calma=excluded.n_calma, medido_at=excluded.medido_at",
        (bot, umbral, lift, pe, pc, n_ev, n_ca))
    conn.commit()
    UMBRAL_QUORUM[bot] = float(umbral)


def cargar_umbrales_quorum(conn: sqlite3.Connection) -> int:
    try:
        filas = conn.execute(f"SELECT bot, umbral FROM {TABLA_UMBRAL}").fetchall()
    except sqlite3.OperationalError as e:
        if not falta_esquema(e):
            raise
        filas = []
    UMBRAL_QUORUM.clear()
    for bot, u in filas:
        UMBRAL_QUORUM[bot] = float(u)
    return len(UMBRAL_QUORUM)


def umbral_aviso(bot: Optional[str], cuenta: int) -> float:
    if bot is not None and bot in UMBRAL_QUORUM:
        return UMBRAL_QUORUM[bot]
    return minimo_emparejamiento(int(cuenta))


# ─── Banda propia de cada firma ─────────────────────────────────────────────

# ─── Episodios independientes (medido 2026-12-14, prueba sobre copia) ───────
#
# La primera prueba real (30.000 eventos) mostró que las recurrencias de una
# firma son, sobre todo, PSEUDO-RÉPLICAS: sismos del mismo enjambre con
# ventanas de 336 h casi idénticas. La varianza dentro de firma salía ~0
# (padre, kp_mean: σ 0,02 contra 0,58 entre centros), las bandas eran agujas
# y el padre se partió en 13.032 firmas (6.282 vistas una vez). La banda solo
# aprende de avistamientos cuyas ventanas NO se solapan con la del último que
# la movió: separación ≥ VENTANA_HORAS (336 h), el criterio exacto de
# independencia de la ventana, no una perilla. La recurrencia se sigue
# contando igual; lo que no cuenta es la varianza de lo repetido.
SEPARACION_EPISODIO_H = 336
_CLAVE_T = "_t"


def _horas_entre(a: str, b: str) -> Optional[float]:
    from datetime import datetime
    try:
        ta = datetime.fromisoformat(str(a)[:16])
        tb = datetime.fromisoformat(str(b)[:16])
    except ValueError:
        return None
    return abs((tb - ta).total_seconds()) / 3600.0


def banda_nueva(vt: np.ndarray, ts: Optional[str] = None) -> Dict[str, List[float]]:
    """La banda de una firma recién nacida: n=1, centro = el avistamiento."""
    claves = _claves()
    b: Dict = {claves[i]: [1.0, float(vt[i]), 0.0]
               for i in range(len(claves)) if np.isfinite(vt[i])}
    if ts is not None:
        b[_CLAVE_T] = str(ts)[:16]
    return b


def actualizar_banda(banda: Optional[Dict[str, List[float]]], vt: np.ndarray,
                     bot: Optional[str] = None,
                     ts: Optional[str] = None) -> Dict[str, List[float]]:
    """Welford por rasgo: una recurrencia mueve el centro y acumula variación.

    Con `bot`, lo que la recurrencia aporta a la varianza DENTRO de firma
    (un grado de libertad y su ΔM2 por rasgo que ya tenía centro) se acumula
    en el dominio de ese bot. Un rasgo que la firma ve por primera vez solo
    fija centro: no aporta varianza. Con `ts`, un avistamiento a menos de
    `SEPARACION_EPISODIO_H` del último que movió la banda es el MISMO
    episodio y no la toca.
    """
    if banda and ts is not None and _CLAVE_T in banda:
        h = _horas_entre(banda[_CLAVE_T], ts)
        if h is not None and h < SEPARACION_EPISODIO_H:
            return {k: (list(v) if isinstance(v, list) else v) for k, v in banda.items()}
    claves = _claves()
    out = {k: (list(v) if isinstance(v, list) else v) for k, v in (banda or {}).items()}
    if ts is not None:
        out[_CLAVE_T] = str(ts)[:16]
    gl = np.zeros(len(claves))
    dm2 = np.zeros(len(claves))
    for i, k in enumerate(claves):
        x = vt[i]
        if not np.isfinite(x):
            continue
        n, m, m2 = out.get(k, [0.0, 0.0, 0.0])
        n += 1.0
        delta = x - m
        m += delta / n
        inc = delta * (x - m)
        m2 += inc
        out[k] = [n, m, m2]
        if n >= 2.0:
            gl[i] = 1.0
            dm2[i] = inc
    if bot is not None and gl.any():
        dominio(bot).acumular(gl, dm2)
    return out


def arrays_de_banda(banda: Optional[Dict[str, List[float]]]) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(n, centro, M2) alineados a FEATURE_KEYS; NaN donde la firma no tiene el rasgo."""
    claves = _claves()
    d = len(claves)
    n = np.zeros(d)
    m = np.full(d, np.nan)
    m2 = np.zeros(d)
    for i, k in enumerate(claves):
        t = (banda or {}).get(k)
        if t:
            n[i], m[i], m2[i] = t
    return n, m, m2


def banda_json(banda: Dict[str, List[float]]) -> str:
    return json.dumps(banda, separators=(",", ":"))


def banda_desde_json(s: Optional[str]) -> Optional[Dict[str, List[float]]]:
    if not s:
        return None
    try:
        return json.loads(s)
    except (TypeError, ValueError):
        return None


def anchos(N: np.ndarray, M2: np.ndarray, sigma2_dom: np.ndarray) -> np.ndarray:
    """b por (firma, rasgo): encogimiento de la varianza propia hacia el
    dominio con K0 pseudo-observaciones. Sin dominio medido el rasgo NO tiene
    banda (NaN): una varianza propia de 1–2 g.l. sola daría bandas de ancho
    ~0 o arbitrario.

    TOPE: una firma puede ser más estrecha que su dominio (un patrón
    específico) pero nunca más ancha. Medido en la prueba del 2026-12-14: sin
    tope, la varianza propia de una firma con miles de miembros crece hasta la
    de todo lo que absorbió y la firma se traga la clase (alfa1: una firma con
    10.478 de 29.996 avistamientos). Más ancha que el patrón típico del bot ya
    no es UN patrón."""
    with np.errstate(invalid="ignore", divide="ignore"):
        s2 = np.broadcast_to(sigma2_dom, N.shape)
        b2 = (M2 + K0_DOMINIO * s2) / (N - 1.0 + K0_DOMINIO)
        b2 = np.minimum(b2, s2)
        b2 = np.where((N >= 1) & np.isfinite(s2), b2, np.nan)
    return np.sqrt(b2)


def similitudes_bandas_detalle(vt: np.ndarray, M: np.ndarray, N: np.ndarray, M2: np.ndarray,
                               sigma2_dom: np.ndarray, pesos: Optional[np.ndarray] = None,
                               min_dims: int = 4) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(quórum, rasgos comparables, |z| medio) por firma.

    `vt` ya transformado (d,); M, N, M2 (n_firmas × d); `sigma2_dom` (d,) o
    (n_firmas × d). Un rasgo es comparable si el avistamiento lo tiene, la
    firma lo tiene y su banda es finita. Con menos de `min_dims` comparables
    el quórum es 0 y la firma NO tiene banda utilizable (el llamador decide
    el criterio de respaldo mirando `cuenta`). El |z| medio desempata
    quórums iguales: entre dos firmas que reconocen al avistamiento, la más
    cercana a su centro.
    """
    nf = M.shape[0]
    if M.size == 0:
        return np.zeros(0), np.zeros(0, dtype=int), np.zeros(0)
    b = anchos(N, M2, sigma2_dom)
    comp = np.isfinite(vt)[None, :] & np.isfinite(M) & np.isfinite(b) & (b > 0)
    with np.errstate(invalid="ignore", divide="ignore"):
        z = np.where(comp, np.abs(vt[None, :] - M) / np.where(comp, b, 1.0), 0.0)
    dentro = comp & (z <= Z_BANDA)
    cuenta = comp.sum(axis=1)
    w = np.ones(M.shape[1]) if pesos is None else pesos
    wc = np.where(comp, w[None, :], 0.0)
    suma = wc.sum(axis=1)
    sim = np.zeros(nf)
    ok = (cuenta >= min_dims) & (suma > 1e-12)
    resto = (cuenta >= min_dims) & ~(suma > 1e-12)
    if MODO_QUORUM == "suave":
        pen = np.where(comp, np.minimum(z / Z_BANDA, 2.0), 0.0)
        sim[ok] = 1.0 - ((pen * wc).sum(axis=1)[ok] / suma[ok]) / 2.0
        if resto.any():
            sim[resto] = 1.0 - (pen[resto].sum(axis=1) / cuenta[resto]) / 2.0
        sim = np.maximum(sim, 0.0)
    else:
        sim[ok] = (np.where(dentro, wc, 0.0).sum(axis=1)[ok]) / suma[ok]
        # Sin peso comparable (pesos cero en todo lo comparable): fracción simple.
        if resto.any():
            sim[resto] = dentro[resto].sum(axis=1) / cuenta[resto]
    zmed = np.where(cuenta > 0, z.sum(axis=1) / np.maximum(cuenta, 1), np.inf)
    return sim, cuenta, zmed


def similitudes_bandas(vt, M, N, M2, sigma2_dom, pesos=None, min_dims: int = 4) -> np.ndarray:
    return similitudes_bandas_detalle(vt, M, N, M2, sigma2_dom, pesos, min_dims)[0]


def evaluar_banda(features_evento: Dict[str, float], banda: Optional[Dict[str, List[float]]],
                  bot: str, pesos: Optional[np.ndarray] = None,
                  min_dims: int = 4) -> Optional[Tuple[float, int]]:
    """(quórum, comparables) de UN avistamiento contra UNA firma, o None si la
    firma no tiene banda utilizable (sin banda guardada, o menos de
    `min_dims` rasgos con dominio medido)."""
    if not banda:
        return None
    from sentinel_omega.core.firmas.signature_engine import _vector
    vt = transformar(_vector(features_evento))
    n, m, m2 = arrays_de_banda(banda)
    sim, cuenta, _ = similitudes_bandas_detalle(
        vt, m[None, :], n[None, :], m2[None, :], dominio(bot).sigma2(), pesos, min_dims)
    if cuenta[0] < min_dims:
        return None
    return float(sim[0]), int(cuenta[0])
