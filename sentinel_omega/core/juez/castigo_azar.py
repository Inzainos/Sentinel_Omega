"""Castigo contra el azar, EN SOMBRA (GO del Capitán 2026-12-15).

El castigo vigente resta por cada error y casi nunca devuelve: repasadas las 799
rondas vivas desde el 5-oct, los ocho bots acaban en el piso 0.30 --- también
beta1 ---, así que el peso deja de decir quién es mejor. Y cada reentrenamiento
lo borra. Aquí el peso se RECALCULA de todo el historial vivo:

    peso = (sismos vistos + K) / (sismos que vería por azar + K)

Por azar, quien avisa el 45 % del tiempo «ve» el 45 % de los sismos. Debajo de
eso, baja; encima, sube; sin historia o sin avisar nunca, 1.0. K evita que uno o
dos sismos muevan el peso de golpe.

No toca `TBL_PESOS_BOTS` ni el voto del Padre: escribe en `tbl_peso_sombra`.
"""
from __future__ import annotations

import bisect
import json
import logging
import sqlite3
import time
from typing import Any, Dict, List, Optional, Tuple

from sentinel_omega.core.juez.pesos import PESO_MAX, PESO_MIN
from sentinel_omega.core.sismicidad import filtro_validos

logger = logging.getLogger(__name__)

K_PRUDENCIA = 5.0      # sismos «de fianza» a cada lado
UMBRAL_VOZ = 0.6       # el mismo PESO_DEMOTION_THRESHOLD del Padre
SIGNIFICANCIA = 0.05
MAG_LECCION = 4.5      # la misma de `medir_discriminacion_firmas`
VECINDAD_S = 7 * 86400.0
AVISOS = ("alert", "watch")
VENTANA_H = 2          # la de todo el historial; la del Juez es 72 desde el 2026-12-16

SQL_TABLA = """
CREATE TABLE IF NOT EXISTS tbl_peso_sombra (
    ts REAL NOT NULL, bot_name TEXT NOT NULL,
    peso_sombra REAL NOT NULL, peso_vivo REAL,
    rondas INTEGER NOT NULL, fraccion_alarma REAL,
    eventos INTEGER NOT NULL, vistos INTEGER NOT NULL, esperados_azar REAL,
    p_azar REAL, supera_azar INTEGER NOT NULL,
    PRIMARY KEY (ts, bot_name)
)
"""

# ts, predicción, ciclos, sismo NUEVO en sus nodos durante la ventana
Fila = Tuple[float, str, float, bool]


def rondas_vivas(conn: sqlite3.Connection,
                 hasta: Optional[float] = None) -> Dict[str, List[Fila]]:
    """Todo lo predicho EN VIVO, también lo archivado como `pre_*` al cambiar
    la topología: un reentrenamiento no borra los errores.

    La verdad se toma del catálogo y no del veredicto guardado, porque el piso
    del Juez subió a M5.5 el 2026-11-12: con ventana de 2 h y 5 nodos, en los 33
    días siguientes no hubo un solo sismo exigible y callar siempre «acertaba».
    Una misma vara para todo el periodo, o no se pueden comparar los bots.
    """
    sismos = conn.execute(
        "SELECT CAST(strftime('%s', time_utc) AS REAL), id_nodo, usgs_id "
        "FROM tbl_eventos_sismicos_fuente WHERE mag >= ? AND id_nodo IS NOT NULL "
        f"AND {filtro_validos(conn)} ORDER BY 1", (MAG_LECCION,)).fetchall()
    if not sismos:
        return {}
    horas = [e[0] for e in sismos]
    # El catálogo se baja por lotes: más allá de su último dato no hay verdad.
    # fin usa la tabla SIN filtro de magnitud (incluye la fila marca 'fin' con mag<4.5)
    fin = conn.execute(
        "SELECT MAX(CAST(strftime('%s', time_utc) AS REAL)) "
        "FROM tbl_eventos_sismicos_fuente"
    ).fetchone()[0]
    filas = conn.execute(
        "SELECT LOWER(bot_name), timestamp, LOWER(prediccion), "
        "json_extract(detalles_json, '$.nodos'), "
        "COALESCE(json_extract(detalles_json, '$.ciclos'), 1) "
        "FROM TBL_JUEZ_AUDITORIA WHERE (fase = 'viva' OR fase LIKE 'pre\\_%' ESCAPE '\\') "
        "AND COALESCE(en_vivo, 1) = 1 AND detalles_json IS NOT NULL "
        "AND timestamp < ? ORDER BY timestamp, id",
        (hasta if hasta is not None else float("inf"),)).fetchall()
    fuera: Dict[str, List[Fila]] = {}
    vistos: Dict[str, set] = {}
    for bot, ts, pred, nodos, ciclos in filas:
        cierre = ts + VENTANA_H * 3600
        if not nodos or cierre > fin or (hasta is not None and cierre > hasta):
            continue
        ids = {int(n["id"]) for n in json.loads(nodos)}
        ya = vistos.setdefault(bot, set())
        nuevos = {e[2] for e in sismos[bisect.bisect_left(horas, ts):
                                       bisect.bisect_right(horas, cierre)]
                  if e[1] in ids} - ya
        ya |= nuevos
        fuera.setdefault(bot, []).append((float(ts), pred, float(ciclos), bool(nuevos)))
    return fuera


