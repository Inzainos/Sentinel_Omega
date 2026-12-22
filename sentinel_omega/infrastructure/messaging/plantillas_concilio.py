"""Plantillas cascada del Concilio (pedido del operador, 2026-10-20).

Cuatro plantillas con la MISMA dinámica de agregación que los reportes del
sistema, pero en ventanas de horas y para el teléfono:

- **P2H** (cada 3 h): el ESTADO de la Tierra — solo lo que la API ve AHORA.
  Fantasma, muro, telemetría, GOES, térmico, precursores activos con su
  sitio (nombre → nodo → coords) y su lag RESTÁNDOSE. Es el snapshot.
- **P6H** (cada 6 h): el COMPORTAMIENTO — junta las dos P2H anteriores más
  la del momento: hacia dónde va el fantasma, qué señales entraron o
  salieron, tendencias. El reporte detallado.
- **P12H** (cada 12 h): el COMPARATIVO de medio día — contra la P6H
  anterior.
- **P24H** (cada 24 h): el comparativo del día.

Mecánica de la cascada: cada P2H persiste su SNAPSHOT en JSON
(`estado/plantillas/`); las mayores leen los snapshot de las menores y
comparan. La marca de cadencia vive en `data/estado_plantillas.json`
(mismo patrón que el digesto: sobrevive procesos, una sola fuente de
verdad). El texto sale por la cola de Telegram (el canal del Concilio)
y el JSON queda para que el Concilio lo lea en su próxima sesión.
"""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from sentinel_omega.core.nodos import (
    formato_lag,
    lag_restante_h,
    sitio_nodo_desde_fila,
)

from sentinel_omega.core.sismicidad import filtro_validos
from sentinel_omega.infrastructure.messaging import lenguaje_claro as claro

logger = logging.getLogger(__name__)

DIR_PLANTILLAS = Path(
    "/home/deamon/Sentinel_Omega/estado/plantillas"
)
ESTADO_FILE = "estado_plantillas.json"


# ── Cadencia ────────────────────────────────────────────────────────────────

