"""
Sentinel Omega — AlertService unificado
Centraliza reportes, alertas y mensajes de Telegram/Log.
Antes: formatos dispersos en telegram.py, correo.py, muro_*.py, risk_calculator.py
Ahora: unico punto con templates versionables y despacho multi-canal.

Telegram (canal Padre / consenso):
  AlertService.dispatch → ConsensoVigilante
    - digest horario SIEMPRE (TG_DIGEST_MINUTES, default 60)
    - envío inmediato SOLO si is_unprecedented (sin registro previo)
  Log no pasa por el vigilante.
"""
from __future__ import annotations
import logging, os
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from enum import Enum
from html import escape as _esc, unescape as _unesc
from typing import Optional, Dict, List, Any
from pathlib import Path
logger = logging.getLogger(__name__)
class Severity(str, Enum):
    ROJO = "rojo"
    AMARILLO = "amarillo"
    VERDE = "verde"
    AZUL = "azul"
SEVERITY_EMOJI = {Severity.ROJO: "🔴", Severity.AMARILLO: "🟠", Severity.VERDE: "🟢", Severity.AZUL: "🔵"}
@dataclass
class FormattedMessage:
    html: str
    markdown: str
    plain: str
    subject: str
    severity: Severity
    alert_type: str
def _now_utc_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
def _window_str(hours: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).strftime("%d/%m %H:%M UTC")
def _strip_tags(html: str) -> str:
    """Versión sin marcado. `_unesc` al final porque «sin marcado» incluye las
    entidades: desde que el texto de la DB se escapa, sin esto el panel de
    Streamlit mostraría `&lt;50)` en vez de `(<50)`."""
    return _unesc(
        html.replace("<b>", "").replace("</b>", "")
        .replace("<i>", "").replace("</i>", "")
        .replace("<code>", "").replace("</code>", "")
        .replace("<br>", "\n").replace("<br/>", "\n")
    )
