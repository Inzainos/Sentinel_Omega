"""D-CRIT-1 (2026-12-07): umbral CRITICO recalibrado a la banda ALTA MINI ≥29 (r ≥ 2.9).

Antes: TH_RISK_CRIT = 0.75 (7.5 MINI), por debajo de la media del Fantasma
(12.88) — CRITICO en el 92.8% de los ciclos históricos (99.6% hoy).
Después: TH_RISK_CRIT = 2.9 (29 MINI) — CRITICO en el 4.7% histórico, 0 hoy.

Se ancla a la FUNCIÓN (el tipo de alerta que devuelve), no a la ortografía
del mensaje (regla 12 del AGENTS.md del repo).
"""
from sentinel_omega.infrastructure.api.telegram import (
    TH_RISK_CRIT,
    format_centinela_threat,
)


def _tipo(risk, bz=1.0, wind=500.0):
    r = format_centinela_threat(risk=risk, bz=bz, wind=wind)
    return r[0] if r is not None else None


def test_umbral_critico_es_2_9():
    """El default del código es 2.9 (29 MINI), no 0.75."""
    assert TH_RISK_CRIT == 2.9


def test_bajo_el_umbral_no_es_critico():
    """28.0 MINI (r=2.8) ya no es CRITICO; cae a ADVERTENCIA (r >= 0.60)."""
    assert _tipo(28.0) == "ADVERTENCIA"


def test_en_el_umbral_si_es_critico():
    """29.0 MINI (r=2.9) es CRITICO."""
    assert _tipo(29.0) == "CRITICO"


def test_ciclo_30705_ya_no_es_critico():
    """El ciclo 30705 (Fantasma 12.81 MINI, r=1.28) era CRITICO con 0.75;
    con 2.9 es ADVERTENCIA."""
    assert _tipo(12.81, bz=1.17, wind=543.5) == "ADVERTENCIA"


def test_umbral_viejo_ya_no_dispara():
    """7.5 MINI (r=0.75, el umbral viejo) ya no es CRITICO."""
    assert _tipo(7.5) == "ADVERTENCIA"


def test_grieta_y_tormenta_intactas():
    """D-CRIT-1 no toca GRIETA ni TORMENTA (orden y umbrales sin cambio)."""
    assert _tipo(12.0, bz=-6.0, wind=500.0) == "GRIETA"
    assert _tipo(12.0, bz=1.0, wind=650.0) == "TORMENTA"


def test_advertencia_intacta():
    """El umbral WARN (0.60) no cambia: r=1.0 sigue siendo ADVERTENCIA."""
    assert _tipo(10.0) == "ADVERTENCIA"
