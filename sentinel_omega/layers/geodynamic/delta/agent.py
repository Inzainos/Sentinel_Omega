"""
Delta Agent — Financial Cross-Correlation & Earth Sentiment
Sources: Crypto (Binance, CoinGecko), Bolsa (Yahoo, VIX), Fear & Greed
Variables: BTC dominance, VIX, yield spread, Fear & Greed, sector topology
Training window: 10 years
Role: CONTEXT provider — never a seismic-alert vote

The "humor de la tierra" — market fear, social sentiment, and financial stress
often shift before or during major natural events. Delta captures these signals
for cross-correlation against the Schumann baseline (via Padre).

Honestidad de rol (v2.5.1):
  - Delta NUNCA emite ALERT al consenso: su techo es WATCH. El estrés
    financiero es contexto correlacionable, no evidencia sísmica directa —
    un VIX en 45 no vota por un sismo, solo enriquece la firma del Padre.
  - Se eliminó el "friction" institucional hardcodeado (0.4/0.3/0.5): eran
    constantes inventadas que inflaban el score compuesto sin dato real
    detrás. El score compuesto ahora sale solo de entradas medidas
    (Fear&Greed, VIX, curva de rendimientos). Los «bonos de topología»
    cripto/sectorial que se añadieron después corrieron la misma suerte el
    2026-10-09: medidos, disparaban en 2.674/2.674 ciclos (b estructural de
    -4,85 contra umbral -0,2; concentration en dólares crudos contra 0,7) y
    dejaban el compuesto clavado en 0,300 --- un desplazamiento aditivo fijo
    con cara de señal. Ver analyze().
"""

import numpy as np
import math
from typing import Any, Dict, Optional

import logging

from sentinel_omega.core.shared.agent_base import (
    AgentSignal,
    BaseAgent,
    SignalType,
    valor_medido,
)
from sentinel_omega.core.snt_engine import SatellizationEngine, NBodyMatrix


logger = logging.getLogger(__name__)


def _n(v, dec: int) -> str:
    """Formatea un número que puede ser None, sin fingir un cero."""
    return "sin dato" if v is None else f"{float(v):.{dec}f}"


