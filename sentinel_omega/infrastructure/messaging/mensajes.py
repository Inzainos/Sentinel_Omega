"""Los mensajes de Telegram que lee el Capitán (rediseño 2026-12-15).

Medido antes: ~85 notificaciones al día. Cada hora un texto técnico MÁS una foto
con lo mismo; a medianoche cuatro plantillas casi idénticas; «GRIETA» cada media
hora por el mismo episodio. Ahora:

* cada hora, UN mensaje corto (`texto_hora`);
* cada 6/12/24 h, UN corte con gráfica (`texto_corte`, `grafica_corte`), que
  sustituye al de esa hora;
* de inmediato, solo lo que cambia algo: color Aviso/Crítico (`aviso_color`),
  sismo M6+ (`avisos_sismos`) y las alertas del Centinela, una por episodio.

Lo ausente se dice ausente; un parecido nunca se presenta como pronóstico.
"""
from __future__ import annotations

import json
import logging
import math
import os
import sqlite3
import time
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

from sentinel_omega.core.sismicidad import filtro_validos
from sentinel_omega.infrastructure.messaging import lenguaje_claro as claro

logger = logging.getLogger(__name__)

TZ_MX = ZoneInfo("America/Mexico_City")
_MESES = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct",
          "nov", "dic")
EMOJI = {"VERDE": "🟢", "AZUL": "🔵", "AMARILLO": "🟡", "NARANJA": "🟠", "ROJO": "🔴"}
TITULO_CORTE = {6: "Corte de 6 horas", 12: "Corte de medio día", 24: "Resumen del día"}
NO_PRONOSTICO = "<i>Parecido con el pasado, no pronóstico.</i>"
#: Hueco entre ciclos que ya no cuenta como muro encendido sin interrupción.
HUECO_MAX_S = 900.0
MAG_AVISO = 6.0
RADIO_ZONA_KM = 500.0
ESTADO_AVISOS = "estado_avisos.json"
REPETIR_COLOR_S = 6 * 3600.0


# ── Piezas ───────────────────────────────────────────────────────────────────

def dia(ts: float) -> str:
    d = datetime.fromtimestamp(float(ts), TZ_MX)
    return f"{d.day} {_MESES[d.month - 1]}"


def dia_hora(ts: float) -> str:
    d = datetime.fromtimestamp(float(ts), TZ_MX)
    return f"{dia(ts)}, {d.hour}:{d.minute:02d}"


def hace(segundos: float) -> str:
    if segundos < 5400:
        return f"hace {max(1, round(segundos / 60))} min"
    if segundos < 129600:
        return f"hace {round(segundos / 3600)} h"
    return f"hace {round(segundos / 86400)} días"


def _duracion(h: float) -> str:
    return f"{max(1, round(h * 60))} min" if h < 1.5 else f"{h:.0f} h"


_RUMBOS = {"N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW",
           "WSW", "W", "WNW", "NW", "NNW"}


def lugar_txt(lugar: Any) -> str:
    """«3 km WNW of Nuing» → «3 km al ONO de Nuing» (el USGS viene en inglés)."""
    t = str(lugar or "").strip()
    p = t.split(" ", 4)
    if len(p) == 5 and p[0].isdigit() and p[1] == "km" and p[2] in _RUMBOS and p[3] == "of":
        t = f"{p[0]} km al {p[2].replace('W', 'O')} de {p[4]}"
    return t or "lugar sin nombre"


def _zona(sitio: Any) -> str:
    return str(sitio or "zona sin nombre").split(" (")[0]


def app_minima(snap: Dict[str, Any]) -> Dict[str, Any]:
    """El snapshot básico del digesto con la forma del de la mini app."""
    from sentinel_omega.core.precursor.semaforo import semaforo
    f = snap.get("fantasma")
    try:
        f = float(f) if f is not None else None
    except (TypeError, ValueError):
        f = None
    sem = semaforo(f, snap.get("muro_n"), snap.get("muro_breach"), None)
    sem["texto"] = claro.COLOR_TXT.get(sem["color"])
    return {"semaforo": sem, "ciclo": {"fantasma": f, "nivel_riesgo": snap.get("nivel")},
            "telemetria": snap.get("telemetry") or {}, "senales": None, "bots": None}