def _cargar_estado(db_path: str) -> Dict[str, float]:
    ruta = Path(db_path).parent / ESTADO_FILE
    try:
        return json.loads(ruta.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _guardar_estado(db_path: str, estado: Dict[str, float]) -> None:
    ruta = Path(db_path).parent / ESTADO_FILE
    try:
        ruta.parent.mkdir(parents=True, exist_ok=True)
        tmp = ruta.with_suffix(".tmp")
        tmp.write_text(json.dumps(estado), encoding="utf-8")
        os.replace(tmp, ruta)
    except OSError as exc:
        logger.warning("plantillas: no se pudo guardar la marca: %s", exc)


def debidas(ahora_ts: Optional[float] = None, db_path: str = "") -> List[str]:
    """Qué plantillas tocan AHORA (['p2h'], ['p2h','p6h'], ...).

    La cadencia vive en la HORA LOCAL del sistema (el operador lee su
    teléfono en MX): P2H en horas múltiplo de 3, P6H de 6, P12H de 12,
    P24H a medianoche. La marca en disco evita dobles corridas del mismo
    tramo horario.
    """
    ahora = datetime.fromtimestamp(ahora_ts or time.time(),
                                  tz=timezone.utc)
    # hora local MX (UTC-6, sin DST) para que los cortes coincidan con lo
    # que el operador espera ver en su teléfono.
    hora_local = (ahora.hour - 6) % 24
    estado = _cargar_estado(db_path)
    tramo = int(time.time() // 3600)  # tramo horario único
    debidas: List[str] = []
    tipos_hora = [("p2h", 3), ("p6h", 6), ("p12h", 12), ("p24h", 24)]
    for tipo, cada in tipos_hora:
        toca = (hora_local % cada == 0) if tipo != "p24h" else (hora_local == 0)
        if toca and estado.get(tipo, 0) != tramo:
            debidas.append(tipo)
    return debidas


#: Corte que se MANDA → horas que resume. La P2H ya no se manda (2026-12-15):
#: se guarda como eslabón y el reporte horario cubre esas horas.
CORTES = {"p6h": 6, "p12h": 12, "p24h": 24}


def corte_debido(db_path: str, ahora_ts: Optional[float] = None) -> Optional[str]:
    """El corte más largo que toca ahora, o ``None``."""
    tocan = [t for t in debidas(ahora_ts, db_path) if t in CORTES]
    return max(tocan, key=CORTES.__getitem__) if tocan else None


def marcar(db_path: str, tipo: str) -> None:
    estado = _cargar_estado(db_path)
    estado[tipo] = int(time.time() // 3600)
    _guardar_estado(db_path, estado)


# ── Snapshot (la P2H es su versión serializable) ─────────────────────────────

def _fila(r, *campos):
    d = dict(r) if r is not None else {}
    return {c: d.get(c) for c in campos}


def snapshot_2h(conn: sqlite3.Connection) -> Dict[str, Any]:
    """El estado de la Tierra AHORA — la base de toda la cascada."""
    conn.row_factory = sqlite3.Row
    ahora = time.time()
    snap: Dict[str, Any] = {"ts": ahora}

    ciclo = conn.execute(
        "SELECT timestamp, geo_signal, geo_confidence, fantasma, nivel_riesgo, "
        "precursors_count, precursor_types, muro_walls_active, muro_breach "
        "FROM TBL_CICLOS ORDER BY id DESC LIMIT 1"
    ).fetchone()
    snap["ciclo"] = _fila(ciclo, "timestamp", "geo_signal", "geo_confidence",
                          "fantasma", "nivel_riesgo", "precursors_count",
                          "precursor_types", "muro_walls_active", "muro_breach")

    tele = conn.execute(
        "SELECT bz_nT, viento_km_s, kp, presion_hpa, schumann_activity "
        "FROM TBL_PRECURSORES_COSMICOS ORDER BY timestamp DESC LIMIT 1"
    ).fetchone()
    snap["telemetria"] = _fila(tele, "bz_nT", "viento_km_s", "kp",
                              "presion_hpa", "schumann_activity")

    try:
        row = conn.execute(
            "SELECT MAX(flux_max) FROM tbl_xray_vivo "
            "WHERE banda='0.1-0.8nm' "
            "AND timestamp_blk >= datetime('now','-24 hours')"
        ).fetchone()
        fx = float(row[0]) if row and row[0] is not None else None
        snap["goes_flux_max_24h"] = fx
        snap["goes_clase"] = ("X" if fx and fx >= 1e-4 else
                              "M" if fx and fx >= 1e-5 else
                              "C" if fx and fx >= 1e-6 else None)
    except sqlite3.Error:
        snap["goes_clase"] = None
        snap["goes_flux_max_24h"] = None

    # Cimática espectral (tela SNT sobre firmas, audit 2026-10-21): el
    # tono de la ventana viva. Entra como EVIDENCIA — lee el RÉGIMEN de
    # clima espacial, no la familia del evento (la víspera sísmica es
    # climáticamente indistinguible del fondo quieto: holdout temporal
    # sismico 25%, volcanico 63%). Sin centroides → None visible.
    try:
        from sentinel_omega.core.firmas.cimatica_espectral import tono_actual
        snap["tono"] = tono_actual(conn)
    except Exception as exc:  # noqa: BLE001 — la plantilla sale igual
        logger.warning("plantillas: tono cimático ilegible: %s", exc)
        snap["tono"] = None

    # Evidencia cimática del Padre (2026-10-26): qué vísperas históricas
    # empareja la figura viva (idéntica o similar). EVIDENCIA con etiqueta
    # honesta — la calibración (medir_cimatica_evidencia: 147 vísperas LOO
    # vs 44 calmas) midió que la calma empareja igual o MÁS (15,9% de las
    # calmas son idénticas a alguna víspera): contexto, nunca predicción.
    # La figura viva: el ÚLTIMO patrón cimático (su telemetría completa),
    # que el launcher refresca cada ciclo.
    try:
        from sentinel_omega.core.firmas.biblioteca_cimatica import (
            cimatica_evidencia,
        )
        fila = conn.execute(
            "SELECT telemetria_json FROM tbl_cimatica_patrones "
            "ORDER BY ultima_vez DESC LIMIT 1"
        ).fetchone()
        feats = json.loads(fila[0]) if fila and fila[0] else {}
        snap["cimatica_evidencia"] = (
            cimatica_evidencia(conn, feats) if feats else None
        )
    except Exception as exc:  # noqa: BLE001 — la plantilla sale igual
        logger.warning("plantillas: evidencia cimática ilegible: %s", exc)
        snap["cimatica_evidencia"] = None

    try:
        row = conn.execute(
            "SELECT COUNT(*), MAX(thermal_anomalies) FROM tbl_cobertura_satelital "
            "WHERE timestamp_blk=(SELECT MAX(timestamp_blk) FROM tbl_cobertura_satelital) "
            "AND thermal_anomalies>0"
        ).fetchone()
        snap["termico"] = {"zonas": int(row[0]), "max": int(row[1] or 0)} \
            if row else {"zonas": 0, "max": 0}
    except sqlite3.Error:
        snap["termico"] = None

    # Firma matches del último registro del padre → señales VIVAS con countdown
    señales: List[Dict[str, Any]] = []
    try:
        reg = conn.execute(
            "SELECT timestamp, detalles_json FROM TBL_JUEZ_AUDITORIA "
            "WHERE bot_name='padre' AND detalles_json LIKE '%firma_matches%' "
            "ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if reg:
            det = json.loads(reg["detalles_json"] or "{}")
            for m in det.get("firma_matches", [])[:6]:
                vh = m.get("ventana_tipica_h")
                rest, ancla = lag_restante_h(
                    conn, ventana_tipica_h=vh, ahora_ts=ahora,
                    id_nodo=m.get("id_nodo"),
                    event_class=str(m.get("event_class") or ""),
                    timestamp_actual=reg["timestamp"],
                )
                señales.append({
                    "sitio": sitio_nodo_desde_fila(conn, m.get("id_nodo")),
                    "id_nodo": m.get("id_nodo"),
                    "evento": m.get("event_class"),
                    "evento_txt": claro.evento_txt(m.get("event_class")),
                    "exigible": claro.evento_exigible(m.get("event_class")),
                    # Con cuántos casos se midió ese lag: 14 días sobre 3
                    # casos no se lee igual que sobre 300.
                    "lag_n": m.get("lag_n"),
                    "similitud": m.get("similitud"),
                    "recurrencia": m.get("recurrencia"),
                    "lag_inicial_h": vh,
                    "lag_restante_h": round(rest, 1) if rest is not None else None,
                    "ancla_ts": ancla,
                })
    except Exception as exc:  # noqa: BLE001 — la plantilla sale igual
        logger.warning("plantillas: firma matches ilegibles: %s", exc)
    snap["senales"] = señales

    try:
        ml = conn.execute(
            "SELECT clases, detectado_en, fecha_inicio, fecha_fin "
            "FROM tbl_muro_lags_estado WHERE id=1 AND activo=1"
        ).fetchone()
        # dias_restantes NO es columna: se calcula en lectura igual que
        # /api/muro_lags (api.py). El SELECT original pedía una columna
        # inexistente y el except lo tragaba en silencio → None eterno.
        if ml:
            ml = dict(ml)
            try:
                hoy = datetime.now(timezone.utc).date()
                dini = datetime.strptime(ml["fecha_inicio"], "%Y-%m-%d").date()
                dfin = datetime.strptime(ml["fecha_fin"], "%Y-%m-%d").date()
                ml["dias_restantes"] = [
                    max(0, (dini - hoy).days), max(0, (dfin - hoy).days)
                ]
            except (KeyError, TypeError, ValueError):
                ml["dias_restantes"] = None
        snap["muro_lags"] = ml if ml else None
    except sqlite3.Error:
        snap["muro_lags"] = None

    return snap


# ── Render ───────────────────────────────────────────────────────────────────

def _f(v, dec=1):
    try:
        return f"{float(v):.{dec}f}"
    except (TypeError, ValueError):
        return "—"


def _render_p2h(snap: Dict[str, Any]) -> str:
    c = snap.get("ciclo") or {}
    t = snap.get("telemetria") or {}
    L = ["<b>🌱 ESTADO DE LA TIERRA — P2H</b>"]
    L.append(f"<i>{datetime.now(timezone.utc).strftime('%H:%M')} UTC</i>")
    L.append("")
    L.append(f"👻 Fantasma <code>{_f(c.get('fantasma'))}</code> · "
             f"{str(c.get('nivel_riesgo') or '—').upper()} · "
             f"muro <code>{c.get('muro_walls_active')}/4</code>"  # H-M3: 4 muros (D11)
             + (" 🚨 BREACH" if c.get("muro_breach") else ""))
    tel = []
    if t.get("bz_nT") is not None:
        tel.append(f"Bz {_f(t['bz_nT'])} nT")
    if t.get("viento_km_s") is not None:
        tel.append(f"viento {_f(t['viento_km_s'], 0)} km/s")
    if t.get("kp") is not None:
        tel.append(f"Kp {_f(t['kp'])}")
    if t.get("presion_hpa") is not None:
        tel.append(f"presión {_f(t['presion_hpa'], 0)} hPa")
    if tel:
        L.append("🛰 " + " · ".join(tel))
    if snap.get("goes_clase"):
        L.append(f"☀️ GOES clase <code>{snap['goes_clase']}</code> "
                 f"(máx 24 h: {snap.get('goes_flux_max_24h'):.1e} W/m²)"
                 if snap.get("goes_flux_max_24h") else
                 f"☀️ GOES clase <code>{snap['goes_clase']}</code>")
    term = snap.get("termico")
    if term and term.get("zonas"):
        L.append(f"🛰️ Térmico Alfa-2: {term['zonas']} zona(s) sin precedente (máx {term['max']})")
    tono = snap.get("tono")
    if tono:
        # El tono lee el RÉGIMEN de clima espacial (audit 2026-10-21):
        # las etiquetas son las vísperas del corpus, no una predicción
        # de familia — la víspera sísmica es indistinguible del fondo.
        dists = " · ".join(
            f"{f} {_f(d, 2)}" for f, d in sorted(
                ((f, d) for f, d in (tono.get("dist") or {}).items()
                 if d is not None), key=lambda kv: kv[1]))
        if dists:
            L.append(f"🎼 Cimática espectral: régimen <b>{tono.get('tono')}</b> "
                     f"({dists})")
    ev = snap.get("cimatica_evidencia")
    if ev and ev.get("mejor_sim"):
        # El filtro cimático del Padre: la figura viva contra la
        # biblioteca de vísperas. La etiqueta va PEGADA al número porque
        # la calibración mostró que la calma empareja igual — sin ella
        # esta línea se leería como predicción y no lo es.
        if ev.get("match_exacto"):
            L.append(f"⚛️ Figura del Padre: <b>IDÉNTICA</b> a la víspera de "
                     f"{ev['mejor_n_eventos']}×<b>{ev['mejor_clase']}</b> "
                     f"— contexto, no predicción")
        else:
            L.append(f"⚛️ Figura del Padre: similar {_f(ev['mejor_sim'], 2)} a "
                     f"víspera de <b>{ev['mejor_clase']}</b> "
                     f"(n={ev['mejor_n_eventos']}) — contexto, no predicción")
    L.append("")
    sen = snap.get("senales") or []
    if sen:
        L.append("<b>📡 Señales vivas (lag restándose):</b>")
        for s in sen:
            lag = formato_lag(s.get("lag_restante_h"))
            L.append(f"  · <b>{s['evento']}</b> — {s['sitio']}")
            L.append(f"      parecido {_f(s.get('similitud'), 2) if isinstance(s.get('similitud'), float) else '—'}"
                     f" · visto {s.get('recurrencia') or '—'}× · lag <code>{lag}</code>")
    else:
        L.append("📡 Sin señales de firma activas ahora.")
    ml = snap.get("muro_lags")
    if ml:
        dr = ml.get("dias_restantes")
        if isinstance(dr, (list, tuple)) and len(dr) == 2:
            L.append("")
            L.append(f"🕐 Convergencia: faltan ~{dr[0]}–{dr[1]} d "
                     f"({ml.get('fecha_inicio')} → {ml.get('fecha_fin')}) · "
                     f"{', '.join(json.loads(ml.get('clases') or '[]'))}")
    L.append("")
    L.append("<i>Snapshot P2H — la P6H lo junta con los anteriores.</i>")
    return "\n".join(L)


def _leer_snapshots(tipo: str, n: int) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    try:
        archivos = sorted(DIR_PLANTILLAS.glob(f"{tipo}_*.json"),
                          reverse=True)[:n]
        for a in archivos:
            try:
                out.append(json.loads(a.read_text(encoding="utf-8")))
            except Exception:
                continue
    except FileNotFoundError:
        pass
    return out


def _render_comparativo(titulo: str, emojí: str, previos: List[Dict],
                         actual: Dict) -> str:
    """La dinámica compartida de P6H/P12H/P24H: antes vs ahora, y hacia dónde."""
    L = [f"<b>{emojí} {titulo}</b>",
         f"<i>{datetime.now(timezone.utc).strftime('%H:%M')} UTC</i>", ""]

    def fant(s):
        c = s.get("ciclo") or {}
        try:
            return float(c.get("fantasma"))
        except (TypeError, ValueError):
            return None

    f_now = fant(actual)
    f_prev = [fant(p) for p in previos if fant(p) is not None]
    if f_now is not None and f_prev:
        delta = f_now - f_prev[0]
        flecha = "▲ sube" if delta > 0.5 else ("▼ baja" if delta < -0.5 else "＝ estable")
        serie = " · ".join(_f(v) for v in
                           [fant(p) for p in reversed(previos)] + [f_now]
                           if v is not None)
        L.append(f"👻 Fantasma: {serie} → <b>{flecha}</b> "
                 f"({delta:+.1f} en la ventana)")

    eventos_prev: set = set()
    for p in previos:
        for s in p.get("senales") or []:
            eventos_prev.add((s.get("id_nodo"), s.get("evento")))
    eventos_now = {(s.get("id_nodo"), s.get("evento"))
                   for s in actual.get("senales") or []}
    entraron = eventos_now - eventos_prev
    salieron = eventos_prev - eventos_now
    if entraron:
        L.append("")
        L.append("🆕 <b>Señales que ENTRARON:</b>")
        for s in actual.get("senales") or []:
            if (s.get("id_nodo"), s.get("evento")) in entraron:
                L.append(f"  · {s['evento']} — {s['sitio']} · "
                         f"lag {formato_lag(s.get('lag_restante_h'))}")
    if salieron:
        L.append("")
        L.append("🏁 <b>Señales que SALIERON</b> (ventana vencida o patrón disipado):")
        prev_map = {(s.get("id_nodo"), s.get("evento")): s
                    for p in previos for s in p.get("senales") or []}
        for key in salieron:
            s = prev_map.get(key, {})
            L.append(f"  · {key[1]} — {s.get('sitio', f'nodo {key[0]}')} "
                     f"(quedaba {formato_lag(s.get('lag_restante_h'))})")
    persistentes = eventos_prev & eventos_now
    if persistentes:
        L.append("")
        L.append("🔁 <b>Persistentes (el lag sigue restándose):</b>")
        for s in actual.get("senales") or []:
            if (s.get("id_nodo"), s.get("evento")) in persistentes:
                L.append(f"  · {s['evento']} — {s['sitio']} · "
                         f"lag <code>{formato_lag(s.get('lag_restante_h'))}</code>")

    # Tendencias de telemetría en la ventana
    def tel(key, dec=1):
        vals = []
        for p in reversed(previos):
            v = (p.get("telemetria") or {}).get(key)
            if v is not None:
                vals.append(float(v))
        v_now = (actual.get("telemetria") or {}).get(key)
        if v_now is not None:
            vals.append(float(v_now))
        return vals

    kp = tel("kp")
    bz = tel("bz_nT")
    bits = []
    if len(kp) >= 2:
        bits.append(f"Kp {min(kp):.1f}→{kp[-1]:.1f}")
    if len(bz) >= 2:
        bits.append(f"Bz {bz[0]:.1f}→{bz[-1]:.1f} nT")
    if bits:
        L.append("")
        L.append("🛰 " + " · ".join(bits))
    gc = [p.get("goes_clase") for p in previos] + [actual.get("goes_clase")]
    clases = {c for c in gc if c}
    if clases:
        L.append(f"☀️ GOES en la ventana: {', '.join(sorted(clases))}")
    L.append("")
    L.append("<i>Para el Concilio: estado, comportamiento y convergencias "
             "de la ventana.</i>")
    return "\n".join(L)


def leer_previo(ts: float, max_atraso_s: float = 4 * 3600.0) -> Optional[Dict[str, Any]]:
    """El último snapshot guardado ANTES de `ts` (cualquier corte), si no es viejo."""
    mejor: Optional[tuple] = None
    for a in DIR_PLANTILLAS.glob("p*h_*.json"):
        try:
            sello = datetime.strptime(a.stem.split("_", 1)[1], "%Y%m%d_%H%M").replace(
                tzinfo=timezone.utc).timestamp()
        except (ValueError, IndexError):
            continue
        if ts - max_atraso_s <= sello <= ts and (mejor is None or sello > mejor[0]):
            mejor = (sello, a)
    if mejor is None:
        return None
    try:
        return json.loads(mejor[1].read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("plantillas: %s ilegible: %s", mejor[1].name, exc)
        return None


# ── Orquestación de una corrida ──────────────────────────────────────────────

def generar(tipo: str, conn: sqlite3.Connection) -> bool:
    """Guarda la plantilla debida (JSON + MD): es la cadena de la cascada."""
    DIR_PLANTILLAS.mkdir(parents=True, exist_ok=True)
    snap = snapshot_2h(conn)
    ts_tag = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M")

    if tipo == "p2h":
        texto = _render_p2h(snap)
    elif tipo == "p6h":
        previos = _leer_snapshots("p2h", 2)
        texto = _render_comparativo("COMPORTAMIENTO DE LA TIERRA — P6H", "🌍",
                                    previos, snap)
    elif tipo == "p12h":
        previos = _leer_snapshots("p6h", 1) or _leer_snapshots("p2h", 4)
        texto = _render_comparativo("COMPARATIVO MEDIO DÍA — P12H", "🌗",
                                    previos, snap)
    elif tipo == "p24h":
        previos = _leer_snapshots("p12h", 1) or _leer_snapshots("p6h", 2)
        texto = _render_comparativo("COMPARATIVO DEL DÍA — P24H", "📅",
                                    previos, snap)
    else:
        return False

    # Snapshot JSON (cadena de la cascada) + MD legible
    (DIR_PLANTILLAS / f"{tipo}_{ts_tag}.json").write_text(
        json.dumps(snap, default=str), encoding="utf-8")
    (DIR_PLANTILLAS / f"{tipo.upper()}_{ts_tag}.md").write_text(
        texto.replace("<b>", "**").replace("</b>", "**")
             .replace("<code>", "`").replace("</code>", "`")
             .replace("<i>", "*").replace("</i>", "*"),
        encoding="utf-8")

    return True


def enviar_corte(tipo: str, conn: sqlite3.Connection, ahora: Optional[float] = None) -> bool:
    """El corte con su gráfica, en UN mensaje. Sustituye al reporte de la hora."""
    from sentinel_omega.infrastructure.api.telegram import send_alert, send_photo
    from sentinel_omega.infrastructure.messaging import mensajes
    from sentinel_omega.infrastructure.messaging.consenso_vigilante import (
        get_vigilante, webapp_url)

    ahora = time.time() if ahora is None else ahora
    horas = CORTES[tipo]
    desde = ahora - horas * 3600.0
    texto = mensajes.texto_corte(
        horas, conn, snapshot_miniapp(conn), leer_previo(desde + 1800.0),
        ahora=ahora, url=webapp_url())
    foto = None
    try:
        foto = mensajes.grafica_corte(conn, desde, ahora, DIR_PLANTILLAS / f"corte_{tipo}.png")
    except Exception as exc:  # noqa: BLE001 — el texto sale aunque no haya gráfica
        logger.warning("CORTE %s sin gráfica: %s", tipo, exc)
    en_pie = foto is not None and len(texto) <= 990   # límite del pie de foto
    ok = en_pie and send_photo(str(foto), caption=texto)
    if not ok:
        ok = send_alert(texto, alert_type="CORTE")
        if ok and foto is not None and not en_pie:
            send_photo(str(foto))
    if ok:
        get_vigilante().marcar_corte()
    logger.info("CORTE %s %s", tipo, "enviado" if ok else "NO salió; se reintenta")
    return ok


# ── Snapshot para la MiniApp (fresco cada ciclo, ≤5 min) ─────────────────────

MINIAPP_JSON = Path("/home/deamon/Sentinel_Omega/estado/miniapp_estado.json")


def _bots_miniapp(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    """Lo último que dijo cada bot y lo que opina su modelo en sombra.

    Un bot sin fila viva sale con `senal=None` (no desaparece), y un modelo de
    sombra que no opinó sale `None`: callarse no es decir «calma».
    """
    from sentinel_omega.core.sombra import medir_sombra

    salida: List[Dict[str, Any]] = []
    for bot, info in claro.BOTS.items():
        f = conn.execute(
            "SELECT timestamp, prediccion, confianza, detalles_json "
            "FROM viva_real WHERE COALESCE(en_vivo,1)=1 AND bot_name=? "
            "ORDER BY id DESC LIMIT 1", (bot,)
        ).fetchone()
        try:
            det = json.loads(f[3] or "{}") if f else {}
        except ValueError:
            det = {}
        m = medir_sombra(conn, bot)
        salida.append({
            "bot": bot, **info,
            "ts": f[0] if f else None,
            "senal": f[1] if f else None,
            "senal_txt": claro.senal_txt(f[1]) if f else None,
            "confianza": f[2] if f else None,
            "sombra_senal": det.get("sombra_senal"),
            "sombra_txt": claro.senal_txt(det.get("sombra_senal")),
            "sombra_conf": det.get("sombra_conf"),
            "sombra_peso": det.get("sombra_peso"),
            "sombra_n": m["n"],
            "sombra_eventos": m["eventos"],
            "sombra_ganancia": m["ganancia"],
        })
    return salida


def _muros_miniapp(conn: sqlite3.Connection) -> Dict[str, Any]:
    """Cada muro: si está activo, qué lo encendió y cuándo fue la última vez.

    `max_24h` existe porque una perturbación dura horas: ver solo el instante
    hace parecer que nunca pasó nada (el Capitán vio 2 muros a las 6:40 y a las
    8:00 ya eran 0).
    """
    from sentinel_omega.core.precursor.muro_cinco_eventos import (
        WALL_ATMOSFERICO, WALL_GEOFISICO, WALL_MEMBERS, WALL_OCEANICO, WALL_SOLAR)

    miembros = {"wall_geofisico": WALL_GEOFISICO, "wall_atmosferico": WALL_ATMOSFERICO,
                "wall_oceanico": WALL_OCEANICO, "wall_solar": WALL_SOLAR}
    ult = conn.execute(
        "SELECT * FROM TBL_MURO_EVENTOS ORDER BY id DESC LIMIT 1").fetchone()
    if ult is None:
        return {"ts": None, "lista": None, "max_24h": None, "max_24h_ts": None}

    def causas(fila, col):
        de_este = {t.value for t in WALL_MEMBERS[miembros[col]]}
        return [claro.precursor_txt(t)
                for t in json.loads(fila["active_types_json"] or "[]") if t in de_este]

    lista = []
    for col, (nombre, vigila) in claro.MUROS.items():
        previa = conn.execute(
            f"SELECT timestamp, active_types_json FROM TBL_MURO_EVENTOS "
            f"WHERE {col}=1 ORDER BY id DESC LIMIT 1").fetchone()
        lista.append({
            "nombre": nombre, "vigila": vigila, "activo": bool(ult[col]),
            "causas": causas(ult, col) if ult[col] else [],
            "ultima_vez": previa["timestamp"] if previa else None,
            "ultima_causa": causas(previa, col) if previa else [],
        })
    pico = conn.execute(
        "SELECT walls_active, MAX(timestamp) FROM TBL_MURO_EVENTOS "
        "WHERE timestamp >= ? GROUP BY walls_active ORDER BY walls_active DESC LIMIT 1",
        (ult["timestamp"] - 86400,)).fetchone()
    return {"ts": ult["timestamp"], "lista": lista,
            "max_24h": pico[0], "max_24h_ts": pico[1]}


def _volcanes_miniapp(conn: sqlite3.Connection, dias: int = 7) -> Dict[str, Any]:
    """Volcanes con calor visto por satélite (FIRMS) en los últimos `dias`.

    Contexto: todavía no entra al voto de Alfa-2. `hasta` dice hasta qué día
    hay dato cargado, para que «ninguno» no se confunda con «sin descargar».
    """
    hasta = conn.execute("SELECT MAX(hasta) FROM tbl_firms_log").fetchone()[0]
    filas = conn.execute(
        "SELECT volcan, SUM(n_focos), COUNT(DISTINCT fecha), MAX(fecha) "
        "FROM tbl_firms_volcan_dia "
        "WHERE fecha >= date('now', ?) AND n_focos > 0 "
        "GROUP BY volcan ORDER BY 2 DESC, 1", (f"-{int(dias)} days",)
    ).fetchall()
    return {"dias": dias, "hasta": hasta, "lista": [
        {"volcan": r[0], "focos": r[1], "dias_con_calor": r[2], "ultimo": r[3]}
        for r in filas]}


def snapshot_miniapp(conn: sqlite3.Connection) -> Dict[str, Any]:
    """TODO lo que la MiniApp sirve, calculado con el código de ESTE repo.

    El endpoint del Concilio (otro proyecto, otro proceso) solo lee el
    JSON — así el formato de nodo, el countdown del lag y la ganancia del
    Juez viven UNA sola vez (regla del repo), y la MiniApp queda fresca
    a ≤5 min sin algoritmos duplicados. El countdown lo TICKA el cliente
    con `lag_restante_h` + `ts`.
    """
    snap = snapshot_2h(conn)
    conn.row_factory = sqlite3.Row

    # Auditoría del Juez (fase viva, sin duplicados) + ganancia
    aud = {"aciertos": 0, "fallos": 0, "falsos_positivos": 0}
    _mapa = {"ACIERTO": "aciertos", "FALLO": "fallos",
             "FALSO_POSITIVO": "falsos_positivos"}
    ganancia = asertividad = asertividad_muda = None
    juzgadas = con_evento = None
    juzgado_desde = None
    bots_juzgados = ventanas_padre = None
    try:
        filas = conn.execute(
            "SELECT resultado, COUNT(*) n FROM viva_real "
            "WHERE COALESCE(en_vivo,1)=1 AND resultado != 'PENDIENTE' "
            "GROUP BY resultado"
        ).fetchall()
        for r in filas:
            clave = _mapa.get(str(r["resultado"]).upper())
            if clave:
                aud[clave] = int(r["n"])
        from sentinel_omega.core.precursor.baseline import evaluar_veredictos
        pares = conn.execute(
            "SELECT verdad, resultado FROM viva_real "
            "WHERE COALESCE(en_vivo,1)=1 AND resultado != 'PENDIENTE' "
            "AND verdad != ''"
        ).fetchall()
        m = evaluar_veredictos([(p[0], p[1]) for p in pares])
        if m is not None:
            ganancia = m.ganancia
            asertividad = m.asertividad
            asertividad_muda = m.asertividad_muda
            con_evento = m.con_evento
            juzgadas = m.ventanas
        juzgado_desde = conn.execute(
            "SELECT MIN(timestamp) FROM viva_real "
            "WHERE COALESCE(en_vivo,1)=1 AND resultado != 'PENDIENTE'"
        ).fetchone()[0]
        # `juzgadas` suma los veredictos de TODOS los bots (auditoría
        # 2026-12-22: 264 = 33 ventanas × 8 bots). Se publica de qué está
        # hecho para que nadie lo lea como 264 predicciones del sistema.
        _vb = conn.execute(
            "SELECT COUNT(DISTINCT bot_name), "
            "SUM(bot_name='padre') FROM viva_real "
            "WHERE COALESCE(en_vivo,1)=1 AND resultado != 'PENDIENTE' "
            "AND verdad != ''").fetchone()
        bots_juzgados, ventanas_padre = (int(_vb[0] or 0), int(_vb[1] or 0))
    except Exception as exc:  # noqa: BLE001 — la MiniApp sirve lo que haya
        logger.warning("miniapp: auditoría ilegible: %s", exc)
    snap["auditoria"] = {
        **aud,
        "ganancia": ganancia,
        "asertividad": asertividad,
        "asertividad_muda": asertividad_muda,
        "juzgadas": juzgadas,
        "bots_juzgados": bots_juzgados,
        "ventanas_padre": ventanas_padre,
        "con_evento": con_evento,
        "desde": juzgado_desde,
    }

    # Lo que el Capitán lee primero (2026-12-15): nivel en español con los
    # umbrales del motor, la clase del Sol completa, cada bot con su sombra y
    # los volcanes con calor. Cada bloque falla solo y deja None visible.
    from sentinel_omega.core.precursor.risk_calculator import RISK_THRESHOLDS
    snap["umbrales"] = dict(RISK_THRESHOLDS)
    snap["nivel_txt"] = claro.nivel_txt(
        (snap.get("ciclo") or {}).get("nivel_riesgo"))
    snap["goes_txt"] = claro.clase_goes(snap.get("goes_flux_max_24h"))
    from sentinel_omega.core.precursor.semaforo import semaforo
    _c = snap.get("ciclo") or {}
    snap["semaforo"] = semaforo(
        _c.get("fantasma"), _c.get("muro_walls_active"), _c.get("muro_breach"),
        max((s["similitud"] for s in snap.get("senales") or []
             if s.get("similitud") is not None), default=None))
    snap["semaforo"]["texto"] = claro.COLOR_TXT.get(snap["semaforo"]["color"])
    for clave, calcular in (("bots", _bots_miniapp), ("muros", _muros_miniapp),
                            ("volcanes", _volcanes_miniapp)):
        try:
            snap[clave] = calcular(conn)
        except Exception as exc:  # noqa: BLE001 — la MiniApp sirve lo que haya
            logger.warning("miniapp: %s ilegible: %s", clave, exc)
            snap[clave] = None
    snap["resumen"] = claro.resumen_ahora(snap)

    # Cimática
    try:
        n = conn.execute("SELECT COUNT(*) FROM tbl_cimatica_patrones").fetchone()
        snap["cimatica_total"] = int(n[0]) if n else 0
        snap["cimatica_top"] = [
            {"frecuencia": r[0], "event_class": r[1], "ambito": r[2]}
            for r in conn.execute(
                "SELECT frecuencia, event_class, ambito FROM tbl_cimatica_patrones "
                "ORDER BY frecuencia DESC LIMIT 6"
            ).fetchall()
        ]
    except sqlite3.Error:
        snap["cimatica_total"] = None
        snap["cimatica_top"] = []

    # Serie fantasma (últimos 48 ciclos) + nivel para colorear
    try:
        snap["serie_fantasma"] = [
            {"ts": r[0], "fantasma": r[1], "nivel": r[2]}
            for r in conn.execute(
                "SELECT timestamp, fantasma, nivel_riesgo FROM TBL_CICLOS "
                "ORDER BY id DESC LIMIT 48"
            ).fetchall()
        ][::-1]
    except sqlite3.Error:
        snap["serie_fantasma"] = []

    # Sismos recientes M4.5+
    try:
        snap["sismos_recientes"] = [
            {"ts": r[0], "mag": r[1], "lugar": r[2]}
            for r in conn.execute(
                "SELECT timestamp, magnitude, region FROM TBL_HISTORICO_SISMICO "
                f"WHERE magnitude >= 4.5 AND {filtro_validos(conn, tabla='TBL_HISTORICO_SISMICO')} "
                "ORDER BY timestamp DESC LIMIT 5"
            ).fetchall()
        ]
    except sqlite3.Error:
        snap["sismos_recientes"] = []

    return snap


def refrescar_miniapp(conn: sqlite3.Connection) -> Optional[Dict[str, Any]]:
    """Persiste el snapshot de la MiniApp (lo llama el launcher cada ciclo)."""
    try:
        snap = snapshot_miniapp(conn)
        tmp = MINIAPP_JSON.with_suffix(".tmp")
        tmp.write_text(json.dumps(snap, default=str), encoding="utf-8")
        os.replace(tmp, MINIAPP_JSON)
        return snap
    except Exception as exc:  # noqa: BLE001 — nunca tumba el ciclo
        logger.warning("miniapp: no se pudo refrescar el snapshot: %s", exc)
        return None


def avisos_del_ciclo(conn: sqlite3.Connection, db_path: str,
                     snap: Optional[Dict[str, Any]]) -> int:
    """Avisos inmediatos de color y de sismos M6+ (cada ciclo)."""
    if snap is None:
        return 0
    from sentinel_omega.infrastructure.api.telegram import send_alert
    from sentinel_omega.infrastructure.messaging import mensajes
    from sentinel_omega.infrastructure.messaging.consenso_vigilante import webapp_url
    pie = mensajes.pie_panel(webapp_url())
    return mensajes.revisar_avisos(
        conn, db_path, snap, lambda ts: leer_previo(ts, 12 * 3600.0),
        lambda texto, alert_type: send_alert(texto + pie, alert_type=alert_type))


def correr_debidas(conn: sqlite3.Connection, db_path: str) -> List[str]:
    """Punto de entrada del ciclo: guarda lo que toca y manda UN solo corte.

    La marca va después: si el corte no salió, sus plantillas quedan debidas y
    el siguiente ciclo reintenta (2026-11-10).
    """
    tocan = debidas(db_path=db_path)
    corte = corte_debido(db_path)
    hechas: List[str] = []
    for tipo in tocan:
        try:
            generar(tipo, conn)
            hechas.append(tipo)
        except Exception as exc:  # noqa: BLE001
            logger.warning("plantilla %s falló: %s", tipo, exc)
    enviado = True
    if corte is not None:
        try:
            enviado = enviar_corte(corte, conn)
        except Exception as exc:  # noqa: BLE001
            logger.error("CORTE %s falló: %s", corte, exc)
            enviado = False
    for tipo in hechas:
        if enviado or tipo not in CORTES:
            marcar(db_path, tipo)
    return hechas
