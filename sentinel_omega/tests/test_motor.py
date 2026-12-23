"""Motor Delta (H01–H05) — tests del paquete motor+ONNX.

Verifican las correcciones del §7 ítem 3 contra el repo SNT, con números
calculados a mano (no con el propio código bajo test):

  H01 (C-G1): la anomalía se mide contra el b ESPERADO para la fricción del
      mercado (crypto → LOW → 0.60; stock_market → MEDIUM → 0.30). La misma
      serie da anomalía 0.0 en crypto y 1.0 en stock_market.
  H02 (C-M2): por encima de b = 1 ningún régimen se afirma (RC1 2026-10-02):
      UNCLASSIFIED; las bandas ROCHE_RADIUS/EXTREME quedan retiradas.
  H03 (C-M3): el leapfrog es un CRUCE en la serie de b rodante (mitad
      temprana > 0.1 y mitad tardía < −0.1), no un b puntual < −0.1.
  H04 (C-M4): confianza = 0.5·max(R²,0) + 0.3·min(anomalía,1) + 0.2·sig,
      con sig = 1.0 si p < 0.05 y 0.5 si no (bandera, no el p-valor).
  H05 (C-M5): umbrales del repo — leapfrog o b ≤ −0.1 → shadow_leapfrog;
      b > 0.05 → hub_dominates; resto → "balanced" (antes "equilibrium").

Los tests discriminadores FALLAN con el código original (ver REPORTE):
la anomalía vieja (min(1, |b|/2)) no distingue mercados, el régimen viejo
emite ROCHE_RADIUS/EXTREME, la dirección vieja no conoce el cruce ni el
umbral 0.05, y la confianza vieja era solo R².
"""

import numpy as np

from sentinel_omega.core.delta_enriched.delta_engine import (
    DeltaSignal,
    analyze_pair,
)
from sentinel_omega.core.delta_enriched.composite import (
    GeophysicalContext,
    _regime_label,
)
from sentinel_omega.core.snt_engine.friction import FrictionLevel
from sentinel_omega.core.snt_engine.satellization import (
    DominanceRegime,
    SatellizationEngine,
)

ENGINE = SatellizationEngine()


def _serie(b, n=50, a=2.0):
    """hub/shadow con ratio exacto a·t^b (shadow constante 100). El ajuste
    recupera b exacto, R² = 1.0 y p ≈ 0 (sig = 1.0)."""
    t = np.arange(1, n + 1, dtype=float)
    shadow = np.full(n, 100.0)
    hub = 100.0 * a * np.power(t, b)
    return hub, shadow


def _serie_cruce(n=30):
    """Ratio que sube como t^0.3 hasta t=15 y luego cae como (t/15)^-0.2
    (continuo en el codo). El b de toda la serie es positivo, pero la serie
    de b rodante cruza: mitades ~0.3 / ~-0.2 → leapfrog del repo."""
    t = np.arange(1, n + 1, dtype=float)
    shadow = np.full(n, 100.0)
    ratio = np.where(
        t <= 15,
        np.power(t, 0.3),
        np.power(15.0, 0.3) * np.power(t / 15.0, -0.2),
    )
    return 100.0 * ratio, shadow


def _senal(direction, b):
    return DeltaSignal(
        hub="HUB", shadow="SHD", market="crypto",
        b=b, anomaly_score=0.5, confidence=0.5,
        regime="satellization_active", direction=direction,
    )


# ── H01: anomalía contra el b esperado por fricción ──────────────────


def test_h01_misma_serie_distinto_mercado():
    """Discriminador H01: b = 0.6 es LO ESPERADO en crypto (anomalía 0) y
    el DOBLE de lo esperado en stock_market (anomalía 1.0). El código viejo
    daba 0.3 en los dos (min(1, |b|/2))."""
    hub, shadow = _serie(0.6)
    crypto = analyze_pair(hub, shadow, market="crypto")
    assert abs(crypto.anomaly_score - 0.0) < 1e-3, crypto.anomaly_score
    equity = analyze_pair(hub, shadow, market="stock_market")
    assert abs(equity.anomaly_score - 1.0) < 1e-3, equity.anomaly_score


def test_h01_mercado_desconocido_es_medium():
    """Mercado desconocido → MEDIUM (default de B_EXPECTATIONS): b = 0.3
    es lo esperado → anomalía 0, igual que en stock_market."""
    hub, shadow = _serie(0.3)
    assert abs(analyze_pair(hub, shadow, market="unknown").anomaly_score) < 1e-3
    assert abs(analyze_pair(hub, shadow, market="stock_market").anomaly_score) < 1e-3


