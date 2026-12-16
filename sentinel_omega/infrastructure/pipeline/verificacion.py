"""
Verificación del Juez — real vs predicción, cada 4 horas.

Cada ciclo del Padre (~2 h) registra predicciones; el Juez confronta las
pendientes cuya ventana ya expiró contra el catálogo real (USGS + futuros
multi-evento). Ventana por fila: 72 h desde el 2026-12-16 (las anteriores
conservan la suya, 2 h).

El ritmo se auto-impone: si la última resolución viva tiene menos de
RITMO_HORAS, la pasada se salta (salvo forzar=True). Los vigilantes llaman
cada 2 h y el Juez decide solo si le toca — así local y GitHub Actions
convergen al mismo ritmo sin coordinarse.

2026-09-30 (orden del operador): RITMO_HORAS pasa de 2 a 4, como siempre
dijeron AGENTS.md y los comentarios de rutinas_locales.sh / verificacion_juez.py
— pero ni el código (2 h) ni el caller (forzar=True, que pisaba el ritmo)
lo cumplían: la verificación corría forzada cada 2 h. forzar queda para
pruebas manuales.
"""

import logging
import sqlite3
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from sentinel_omega.infrastructure.api._redact import sin_credenciales

logger = logging.getLogger(__name__)

RITMO_HORAS = 4


def _ultima_resolucion_ts(conn: sqlite3.Connection) -> Optional[float]:
    fila = conn.execute(
        "SELECT MAX(resuelto_at) FROM TBL_JUEZ_AUDITORIA WHERE fase = 'viva'"
    ).fetchone()
    if not fila or not fila[0]:
        return None
    try:
        return datetime.strptime(fila[0], "%Y-%m-%d %H:%M:%S").replace(
            tzinfo=timezone.utc).timestamp()
    except ValueError:
        return None


