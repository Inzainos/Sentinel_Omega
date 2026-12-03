"""
delta_engine.py — Adapter: SatellizationEngine → DeltaSignal / analyze_pair
===========================================================================
Provee la interfaz que espera delta_composite.py (DeltaSignal, analyze_pair)
envolviendo el SatellizationEngine ya presente en sentinel_omega.core.snt_engine.

DeltaSignal mapea los campos de SatellizationResult a los atributos que usan
_compute_score(), _regime_label() y _build_narrative() en composite.py:
  - b            : exponente de la ley de potencia  (R(t)=a·t^b)
  - anomaly_score: desviación del b observado respecto al b ESPERADO para la
                   fricción del mercado (H01), normalizada [0,1]
  - confidence   : confianza compuesta del repo (H04): 0.5·R² + 0.3·anomalía
                   + 0.2·sig, con sig = 1.0 si p < 0.05 y 0.5 si no
  - regime       : cadena descriptiva del régimen (ej. "satellization_active")
  - direction    : "hub_dominates" | "shadow_leapfrog" | "balanced" (H05:
                   umbrales del repo; "balanced" sustituye a "equilibrium")
  - hub / shadow : nombres de los activos analizados
"""

from __future__ import annotations

import numpy as np
from dataclasses import dataclass
from typing import Optional

from sentinel_omega.core.snt_engine.satellization import (
    SatellizationEngine,
    DominanceRegime,
)
from sentinel_omega.core.snt_engine.friction import (
    FrictionLevel,
    FrictionProfile,
    InstitutionalFrictionCalculator,
)

_ENGINE = SatellizationEngine()
_FRICCION = InstitutionalFrictionCalculator()

# H01 (C-G1): el perfil de fricción del mercado, construido a partir de la
# banda que DOMAIN_BASELINES le asigna (crypto → LOW, stock_market → MEDIUM;
# mercado desconocido → MEDIUM, el default de B_EXPECTATIONS.get(level, 0.30)).
#
# FrictionProfile exige puntaje y componentes: se les pone el PUNTO MEDIO de
# la banda que `calculate()` mapea a ese nivel (ZERO [0, 0.1) → 0.05,
# LOW [0.1, 0.3) → 0.20, MEDIUM [0.3, 0.6) → 0.45, HIGH [0.6, 0.85) → 0.725,
# MAXIMUM [0.85, 1] → 0.925), el mismo valor en los tres componentes, de modo
# que puntaje == 0.4·densidad + 0.35·barreras + 0.25·inercia se cumple
# idénticamente y el nivel derivado del puntaje es el de la banda. El perfil
# es autoconsistente por construcción; además `anomaly_score` solo lee
# `.level` (vía `expected_b`), así que el puntaje no entra en la anomalía.
_PUNTAJE_MEDIO_BANDA = {
    FrictionLevel.ZERO: 0.05,
    FrictionLevel.LOW: 0.20,
    FrictionLevel.MEDIUM: 0.45,
    FrictionLevel.HIGH: 0.725,
    FrictionLevel.MAXIMUM: 0.925,
}


def _perfil_friccion(market: str) -> FrictionProfile:
    """Perfil de fricción del mercado según DOMAIN_BASELINES (H01)."""
    level = InstitutionalFrictionCalculator.DOMAIN_BASELINES.get(
        market, FrictionLevel.MEDIUM
    )
    puntaje = _PUNTAJE_MEDIO_BANDA[level]
    return FrictionProfile(
        level=level,
        score=puntaje,
        regulatory_density=puntaje,
        structural_barriers=puntaje,
        temporal_inertia=puntaje,
        domain=market,
    )


def _rolling_b(t: np.ndarray, h: np.ndarray, s: np.ndarray, ventana: int = 3) -> np.ndarray:
    """b por sub-ventana (paso 1) para el leapfrog del repo (H03).

    Ventana 3 = mínimo ajustable de una ley de potencia (2 parámetros + 1
    grado de libertad); paso 1 para maximizar el número de valores (n−2).
    Cada sub-ventana se ajusta con su t ABSOLUTO (el de la serie): el
    exponente b se define respecto al tiempo absoluto, y un t relativo
    (1, 2, 3) comprimiría la pendiente — una ventana en t = 5, 6, 7 con
    ratio t^0.3 ajustada contra (1, 2, 3) da b ≈ 0.09, no 0.3. Las
    ventanas que no ajustan (precios no positivos, < 3 puntos válidos) se
    saltan. Los b de 3 puntos son ruidosos, pero el criterio de leapfrog
    promedia mitades y Datos mide cuántos pares cruzan (auditoría §2).
    """
    valores = []
    for i in range(0, len(h) - ventana + 1):
        try:
            valores.append(
                _ENGINE.fit(t[i:i + ventana], h[i:i + ventana], s[i:i + ventana]).b
            )
        except Exception:
            continue
    return np.array(valores, dtype=float)


@dataclass
class DeltaSignal:
    """Resultado SNT para un par hub/shadow en el dominio financiero-geofísico."""
    hub: str
    shadow: str
    market: str
    b: float                   # exponente ley de potencia
    anomaly_score: float       # magnitud de la anomalía [0, 1]
    confidence: float          # confianza del ajuste  [0, 1]
    regime: str                # descripción del régimen
    direction: str             # "hub_dominates" | "shadow_leapfrog" | "balanced"
    r_squared: float = 0.0
    n: int = 0


