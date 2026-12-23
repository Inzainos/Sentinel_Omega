"""
Sentinel Omega — Master Orchestrator
Precursor detection platform for natural events.

Architecture:
  Agents (Alfa-1, Alfa-2, Beta-1, Beta-2, Delta, Omega, Padre) in a single system.
  Everything correlates against Schumann resonance (Beta-1) — the heartbeat of the Earth.
  Hierarchical validation: #2 → #1 → Padre → cross-family check + Omega dual-ask.

Pipeline: Real API connectors → Data Pipeline → Agent ingest() → Consensus → Risk
Alerts: Telegram dispatch when precursor risk is elevated
"""

import logging
import os
import sqlite3
import time
from typing import Any, Dict, List, Optional
from dataclasses import dataclass, field

from sentinel_omega.config.sentinel_config import SentinelOmegaConfig
from sentinel_omega.core.shared.agent_base import AgentSignal, ConsensusResult, SignalType
from sentinel_omega.core.precursor.risk_calculator import PrecursorRisk, format_risk_report
from sentinel_omega.infrastructure.api.telegram import (
    send_alert,
    dispatch_cycle_alerts,
    send_alert_gated,
    format_consensus_alert,
    format_omega_dual_ask,
    format_precursor_alert,
)
from sentinel_omega.core.precursor.muro_cinco_eventos import format_muro_report

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [SENTINEL-OMEGA] %(levelname)s %(message)s",
)
logger = logging.getLogger(__name__)


@dataclass
class SystemStatus:
    is_online: bool = False
    last_consensus: Optional[ConsensusResult] = None
    last_precursor_risk: Optional[PrecursorRisk] = None
    # A4 (tuning P0-C, 2026-11-10): ciclo que produjo `last_precursor_risk`.
    # El launcher solo persiste el risk si este sello == ciclo actual; sin
    # él, un ciclo fallido re-persistía el risk rancio del ciclo anterior
    # (133 "Cycle failed" medidos: 80×300 s + 53×420 s, verificación p. 2).
    last_risk_cycle: int = 0
    last_muro: Optional[Any] = None
    active_precursors: List[str] = field(default_factory=list)
    uptime_s: float = 0.0
    total_signals: int = 0
    cycle_count: int = 0
    alerts_dispatched: int = 0
    # Alertas de ESTE ciclo. `alerts_dispatched` es el acumulado del proceso
    # (para el log); TBL_CICLOS guardaba ese acumulado como si fuera del
    # ciclo (76, 71, 66… medido 2026-12-22) y `reporte_periodico` lo SUMA por
    # día, inflando las alertas. Se pone en 0 al empezar cada ciclo.
    alerts_cycle: int = 0


