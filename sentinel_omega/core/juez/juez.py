"""
Juez — disciplinary audit engine over TBL_JUEZ_AUDITORIA.

Cycle contract:
  1. register_prediccion() — each cycle, what each bot/Padre said (PENDIENTE).
  2. evaluar_pendientes() — once a prediction's window expires, compare
     against observed truth (USGS events) and resolve it:
        ACIERTO         — predicted event, event happened
        FALLO           — predicted calm / stayed silent, event happened
        FALSO_POSITIVO  — predicted event, nothing happened
  3. Severity is asymmetric and recidivism-scaled: missing a KNOWN
     (consolidated) signature is the gravest failure. Falsos positivos are
     recorded but cheap — the system prefers over-alerting.
  4. The Juez never adjusts predictor weights in-cycle; its record feeds
     offline recalibration only.
"""

import json
import logging
import math
import sqlite3
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

# Techo de la racha: con el factor 1 + 0,25·r, 4 eventos seguidos sin ver ya
# duplican el castigo. Más allá no aporta --- solo infla el número --- y deja la
# severidad dentro del rango del diseño, que es lo que permite que la gravedad
# vuelva a distinguir un M5 de un M7.
REINCIDENCIA_MAXIMA = 4
SEVERIDAD_FALLO_BASE = 10.0
SEVERIDAD_FALSO_POSITIVO = 1.0
SEVERIDAD_FALLO_FIRMA_CONOCIDA = 20.0  # missed a consolidated signature

ALERT_SIGNALS = ("alert", "watch")


