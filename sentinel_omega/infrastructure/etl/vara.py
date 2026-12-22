"""Número 1 — la vara viva: asertividad, la del bot mudo y la ganancia de Molchan.

Hasta el 2026-12-22 la calculaban por su cuenta el API (dos veces), el Dash
(dos pestañas), la MiniApp, el vigilante y los reportes. Medido ese día:
- la pestaña ASERTIVIDAD del Dash daba ACIERTO/(ACIERTO+FALLO), sin las falsas
  alarmas en el denominador: Delta 100 % contra 21.6 % de la vara;
- la pestaña «Por bot» ponía la asertividad de 7 días junto a la ganancia de
  todo el periodo;
- el vigilante no excluía las verdades vacías (que la regla cuenta como
  evento) y los conteos del API y de la MiniApp tampoco, aunque su Molchan sí.

Definición (la de `baseline.evaluar_veredictos`, que sigue siendo la
referencia y la prueba exige iguales): veredictos de `viva_real` con
`COALESCE(en_vivo,1)=1`, resueltos y con verdad. Hubo evento si la verdad no
empieza por «sin eventos»; alarma = falso positivo o acierto con evento.

Vistas: `v_out_vara_viva` (todo el periodo), `v_out_vara_viva_7d` y
`v_out_vara_viva_30d`. Una fila
por bot (`alcance='bot'`) y una de todos los veredictos juntos
(`alcance='todos'`, `bot_name` NULL).
"""
from __future__ import annotations

import sqlite3
import time
from typing import Any, Dict, Optional

VISTA = "v_out_vara_viva"
VISTA_7D = "v_out_vara_viva_7d"
VISTA_30D = "v_out_vara_viva_30d"


def _sql(filtro: str = "") -> str:
    base = (
        "SELECT bot_name, timestamp, resultado, "
        "CASE WHEN substr(verdad, 1, 11) = 'sin eventos' THEN 0 ELSE 1 END AS ev "
        "FROM viva_real WHERE COALESCE(en_vivo, 1) = 1 AND resultado != 'PENDIENTE' "
        "AND verdad IS NOT NULL AND verdad != ''" + filtro)
    conteos = (
        "COUNT(*) AS ventanas, SUM(ev) AS con_evento, "
        "SUM(resultado = 'ACIERTO') AS aciertos, "
        "SUM(resultado = 'ACIERTO' AND ev = 1) AS detectados, "
        "SUM(resultado = 'FALLO') AS fallos, "
        "SUM(resultado = 'FALSO_POSITIVO') AS falsos_positivos, "
        "MIN(timestamp) AS desde, MAX(timestamp) AS hasta")
    return (
        f"WITH f AS ({base}), g AS ("
        f"SELECT 'bot' AS alcance, bot_name, {conteos} FROM f GROUP BY bot_name "
        f"UNION ALL SELECT 'todos', NULL, {conteos} FROM f HAVING COUNT(*) > 0) "
        "SELECT alcance, bot_name, ventanas, con_evento, aciertos, detectados, fallos, "
        "falsos_positivos, detectados + falsos_positivos AS alarmas, "
        "1.0 * con_evento / ventanas AS tasa_base, "
        "CASE WHEN detectados + falsos_positivos > 0 "
        "THEN 1.0 * detectados / (detectados + falsos_positivos) END AS precision, "
        "1.0 * (detectados + falsos_positivos) / ventanas AS tau, "
        "CASE WHEN con_evento > 0 THEN 1.0 * detectados / con_evento END AS deteccion, "
        "CASE WHEN detectados + falsos_positivos > 0 AND con_evento > 0 THEN ROUND("
        "(1.0 * detectados / (detectados + falsos_positivos)) / (1.0 * con_evento / ventanas), 3) "
        "END AS ganancia, "
        "1.0 * aciertos / ventanas AS asertividad, "
        "1.0 * (ventanas - con_evento) / ventanas AS asertividad_muda, "
        "desde, hasta FROM g")