def test_h01_anomalia_satura_en_uno():
    """Crypto con b = 2.0: |2−0.6|/0.6 = 2.33, fuera del contrato [0,1] —
    se satura en 1.0 (igual que saturaba el código viejo, ahora medido
    contra el esperado)."""
    hub, shadow = _serie(2.0)
    sig = analyze_pair(hub, shadow, market="crypto")
    assert sig.anomaly_score == 1.0, sig.anomaly_score
    assert sig.regime == "unclassified"  # H02, al nivel de analyze_pair


def test_h01_perfil_friccion_autoconsistente():
    """El perfil construido es autoconsistente: puntaje == 0.4·rd + 0.35·sb
    + 0.25·ti (los tres componentes valen el punto medio de la banda) y el
    nivel que `calculate()` deriva de esos componentes es el de la banda."""
    from sentinel_omega.core.delta_enriched.delta_engine import (
        _FRICCION,
        _perfil_friccion,
    )
    for market, level in (
        ("crypto", FrictionLevel.LOW),
        ("stock_market", FrictionLevel.MEDIUM),
        ("unknown", FrictionLevel.MEDIUM),
        ("sovereign", FrictionLevel.HIGH),
    ):
        perfil = _perfil_friccion(market)
        assert perfil.level == level, (market, perfil.level)
        assert perfil.domain == market
        recompuesto = (
            0.4 * perfil.regulatory_density
            + 0.35 * perfil.structural_barriers
            + 0.25 * perfil.temporal_inertia
        )
        assert abs(recompuesto - perfil.score) < 1e-12
        assert _FRICCION.calculate(
            perfil.regulatory_density,
            perfil.structural_barriers,
            perfil.temporal_inertia,
        ).level == level


# ── H02: por encima de b = 1, sin clasificar ─────────────────────────


def test_h02_regimen_b_mayor_uno_sin_clasificar():
    assert ENGINE._classify_regime(2.5) == DominanceRegime.UNCLASSIFIED
    assert ENGINE._classify_regime(1.5) == DominanceRegime.UNCLASSIFIED
    assert ENGINE._classify_regime(0.5) == DominanceRegime.SATELLIZATION_ACTIVE
    assert ENGINE._classify_regime(0.1) == DominanceRegime.SATELLIZATION_GRADUAL
    assert ENGINE._classify_regime(0.0) == DominanceRegime.EQUILIBRIUM
    assert ENGINE._classify_regime(-0.2) == DominanceRegime.CONVERGENCE


def test_h02_enum_retirados_siguen_existiendo():
    """ROCHE_RADIUS y EXTREME siguen en el enum (compatibilidad: el mapa de
    colores del dashboard las referencia); solo dejan de emitirse."""
    assert DominanceRegime.ROCHE_RADIUS.value == "roche_radius"
    assert DominanceRegime.EXTREME.value == "extreme"
    assert DominanceRegime.UNCLASSIFIED.value == "unclassified"


# ── H03: leapfrog = cruce en la serie de b ──────────────────────────


def test_h03_detect_leapfrog_mitades():
    assert ENGINE.detect_leapfrog(np.array([0.3, 0.3, -0.2, -0.2])) is True
    assert ENGINE.detect_leapfrog(np.array([0.3, 0.3, 0.3, 0.3])) is False
    assert ENGINE.detect_leapfrog(np.array([0.3, -0.1])) is False
    assert ENGINE.detect_leapfrog(np.array([0.3, -0.2, -0.2])) is False
    # Umbral tardío estricto (< −0.1): −0.1 exacto no cruza. Con 4 valores
    # la media de la mitad tardía es exacta (media de dos valores iguales);
    # con 15 valores el ruido de coma flotante movería la frontera.
    assert ENGINE.detect_leapfrog(np.array([0.3, 0.3, -0.1, -0.1])) is False


def test_h03_analyze_pair_leapfrog_por_cruce():
    """Discriminador H03: el b de toda la serie es POSITIVO (> −0.1), así
    que el código viejo no etiquetaría leapfrog; el nuevo lo detecta por
    el cruce de la serie de b rodante."""
    hub, shadow = _serie_cruce()
    sig = analyze_pair(hub, shadow, market="crypto")
    assert sig.b > -0.1, sig.b  # la etiqueta NO viene de b
    from sentinel_omega.core.delta_enriched.delta_engine import _rolling_b
    t = np.arange(1, 31, dtype=float)
    rolling = _rolling_b(t, hub, shadow)
    assert len(rolling) >= 4
    half = len(rolling) // 2
    assert float(np.mean(rolling[:half])) > 0.1
    assert float(np.mean(rolling[half:])) < -0.1
    assert sig.direction == "shadow_leapfrog", sig.direction


def test_h03_analyze_pair_sin_cruce():
    """Sin cruce no hay leapfrog: b = 0.3 → hub_dominates; b = −0.3 →
    shadow_leapfrog POR b (no por cruce)."""
    hub, shadow = _serie(0.3)
    assert analyze_pair(hub, shadow, market="crypto").direction == "hub_dominates"
    hub, shadow = _serie(-0.3)
    assert analyze_pair(hub, shadow, market="crypto").direction == "shadow_leapfrog"