class DeltaAgent(BaseAgent):

    TRAINING_YEARS = 10

    def __init__(self):
        super().__init__(name="delta", layer="geodynamic")
        self._snt = SatellizationEngine()
        self._nbody = NBodyMatrix()

        self._ingested: bool = False
        self._fear_greed: Optional[float] = None
        self._vix: Optional[float] = None
        self._btc_dominance: Optional[float] = None
        self._yield_spread: Optional[float] = None
        self._sector_values: Dict[str, float] = {}
        self._crypto_ratios: Dict[str, float] = {}
        # P1 / H06 opción A (GO del Capitán 2026-12-14): composite del Delta
        # enriquecido (`delta_composite_score` del pipeline). None = no medido.
        self._composite: Optional[float] = None

    def ingest(self, data: Dict[str, Any]) -> None:
        # Sin respaldos fabricados (2026-09-26, auditoría). Los cuatro valores
        # por defecto describían un mercado NORMAL --- miedo 50, VIX 20,
        # dominancia 0,5 y spread 0,5 --- y la decisión los leía como medidos:
        # `if self._yield_spread < 0` con el 0,5 de relleno concluye «curva no
        # invertida» sin haber consultado nada. Delta no tiene fuente financiera
        # desde el 2026-01-01, así que venía decidiendo con los cuatro inventados.
        self._fear_greed = valor_medido(data, "fear_greed")
        self._vix = valor_medido(data, "vix")
        self._btc_dominance = valor_medido(data, "btc_dominance")
        self._yield_spread = valor_medido(data, "yield_spread")
        self._sector_values = data.get("sector_market_caps", {})
        self._crypto_ratios = data.get("crypto_ratios", {})
        _c = valor_medido(data, "delta_composite_score")
        try:
            _c = float(_c) if _c is not None else None
        except (TypeError, ValueError):
            _c = None
        self._composite = _c if _c is not None and math.isfinite(_c) else None
        self._ingested = True
        self.logger.info(
            f"Delta: FGI={_n(self._fear_greed, 0)}, VIX={_n(self._vix, 1)}, "
            f"BTC_dom={_n(self._btc_dominance, 3)}, "
            f"spread={_n(self._yield_spread, 2)}"
        )

    def _market_fear_score(self) -> float:
        score = 0.0
        if self._fear_greed is not None:
            if self._fear_greed < 20:
                score += 0.4
            # F-DELTA-4 (2026-11-13): la codicia extrema pesa lo mismo que
            # el miedo extremo (0.4): antes 0.3 quedaba por debajo del
            # umbral WATCH 0.35 que el propio comentario promete para
            # "al menos UNA fuente extrema".
            elif self._fear_greed > 80:
                score += 0.4
        if self._vix is not None:
            if self._vix > 35:
                score += 0.4
            elif self._vix < 12:
                score += 0.2
        # Sin spread NO se suma ni se descarta: no medir no es «curva normal».
        if self._yield_spread is not None and self._yield_spread < 0:
            score += 0.2
        return min(1.0, score)

    def _crypto_topology(self) -> Dict[str, Any]:
        if not self._crypto_ratios or len(self._crypto_ratios) < 3:
            return {"signal": SignalType.NEUTRAL, "confidence": 0.3, "b": 0.0}

        hub = max(self._crypto_ratios, key=self._crypto_ratios.get)
        result = self._nbody.analyze(self._crypto_ratios, hub)

        if result.power_law_b > 0.5:
            return {"signal": SignalType.BEARISH, "confidence": 0.65, "b": result.power_law_b}
        elif result.power_law_b < -0.2:
            return {"signal": SignalType.BULLISH, "confidence": 0.6, "b": result.power_law_b}
        return {"signal": SignalType.NEUTRAL, "confidence": 0.3, "b": result.power_law_b}

    def _sector_topology(self) -> Dict[str, Any]:
        if not self._sector_values or len(self._sector_values) < 3:
            return {"concentration": 0.0}

        hub = max(self._sector_values, key=self._sector_values.get)
        result = self._nbody.analyze(self._sector_values, hub)
        return {
            "power_law_b": result.power_law_b,
            "concentration": result.composite_gradient,
        }

    def analyze(self) -> AgentSignal:
        fear_score = self._market_fear_score()
        crypto_topo = self._crypto_topology()
        sector_topo = self._sector_topology()

        # Score compuesto = SOLO el miedo medido. Los dos «bonos de topología»
        # que vivían aquí (2026-10-08) eran un desplazamiento aditivo fijo sin
        # información, medido el 2026-10-09 sobre 2.674 ciclos:
        #
        #   * crypto: `power_law_b` sobre precios RELATIVOS A BTC es
        #     estructuralmente empinado --- medido en vivo: b = -4,85 contra un
        #     umbral de -0,2. Disparó en 2.674/2.674 ciclos: BEARISH/BULLISH
        #     siempre, no describe nada.
        #   * sector: `concentration` guarda `composite_gradient` en DÓLARES
        #     CRUDOS (~8×10⁹ de close×volumen) y se comparaba contra 0,7
        #     --- una fracción. Tautología: 8×10⁹ > 0,7 no puede ser falso.
        #
        # Juntos dejaban `combined` clavado en 0,300 --- una delta de Dirac,
        # exactamente 0,05 por debajo de su propio umbral de WATCH. Un valor
        # constante no discrimina nada (regla 8). Se quitan; `crypto_b` y
        # `sector_concentration` siguen en `signal_data` para que, si algún
        # día se les encuentra una distribución calibrada, haya con qué.
        #
        # Umbrales sobre fear_score (0-1, suma de fuentes extremas medidas):
        #   0,35 = al menos UNA fuente extrema (FGI<20, FGI>80, VIX>35…)  -> WATCH
        #   0,60 = al menos una y media (extrema + curva invertida) -> WATCH fuerte (techo)
        combined = fear_score

        signal_data = {
            "fear_greed": self._fear_greed,
            "vix": self._vix,
            "btc_dominance": self._btc_dominance,
            "yield_spread": self._yield_spread,
            "market_fear_score": fear_score,
            "crypto_b": crypto_topo.get("b", 0.0),
            "sector_concentration": sector_topo.get("concentration", 0.0),
            "delta_composite": self._composite,
        }

        # Diagnóstico: delta emitió NEUTRAL en 1.815 ciclos seguidos. Registra
        # el compuesto y sus entradas para ver si es calma real o señal rota.
        logger.info(
            "DELTA diag: combined=%.3f fear=%.3f vix=%s spread=%s | "
            "umbral WATCH fuerte(>=0.6) moderado(>0.35)",
            combined, fear_score, _n(self._vix, 1), _n(self._yield_spread, 2),
        )

        # F-DELTA-4 (2026-11-13): `>= 0.6`, no `> 0.6`: FGI<20 (0.4) +
        # spread<0 (0.2) = 0.6 exacto es un WATCH fuerte, no un borde que
        # se cae. Mismo patrón que el FGI=20.0 del scanner: los bordes
        # estaban mal puestos.
        if combined >= 0.6:
            reasons = []
            if fear_score > 0.5:
                reasons.append(f"market fear ({fear_score:.2f})")
            if self._vix is not None and self._vix > 35:
                reasons.append(f"VIX extreme ({self._vix:.1f})")
            if self._yield_spread is not None and self._yield_spread < 0:
                reasons.append("yield curve inverted")
            sin_dato = [n for n, v in (("VIX", self._vix),
                                       ("spread", self._yield_spread),
                                       ("FGI", self._fear_greed))
                        if v is None]
            if sin_dato:
                reasons.append(f"sin dato: {', '.join(sin_dato)}")
            # Techo WATCH: el estrés financiero es CONTEXTO para el Padre, no
            # evidencia sísmica.
            #
            # Hasta el 2026-09-26 este comentario decía exactamente eso y la
            # línea siguiente emitía ALERT. Tres fuentes no concordaban:
            #
            #   este comentario        -> «nunca un voto de ALERT sísmico»
            #   infrastructure/pipeline/layer_runners.py:664 -> SIN_ALERTA = {"delta"}
            #   CLAUDE.md              -> «ALERT si combined>0.6»
            #
            # Y el tope de `SIN_ALERTA` sólo capa la rama ONNX
            # (`permitir_alerta`), así que la regla podía emitir ALERT cuando el
            # modelo callaba --- es decir, el techo se caía justo cuando delta
            # tenía menos datos. Era un hueco latente: en fase viva delta nunca
            # alarmó (2.464 neutral, 0 alert), y los 65.232 «alert» de la fase
            # de reconocimiento son del arnés de entrenamiento, que registra
            # `alert` para los OCHO bots al reproducir eventos conocidos.
            #
            # La confianza se conserva: un estrés fuerte (combined >= 0,6) sigue
            # valiendo más que el WATCH moderado de abajo, y esa diferencia es
            # información que el Padre usa.
            return self.emit_signal(
                SignalType.WATCH, self._modular_opcion_a(min(0.5 + combined * 0.3, 0.8), signal_data),
                data=signal_data,
                reasoning=(
                    f"Financial stress (contexto, techo WATCH): "
                    f"{', '.join(reasons) or 'elevated composite'}"
                ),
            )

        if combined > 0.35:
            return self.emit_signal(
                SignalType.WATCH, self._modular_opcion_a(0.4 + combined * 0.2, signal_data),
                data=signal_data,
                reasoning=f"Moderate financial anomaly (score={combined:.2f})",
            )

        # «Normal bounds» solo si se midió algo. Sin una sola fuente ---
        # y delta no tiene fuente financiera desde el 2026-01-01 --- decir
        # «mercados dentro de lo normal» es afirmar lo que no se consultó.
        medidos = [v for v in (self._fear_greed, self._vix,
                               self._btc_dominance, self._yield_spread)
                   if v is not None]
        if not medidos:
            return self.emit_signal(
                SignalType.NO_SIGNAL, 0.0,
                data=signal_data,
                reasoning="Sin datos financieros: no se midió nada",
            )
        return self.emit_signal(
            SignalType.NEUTRAL, 0.3,
            data=signal_data,
            reasoning="Financial markets within normal bounds",
        )

    def _modular_opcion_a(self, conf_regla: float, signal_data: Dict[str, Any]) -> float:
        """P1 / H06 opción A: el composite enriquecido modula la confianza del
        WATCH — conf′ = conf_regla × composite (definición M1 del estudio
        `docs/ESTUDIO_SATURA_H06_2026-11-26.md` §2.2). El voto (WATCH) y el
        techo NO cambian; la fuerza (moderado/fuerte) depende solo de
        `combined`. Sin composite medido la confianza queda como la regla
        (no se inventa un factor). GO del Capitán 2026-12-14, sabiendo que la
        medición del día (1,653 ciclos) da Δ composite WATCH−NEUTRAL 0.003.
        """
        signal_data["conf_regla"] = conf_regla
        if self._composite is None:
            signal_data["conf_modulada_opcion_a"] = False
            return conf_regla
        signal_data["conf_modulada_opcion_a"] = True
        return max(0.0, min(1.0, conf_regla * self._composite))

    def health_check(self) -> bool:
        # Flag explícito: VIX==20.0 o FGI==50.0 exactos son valores válidos,
        # no evidencia de "sin datos".
        return self._ingested