def verificar_juez(
    conn: sqlite3.Connection,
    forzar: bool = False,
    tracker=None,
) -> Dict[str, Any]:
    """Pasa el Juez: resuelve pendientes vivas contra USGS (verdad por fila).

    forzar=True ignora el ritmo (prueba manual).
    tracker: AssertivityTracker opcional — se alimenta con los eventos para
    la ganancia de Molchan en vivo.
    """
    from sentinel_omega.core.juez.juez import Juez

    ahora = time.time()
    ultima = _ultima_resolucion_ts(conn)
    if not forzar and ultima and (ahora - ultima) < RITMO_HORAS * 3600:
        faltan = (RITMO_HORAS * 3600 - (ahora - ultima)) / 3600
        logger.info(
            f"Juez: última verificación hace <{RITMO_HORAS}h "
            f"(próxima en ~{faltan:.1f}h) — se respeta el ritmo"
        )
        return {"saltada": True}

    from sentinel_omega.infrastructure.api.usgs import fetch_earthquakes
    eq = fetch_earthquakes(min_magnitude=5.5, days=30)  # D2: piso de evento 5.5
    if eq is None:
        logger.warning("Juez: USGS sin respuesta — verificación pospuesta")
        return {"saltada": True, "motivo": "usgs_caido"}

    eventos: List[Dict[str, Any]] = []
    for _, ev in eq.iterrows():
        try:
            eventos.append({
                "epoch": ev["time"].timestamp(),
                "lat": ev["latitude"],
                "lon": ev["longitude"],
                "magnitude": ev["magnitude"],
            })
        except (KeyError, AttributeError, TypeError):
            continue

    zonas = [
        (z[0], z[1]) for z in conn.execute(
            "SELECT lat, lon FROM TBL_NODOS_TOPOLOGIA "
            "WHERE tipo = 'real' AND activo = 1").fetchall()
    ]

    juez = Juez(conn)
    resueltos = juez.evaluar_pendientes(
        evento_ocurrido=False,
        eventos=eventos,
        zonas=zonas or None,
        fase="viva",
    )

    try:
        from sentinel_omega.core.firmas.cimatica import retroetiquetar_patrones
        retroetiquetar_patrones(conn, eventos)
    except Exception as e:
        logger.warning(f"Retro-etiquetado cimático falló (non-blocking): {sin_credenciales(e)}")

    # «Por evento se integraría de igual forma su figura cimática»
    # (2026-10-25): las figuras que la víspera dejó etiquetadas cruzan a la
    # biblioteca con n_eventos+1 POR EVENTO, deduplicadas e idempotentes
    # (tbl_cimatica_bib_eventos guarda el epoch ya integrado — corridas
    # superpuestas del Juez no inflan el conteo).
    try:
        from sentinel_omega.core.firmas.biblioteca_cimatica import (
            integrar_evento_biblioteca,
        )
        integrar_evento_biblioteca(conn, eventos)
    except Exception as e:
        logger.warning(
            f"Integración por evento a la biblioteca falló (non-blocking): "
            f"{sin_credenciales(e)}"
        )

    # Schumann POR EVENTO (2026-10-26): a cada evento real M5.5+ se le
    # agrega SU Schumann — la lectura a su hora y el comportamiento de las
    # 24 h previas — para que el registro del evento lleve el dato y su
    # comportamiento. Idempotente por epoch.
    try:
        from sentinel_omega.core.schumann_vivo import enriquecer_eventos
        enriquecer_eventos(conn, eventos)
    except Exception as e:
        logger.warning(
            f"Schumann por evento falló (non-blocking): {sin_credenciales(e)}"
        )

    conteo: Dict[str, int] = {}
    for r in resueltos:
        conteo[r["resultado"]] = conteo.get(r["resultado"], 0) + 1
    viva = dict(conn.execute(
        "SELECT resultado, COUNT(*) FROM viva_real GROUP BY resultado"
    ).fetchall())
    logger.info(
        f"JUEZ verificó: {len(resueltos)} resueltas {conteo or ''} — "
        f"acumulado viva: {viva}"
    )

    if tracker is not None and eventos and tracker.prediction_count:
        try:
            tracker.ingest_events([
                {"latitude": e["lat"], "longitude": e["lon"],
                 "magnitude": e["magnitude"], "time": e["epoch"]}
                for e in eventos
            ])
            res_a, base_a = tracker.validate_with_baseline()
            logger.info(
                f"Molchan vivo: hit={res_a.hit_rate:.0%} "
                f"base={base_a.base_rate:.0%} ganancia={base_a.gain} — "
                f"{base_a.veredicto}"
            )
        except Exception as e:
            logger.warning(f"Molchan vivo falló (non-blocking): {sin_credenciales(e)}")

    castigos = []
    refuerzos = []
    silencios_acertados = 0
    try:
        from sentinel_omega.core.juez.juez import ALERT_SIGNALS
        from sentinel_omega.core.juez.pesos import castigar, reforzar
        for r in resueltos:
            bot = r["bot_name"]
            res = r["resultado"]
            sev = float(r.get("severidad") or 0)
            es_padre = bot in ("padre", "padre_geo")
            # Las ventanas de 72 h se enciman: cada fila paga o cobra solo su
            # parte, para que un sismo cuente una vez (Juez._parte).
            parte = float(r.get("parte", 1.0))
            if res == "FALLO":
                # La gravedad la calcula el Juez a partir de la magnitud del
                # evento (1 + M - 5.5, D2) y ahora VIAJA en el veredicto. Antes se
                # reconstruía como sqrt(severidad/10), que solo acierta si la
                # reincidencia vale 1: medido el 2026-09-25 salía topada en 3.0
                # el 78,6 % de las veces, o sea que perder un M5 castigaba igual
                # que perder un M7. El respaldo se mantiene para veredictos
                # viejos que no traen el campo.
                gravedad = r.get("gravedad")
                if gravedad is None:
                    gravedad = (sev / 10.0) ** 0.5 if sev else 1.0
                gravedad = max(1.0, min(3.0, float(gravedad)))
                nuevo = castigar(conn, bot, es_padre=es_padre, gravedad=gravedad * parte)
                castigos.append({"bot": bot, "peso": nuevo, "motivo": "FALLO"})
            elif res == "FALSO_POSITIVO":
                # P2-A (M3-M32, GO del Capitán 2026-12-04): un falso
                # positivo castiga la mitad que fallar un M5 (gravedad 0.5,
                # no 1.0). El clamp de castigar() se relajó a max(0.0, ...)
                # para que el 0.5 llegue entero; el FALLO sigue en [1.0, 3.0].
                nuevo = castigar(conn, bot, es_padre=es_padre, gravedad=0.5 * parte)
                castigos.append({"bot": bot, "peso": nuevo, "motivo": "FALSO_POSITIVO"})
            elif res == "ACIERTO":
                # NO todo acierto refuerza. Medido el 2026-09-25/26: el 98,9 %
                # de los aciertos son «dije calma y hubo calma», y con eso el
                # refuerzo borraba cualquier castigo en 5,9 h de mediana. Peor:
                # premiaba a quien no participa. Los tres bots que NUNCA
                # alarmaban (loki, delta, alfa2) perdieron los 37 eventos del
                # periodo y seguían en el techo 1.000, mientras alfa1 --- el de
                # mejor precisión por episodios (12,5 %) --- estaba en el suelo
                # por haberse mojado 669 veces.
                #
                # Ahora solo refuerza el acierto que COSTÓ algo: haber alarmado
                # y que el evento ocurriera. Acertar callando es lo esperable,
                # no un mérito.
                predijo = str(r.get("prediccion") or "").lower()
                verdad = str(r.get("verdad") or "")
                hubo_evento = bool(verdad) and not verdad.startswith("sin eventos")
                if predijo in ALERT_SIGNALS and hubo_evento:
                    nuevo = reforzar(conn, bot, parte=parte)
                    refuerzos.append({"bot": bot, "peso": nuevo})
                else:
                    silencios_acertados += 1
        if castigos or refuerzos:
            conn.commit()
            logger.info(
                "Juez disciplina: castigos=%d refuerzos=%d "
                "(silencios acertados que ya NO refuerzan: %d)",
                len(castigos), len(refuerzos), silencios_acertados,
            )
    except Exception as e:
        logger.warning(f"Disciplina post-Juez falló (non-blocking): {sin_credenciales(e)}")

    return {"saltada": False, "resueltas": len(resueltos),
            "conteo": conteo, "viva": viva,
            "castigos": castigos, "refuerzos": refuerzos}