def encabezado(app: Dict[str, Any]) -> str:
    s = app.get("semaforo") or {}
    if s.get("color") is None:
        return "⚪ <b>Sin lectura</b>"
    muros = ("muros sin lectura" if s.get("muros") is None
             else f"muros {s['muros']} de {s['total_muros']}")
    return f"{EMOJI[s['color']]} <b>{s.get('texto') or s['color']}</b> · {muros}"


def linea_padre_indice(app: Dict[str, Any]) -> str:
    partes = []
    padre = next((b for b in app.get("bots") or [] if b.get("bot") == "padre"), None)
    if padre and padre.get("senal_txt"):
        c = padre.get("confianza")
        partes.append(f"El Padre dice «{padre['senal_txt']}»"
                      + (f" ({float(c) * 100:.0f} %)" if c is not None else ""))
    ciclo = app.get("ciclo") or {}
    if ciclo.get("fantasma") is None:
        partes.append("Índice sin lectura")
    else:
        banda = claro.NIVEL_TXT.get(str(ciclo.get("nivel_riesgo") or "").upper())
        partes.append(f"Índice {float(ciclo['fantasma']):.1f}"
                      + (f", {banda}" if banda else ""))
    return ". ".join(partes) + "."


def lineas_senales(app: Dict[str, Any], maximo: int = 3) -> List[str]:
    """Una línea por zona: primero lo exigible (M5.5+), luego lo más parecido."""
    senales = app.get("senales")
    if senales is None:
        return []
    if not senales:
        return ["Ninguna zona se parece ahora a lo que hubo antes de otros eventos."]
    orden = sorted(senales, key=lambda s: (not s.get("exigible"), -(s.get("similitud") or 0)))
    zonas: Dict[Any, Dict[str, Any]] = {}
    for s in orden:
        zonas.setdefault(s.get("id_nodo") or s.get("sitio"), s)
    out = []
    for s in list(zonas.values())[:maximo]:
        txt = f"• {escape(_zona(s.get('sitio')))}: {escape(str(s.get('evento_txt') or s.get('evento') or 'evento sin clase'))}"
        rest = s.get("lag_restante_h")
        if rest is not None and rest > 0:
            txt += f", hacia el {dia(float(app.get('ts') or time.time()) + rest * 3600)}"
        if s.get("similitud") is not None:
            txt += f" · parecido {float(s['similitud']) * 100:.0f} %"
        out.append(txt)
    if len(zonas) > maximo:
        n = len(zonas) - maximo
        out.append(f"• y {n} zona{'s' if n > 1 else ''} más en el panel")
    return out


def _que_se_juzgo(a: Dict[str, Any]) -> str:
    """«264 veredictos (33 ventanas × 8 bots)»: el total junta a todos los bots."""
    n = a["juzgadas"]
    vb, vp = a.get("bots_juzgados"), a.get("ventanas_padre")
    if vb and vp:
        return f"{n} veredictos ({vp} ventanas del Padre, {vb} bots)"
    return f"{n} veredictos de los bots"


def linea_confianza(app: Dict[str, Any]) -> Optional[str]:
    """La ganancia manda; la asertividad nunca va sola."""
    a = app.get("auditoria") or {}
    if not a.get("juzgadas"):
        return None
    g = a.get("ganancia")
    if g is None:
        return (f"Confiabilidad sin medir: {_que_se_juzgo(a)}, "
                f"{a.get('con_evento')} con evento real.")
    return (f"Confiabilidad: {g:.2f}× contra avisar al azar"
            + (" (no le gana al azar)" if g <= 1 else "")
            + f", con {_que_se_juzgo(a)}.")


# ── Qué pasó en una ventana ──────────────────────────────────────────────────