class Juez:

    def __init__(self, conn: sqlite3.Connection):
        self._conn = conn

    # ── Registro ─────────────────────────────────────────────────

    def registrar_prediccion(
        self,
        bot_name: str,
        prediccion: str,
        confianza: float,
        ventana_h: int = 72,
        detalles: Optional[Dict[str, Any]] = None,
        timestamp: Optional[float] = None,
        fase: Optional[str] = None,
    ) -> int:
        """fase es ESTRICTA (columna real): 'viva' para operación, o
        'reconocimiento'/'backtest'/'observacion' para entrenamiento. Si no
        se pasa, se toma de detalles['fase'] (compat) o default 'viva'."""
        ts = timestamp or time.time()
        fase_final = fase or (detalles or {}).get("fase") or "viva"
        cur = self._conn.execute(
            "INSERT INTO TBL_JUEZ_AUDITORIA "
            "(timestamp, bot_name, prediccion, confianza, ventana_h, "
            " detalles_json, fase) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (ts, bot_name, prediccion, confianza, ventana_h,
             json.dumps(detalles or {}), fase_final),
        )
        self._conn.commit()
        return cur.lastrowid

    _INDICES_LISTOS = False

    def asegurar_indices(self) -> None:
        """El índice que hace barata la racha. Una vez por proceso."""
        if Juez._INDICES_LISTOS:
            return
        try:
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_juez_bot_id "
                "ON TBL_JUEZ_AUDITORIA(bot_name, id)"
            )
            # Los dos resúmenes que se recalculan al arrancar y tras cada
            # verificación leían la tabla entera (1.6 GB cada vez, 2026-12-15).
            # El parcial deja fuera el entrenamiento, que es casi todo.
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_juez_bot_res_sev "
                "ON TBL_JUEZ_AUDITORIA(bot_name, resultado, severidad)"
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_juez_discrimina "
                "ON TBL_JUEZ_AUDITORIA(fase, resultado, bot_name, verdad) "
                "WHERE fase != 'reconocimiento'"
            )
            # Los pendientes se buscan en cada evento; por `fase` sola se leían
            # todas las filas de la fase (80 % del SQL de la Fase 1).
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_juez_pendientes "
                "ON TBL_JUEZ_AUDITORIA(fase) WHERE resultado = 'PENDIENTE'"
            )
            self._conn.commit()
        except sqlite3.Error as e:
            logger.warning("JUEZ: índices no creados, irá lento: %s", e)
        Juez._INDICES_LISTOS = True

    def reincidencia(self, bot_name: str) -> int:
        """Eventos seguidos que el bot NO ha visto, sin acierto de por medio.

        Era el recuento de FALLOs DESDE SIEMPRE, y no tenía techo: medido el
        2026-09-25, loki acumulaba 653 --- multiplicador x164 --- y la severidad
        dejaba de medir el error para medir la antigüedad del bot (mediana
        1.384, máximo 22.080, cuando el diseño tope es 180). El daño real no era
        el número feo: `verificacion.py` reconstruía la gravedad como
        sqrt(sev/10) y salía topada en 3.0 el 78,6 % de las veces, así que
        perder un M5 castigaba igual que perder un M7 y la escala de gravedad
        no distinguía nada.

        Reincidente es el que vuelve a fallar SIN haber acertado en medio. Las
        ventanas en calma no cuentan: son el 98 % y borrarían cualquier racha.
        Solo cuentan los eventos, que es donde el bot tiene algo que ver.
        """
        # `ORDER BY id DESC` y no por fecha: `id` es el rowid, así que con el
        # índice (bot_name, id) SQLite recorre hacia atrás y para al quinto.
        # Ordenar por COALESCE(resuelto_at, created_at) obligaba a un B-TREE
        # temporal sobre TODAS las filas del bot --- hasta 150.000 --- para
        # sacar cinco. Medido el 2026-09-26: eso se comía **24 de los 38
        # segundos** de un entrenamiento de 40 eventos, el 62 % del tiempo.
        # Lo introduje yo el día anterior al añadir la racha; el índice que le
        # faltaba va en `asegurar_indices()`.
        # `INDEXED BY` a propósito: sin estadísticas, SQLite prefería
        # (bot_name, resultado, severidad) y ordenaba TODAS las filas del bot en
        # cada evento; la Fase 1 llegó a 4 min por 1,000 sismos (2026-12-15).
        self.asegurar_indices()
        consulta = (
            "SELECT resultado FROM TBL_JUEZ_AUDITORIA {} "
            "WHERE bot_name = ? AND resultado IN ('FALLO', 'ACIERTO') "
            "AND verdad != '' AND verdad NOT LIKE 'sin eventos%' "
            "ORDER BY id DESC "
            "LIMIT ?"
        )
        valores = (bot_name, REINCIDENCIA_MAXIMA + 1)
        try:
            filas = self._conn.execute(
                consulta.format("INDEXED BY idx_juez_bot_id"), valores).fetchall()
        except sqlite3.OperationalError as e:
            if "no such index" not in str(e):
                raise
            # Mismo resultado, solo más lento: una base sin el índice no debe
            # dejar al Juez sin evaluar.
            logger.warning("JUEZ: falta idx_juez_bot_id; la racha irá lenta")
            filas = self._conn.execute(consulta.format(""), valores).fetchall()
        racha = 0
        for (res,) in filas:
            if res != "FALLO":
                break
            racha += 1
        return min(racha, REINCIDENCIA_MAXIMA)

    # ── Evaluación ───────────────────────────────────────────────

    def evaluar_pendientes(
        self,
        evento_ocurrido: bool,
        verdad: str = "",
        ahora: Optional[float] = None,
        firma_conocida: bool = False,
        multiplicador: float = 1.0,
        gravedad: float = 1.0,
        fase: Optional[str] = None,
        eventos: Optional[List[Dict[str, Any]]] = None,
        zonas: Optional[Sequence[Tuple[float, float]]] = None,
        radio_deg: float = 5.0,
    ) -> List[Dict[str, Any]]:
        """Resolve every PENDIENTE prediction whose window has expired.

        evento_ocurrido: whether a qualifying real event happened within the
        prediction window (caller checks USGS/catalog truth).
        firma_conocida: True when the missed event matched a consolidated
        signature — gravest failure class.
        fase: resolve ONLY records of this fase. El entrenamiento debe pasar
        su propia fase para no resolver (contaminar) las predicciones VIVAS
        del launcher con verdades del histórico — y viceversa.

        eventos: si se pasa, la verdad se evalúa POR FILA — un evento cuenta
        solo si cayó dentro de la ventana [ts, ts+ventana_h] de ESA
        predicción (y, si hay `zonas`, a <= radio_deg de alguna zona
        monitoreada). Cada dict: {"epoch": s, "lat": .., "lon": ..,
        "magnitude": ..}. Sin esto, un solo booleano global resuelve todas
        las filas con la misma verdad — el criterio "hubo M5.5+ en la Tierra
        en 4 días" es cierto casi siempre y convierte la asertividad en el
        modelo nulo de Molchan (alertar-siempre gana). Con `eventos`, la
        vara es honesta: ventana propia + geografía monitoreada.

        Especificidad por nodo: si la fila trae `nodos` en su detalles_json
        ([{"id":.., "lat":.., "lon":..}] — los nodos de las firmas que
        motivaron la predicción), la verdad de ESA fila se evalúa SOLO
        contra esos nodos, no contra toda la malla. Un aviso solo vale si
        acierta DÓNDE avisó — así se le gana al modelo nulo.
        """
        now = ahora or time.time()
        if fase is not None:
            pendientes = self._conn.execute(
                "SELECT id, timestamp, bot_name, prediccion, confianza, "
                "ventana_h, detalles_json "
                "FROM TBL_JUEZ_AUDITORIA WHERE resultado = 'PENDIENTE' "
                "AND fase = ?", (fase,)
            ).fetchall()
        else:
            pendientes = self._conn.execute(
                "SELECT id, timestamp, bot_name, prediccion, confianza, "
                "ventana_h, detalles_json "
                "FROM TBL_JUEZ_AUDITORIA WHERE resultado = 'PENDIENTE'"
            ).fetchall()

        resueltos = []
        for pid, ts, bot, pred, conf, ventana_h, det_json in pendientes:
            parte = 1.0
            if now - ts < ventana_h * 3600:
                continue  # window still open

            fk_fila = firma_conocida
            if eventos is not None:
                zonas_fila = zonas
                es_zona_propia = False
                try:
                    det = json.loads(det_json or "{}")
                    nodos_pred = det.get("nodos") or []
                    propias = [
                        (n["lat"], n["lon"]) for n in nodos_pred
                        if n.get("lat") is not None and n.get("lon") is not None
                    ]
                    if propias:
                        zonas_fila = propias
                        es_zona_propia = True
                    # firma_conocida POR FILA: si la propia predicción traía
                    # firmas matcheadas, un fallo es fallo de firma conocida.
                    fk_fila = fk_fila or bool(det.get("firma_matches"))
                except (json.JSONDecodeError, TypeError):
                    pass
                matches = self._eventos_en_ventana(
                    eventos, ts, ventana_h, zonas_fila, radio_deg
                )
                evento_ocurrido = bool(matches)
                mayor = max(matches, key=lambda m: m.get("magnitude") or 0.0) if matches else None
                parte = self._parte(bot, ts, ventana_h, fase, mayor, radio_deg)
                ambito = (
                    "nodos de la predicción" if es_zona_propia
                    else ("zonas monitoreadas" if zonas_fila else "global")
                )
                if matches:
                    mag_max = max(m.get("magnitude", 0.0) or 0.0 for m in matches)
                    # D2 (2026-11-12): la gravedad se mide desde el piso
                    # exigible 5.5 — perder un M5.6 pesa 1.1, no 2.1.
                    gravedad = 1.0 + max(0.0, mag_max - 5.5)
                    verdad = (
                        f"{len(matches)} eventos en ventana de {ventana_h}h "
                        f"(máx M{mag_max:.1f}, {ambito})"
                    )
                else:
                    gravedad = 1.0
                    verdad = f"sin eventos en ventana de {ventana_h}h ({ambito})"

            predijo_evento = pred.lower() in ALERT_SIGNALS
            if predijo_evento and evento_ocurrido:
                resultado, severidad = "ACIERTO", 0.0
            elif predijo_evento and not evento_ocurrido:
                resultado, severidad = "FALSO_POSITIVO", SEVERIDAD_FALSO_POSITIVO
            elif not predijo_evento and evento_ocurrido:
                resultado = "FALLO"
                base = (
                    SEVERIDAD_FALLO_FIRMA_CONOCIDA
                    if fk_fila
                    else SEVERIDAD_FALLO_BASE
                )
                reincid = self.reincidencia(bot)
                # base_geo: exponential punishment for falsos negativos —
                # severity grows with the SQUARE of the error gravity.
                severidad = (
                    base
                    * (max(1.0, gravedad) ** 2)
                    * (1.0 + 0.25 * reincid)
                    * multiplicador
                )
            else:
                resultado, severidad = "ACIERTO", 0.0  # calm predicted, calm held

            reincid_final = self.reincidencia(bot) + (1 if resultado == "FALLO" else 0)
            self._conn.execute(
                "UPDATE TBL_JUEZ_AUDITORIA SET resultado = ?, severidad = ?, "
                "verdad = ?, reincidencia = ?, resuelto_at = datetime('now') "
                "WHERE id = ?",
                (resultado, severidad, verdad, reincid_final, pid),
            )
            resueltos.append({
                "id": pid, "bot_name": bot, "prediccion": pred,
                "resultado": resultado, "severidad": severidad,
                # La gravedad VIAJA. Antes se tiraba aquí y `verificacion.py`
                # intentaba reconstruirla como sqrt(severidad/10), que solo
                # acierta si la reincidencia vale 1: con la racha o la firma
                # conocida de por medio salía topada en 3.0 casi siempre.
                "gravedad": float(max(1.0, gravedad)),
                # Qué fracción del premio o castigo le toca a ESTA fila.
                "parte": parte,
                # La verdad VIAJA también. Sin ella, la disciplina no puede
                # distinguir un acierto que costó algo (alarmó y ocurrió) de
                # uno que salió gratis (calló y hubo calma), y acababa
                # premiando a quien nunca se moja.
                "verdad": verdad,
            })
            if resultado == "FALLO":
                logger.warning(
                    f"JUEZ: FALLO de {bot} (severidad={severidad:.1f}, "
                    f"reincidencia={reincid_final}) — predijo '{pred}', "
                    f"ocurrió: {verdad}"
                )

        if resueltos:
            self._conn.commit()
        return resueltos

    def _parte(self, bot: str, ts: float, ventana_h: int, fase: Optional[str],
               evento: Optional[Dict[str, Any]], radio_deg: float) -> float:
        """1/N, con N = predicciones del bot que comparten este mismo hecho.

        Con ventanas de 72 h y una fila cada ~2 h, un solo sismo cae en unas 36
        filas: sin repartir, se castigaría 36 veces. Así un sismo cuesta a lo más
        UN castigo, proporcional a cuánto tiempo calló el bot, y tres días
        seguidos de falsa alarma cuestan UNA falsa alarma. Al resolver una fila
        ya existen todas las que cubrían su sismo, así que no hace falta estado.
        """
        if ventana_h <= 0:
            return 1.0
        ancho = ventana_h * 3600
        sql = ("FROM TBL_JUEZ_AUDITORIA WHERE bot_name = ? AND ventana_h = ? "
               "AND (? IS NULL OR fase = ?) AND timestamp ")
        base = (bot, ventana_h, fase, fase)
        if evento is None:
            antes = self._conn.execute(
                "SELECT COUNT(*) " + sql + "> ? AND timestamp <= ?",
                base + (ts - ancho, ts)).fetchone()[0]
            despues = self._conn.execute(
                "SELECT COUNT(*) " + sql + ">= ? AND timestamp < ?",
                base + (ts, ts + ancho)).fetchone()[0]
            return 1.0 / max(1, antes, despues)
        t = evento["epoch"]
        n = 0
        for (det,) in self._conn.execute(
                "SELECT detalles_json " + sql + ">= ? AND timestamp <= ?",
                base + (t - ancho, t)):
            try:
                nodos = json.loads(det or "{}").get("nodos") or []
            except (json.JSONDecodeError, TypeError):
                nodos = []
            zonas = [(x["lat"], x["lon"]) for x in nodos
                     if x.get("lat") is not None and x.get("lon") is not None]
            n += bool(self._eventos_en_ventana([evento], t, 0, zonas or None, radio_deg))
        return 1.0 / max(1, n)

    @staticmethod
    def _eventos_en_ventana(
        eventos: List[Dict[str, Any]],
        ts: float,
        ventana_h: int,
        zonas: Optional[Sequence[Tuple[float, float]]],
        radio_deg: float,
    ) -> List[Dict[str, Any]]:
        """Eventos dentro de la ventana temporal de UNA predicción y (si hay
        zonas) a <= radio_deg euclidiano en grados de alguna zona."""
        fin = ts + ventana_h * 3600
        matches = []
        for ev in eventos:
            epoch = ev.get("epoch")
            if epoch is None or not (ts <= epoch <= fin):
                continue
            if zonas:
                elat, elon = ev.get("lat"), ev.get("lon")
                if elat is None or elon is None:
                    continue
                cerca = any(
                    math.sqrt((elat - zlat) ** 2 + (elon - zlon) ** 2) <= radio_deg
                    for zlat, zlon in zonas
                )
                if not cerca:
                    continue
            matches.append(ev)
        return matches

    # ── Reportes ─────────────────────────────────────────────────

    def resumen_por_bot(self) -> Dict[str, Dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT bot_name, resultado, COUNT(*), COALESCE(SUM(severidad),0) "
            "FROM TBL_JUEZ_AUDITORIA WHERE resultado != 'PENDIENTE' "
            "GROUP BY bot_name, resultado"
        ).fetchall()

        resumen: Dict[str, Dict[str, Any]] = {}
        for bot, resultado, n, sev in rows:
            entry = resumen.setdefault(bot, {
                "ACIERTO": 0, "FALLO": 0, "FALSO_POSITIVO": 0,
                "severidad_total": 0.0,
            })
            entry[resultado] = n
            entry["severidad_total"] += sev

        for bot, entry in resumen.items():
            total = entry["ACIERTO"] + entry["FALLO"] + entry["FALSO_POSITIVO"]
            entry["asertividad"] = (
                round(entry["ACIERTO"] / total, 3) if total else 0.0
            )
        return resumen
