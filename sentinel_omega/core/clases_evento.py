"""Clases de evento: la única definición (2026-12-22).

Vivían en `infrastructure/pipeline/entrenamiento.py`, que al importarse arranca
el pipeline (LOCF en la base). Se movieron aquí, sin cambiar una línea, para que
la dimensión `dim_clase_evento` (`infrastructure/database/etiquetas.py`) se
derive de ellas sin ese efecto. `entrenamiento` las sigue exponiendo con los
mismos nombres.
"""
from __future__ import annotations

from typing import Optional


def _event_class(mag: float) -> str:
    if mag >= 7.0:
        return "SISMO_M7"
    if mag >= 6.0:
        return "SISMO_M6"
    if mag >= 5.5:
        return "SISMO_M5"      # 5.5–5.99: piso de prediccion (Molchan gain > 1)
    if mag >= 5.0:
        return "SISMO_M5_low"  # 5.0–5.49: se aprende y se castiga; no es prediccion
    if mag >= 4.5:
        return "SISMO_M4"      # 4.5–4.99: idem (MIN_MAGNITUD_APRENDER)
    if mag >= 4.0:
        return "SISMO_M4_obs"  # 4.0–4.49: observado, no exigible
    if mag >= 3.0:
        return "SISMO_M3_obs"  # 3.0–3.99: observado, no exigible
    return "SISMO_M2_obs"      # 2.0–2.99: observado, no exigible


# Orden de lo que la cimática PRIORIZA (el Capitán, 2026-12-17): del mínimo de
# los bots (M4.5, MIN_MAGNITUD_APRENDER) hacia arriba. Lo de abajo (`*_obs`) se
# conoce y se identifica, pero no cuenta como víspera de lo que importa.
_RANGO_SISMO = ("SISMO_M4", "SISMO_M5_low", "SISMO_M5", "SISMO_M6", "SISMO_M7")


def es_prioridad(clase: Optional[str]) -> bool:
    """¿Es una clase del mínimo de los bots para arriba (o no sísmica)?"""
    return bool(clase) and not str(clase).endswith("_obs")


def rango_clase(clase: Optional[str]) -> int:
    """0 sin clase; 1 debajo del mínimo; 2+ prioridad, más alto si es mayor."""
    if not clase:
        return 0
    if not es_prioridad(clase):
        return 1
    return 2 + (_RANGO_SISMO.index(clase) if clase in _RANGO_SISMO else 0)


def _event_class_volcanico(vei: float) -> str:
    """Volcanic event class by VEI (Volcanic Explosivity Index)."""
    if vei >= 5.0:
        return "ERUPCION_VEI5"
    if vei >= 4.0:
        return "ERUPCION_VEI4"
    return "ERUPCION_VEI3"


def _event_class_solar(kp_max: float) -> str:
    """Solar storm event class by Kp index (NOAA G-scale proxy)."""
    if kp_max >= 9.0:
        return "TORMENTA_Kp9"   # G5 extreme
    if kp_max >= 7.0:
        return "TORMENTA_Kp7"   # G3 strong
    return "TORMENTA_Kp6"       # G2 moderate