class AlertTemplates:
    @staticmethod
    def centinela_grieta(bz: float) -> FormattedMessage:
        subj = f"[SENTINEL] GRIETA — Bz {bz:.1f} nT"
        html = (
            f"🛡️ <b>FALLO DE ESCUDO (GRIETA)</b>\n\n"
            f"Bz colapsado: <b>{bz:.1f} nT</b>\n"
            f"Qué significa: el campo magnético terrestre se abrió hacia el sur; "
            f"puede entrar energía solar. No implica un sismo por sí solo.\n"
            f"<i>{_now_utc_str()}</i>"
        )
        md = f"**FALLO DE ESCUDO (GRIETA)**\n\nBz colapsado: **{bz:.1f} nT**"
        return FormattedMessage(html=html, markdown=md, plain=_strip_tags(html), subject=subj, severity=Severity.ROJO, alert_type="GRIETA")
    @staticmethod
    def centinela_tormenta(wind: float) -> FormattedMessage:
        subj = f"[SENTINEL] TORMENTA SOLAR — Viento {wind:.0f} km/s"
        html = (
            f"🌪️ <b>TORMENTA SOLAR</b>\n\n"
            f"Viento: <b>{wind:.0f} km/s</b> (típico ~400; tormenta ≥600).\n"
            f"Qué significa: presión sobre la magnetosfera. Puede subir Kp y Fantasma; "
            f"no es un aviso de sismo ni de epicentro.\n"
            f"<i>{_now_utc_str()}</i>"
        )
        md = f"**TORMENTA SOLAR**\n\nViento: **{wind:.0f} km/s**"
        return FormattedMessage(html=html, markdown=md, plain=_strip_tags(html), subject=subj, severity=Severity.AMARILLO, alert_type="TORMENTA")
    @staticmethod
    def centinela_advertencia(risk: float, bz: float, wind: float) -> FormattedMessage:
        subj = f"[SENTINEL] Actividad elevada — Fantasma {risk:.2f}"
        html = (
            f"🟠 <b>ACTIVIDAD ELEVADA</b>\n\n"
            f"Fantasma: {risk:.2f} — por encima del umbral de vigilancia, aún no crítico.\n"
            f"Bz: {bz:.1f} nT | Viento: {wind:.0f} km/s\n"
            f"Qué significa: el índice subió; entra al reporte horario del Padre, "
            f"no es un page inmediato salvo que sea un patrón sin precedentes.\n"
            f"<i>{_now_utc_str()}</i>"
        )
        md = f"**ACTIVIDAD ELEVADA**\n\nFantasma: {risk:.2f}"
        return FormattedMessage(html=html, markdown=md, plain=_strip_tags(html), subject=subj, severity=Severity.AMARILLO, alert_type="ADVERTENCIA")
    @staticmethod
    def precursor(
        precursor_type: str,
        display_name: str,
        value: float,
        details: str,
        lat: Optional[float] = None,
        lon: Optional[float] = None,
        lugar: Optional[str] = None,
        lag_horas: Optional[float] = None,
        lag_max_h: Optional[float] = None,
        id_nodo=None,
        nodo_nombre: Optional[str] = None,
        region: Optional[str] = None,
        enriched: Optional[Dict] = None,
    ) -> FormattedMessage:
        subj = "[SENTINEL] PRECURSOR %s — %.0f%%" % (display_name, value * 100)
        en: Dict = dict(enriched or {})
        if lugar and not en.get("lugar"):
            en["lugar"] = lugar
        if lat is not None:
            en.setdefault("lat", lat)
        if lon is not None:
            en.setdefault("lon", lon)
        if id_nodo is not None:
            en.setdefault("id_nodo", id_nodo)
        if nodo_nombre:
            en.setdefault("nodo_nombre", nodo_nombre)
        if region:
            en.setdefault("region", region)
        if lag_horas is not None:
            en.setdefault("lag_horas", lag_horas)
        if lag_max_h is not None:
            en.setdefault("lag_max_h", lag_max_h)
        try:
            from sentinel_omega.infrastructure.messaging.alert_enrichment import (
                location_block, format_lag_line,
            )
            loc = location_block(en)
            lag_line = format_lag_line(
                en.get("lag_horas"), 
                en.get("lag_max_h"),
                en.get("primera_vez"),  # first detection time for countdown
                en.get("frecuencia")    # frequency for context
            )
        except Exception:
            loc = ""
            if en.get("lugar"):
                loc += "📍 <b>Ubicación:</b> " + str(en["lugar"])
            if en.get("lat") is not None and en.get("lon") is not None:
                loc += (
                    chr(10) + "🌐 <b>Coords:</b> <code>%.2f, %.2f</code>"
                    % (float(en["lat"]), float(en["lon"]))
                )
            lag_line = ""
            if en.get("lag_horas"):
                lag_line = (
                    "⏱ <b>Lag / ventana:</b> ~%.0f h → %s"
                    % (float(en["lag_horas"]), _window_str(int(float(en["lag_horas"]))))
                )
        if not lag_line:
            lag_line = (
                "⏱ <b>Ventanas de vigilancia:</b> 72h→%s · 48h→%s · 24h→%s"
                % (_window_str(72), _window_str(48), _window_str(24))
            )
        det = (details or "").strip()
        if en.get("detalle") and str(en["detalle"]) not in det:
            det = (str(en["detalle"]) + ((chr(10) + det) if det else "")).strip()
        parts = [
            "<b>SENTINEL OMEGA — PRECURSOR</b>",
            "",
            "<b>Tipo:</b> " + str(display_name),
            ("<b>Confianza:</b> <code>%.0f%%</code> — parecido a firmas ya vistas; "
             "no es probabilidad de sismo ni de epicentro.") % (value * 100),
        ]
        if loc:
            parts.append(loc)
        parts.append(lag_line)
        parts.append("📋 <b>Detalle:</b> " + (det or "sin métricas extra"))
        parts.append("")
        parts.append("<i>Entra al reporte horario del Padre; solo pagina si es un patrón sin registro previo.</i>")
        parts.append("<i>%s</i>" % _now_utc_str())
        html = chr(10).join(parts)
        md = "**SENTINEL OMEGA — PRECURSOR %s**%sConf: **%.0f%%**%s%s" % (
            display_name, chr(10), value * 100, chr(10), det)
        sev = Severity.ROJO if value >= 0.75 else Severity.AMARILLO if value >= 0.55 else Severity.VERDE
        return FormattedMessage(
            html=html, markdown=md, plain=_strip_tags(html), subject=subj,
            severity=sev, alert_type="PRECURSOR_%s" % precursor_type.upper(),
        )

    @staticmethod
    def consenso(
        layer: str, signal_type: str, confidence: float, agents_n: int, 
        dual_ask: Optional[Dict]=None, omega_voto: Optional[Dict]=None,
        model_info: Optional[Dict]=None
    ) -> FormattedMessage:
        sev = Severity.ROJO if signal_type.lower()=="alert" else Severity.AMARILLO if signal_type.lower()=="watch" else Severity.VERDE
        subj = f"[SENTINEL] {layer.upper()} CONSENSO — {signal_type} {confidence:.0%}"
        lines = [
            f"<b>SENTINEL OMEGA — {layer.upper()} CONSENSUS</b>\n",
            f"Final: <code>{signal_type}</code> ({confidence:.0%}) — voto cruzado de los agentes; no es un tip ni un pronóstico.",
            f"Agents: <code>{agents_n}</code>",
        ]
        if omega_voto: lines.append(f"Ω Omega: <code>{omega_voto.get('signal')}</code> ({float(omega_voto.get('confidence') or 0):.0%})")
        if dual_ask: lines.append(f"\n🔁 <b>Dual-ask</b>: {dual_ask.get('texto','')}")
        
        # Add model info if available
        if model_info:
            lines.append(f"\n🤖 <b>Modelos ONNX:</b> {model_info.get('active_count', 0)}/{model_info.get('total_count', 8)} activos")
            if model_info.get('lag_reduction'):
                lines.append(f"📉 <b>Lag reducido:</b> {model_info['lag_reduction']}")
        
        lines.append(f"\n<i>{_now_utc_str()}</i>")
        html = "\n".join(lines)
        md = html.replace("<b>","**").replace("</b>","**").replace("<code>","`").replace("</code>","`")
        return FormattedMessage(html=html, markdown=md, plain=_strip_tags(html), subject=subj, severity=sev, alert_type=f"CONSENSUS_{signal_type.upper()}")
    @staticmethod
    def cimatica_consistente(patron_id: int, clave: str, frecuencia: int, event_class=None, ambito: str = "general", id_nodo=None) -> FormattedMessage:
        subj = f"[SENTINEL] CIMATICA CONSISTENTE - patron {patron_id} x{frecuencia}"
        nodo = f" · nodo #{id_nodo}" if id_nodo is not None else ""
        ec = f" asoc. {_esc(str(event_class))}" if event_class else " (sin clase aun)"
        desc = (
            "Patrón repetido 3+ veces — deja de ser coincidencia y se vuelve firma. "
            "Revisar entrenamiento del Padre. Como ya hay registro, va al reporte horario; no pagina."
        )
        # Saltos de línea, no `<br>`: Telegram no admite esa etiqueta y
        # rechazaba el mensaje entero («unsupported start tag»). Su hermana
        # `cimatica_nuevo` ya usaba `\n`; esta se quedó atrás.
        html = (
            f"<b>CIMATICA CONSISTENTE</b>\n"
            f"<b>Patron:</b> <code>{patron_id}</code>{nodo} ({_esc(str(ambito))})\n"
            f"<b>Frecuencia:</b> <code>{frecuencia} veces</code>{ec}\n"
            f"<b>Clave:</b> <code>{_esc(str(clave)[:64])}</code>\n"
            f"<b>Que significa:</b> {desc}\n"
            f"<i>{_now_utc_str()}</i>"
        )
        md = f"**CIMATICA CONSISTENTE** Patron {patron_id}{nodo} x{frecuencia}{ec}"
        return FormattedMessage(html=html, markdown=md, plain=_strip_tags(html), subject=subj, severity=Severity.AMARILLO, alert_type="CIMATICA")

    @staticmethod
    def cimatica_nuevo(patron_id: int, clave: str, ambito: str = "general", id_nodo=None, event_class=None) -> FormattedMessage:
        subj = f"[SENTINEL] CIMATICA NUEVO — patron {patron_id}"
        nodo = f" · nodo #{id_nodo}" if id_nodo is not None else ""
        ec = f" asoc. {_esc(str(event_class))}" if event_class else ""
        html = (
            f"🆕 <b>CIMATICA SIN PRECEDENTES</b>\n\n"
            f"<b>Patrón:</b> <code>{patron_id}</code>{nodo} ({_esc(str(ambito))}){ec}\n"
            f"<b>Clave:</b> <code>{_esc(str(clave or '')[:64])}</code>\n"
            f"<b>Qué significa:</b> esta combinación de telemetría no estaba en "
            f"<code>tbl_cimatica_patrones</code> (frecuencia=1, NUEVO). "
            f"No es un sismo ni un pronóstico — es un patrón que el sistema no había visto.\n"
            f"<i>{_now_utc_str()}</i>"
        )
        md = f"**CIMATICA NUEVO** Patron {patron_id}{nodo}"
        return FormattedMessage(html=html, markdown=md, plain=_strip_tags(html), subject=subj, severity=Severity.AMARILLO, alert_type="CIMATICA_NUEVO")

    @staticmethod
    def firma_nueva(bot_name: str, event_class: str, firma_id: Optional[int] = None, recurrencia: int = 1) -> FormattedMessage:
        subj = f"[SENTINEL] FIRMA NUEVA — {bot_name} {event_class}"
        fid = f" id={firma_id}" if firma_id else ""
        html = (
            f"🆕 <b>FIRMA SIN PRECEDENTES</b>\n\n"
            f"<b>Bot:</b> <code>{_esc(str(bot_name))}</code>  <b>Clase:</b> <code>{_esc(str(event_class))}</code>{fid}\n"
            f"<b>Recurrencia:</b> <code>{recurrencia}</code> (estado <code>nueva</code>)\n"
            f"<b>Qué significa:</b> TBL_FIRMAS no tenía este patrón. Las firmas recurrentes "
            f"ya no pagan — van al reporte horario.\n"
            f"<i>{_now_utc_str()}</i>"
        )
        md = f"**FIRMA NUEVA** {bot_name} {event_class}"
        return FormattedMessage(html=html, markdown=md, plain=_strip_tags(html), subject=subj, severity=Severity.AMARILLO, alert_type="FIRMA_NUEVA")

    @staticmethod
    def muro_breach(muro_tipo: str, walls_active: Optional[int] = None, novel: bool = False) -> FormattedMessage:
        subj = f"[SENTINEL] MURO {'NUEVO ' if novel else ''}{muro_tipo}"
        n = f"{walls_active}/4" if walls_active is not None else "n/d"  # H-M3: 4 muros (D11)
        kind = "MURO_BREACH_NUEVO" if novel else "MURO_BREACH"
        html = (
            f"🧱 <b>MURO {'SIN PRECEDENTES' if novel else 'BREACH'}</b>\n\n"
            f"<b>Tipo:</b> <code>{muro_tipo}</code>  <b>Activos:</b> <code>{n}</code>\n"
            f"<b>Qué significa:</b> cuántas de las 4 barreras de precursores se encendieron. "
            f"{'Este tipo de rotura no tenía registro previo.' if novel else 'Ya se había visto este tipo; entra al reporte horario.'}\n"
            f"<i>{_now_utc_str()}</i>"
        )
        sev = Severity.ROJO if novel else Severity.AMARILLO
        return FormattedMessage(html=html, markdown=html, plain=_strip_tags(html), subject=subj, severity=sev, alert_type=kind)

    @staticmethod
    def sin_precedente(inner: FormattedMessage) -> str:
        """Wrap an unprecedented event with a clear Spanish header for Telegram."""
        return (
            f"🚨 <b>SIN PRECEDENTES — aviso inmediato</b>\n"
            f"<i>El Padre no tenía registro de esto. Los precursores de siempre van en el reporte horario.</i>\n\n"
            f"{inner.html}"
        )

    @staticmethod
    def reporte_resumen(fantasma: float, muro: str, precursores: list, consenso: str = "") -> FormattedMessage:
        # `<br>` NO existe en Telegram: la etiqueta se sanea a salto de línea
        # en send_alert, pero usar \n directamente es más claro y no depende
        # del saneador. (2026-10-11: esta plantilla es huérfana --- nadie la
        # llama --- pero se corrige para el día que se cablee.)
        n = len(precursores)
        tabla = ""
        if precursores:
            tabla = "<b>Precursores</b> (qué se vio; no son pings ni tips)\n"
            for r in precursores[:5]:
                tabla += f"- {r.get('tipo', r.get('display_name', ''))} {r.get('conf', '')} {r.get('zona', '')}\n"
        html = (
            f"<b>SENTINEL OMEGA - RESUMEN</b>\n"
            f"<b>Fantasma:</b> <code>{fantasma:.1f}</code> — estrés geofísico  "
            f"<b>Muro:</b> <code>{muro}</code> — barreras 1–4  "
            f"<b>Precursores:</b> <code>{n}</code>\n"
            f"{tabla}"
            f"<b>Consenso:</b> {consenso or ''}\n"
            f"<i>{_now_utc_str()}</i> - ver estado/REPORTE.md"
        )
        return FormattedMessage(html=html, markdown=html, plain=_strip_tags(html), subject=f"[SENTINEL] RESUMEN Fantasma {fantasma:.1f}", severity=Severity.AZUL, alert_type="RESUMEN")

    @staticmethod
    def sistema_online() -> FormattedMessage:
        return FormattedMessage(
            html="🔵 <b>SISTEMA ONLINE</b>\nSentinel Omega vigilando telemetría y precursores. El Padre agrupa avisos en un reporte cada hora.",
            markdown="**SISTEMA ONLINE**",
            plain="SISTEMA ONLINE",
            subject="[SENTINEL] Sistema ONLINE",
            severity=Severity.AZUL,
            alert_type="ONLINE",
        )
    @staticmethod
    def sistema_dead(minutes: float) -> FormattedMessage:
        return FormattedMessage(
            html=(
                f"💀 <b>FALLO DE CICLO PRINCIPAL</b>\n\n"
                f"Sin datos recientes (~{int(minutes)} min). No hay registro de un ciclo sano.\n"
                f"Qué significa: el loop del Padre dejó de escribir. Revisar launcher / orchestrator."
            ),
            markdown=f"**FALLO DE CICLO** — {int(minutes)} min",
            plain=f"FALLO {int(minutes)} min",
            subject="[SENTINEL] FALLO DE CICLO",
            severity=Severity.ROJO,
            alert_type="SYSTEM_DEAD",
        )
    @staticmethod
    def heartbeat(status_line: str) -> FormattedMessage:
        return FormattedMessage(
            html=f"💓 <b>REPORTE DE ESTADO</b>\n{status_line}\n<i>{_now_utc_str()}</i>",
            markdown=f"**REPORTE DE ESTADO**\n{status_line}",
            plain=status_line,
            subject="[SENTINEL] Heartbeat",
            severity=Severity.AZUL,
            alert_type="HEARTBEAT",
        )