DDL = {
    VISTA: f"CREATE VIEW IF NOT EXISTS {VISTA} AS {_sql()}",
    VISTA_7D: (f"CREATE VIEW IF NOT EXISTS {VISTA_7D} AS "
               + _sql(" AND timestamp >= CAST(strftime('%s', 'now', '-7 days') AS REAL)")),
    VISTA_30D: (f"CREATE VIEW IF NOT EXISTS {VISTA_30D} AS "
                + _sql(" AND timestamp >= CAST(strftime('%s', 'now', '-30 days') AS REAL)")),
}


def asegurar(conn: sqlite3.Connection) -> int:
    from sentinel_omega.infrastructure.database.vistas_seguras import crear_si_valida
    # `en_vivo` no la añade ningún código ni el esquema base (revisado el
    # esquema decodificado, 2026-12-22): en producción viene de la marca
    # manual de los duplicados del 2026-09-27. Sin ella, en una base nueva
    # toda consulta con `COALESCE(en_vivo,1)` fallaba. NULL = vivo.
    cols = {r[1] for r in conn.execute("PRAGMA table_info(TBL_JUEZ_AUDITORIA)")}
    if cols and "en_vivo" not in cols:
        conn.execute("ALTER TABLE TBL_JUEZ_AUDITORIA ADD COLUMN en_vivo INTEGER")
    return sum(crear_si_valida(conn, v, d) for v, d in DDL.items())


def vara(conn: sqlite3.Connection, bot: Optional[str] = None,
         dias: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """La fila de la vara (de un bot o de todos), o None si no hay veredictos.
    `dias=7` lee la vista de 7 días; otro número arma la misma consulta con
    su ventana."""
    if dias is None:
        fuente, args = VISTA, ()
    elif dias == 7:
        fuente, args = VISTA_7D, ()
    elif dias == 30:
        fuente, args = VISTA_30D, ()
    else:
        fuente = f"({_sql(' AND timestamp >= ?')})"
        args = (time.time() - dias * 86400,)
    sql = f"SELECT * FROM {fuente} AS v WHERE "
    sql += "alcance = 'todos'" if bot is None else "alcance = 'bot' AND bot_name = ?"
    if bot is not None:
        args = args + (bot,)
    cur = conn.execute(sql, args)
    fila = cur.fetchone()
    if fila is None:
        return None
    return dict(zip([d[0] for d in cur.description], fila))


def resultado(conn: sqlite3.Connection, bot: Optional[str] = None,
              dias: Optional[int] = None,
              sev_fallo: float = 10.0, sev_falso_positivo: float = 1.0):
    """La misma fila como `baseline.VeredictosResult`, para los consumidores
    que ya usan sus atributos (`.ganancia`, `.veredicto`, costes). Los costes
    salen de los conteos con las severidades del Juez."""
    return a_resultado(vara(conn, bot, dias), sev_fallo, sev_falso_positivo)


def a_resultado(f: Optional[Dict[str, Any]], sev_fallo: float = 10.0,
                sev_falso_positivo: float = 1.0):
    """Una fila de `v_out_vara_viva` (dict) como `VeredictosResult`, o None."""
    from sentinel_omega.core.precursor.baseline import VeredictosResult
    if not f:
        return None
    total_sev = sev_fallo + sev_falso_positivo
    return VeredictosResult(
        ventanas=f["ventanas"], con_evento=f["con_evento"], alarmas=f["alarmas"],
        detectados=f["detectados"], fallos=f["fallos"],
        falsos_positivos=f["falsos_positivos"], tasa_base=f["tasa_base"],
        precision=f["precision"], tau=f["tau"], deteccion=f["deteccion"],
        ganancia=f["ganancia"],
        diagonal=(round((1 - f["deteccion"]) + f["tau"], 4)
                  if f["deteccion"] is not None else None),
        asertividad=f["asertividad"], asertividad_muda=f["asertividad_muda"],
        coste_sistema=f["fallos"] * sev_fallo + f["falsos_positivos"] * sev_falso_positivo,
        coste_mudo=f["con_evento"] * sev_fallo,
        coste_alarmista=(f["ventanas"] - f["con_evento"]) * sev_falso_positivo,
        umbral_rentable=(sev_falso_positivo / total_sev) if total_sev > 0 else 0.0,
    )
