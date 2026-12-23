"""Aviso individual por señal viva, con sus tres frenos.

Medido el 2026-12-16: en tres días salieron 45 avisos a Telegram. Solo 2 eran de
la clase M6+ que dispara alerta; 8 eran de «M2 observado». Una misma señal
(Chile Central) se envió 19 veces seguidas, una por ciclo: sin historial
continuo el ancla del lag es «ahora», y con eso toda señal parecía nueva.

Un aviso sale solo si:
1. la clase dispara alerta (`entrenamiento.dispara_alerta`, la misma puerta que
   ya tenían los avisos cimáticos);
2. el patrón ANTICIPA: se midió contra calma y ahí no aparece. Un lag que
   también se ve en calma es cuánto dura el patrón, no tiempo de aviso;
3. no se avisó ya dentro de su propia ventana (estado en disco: sobrevive a un
   reinicio).
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
from pathlib import Path
from typing import Any, Callable, Dict, Optional

logger = logging.getLogger(__name__)

ESTADO = "estado_senales_vivas.json"


def motivo_de_silencio(m: Dict[str, Any], enviados: Dict[str, float], ahora: float) -> Optional[str]:
    """Por qué NO se avisa esta señal; None si se avisa."""
    from sentinel_omega.infrastructure.pipeline.entrenamiento import dispara_alerta
    clase, ventana = m.get("event_class"), m.get("ventana_tipica_h")
    if not clase or not dispara_alerta(clase):
        return "por debajo de la magnitud de alerta"
    if m.get("lag_especifico") is not True or not ventana or ventana <= 0:
        return "el patrón no demostró anticipar"
    antes = enviados.get(_clave(m))
    if antes is not None and ahora - antes < ventana * 3600.0:
        return "ya avisada dentro de su ventana"
    return None


def _clave(m: Dict[str, Any]) -> str:
    return f"{m.get('id_nodo')}|{m.get('event_class')}"


def _leer(ruta: Path) -> Dict[str, float]:
    """Un estado ilegible NO se toma por vacío: levanta, y quien llama calla.
    Vacío significaría volver a avisar todo."""
    if not ruta.exists():
        return {}
    return {str(k): float(v) for k, v in json.loads(ruta.read_text(encoding="utf-8")).items()}


def _guardar(ruta: Path, d: Dict[str, float]) -> None:
    tmp = ruta.with_suffix(".tmp")
    tmp.write_text(json.dumps(d), encoding="utf-8")
    os.replace(tmp, ruta)


def texto(m: Dict[str, Any], ahora: float) -> str:
    from sentinel_omega.core.nodos import formato_lag, sitio_nodo
    h = float(m["ventana_tipica_h"])
    hasta = dt.datetime.fromtimestamp(ahora + h * 3600.0, dt.timezone.utc)
    return (f"📡 <b>SEÑAL VIVA — {m['event_class']}</b>\n\n"
            f"🎯 <b>{sitio_nodo(m.get('nodo_nombre'), m.get('id_nodo'), m.get('nodo_lat'), m.get('nodo_lon'))}</b>\n"
            f"🧲 Parecido <b>{m['similitud']:.0%}</b> · vista <b>{m['recurrencia']:,}×</b> en la historia\n"
            f"⏳ <b>Lag restante:</b> <code>{formato_lag(h)}</code> → {hasta:%d/%m %H:%M} UTC\n"
            f"\n<i>La memoria reconoce el presente; el countdown se actualiza en las plantillas P2H/P6H.</i>")


def avisar(m: Dict[str, Any], carpeta: Path, ahora: float, enviar: Callable[[str], Any]) -> Optional[str]:
    """Envía si pasa los frenos. Devuelve el motivo del silencio, o None si se envió."""
    ruta = Path(carpeta) / ESTADO
    enviados = _leer(ruta)
    motivo = motivo_de_silencio(m, enviados, ahora)
    if motivo:
        return motivo
    if not enviar(texto(m, ahora)):
        return "Telegram no confirmó el envío"       # no se anota: se reintenta
    enviados[_clave(m)] = ahora
    _guardar(ruta, enviados)
    return None