# ── H04: confianza compuesta del repo ────────────────────────────────


def test_h04_confianza_formula_repo():
    """Discriminador H04: serie exacta b = 0.5 en crypto — R² = 1.0,
    anomalía = |0.5−0.6|/0.6 = 0.1667, sig = 1.0 (p ≈ 0) →
    confianza = 0.5·1 + 0.3·0.1667 + 0.2·1 = 0.75. El código viejo
    devolvía R² = 1.0."""
    hub, shadow = _serie(0.5)
    sig = analyze_pair(hub, shadow, market="crypto")
    assert abs(sig.r_squared - 1.0) < 1e-3
    assert abs(sig.anomaly_score - 0.1667) < 1e-3
    assert abs(sig.confidence - 0.75) < 1e-3, sig.confidence
    assert sig.confidence != sig.r_squared


def test_h04_confianza_sig_cero_coma_cinco():
    """Serie sin señal (ruido, semilla fija): p ≥ 0.05 → sig = 0.5 y la
    confianza usa 0.2·0.5. La aserción sobre p es auto-validante: si la
    semilla diese p < 0.05, el test falla en voz alta, no pasa en silencio
    con el sig equivocado."""
    rng = np.random.default_rng(42)
    t = np.arange(1, 51, dtype=float)
    ratio = 5.0 + rng.normal(0, 0.5, len(t))
    ratio = np.maximum(ratio, 0.01)
    shadow = np.full(50, 100.0)
    hub = 100.0 * ratio
    directo = ENGINE.fit(t, hub, shadow)
    assert directo.p_value >= 0.05, directo.p_value
    sig = analyze_pair(hub, shadow, market="crypto")
    esperado = (
        0.5 * max(sig.r_squared, 0.0)
        + 0.3 * min(sig.anomaly_score, 1.0)
        + 0.2 * 0.5
    )
    assert abs(sig.confidence - esperado) < 1e-3, (sig.confidence, esperado)


# ── H05: umbrales del repo + "balanced" ──────────────────────────────


def test_h05_direccion_umbrales_repo():
    """Fronteras exactas (el ajuste redondea b a 4 decimales, así que el
    ruido de coma flotante no mueve la frontera): b = 0.05 → balanced
    (estricto >); b = −0.1 → shadow_leapfrog (≤); b = −0.099 → balanced."""
    assert analyze_pair(*_serie(0.06), market="crypto").direction == "hub_dominates"
    assert analyze_pair(*_serie(0.051), market="crypto").direction == "hub_dominates"
    assert analyze_pair(*_serie(0.05), market="crypto").direction == "balanced"
    assert analyze_pair(*_serie(-0.1), market="crypto").direction == "shadow_leapfrog"
    assert analyze_pair(*_serie(-0.099), market="crypto").direction == "balanced"


def test_h05_direccion_datos_insuficientes_y_error():
    assert analyze_pair(
        np.array([1.0, 2.0]), np.array([1.0, 2.0]), market="crypto"
    ).direction == "balanced"
    assert analyze_pair(
        np.array([1.0, 2.0]), np.array([1.0, 2.0]), market="crypto"
    ).regime == "insufficient_data"
    sin_ajuste = analyze_pair(
        np.zeros(10), np.ones(10), market="crypto"
    )
    assert sin_ajuste.direction == "balanced"
    assert sin_ajuste.regime == "fit_error"


def test_h05_regime_label_vocabulario_propio():
    """Las etiquetas del composite son vocabulario PROPIO (documentado, no
    cambiado). INDEX_LAG usa b ≤ −0.1: con b = −0.1 exacto el código viejo
    (<) NO etiquetaba."""
    geo = GeophysicalContext()
    assert _regime_label(_senal("shadow_leapfrog", -0.3), None, geo) == "ALT_SEASON"
    assert _regime_label(_senal("hub_dominates", 0.6), None, geo) == "BTC_DOMINANCE"
    assert _regime_label(None, _senal("shadow_leapfrog", -0.3), geo) == "SECTOR_BREAKOUT"
    assert _regime_label(None, _senal("balanced", -0.15), geo) == "INDEX_LAG"
    assert _regime_label(None, _senal("balanced", -0.1), geo) == "INDEX_LAG"
    assert _regime_label(None, _senal("balanced", -0.05), geo) == "EQUILIBRIUM"
    assert _regime_label(None, None, geo) == "EQUILIBRIUM"
    assert _regime_label(None, None, GeophysicalContext(storm_active=True)) == "GEOSTORM"
    assert _regime_label(None, None, GeophysicalContext(schumann_anomaly=True)) == "SCHUMANN_SHIFT"