def tramos_muros(conn: sqlite3.Connection, desde: float, hasta: float) -> Dict[str, Dict[str, Any]]:
    """Por muro: tramos encendido, horas, causas y si sigue encendido."""
    from sentinel_omega.core.precursor.muro_cinco_eventos import (
        WALL_ATMOSFERICO, WALL_GEOFISICO, WALL_MEMBERS, WALL_OCEANICO, WALL_SOLAR)
    miembros = dict(zip(claro.MUROS, (WALL_GEOFISICO, WALL_ATMOSFERICO, WALL_OCEANICO, WALL_SOLAR)))
    filas = conn.execute(
        f"SELECT timestamp, active_types_json, {', '.join(claro.MUROS)} "
        "FROM TBL_MURO_EVENTOS WHERE timestamp >= ? AND timestamp <= ? ORDER BY timestamp",
        (desde, hasta)).fetchall()
    out: Dict[str, Dict[str, Any]] = {}
    for i, (col, (nombre, _)) in enumerate(claro.MUROS.items()):
        tramos: List[List[float]] = []
        causas: List[str] = []
        propios = {t.value for t in WALL_MEMBERS[miembros[col]]}
        for k, f in enumerate(filas):
            if not f[2 + i]:
                continue
            # Encendido desde esta lectura hasta la siguiente.
            fin = filas[k + 1][0] if k + 1 < len(filas) else f[0]
            fin = min(fin, f[0] + HUECO_MAX_S)
            if tramos and f[0] - tramos[-1][1] < 1.0:
                tramos[-1][1] = fin
            else:
                tramos.append([f[0], fin])
            for t in json.loads(f[1] or "[]"):
                txt = claro.precursor_txt(t)
                if t in propios and txt not in causas:
                    causas.append(txt)
        out[nombre] = {"tramos": tramos, "causas": causas,
                       "horas": sum(b - a for a, b in tramos) / 3600.0,
                       "activo": bool(filas and filas[-1][2 + i])}
    return out


def lineas_muros(tramos: Dict[str, Dict[str, Any]]) -> List[str]:
    out = []
    for nombre, t in tramos.items():
        if not t["tramos"]:
            continue
        causa = f" por {' y '.join(t['causas'])}" if t["causas"] else ""
        estado = "sigue activo" if t["activo"] else "ya se apagó"
        out.append(f"• Muro {nombre}{causa}: {_duracion(t['horas'])}, {estado}")
    return out


def sismos_llegados(conn: sqlite3.Connection, desde: float, hasta: float,
                    mag: float) -> List[Dict[str, Any]]:
    """Sismos REGISTRADOS en la ventana (no los ocurridos: el catálogo llega
    tarde y por hora de origen se perderían). Sin repetir el de otra red."""
    filas = conn.execute(
        "SELECT event_id, timestamp, lat, lon, depth_km, magnitude, region "
        "FROM TBL_HISTORICO_SISMICO WHERE magnitude >= ? AND timestamp >= ? "
        "AND created_at > ? AND created_at <= ? "
        f"AND {filtro_validos(conn, tabla='TBL_HISTORICO_SISMICO')} "
        "ORDER BY magnitude DESC",
        (mag, desde - 86400.0, _utc(desde), _utc(hasta))).fetchall()
    out: List[Dict[str, Any]] = []
    for f in filas:
        if any(abs(f[1] - o["ts"]) < 90 and _km(f[2], f[3], o["lat"], o["lon"]) < 200 for o in out):
            continue
        out.append(dict(zip(("id", "ts", "lat", "lon", "prof", "mag", "lugar"), f)))
    return out