def _p_local(vistos: int, fracciones: List[float]) -> float:
    """P(ver `vistos` o más) avisando al azar con la fracción de cada fecha."""
    dist = [1.0]
    for a in fracciones:
        dist = [(dist[i] if i < len(dist) else 0.0) * (1 - a)
                + (dist[i - 1] * a if i else 0.0) for i in range(len(dist) + 1)]
    return min(1.0, sum(dist[vistos:]))


def _p_desplazada(avisos: List[bool], con_sismo: List[int], vistos: int) -> float:
    """Igual, pero corriendo la serie de avisos: respeta las rachas largas."""
    n = len(avisos)
    return sum(sum(avisos[(i + s) % n] for i in con_sismo) >= vistos
               for s in range(n)) / n


def medir_bot(filas: List[Fila]) -> Dict[str, Any]:
    """Cada sismo cuenta una vez. Lo esperado por azar sale de cuánto avisaba el
    bot EN ESAS FECHAS (±`VECINDAD_S`): alfa1 pasó de avisar el 90 % del tiempo
    a no avisar nunca, y con el promedio global parecía acertar el doble."""
    ts = [f[0] for f in filas]
    avisos = [f[1] in AVISOS for f in filas]
    con_sismo = [i for i, f in enumerate(filas) if f[3]]
    ciclos = sum(f[2] for f in filas)
    alarma = sum(f[2] for f, a in zip(filas, avisos) if a) / ciclos if ciclos else None
    fracciones = []
    for i in con_sismo:
        r = range(bisect.bisect_left(ts, ts[i] - VECINDAD_S),
                  bisect.bisect_right(ts, ts[i] + VECINDAD_S))
        fracciones.append(sum(filas[k][2] for k in r if avisos[k]) / sum(filas[k][2] for k in r))
    vistos = sum(avisos[i] for i in con_sismo)
    esperados = sum(fracciones)
    if not con_sismo or not alarma:
        peso, p = 1.0, None      # sin con qué medir: ni premio ni castigo
    else:
        peso = max(PESO_MIN, min(PESO_MAX, (vistos + K_PRUDENCIA) / (esperados + K_PRUDENCIA)))
        p = max(_p_local(vistos, fracciones), _p_desplazada(avisos, con_sismo, vistos))
    return {"peso": peso, "rondas": len(filas), "alarma": alarma,
            "eventos": len(con_sismo), "vistos": vistos, "esperados": esperados,
            "p_azar": p, "supera_azar": bool(p is not None and p < SIGNIFICANCIA)}


def pesos_contra_azar(conn: sqlite3.Connection,
                      hasta: Optional[float] = None) -> Dict[str, Dict[str, Any]]:
    return {b: medir_bot(f) for b, f in rondas_vivas(conn, hasta).items()}


def guardar_sombra(conn: sqlite3.Connection, ts: Optional[float] = None) -> int:
    """Guarda la foto de hoy junto al peso con que votan de verdad."""
    medidos = pesos_contra_azar(conn)
    if not medidos:
        logger.warning("Castigo en sombra: no hay veredictos vivos que medir")
        return 0
    vivos = dict(conn.execute("SELECT LOWER(bot_name), peso FROM view_pesos_bots"))
    ahora = float(ts if ts is not None else time.time())
    conn.execute(SQL_TABLA)
    from sentinel_omega.infrastructure.database import por_modelo as _pm
    _pm.asegurar(conn)   # vistas por modelo (2026-12-22)
    conn.executemany(
        "INSERT OR REPLACE INTO tbl_peso_sombra VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        [(ahora, b, m["peso"], vivos.get(b), m["rondas"], m["alarma"], m["eventos"],
          m["vistos"], m["esperados"], m["p_azar"], int(m["supera_azar"]))
         for b, m in medidos.items()])
    conn.commit()
    logger.info("Castigo en sombra: %s",
                {b: round(m["peso"], 2) for b, m in sorted(medidos.items())})
    return len(medidos)