# ─── Historial por alerta (corrección 2026-12-19) ─────────────────────
# La detección TSUNAMI del 2026-12-18 no dejó rastro verificable de su
# despacho: la cola de Telegram no guarda historial por alerta y el
# correo (tbl_correo_salida) nunca estuvo cableado. Cada despacho de
# AlertService deja ahora una fila en tbl_alertas_historial con tipo,
# severidad, canal y acción (sent/buffered/failed/log). Fail-soft: si
# la DB no responde, la alerta sigue su camino y el fallo se registra.
def _registrar_historial(msg, canal: str, accion: str, detalle: str = "") -> None:
    try:
        import sqlite3
        from sentinel_omega.infrastructure.database.ruta_db import (
            ruta_db_canonica,
        )
        ruta = ruta_db_canonica()
        # Nunca crear la DB: ruta_db es puerto de solo lectura y la
        # suite apunta SENTINEL_DB a un archivo inexistente a propósito;
        # crearlo aquí cambiaba el comportamiento de los lectores que
        # distinguen ausencia de presencia (test_mensajes, 2026-12-19).
        if not ruta.exists():
            return
        conn = sqlite3.connect(str(ruta), timeout=5.0)
        try:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS tbl_alertas_historial ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "creado_at TEXT NOT NULL DEFAULT (datetime('now')), "
                "alert_type TEXT NOT NULL, severity TEXT, subject TEXT, "
                "canal TEXT NOT NULL, accion TEXT NOT NULL, detalle TEXT)"
            )
            conn.execute(
                "INSERT INTO tbl_alertas_historial "
                "(alert_type, severity, subject, canal, accion, detalle) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (msg.alert_type, msg.severity.value,
                 # Criterio Ciberseguridad 2026-12-19: historial sin
                 # payload sensible — hash del asunto, no el texto.
                 "sha256:" + __import__("hashlib").sha256(
                     msg.subject.encode("utf-8")).hexdigest()[:16],
                 canal, accion, detalle[:500]),
            )
            conn.commit()
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001 — fail-soft, nunca bloquea
        logger.warning("historial de alerta no registrado (%s): %s",
                       msg.alert_type, exc)

