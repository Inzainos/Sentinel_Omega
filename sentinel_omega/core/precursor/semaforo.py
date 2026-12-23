"""El color del sistema, en UN solo lugar (2026-12-15).

Regla del Capitán: «no puede estar en amarillo y no tener ningún muro activo».
El índice Fantasma es solo clima espacial y su banda MODERATE empieza en la
mediana de 32 años: la mitad de la historia sale «amarilla» sin que ningún
dominio esté alterado. Por eso el índice y las firmas solos llegan a AZUL; de
AMARILLO para arriba hace falta al menos un muro encendido.

Antes esta regla vivía copiada en `generar_reporte` y `reporte_ejecutivo`, y la
mini app pintaba directo la banda del índice.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from sentinel_omega.core.precursor.muro_cinco_eventos import WALL_MEMBERS
from sentinel_omega.core.precursor.risk_calculator import RISK_THRESHOLDS

FIRMA_ALTA = 0.80
FIRMA_MUY_ALTA = 0.85
TOTAL_MUROS = len(WALL_MEMBERS)

ORDEN = ("VERDE", "AZUL", "AMARILLO", "NARANJA", "ROJO")


def color_sistema(fantasma: Optional[float], muros: Optional[int],
                  breach: bool, similitud: Optional[float]) -> Optional[str]:
    """Color del sistema. ``None`` si no hay lectura de muros ni de índice."""
    if fantasma is None and muros is None:
        return None
    f, m, s = fantasma or 0.0, muros or 0, similitud or 0.0
    if breach and f >= RISK_THRESHOLDS["CRITICAL"]:
        return "ROJO"
    if breach or (m and f >= RISK_THRESHOLDS["HIGH"] and s >= FIRMA_MUY_ALTA):
        return "NARANJA"
    cargado = f >= RISK_THRESHOLDS["MODERATE"] or s >= FIRMA_ALTA
    if m and cargado:
        return "AMARILLO"
    if m or cargado:
        return "AZUL"
    return "VERDE"


def reglas_txt() -> Dict[str, str]:
    """La regla de cada color, en texto, para los reportes."""
    u, t = RISK_THRESHOLDS, TOTAL_MUROS
    return {
        "ROJO": f"Muro ≥3/{t} (breach) **y** Fantasma ≥{u['CRITICAL']:g}",
        "NARANJA": f"Muro ≥3/{t} (breach) **o** (al menos 1 muro, Fantasma "
                   f"≥{u['HIGH']:g} y firma ≥85%)",
        "AMARILLO": f"Al menos 1 muro **y** (Fantasma ≥{u['MODERATE']:g} "
                    "o firma ≥80%)",
        "AZUL": f"Solo una cosa: algún muro, **o** Fantasma ≥{u['MODERATE']:g} "
                "/ firma ≥80% sin muros",
        "VERDE": f"Fantasma <{u['MODERATE']:g}, muro 0/{t}, sin firmas ≥80%",
    }


def semaforo(fantasma: Any, muros: Any, breach: Any,
             similitud: Any) -> Dict[str, Any]:
    """Color más los números que lo decidieron."""
    return {"color": color_sistema(fantasma, muros, bool(breach), similitud),
            "fantasma": fantasma, "muros": muros, "total_muros": TOTAL_MUROS,
            "breach": bool(breach), "similitud": similitud}