class SentinelOrchestrator:

    def __init__(self, config: SentinelOmegaConfig):
        self.config = config
        self._start_time = time.time()
        self._status = SystemStatus()
        self._runner = None

        logger.info(f"=== {config.project_name} v{config.version} ===")
        logger.info(f"Author: {config.author}")
        logger.info("Architecture: multi-agent — hierarchical cross-family consensus")

    def _leer_go_alfa2(self) -> tuple[Optional[float], Optional[Dict], Optional[Dict]]:
        """Una conexión read-only para el contexto solar/térmico del despacho.

        Devuelve (xray_max_24h, goes_flare, alfa2_thermal):
          - xray_max: MAX(flux_max) de tbl_xray_vivo en 24 h — alimenta la
            alerta FULGURACION_* de dispatch_cycle_alerts.
          - goes_flare: detalle de la hora pico (flux máx/medio/banda) para
            enriquecer el parte del Centinela; None si no hay ≥ clase C.
          - alfa2_thermal: zonas con anomalía térmica sin precedente en el
            último bloque satelital; None si no hay ninguna.

        Ruta de DB con el patrón de ConsensoVigilante (`SENTINEL_DB` + default
        canónico). La ruta NO sale de la config — `SentinelOmegaConfig` no
        expone `database_path`/`db_path`, y un getattr silencioso devolvía
        None (hallado 2026-10-19: la alerta de fulguración jamás despachó
        por esto, probado contra MockConfig en vez de la config real).
        Sin dato = None (regla 7: sin medición no se informa).
        """
        xray_max: Optional[float] = None
        goes_flare: Optional[Dict] = None
        alfa2_thermal: Optional[Dict] = None
        # Puerto compartido (2026-10-20, ítem 2 del plan de mejoras): la ruta
        # ya NO se inventa desde la config (SentinelOmegaConfig no la expone
        # — bug del 10-19) ni se duplica hardcodeada: sale del mismo módulo
        # que usan vigilante y dashboard.
        from sentinel_omega.infrastructure.database.ruta_db import ruta_db_canonica
        db_path = str(ruta_db_canonica())
        if not db_path or not os.path.exists(db_path):
            return xray_max, goes_flare, alfa2_thermal
        try:
            conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5.0)
        except sqlite3.Error:
            return xray_max, goes_flare, alfa2_thermal
        try:
            row = conn.execute(
                "SELECT flux_max, flux_avg, banda FROM tbl_xray_vivo "
                "WHERE banda='0.1-0.8nm' "
                "AND timestamp_blk >= datetime('now', '-24 hours') "
                "ORDER BY flux_max DESC LIMIT 1"
            ).fetchone()
            if row and row[0] is not None:
                xray_max = float(row[0])
                if xray_max >= 1e-6:
                    goes_flare = {
                        "flux_max": xray_max,
                        "xray_mean": float(row[1] or 0),
                        "banda": row[2],
                    }
            row = conn.execute(
                "SELECT COUNT(*), MAX(thermal_anomalies) "
                "FROM tbl_cobertura_satelital "
                "WHERE timestamp_blk = (SELECT MAX(timestamp_blk) "
                "                       FROM tbl_cobertura_satelital) "
                "AND thermal_anomalies > 0"
            ).fetchone()
            if row and row[0]:
                alfa2_thermal = {
                    "zones_with_anomalies": int(row[0]),
                    "max_anomalies": int(row[1] or 0),
                }
        except sqlite3.Error as exc:
            logger.warning("lectura GOES/Alfa-2 para despacho falló: %s", exc)
        finally:
            conn.close()
        return xray_max, goes_flare, alfa2_thermal

    @classmethod
    def create_with_live_pipelines(cls, config: SentinelOmegaConfig) -> "SentinelOrchestrator":
        """Factory: creates orchestrator with real API-backed layer runner."""
        from sentinel_omega.infrastructure.pipeline.layer_runners import (
            GeodynamicLayerRunner,
        )

        orch = cls(config)
        orch._runner = GeodynamicLayerRunner()
        orch._status.is_online = True
        logger.info("Runner registered: GeodynamicLayerRunner")
        return orch

    def run_cycle(self) -> Dict[str, ConsensusResult]:
        self._status.cycle_count += 1
        self._status.alerts_cycle = 0
        # H-5 (tuning P0-C, 2026-11-10): reset por ciclo. Antes
        # `active_precursors` solo se asignaba `if detections:` en
        # `_analyze_results`, así que un ciclo sin detecciones conservaba los
        # precursores del ciclo anterior y `TBL_CICLOS.precursor_types`
        # mentía por ciclo. El reset va aquí (no solo en `_analyze_results`)
        # para que también se limpie cuando el runner falla y no hay `geo`.
        self._status.active_precursors = []
        logger.info(f"--- Cycle #{self._status.cycle_count} ---")

        results = {}

        if self._runner:
            try:
                consensus = self._runner.run()
                results["geodynamic"] = consensus
                self._status.last_consensus = consensus
                self._status.total_signals += 1
            except Exception as e:
                logger.error(f"Cycle failed: {e}", exc_info=True)

        self._analyze_results(results)
        try:
            from sentinel_omega.infrastructure.messaging.consenso_vigilante import get_vigilante
            get_vigilante().maybe_flush()
        except Exception as _exc:
            logger.debug("consenso digest flush: %s", _exc)
        return results

    def _analyze_results(self, results: Dict[str, ConsensusResult]) -> None:
        geo = results.get("geodynamic")
        if not geo:
            return

        from sentinel_omega.infrastructure.api.telegram import (
            send_alert_gated,
            dispatch_cycle_alerts,
            format_precursor_alert,
        )
        from sentinel_omega.core.precursor.risk_calculator import format_risk_report
        from sentinel_omega.core.precursor.muro_cinco_eventos import format_muro_report

        risk = geo.precursor_risk
        if risk:
            self._status.last_precursor_risk = risk
            # A4 (P0-C): sellar el ciclo que produjo este risk (ver
            # `SystemStatus.last_risk_cycle`).
            self._status.last_risk_cycle = self._status.cycle_count

        detections = getattr(geo, "precursor_detections", None) or []
        # H-5 (P0-C): asignación incondicional — el reset ya se hizo en
        # `run_cycle()`; aquí se reconstruye con las detecciones DE ESTE
        # ciclo (lista vacía si no hay ninguna). NOTA: los
        # `TBL_CICLOS.precursor_types` guardados ANTES de este fix no son
        # fiables por ciclo (arrastraban el ciclo anterior); para el
        # histórico por ciclo usar `TBL_MURO_EVENTOS.active_types_json` /
        # `TBL_DETECCIONES`.
        self._status.active_precursors = [
            getattr(d.tipo, "value", str(d.tipo)) for d in detections
        ]
        if detections:
            for detection in detections:
                if getattr(detection, "confidence", 0) >= 0.5:  # ampliado 0.5
                    details = ", ".join(
                        f"{k}={v}" for k, v in (detection.values or {}).items()
                    )
                    alert_msg = format_precursor_alert(
                        precursor_type=getattr(detection.tipo, "value", str(detection.tipo)),
                        display_name=detection.display_name,
                        value=detection.confidence,
                        details=details,
                        lat=getattr(detection, "lat", None),
                        lon=getattr(detection, "lon", None),
                        lugar=getattr(detection, "station", None),
                    )
                    try:
                        descripciones = {
                            "schumann": "Actividad Schumann medida como contexto; la hipótesis de precursores sísmicos está cerrada en negativo.",
                            "sismo_cluster": "Enjambre sismico - agrupacion anomala. Ventana 14 dias.",
                        }
                        tipo_key = getattr(detection.tipo, "value", str(detection.tipo)).lower()
                        desc = descripciones.get(tipo_key, "")
                        if desc:
                            alert_msg = alert_msg.replace("</i>", f"<br><br><i>{desc}</i>", 1) if "</i>" in alert_msg else alert_msg + f"<br><i>{desc}</i>"
                    except Exception:
                        pass
                    try:
                        from sentinel_omega.infrastructure.messaging.alert_service import (
                            AlertService, AlertTemplates,
                        )
                        from sentinel_omega.infrastructure.messaging.alert_enrichment import (
                            enrich_precursor_row,
                        )
                        _conn = None
                        try:
                            if self._runner and getattr(self._runner, "db_path", None):
                                import sqlite3 as _sq
                                _conn = _sq.connect(
                                    f"file:{self._runner.db_path}?mode=ro",
                                    uri=True, timeout=3.0,
                                )
                        except Exception:
                            _conn = None
                        _en = enrich_precursor_row(
                            _conn,
                            tipo=getattr(detection.tipo, "value", str(detection.tipo)),
                            display_name=detection.display_name,
                            station=getattr(detection, "station", None),
                            lat=getattr(detection, "lat", None),
                            lon=getattr(detection, "lon", None),
                            values=getattr(detection, "values", None),
                            confidence=detection.confidence,
                        )
                        if _conn is not None:
                            try:
                                _conn.close()
                            except Exception:
                                pass
                        _msg = AlertTemplates.precursor(
                            precursor_type=getattr(detection.tipo, "value", str(detection.tipo)),
                            display_name=detection.display_name,
                            value=detection.confidence,
                            details=details or _en.get("detalle") or "",
                            lat=_en.get("lat"),
                            lon=_en.get("lon"),
                            lugar=_en.get("lugar"),
                            lag_horas=_en.get("lag_horas"),
                            lag_max_h=_en.get("lag_max_h"),
                            id_nodo=_en.get("id_nodo"),
                            nodo_nombre=_en.get("nodo_nombre"),
                            region=_en.get("region"),
                            enriched=_en,
                        )
                        AlertService().dispatch(
                            _msg,
                            channels=["telegram", "log"],
                            extra={
                                "tipo": getattr(detection.tipo, "value", str(detection.tipo)),
                                "display_name": detection.display_name,
                                "confidence": detection.confidence,
                                "zona": _en.get("zona"),
                                "lugar": _en.get("lugar"),
                                "lag_horas": _en.get("lag_horas"),
                                "detalle": _en.get("detalle"),
                                "id_nodo": _en.get("id_nodo"),
                                "nodo_nombre": _en.get("nodo_nombre"),
                                "lat": _en.get("lat"),
                                "lon": _en.get("lon"),
                            },
                        )
                        self._status.alerts_dispatched += 1
                        self._status.alerts_cycle += 1
                    except Exception as _e:
                        # Corrección 2026-12-19: era logger.debug y el
                        # fallo de despacho quedaba invisible (detección
                        # TSUNAMI 2026-12-18 sin rastro). Warning con tipo.
                        logger.warning(
                            "precursor dispatch failed tipo=%s: %s",
                            getattr(detection.tipo, "value",
                                    str(detection.tipo)), _e)
                    # Fotos por ciclo desactivadas (ruido). Van en el digest / Mini App.

        muro_msg = None
        muro_walls_active = None
        muro_total_walls = None
        muro_breach = False
        if self._runner and getattr(self._runner, "last_muro", None):
            muro = self._runner.last_muro
            self._status.last_muro = muro
            # D-CRIT-3: el Muro va en la alerta CRITICO (y en GRIETA/
            # TORMENTA/ADVERTENCIA); se pasa por dispatch_cycle_alerts.
            muro_walls_active = getattr(muro, "walls_active", None)
            muro_total_walls = getattr(muro, "total_walls", None)
            muro_breach = bool(getattr(muro, "muro_breach", False))
            if getattr(muro, "muro_breach", False):
                muro_msg = format_muro_report(muro)

        elevated_msg = None
        if risk and getattr(risk, "is_elevated", False):
            elevated_msg = format_risk_report(risk)
            if geo.consensus_reached:
                elevated_msg += (
                    f"\n\n<b>Consensus: REACHED</b> "
                    f"(confidence={geo.confidence:.0%})"
                )

        comps = getattr(risk, "components", None) or {} if risk else {}
        fantasma = float(getattr(risk, "fantasma", 0) or 0) if risk else None
        # 2026-10-12: el Centinela (GRIETA / TORMENTA por viento) clasifica el
        # AHORA, y el "ahora" es la última lectura del feed 1-min, no la media
        # de 24 h — que diluyó la tormenta del 10-oct (Bz_min −28,9 durante 2 h,
        # media ~−3) y dejó el parte sin UN solo GRIETA. El fantasma y PREC
        # siguen con su media; aquí sólo cambia qué Bz ve la clasificación.
        # Respaldo a la media si no hay instantáneo (serie vacía/NaN).
        bz = comps.get("bz_inst")
        if bz is None:
            bz = comps.get("bz_nT")
        wind = comps.get("viento_inst")
        if wind is None:
            wind = comps.get("wind_kms")
        # Los Hz de Schumann salen de beta1, NO de `components`.
        #
        # Encontrado el 2026-09-26 auditando: aquí decía
        # `comps.get("schumann_hz") or comps.get("schumann_wpc")`, y
        # `components` **solo lleva `schumann_wpc`** --- `schumann_hz` no existe
        # en `risk_calculator`. Así que ese `or` no era un respaldo: era el único
        # camino, y mandaba una FRACCIÓN 0-1 al lugar de los Hz.
        # `telegram.py` lo imprime como «Schumann: {x:.2f} Hz», de modo que el
        # parte decía «0,21 Hz» cuando la fundamental es 7,83.
        #
        # Y el `or` se disparaba también con un 0 legítimo, no solo con None.
        #
        # Con Schumann en NULL mientras Tomsk esté caído, `schumann_frequency`
        # no llega y aquí queda None: el parte omite la línea, que es lo honesto.
        # Nunca se sustituye por la fracción --- un número en la unidad
        # equivocada es peor que no dar el dato.
        sch = None
        sch_act = None
        if self._runner is not None:
            _cache = getattr(getattr(self._runner, "pipeline", None), "_cache", {}) or {}
            _hz = (_cache.get("beta1") or {}).get("schumann_frequency")
            if _hz is not None and float(_hz) == float(_hz):   # descarta NaN
                sch = float(_hz)
            # La ACTIVIDAD es lo único medido en vivo desde el retiro del Hz
            # (2026-10-09): el parte CRÍTICO la reporta cuando hay lectura
            # fresca, con la frecuencia declarada sin medir.
            _act = (_cache.get("beta1") or {}).get("schumann_activity")
            if _act is not None:
                try:
                    sch_act = float(_act)
                except (TypeError, ValueError):
                    sch_act = None

        xray_max, goes_flare, alfa2_thermal = self._leer_go_alfa2()

        n = dispatch_cycle_alerts(
            fantasma=fantasma if fantasma is not None else None,
            bz=float(bz) if bz is not None else None,
            wind=float(wind) if wind is not None else None,
            schumann=float(sch) if sch is not None else None,
            schumann_act=sch_act,
            consensus_signal=geo.final_signal.value if geo.final_signal else None,
            consensus_conf=float(geo.confidence or 0),
            agents_n=len(geo.agent_signals or []),
            metadata=getattr(geo, "metadata", None) or {},
            muro_msg=muro_msg,
            elevated_risk_msg=elevated_msg,
            xray_max=xray_max,
            goes_flare=goes_flare,
            alfa2_thermal=alfa2_thermal,
            muro_walls_active=muro_walls_active,
            muro_total_walls=muro_total_walls,
            muro_breach=muro_breach,
        )
        self._status.alerts_dispatched += n
        self._status.alerts_cycle += n

    def get_status(self) -> SystemStatus:
        self._status.uptime_s = time.time() - self._start_time
        return self._status

    def health_check(self) -> Dict[str, bool]:
        return {"geodynamic": self._status.is_online}