def _utc(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _km(la1: float, lo1: float, la2: float, lo2: float) -> float:
    a1, o1, a2, o2 = map(math.radians, (la1, lo1, la2, lo2))
    h = math.sin((a2 - a1) / 2) ** 2 + math.cos(a1) * math.cos(a2) * math.sin((o2 - o1) / 2) ** 2
    return 2 * 6371.0 * math.asin(min(1.0, math.sqrt(h)))


def serie_indice(conn: sqlite3.Connection, desde: float, hasta: float) -> List[Tuple[float, float]]:
    return [(r[0], r[1]) for r in conn.execute(
        "SELECT timestamp, fantasma FROM TBL_CICLOS WHERE timestamp >= ? AND timestamp <= ? "
        "AND fantasma IS NOT NULL ORDER BY timestamp", (desde, hasta))]


def novedades_hora(conn: sqlite3.Connection, desde: float, hasta: float) -> List[str]:
    out = lineas_muros(tramos_muros(conn, desde, hasta))
    for s in sismos_llegados(conn, desde, hasta, 5.0)[:3]:
        out.append(f"• Sismo M{s['mag']:.1f}: {escape(lugar_txt(s['lugar']))}, {hace(hasta - s['ts'])}")
    return out


_SIGUE = {"GRIETA": "Sigue la grieta magnética", "TORMENTA": "Sigue el viento solar de tormenta",
          "CRITICO": "El índice sigue alto"}


def resumen_avisos(avisos: Sequence[Tuple[str, Dict[str, Any], str]],
                   ya_dicho: str = "") -> List[str]:
    """Lo que quedó en espera, en una línea por cosa: (tipo, extra, asunto).

    Lo que el mensaje ya dice por otro lado (índice, consenso del Padre, los
    precursores que encendieron un muro) no se repite.
    """
    out: List[str] = []
    nuevos, repetidos = set(), set()
    for i, (tipo, extra, asunto) in enumerate(avisos):
        t = (tipo or "").upper()
        txt = None
        if t.startswith("CIMATICA"):
            es_nuevo = extra.get("es_nuevo") is True or t.endswith("NUEVO")
            (nuevos if es_nuevo else repetidos).add(extra.get("patron_id") or f"#{i}")
        elif t in _SIGUE:
            txt = _SIGUE[t]
        elif t.startswith("FULGURACION_"):
            txt = f"Fulguración solar clase {t[-1]} en las últimas 24 h"
        elif t.startswith("PRECURSOR_"):
            txt = (claro.precursor_txt(extra["tipo"]) if extra.get("tipo")
                   else asunto.replace("[SENTINEL] PRECURSOR ", "").split(" — ")[0])
            if txt and txt.lower() in ya_dicho.lower():
                txt = None
            elif txt:
                txt = f"Señal: {txt}"
        elif t.startswith(("ADVERTENCIA", "CONSENS", "OMEGA_DUAL", "HEARTBEAT", "ONLINE",
                           "RISK_ELEVATED", "MURO_BREACH", "RESUMEN")):
            continue
        else:
            txt = asunto.replace("[SENTINEL]", "").strip() or t
        if txt and txt not in out:
            out.append(txt)
    if nuevos:
        n = len(nuevos)
        out.append(f"{n} combinaci{'ones' if n > 1 else 'ón'} de mediciones que Sentinel no había visto")
    if repetidos:
        n = len(repetidos)
        out.append(f"{n} patr{'ones' if n > 1 else 'ón'} que ya se repiti{'eron' if n > 1 else 'ó'} 3 veces")
    return out


# ── Mensaje de cada hora ─────────────────────────────────────────────────────

def texto_hora(app: Dict[str, Any], novedades: Optional[Sequence[str]], *,
               ahora: float, avisos: Sequence[str] = (), tormenta: str = "",
               detenido: str = "", url: str = "") -> str:
    """`novedades=None` = no se pudieron leer; `[]` = no hubo."""
    L = [encabezado(app), f"<i>{dia_hora(ahora)}</i>"]
    if detenido:
        L += ["", detenido]
    if tormenta:
        L += ["", tormenta]
    L += ["", linea_padre_indice(app), "", "<b>Desde el último reporte</b>"]
    if novedades is None:
        L.append("No se pudieron leer los muros ni los sismos.")
    L += list(novedades or [])
    L += [f"• {escape(a)}" for a in avisos]
    if novedades is not None and not novedades and not avisos:
        L.append("Sin cambios.")
    sen = lineas_senales(app)
    if sen:
        L += ["", "<b>Zonas con parecido</b>", *sen]
    conf = linea_confianza(app)
    if conf:
        L += ["", conf]
    L.append(NO_PRONOSTICO)
    return "\n".join(L) + pie_panel(url)


# ── Corte de 6 / 12 / 24 h ───────────────────────────────────────────────────

def _cambios_senales(antes: Optional[Dict[str, Any]], app: Dict[str, Any]) -> List[str]:
    if antes is None or app.get("senales") is None:
        return ["• Zonas: sin corte anterior con qué comparar"]
    def mapa(s):                # por zona: lo exigible (M5.5+) primero
        m: Dict[str, Any] = {}
        for x in sorted(s.get("senales") or [],
                        key=lambda x: not claro.evento_exigible(x.get("evento"))):
            m.setdefault(_zona(x.get("sitio")), x)
        return m

    def nombres(claves, m):
        vistos = [f"{z} ({claro.evento_txt(m[z].get('evento')) or 'evento sin clase'})"
                  for z in claves]
        extra = f" y {len(vistos) - 3} más" if len(vistos) > 3 else ""
        return escape(", ".join(vistos[:3]) + extra)
    a, b = mapa(antes), mapa(app)
    out = []
    if b.keys() - a.keys():
        out.append("• Zonas nuevas: " + nombres([k for k in b if k not in a], b))
    if a.keys() - b.keys():
        out.append("• Ya no se parecen: " + nombres([k for k in a if k not in b], a))
    return out or ["• Las mismas zonas que antes"]


def texto_corte(horas: int, conn: sqlite3.Connection, app: Dict[str, Any],
                antes: Optional[Dict[str, Any]], *, ahora: float, url: str = "") -> str:
    desde = ahora - horas * 3600.0
    L = [f"📊 <b>{TITULO_CORTE.get(horas, f'Corte de {horas} horas')}</b>",
         f"<i>{dia_hora(desde)} → {dia_hora(ahora)}</i>", "", encabezado(app),
         linea_padre_indice(app), "", "<b>Qué cambió</b>"]
    serie = serie_indice(conn, desde, ahora)
    if len(serie) < 2:
        L.append("• Índice: sin lecturas suficientes en el tramo")
    else:
        v = [x[1] for x in serie]
        dif = v[-1] - v[0]
        mov = "estable" if abs(dif) < 0.5 else "subió" if dif > 0 else "bajó"
        L.append(f"• Índice: de {v[0]:.1f} a {v[-1]:.1f} ({mov}), máximo {max(v):.1f}")
        hueco = horas - sum(min(b[0] - a[0], HUECO_MAX_S) for a, b in zip(serie, serie[1:])) / 3600.0
        if hueco > 1.0:
            L.append(f"• Sentinel estuvo sin medir unas {hueco:.0f} h de este tramo")
    L += lineas_muros(tramos_muros(conn, desde, ahora)) or ["• Muros: ninguno se activó"]
    L += _cambios_senales(antes, app)
    fuertes = sismos_llegados(conn, desde, ahora, 5.5)
    if fuertes:
        L += [f"• Sismo M{s['mag']:.1f}: {escape(lugar_txt(s['lugar']))}" for s in fuertes[:3]]
    else:
        L.append("• Sin sismos de M5.5 o más")
    r = dict(conn.execute(
        "SELECT resultado, COUNT(*) FROM viva_real WHERE COALESCE(en_vivo,1)=1 "
        "AND resultado != 'PENDIENTE' AND resuelto_at > ? AND resuelto_at <= ? GROUP BY resultado",
        (_utc(desde), _utc(ahora))).fetchall())
    if r:
        L.append(f"• El Juez calificó {sum(r.values())}: {r.get('ACIERTO', 0)} bien, "
                 f"{r.get('FALSO_POSITIVO', 0)} falsas alarmas, {r.get('FALLO', 0)} sin avisar")
    conf = linea_confianza(app)
    if conf:
        L += ["", conf]
    L.append(NO_PRONOSTICO)
    return "\n".join(L) + pie_panel(url)


def grafica_corte(conn: sqlite3.Connection, desde: float, hasta: float, ruta: Path) -> Path:
    """Índice arriba, los cuatro muros abajo y los sismos M5.5+ como marcas."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.dates as mdates
    from matplotlib.figure import Figure
    from sentinel_omega.core.precursor.risk_calculator import RISK_THRESHOLDS

    fondo, tinta, tenue, activo = "#0d1117", "#e6e9f0", "#8b93a7", "#d9a441"
    f = lambda t: mdates.date2num(datetime.fromtimestamp(t, TZ_MX))  # noqa: E731
    fig = Figure(figsize=(8, 5), dpi=150, facecolor=fondo)
    a, b = fig.subplots(2, 1, sharex=True, gridspec_kw={"height_ratios": [3, 2], "hspace": 0.28})
    for ax in (a, b):
        ax.set_facecolor(fondo)
        ax.tick_params(colors=tenue, labelsize=11, length=0)
        for s in ax.spines.values():
            s.set_visible(False)
    serie = serie_indice(conn, desde, hasta)
    xs, ys = [], []
    for i, (t, v) in enumerate(serie):
        if i and t - serie[i - 1][0] > 2 * HUECO_MAX_S:   # sin medir: se corta la línea
            xs.append(f(t)); ys.append(float("nan"))
        xs.append(f(t)); ys.append(v)
    med = RISK_THRESHOLDS["MODERATE"]
    tope = max([med] + [v for _, v in serie]) * 1.3
    a.plot(xs, ys, color=tinta, lw=2)
    a.axhline(med, color=tenue, lw=1, ls=(0, (4, 4)))
    a.set_title(f"- - mitad de la historia: {med:g}", color=tenue, fontsize=10, loc="right")
    a.set_ylim(0, tope)
    a.set_title("Índice Fantasma", color=tinta, fontsize=13, loc="left", fontweight="bold")
    for s in sismos_llegados(conn, desde, hasta, 5.5)[:5]:
        if s["ts"] >= desde:
            a.axvline(f(s["ts"]), color=tenue, lw=1)
            a.text(f(s["ts"]), tope * 0.97, f" M{s['mag']:.1f}", color=tinta, fontsize=11, va="top")
    nombres = [n for n, _ in claro.MUROS.values()]
    tr = tramos_muros(conn, desde, hasta)
    for i, n in enumerate(nombres):
        y = len(nombres) - 1 - i
        b.plot([f(desde), f(hasta)], [y, y], color="#262d3d", lw=9, solid_capstyle="butt")
        for x0, x1 in tr[n]["tramos"]:
            b.plot([f(x0), f(max(x1, x0 + 120))], [y, y], color=activo, lw=9, solid_capstyle="butt")
    b.set_yticks(range(len(nombres)), nombres[::-1])
    b.set_ylim(-0.6, len(nombres) - 0.4)
    b.set_xlim(f(desde), f(hasta))
    b.set_title("Muros (en color, el tiempo que estuvieron activos)", color=tinta,
                fontsize=13, loc="left", fontweight="bold")
    paso = {6: 1, 12: 2}.get(round((hasta - desde) / 3600.0), 4)
    b.xaxis.set_major_locator(mdates.HourLocator(byhour=range(0, 24, paso), tz=TZ_MX))
    b.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M", tz=TZ_MX))
    ruta.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(ruta, facecolor=fondo, bbox_inches="tight")
    return ruta


# ── Avisos inmediatos nuevos: color y sismos fuertes ─────────────────────────

def _leer_estado(ruta: Path) -> Optional[Dict[str, Any]]:
    try:
        return dict(json.loads(ruta.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return None
    except (OSError, ValueError, TypeError) as exc:
        logger.warning("estado de avisos ilegible (%s): se empieza de cero", exc)
        return None


def _guardar_estado(ruta: Path, d: Dict[str, Any]) -> None:
    tmp = ruta.with_suffix(".tmp")
    tmp.write_text(json.dumps(d), encoding="utf-8")
    os.replace(tmp, ruta)


def aviso_color(app: Dict[str, Any], estado: Dict[str, Any], ahora: float) -> Optional[str]:
    """Texto si el sistema SUBIÓ a Aviso o Crítico; ``None`` si no toca.

    El mismo color no se repite si se vio hace menos de 6 h: con 3 muros en el
    borde, el color parpadea de un ciclo a otro.
    """
    from sentinel_omega.core.precursor.semaforo import ORDEN
    color = (app.get("semaforo") or {}).get("color")
    if color not in ("NARANJA", "ROJO"):
        return None
    vistos = estado.setdefault("color", {})
    previo = [vistos.get(c, float("-inf")) for c in ORDEN[ORDEN.index(color):]]
    vistos[color] = ahora
    if ahora - max(previo) < REPETIR_COLOR_S:
        return None
    activos = [f"• {escape(m['nombre'])}: {escape(', '.join(m['causas']) or 'causa sin registrar')}"
               for m in (app.get("muros") or {}).get("lista") or [] if m["activo"]]
    return "\n".join([
        f"{encabezado(app)}", "", "El sistema subió de nivel. Muros activos:",
        *(activos or ["• sin detalle"]), "", linea_padre_indice(app), "",
        "<b>Zonas con parecido</b>", *(lineas_senales(app) or ["No se pudieron leer."]),
        NO_PRONOSTICO])


def zona_prevista(conn: sqlite3.Connection, sismo: Dict[str, Any],
                  previo: Optional[Dict[str, Any]]) -> str:
    """¿Sentinel traía esa zona ANTES del sismo? Contra el último corte previo."""
    if previo is None:
        return "No hay un corte anterior al sismo con qué comparar."
    coords = {r[0]: (r[1], r[2]) for r in conn.execute(
        "SELECT node_id, lat, lon FROM TBL_NODOS_TOPOLOGIA WHERE lat IS NOT NULL")}
    cerca = []
    for s in previo.get("senales") or []:
        if s.get("id_nodo") in coords:
            cerca.append((_km(sismo["lat"], sismo["lon"], *coords[s["id_nodo"]]), s))
    cerca.sort(key=lambda x: x[0])
    if not cerca:
        return "Sentinel no traía ninguna zona señalada."
    km, s = cerca[0]
    que = f"{_zona(s.get('sitio'))}, a {km:,.0f} km, por {claro.evento_txt(s.get('evento')) or 'evento sin clase'}"
    if km <= RADIO_ZONA_KM:
        return f"Sentinel sí traía la zona: {escape(que)}."
    return f"Sentinel no traía esa zona. La señalada más cercana: {escape(que)}."


def avisos_sismos(conn: sqlite3.Connection, estado: Dict[str, Any], ahora: float,
                  leer_previo) -> List[str]:
    """Un aviso por cada M6+ recién registrado. La primera vez solo marca."""
    desde = estado.get("sismos_hasta")
    estado["sismos_hasta"] = ahora
    if desde is None:
        return []
    ya = [v for v in estado.get("sismos_avisados", []) if ahora - v[0] < 3 * 86400]
    out = []
    for s in sismos_llegados(conn, max(float(desde), ahora - 86400), ahora, MAG_AVISO):
        if any(abs(s["ts"] - t) < 90 and _km(s["lat"], s["lon"], la, lo) < 200 for t, la, lo in ya):
            continue                      # el mismo sismo, por otra red
        ya.append([s["ts"], s["lat"], s["lon"]])
        prof = f", a {s['prof']:.0f} km de profundidad" if s["prof"] is not None else ""
        out.append("\n".join([
            f"🌍 <b>Sismo M{s['mag']:.1f}</b>",
            f"{escape(lugar_txt(s['lugar']))}",
            f"{hace(ahora - s['ts'])}{prof}", "",
            zona_prevista(conn, s, leer_previo(s["ts"]))]))
    estado["sismos_avisados"] = ya
    return out


def pie_panel(url: str) -> str:
    """Enlace dentro del texto: la cola de envío no conserva los botones."""
    if not url.lower().startswith("https://"):
        return ""
    return f'\n\n<a href="{escape(url, quote=True)}">Abrir el panel</a>'


def revisar_avisos(conn: sqlite3.Connection, db_path: str, app: Dict[str, Any],
                   leer_previo, enviar, ahora: Optional[float] = None) -> int:
    """Lo llama el launcher cada ciclo. Devuelve cuántos avisos salieron."""
    ahora = time.time() if ahora is None else ahora
    ruta = Path(db_path).parent / ESTADO_AVISOS
    estado = _leer_estado(ruta) or {}
    n = 0

    def _color(e):
        t = aviso_color(app, e, ahora)
        return [t] if t else []

    for tipo, calcular in (("SISMO_FUERTE", lambda e: avisos_sismos(conn, e, ahora, leer_previo)),
                           ("COLOR_ALTO", _color)):
        prueba = json.loads(json.dumps(estado))
        try:
            enviados = [enviar(t, alert_type=tipo) for t in calcular(prueba)]
        except Exception as exc:  # noqa: BLE001 — un aviso roto no calla al otro
            logger.error("AVISO %s falló: %s", tipo, exc)
            continue
        if all(enviados):            # si no salió, se reintenta el siguiente ciclo
            estado = prueba
            n += len(enviados)
        else:
            logger.error("AVISO %s no se pudo encolar; se reintenta", tipo)
    _guardar_estado(ruta, estado)
    return n


# ── Episodios del Centinela ──────────────────────────────────────────────────

#: Cuánto debe empeorar un episodio abierto para volver a avisar.
PASO_EPISODIO = {"GRIETA": 3.0, "TORMENTA": 100.0, "CRITICO": 20.0}
FIN_EPISODIO_S = 3 * 3600.0
FIN_FULGURACION_S = 25 * 3600.0     # su valor es el máximo de 24 h


def toca_avisar(estado: Dict[str, Any], tipo: str, valor: float, ahora: float) -> bool:
    """Un aviso por episodio; otro solo si empeora un paso completo.

    «GRIETA» salía cada media hora mientras Bz seguía abajo, y una fulguración M
    lo haría 24 h seguidas porque se lee el máximo del día.
    """
    ep = estado.get(tipo)
    fin = FIN_FULGURACION_S if tipo.startswith("FULGURACION") else FIN_EPISODIO_S
    if ep is None or ahora - ep["visto"] > fin:
        estado[tipo] = {"visto": ahora, "avisado": valor}
        return True
    ep["visto"] = ahora
    peor = (valor >= 2.0 * ep["avisado"] if tipo.startswith("FULGURACION")
            else valor >= ep["avisado"] + PASO_EPISODIO[tipo])
    if peor:
        ep["avisado"] = valor
    return peor