class AlertService:
    def __init__(self, dry_run: Optional[bool] = None):
        if dry_run is None: dry_run = os.environ.get("SENTINEL_DRY_RUN","").lower() in ("1","true","yes")
        self.dry_run = dry_run
    def dispatch(self, msg: FormattedMessage, channels: Optional[List[str]]=None, conn=None, cooldown: Optional[int]=None, extra: Optional[Dict]=None) -> Dict[str, bool]:
        if channels is None: channels = ["telegram","log"]
        results: Dict[str,bool] = {}
        if "log" in channels:
            logger.info(f"ALERT [{msg.severity.value}/{msg.alert_type}] {msg.subject}")
            results["log"] = True
            _registrar_historial(msg, "log", "log")
        if "telegram" in channels:
            try:
                from sentinel_omega.infrastructure.messaging.consenso_vigilante import get_vigilante
                vig = get_vigilante(dry_run=self.dry_run)
                routed = vig.ingest(msg, extra=extra, conn=conn)
                # P2 2026-11-10: `sent` y `buffered` SEPARADOS (antes
                # `telegram` era True en ambos casos y no se distinguía un
                # envío real de un aviso en cola). `telegram` se conserva
                # como OR por retrocompatibilidad con llamadores que solo
                # miran si el aviso quedó entregado o en cola.
                results["telegram_sent"] = bool(routed.get("sent"))
                results["telegram_buffered"] = routed.get("action") == "buffered"
                results["telegram"] = results["telegram_sent"] or results["telegram_buffered"]
                results["telegram_action"] = routed.get("action")  # type: ignore[assignment]
                _registrar_historial(
                    msg, "telegram",
                    "sent" if results["telegram_sent"]
                    else "buffered" if results["telegram_buffered"]
                    else str(routed.get("action") or "sin_accion"))
            except Exception as e:
                from sentinel_omega.infrastructure.api.telegram import sin_token
                logger.error("Telegram vigilante dispatch failed: %s", sin_token(e))
                results["telegram"] = False
                _registrar_historial(msg, "telegram", "failed",
                                     type(e).__name__)
        return results
    def flush_digest(self, snapshot: Optional[Dict]=None) -> bool:
        """Hourly concentrado. Always attempts to send (dry_run logs only)."""
        from sentinel_omega.infrastructure.messaging.consenso_vigilante import get_vigilante
        rec = get_vigilante(dry_run=self.dry_run).flush_digest(force=True, snapshot=snapshot)
        return bool(rec.sent)