def analyze_pair(
    hub_values: np.ndarray,
    shadow_values: np.ndarray,
    hub: str = "HUB",
    shadow: str = "SHADOW",
    market: str = "unknown",
) -> DeltaSignal:
    """
    Ajusta R(t) = a·t^b sobre la serie hub/shadow y devuelve un DeltaSignal.

    Parámetros
    ----------
    hub_values    : serie de precios del activo dominante (array 1-D)
    shadow_values : serie de precios del activo satélite (array 1-D)
    hub / shadow  : nombres de los activos
    market        : "crypto" | "stock_market" | otros

    Retorna DeltaSignal con:
      anomaly_score : |b − b_esperado(fricción del mercado)| / b_esperado,
                      saturado en [0, 1] (H01; el contrato de DeltaSignal es
                      [0, 1] y la fórmula del repo no lo garantiza: crypto
                      con b = 2.0 da |2−0.6|/0.6 = 2.33)
      direction     : leapfrog (cruce en la serie de b rodante) o b ≤ −0.1 →
                      "shadow_leapfrog"; b > 0.05 → "hub_dominates"; resto →
                      "balanced" (H03/H05, umbrales del repo)
      confidence    : 0.5·max(R², 0) + 0.3·min(anomalía, 1) + 0.2·sig, con
                      sig = 1.0 si p < 0.05 y 0.5 si no (H04, fórmula del repo)
    """
    hub_values = np.asarray(hub_values, dtype=float)
    shadow_values = np.asarray(shadow_values, dtype=float)

    n = min(len(hub_values), len(shadow_values))
    if n < 3:
        return DeltaSignal(
            hub=hub, shadow=shadow, market=market,
            b=0.0, anomaly_score=0.0, confidence=0.0,
            regime="insufficient_data", direction="balanced", n=n,
        )

    t = np.arange(1, n + 1, dtype=float)
    h = hub_values[:n]
    s = shadow_values[:n]

    try:
        result = _ENGINE.fit(t, h, s)
    except Exception:
        return DeltaSignal(
            hub=hub, shadow=shadow, market=market,
            b=0.0, anomaly_score=0.0, confidence=0.0,
            regime="fit_error", direction="balanced", n=n,
        )

    b = result.b
    r2 = max(0.0, result.r_squared)

    # H01 (C-G1): la anomalía se mide contra el b ESPERADO para la fricción
    # del mercado (crypto → LOW → 0.60; stock_market → MEDIUM → 0.30), no
    # contra |b| en crudo. El código anterior (min(1, |b|/2)) le daba la
    # misma anomalía a un b = 0.6 en crypto (lo esperado: anomalía 0) que a
    # un b = 0.6 en stock_market (el doble de lo esperado: anomalía 1.0).
    perfil = _perfil_friccion(market)
    anomaly_score = float(min(1.0, _FRICCION.anomaly_score(b, perfil)))

    # H03 (C-M3): el leapfrog del repo es un CRUCE en la serie de b (media
    # de la primera mitad > 0.1 y media de la segunda < −0.1), no un b
    # puntual < −0.1. Se estima la serie con b rodante (ventana 3, paso 1)
    # y se aplica detect_leapfrog cuando hay ≥ 4 valores (n ≥ 6).
    rolling = _rolling_b(t, h, s)
    leapfrog = bool(_ENGINE.detect_leapfrog(rolling)) if len(rolling) >= 4 else False

    # H05 (C-M5): umbrales del repo — leapfrog o b ≤ −0.1 → shadow_leapfrog;
    # b > 0.05 → hub_dominates; resto → "balanced" (antes "equilibrium", y
    # el umbral de hub era 0.1).
    if leapfrog or b <= -0.1:
        direction = "shadow_leapfrog"
    elif b > 0.05:
        direction = "hub_dominates"
    else:
        direction = "balanced"

    # H04 (C-M4): confianza del repo — 0.5·max(R², 0) + 0.3·min(anomalía, 1)
    # + 0.2·sig, con sig = 1.0 si p < 0.05 y 0.5 si no. OJO: sig es la
    # BANDERA binaria de significancia, no el p-valor en crudo (la frase
    # suelta de la auditoría "el p-valor como sig" se corrige con la
    # extracción del repo, delta/delta_engine.py:77-81). Se redondea a 4
    # decimales como el resto del archivo (el repo redondea a 3).
    sig = 1.0 if result.p_value < 0.05 else 0.5
    confidence = 0.5 * r2 + 0.3 * min(anomaly_score, 1.0) + 0.2 * sig
    confidence = float(min(1.0, max(0.0, confidence)))

    regime = result.regime.value  # string from DominanceRegime enum

    return DeltaSignal(
        hub=hub,
        shadow=shadow,
        market=market,
        b=round(b, 4),
        anomaly_score=round(anomaly_score, 4),
        confidence=round(confidence, 4),
        regime=regime,
        direction=direction,
        r_squared=round(r2, 4),
        n=n,
    )
