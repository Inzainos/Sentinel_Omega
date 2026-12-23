"""Tests for the precursor detection module (TITAN V32/V46 lineage)."""

import time

import numpy as np
import pandas as pd
import pytest

from sentinel_omega.core.precursor.risk_calculator import (
    PrecursorRisk,
    compute_fantasma,
    classify_risk,
    compute_risk_from_signals,
    format_risk_report,
    RISK_THRESHOLDS,
)
from sentinel_omega.core.precursor.assertivity import (
    AssertivityTracker,
    AssertivityResult,
    Prediction,
)
from sentinel_omega.core.precursor.precursor_types import (
    PrecursorType,
    PrecursorProfile,
    PRECURSOR_PROFILES,
    PRECURSOR_DISPLAY_NAMES,
    get_profile,
    detect_blue_jet,
    detect_niebla_tule,
    detect_silent_trigger,
    detect_sprite_rojo,
    detect_hurricane_proximity,
    detect_tsunami_potential,
    detect_seismic_cluster,
    detect_volcanic_precursor,
    compute_precipitacion_potencial,
    detect_precipitacion_potencial,
)


# ── Risk Calculator (TITAN V32 fantasma) ────────────────────────────


class TestFantasmaFormula:

    def test_zero_inputs_produce_low_risk(self):
        risk = compute_fantasma(bz=0, viento=0, sch_wpc=0)
        assert risk.fantasma == 0.0
        assert risk.risk_level == "LOW"

    def test_core_formula_matches_titan_v32(self):
        """fantasma = (viento * 0.02) + (abs(bz) ** 2) + (sch_wpc * 1.5)"""
        bz = -5.0
        viento = 400.0
        sch_wpc = 0.2

        risk = compute_fantasma(bz=bz, viento=viento, sch_wpc=sch_wpc)
        expected = (400 * 0.02) + (5.0 ** 2) + (0.2 * 1.5)
        assert abs(risk.fantasma - expected) < 0.01

    def test_bz_squared_contribution(self):
        risk = compute_fantasma(bz=-10.0, viento=0, sch_wpc=0)
        assert risk.bz_contribution == 100.0
        assert risk.fantasma >= 100.0

    def test_negative_bz_same_as_positive(self):
        r1 = compute_fantasma(bz=-8.0, viento=0, sch_wpc=0)
        r2 = compute_fantasma(bz=8.0, viento=0, sch_wpc=0)
        assert r1.bz_contribution == r2.bz_contribution

    def test_wind_contribution(self):
        risk = compute_fantasma(bz=0, viento=600.0, sch_wpc=0)
        assert risk.wind_contribution == 12.0

    def test_schumann_contribution(self):
        risk = compute_fantasma(bz=0, viento=0, sch_wpc=0.8)
        assert abs(risk.schumann_contribution - 1.2) < 1e-10

    def test_severe_storm_conditions(self):
        """Bz=-20, viento=800, Schumann excited → CRITICAL."""
        risk = compute_fantasma(bz=-20.0, viento=800.0, sch_wpc=0.5)
        assert risk.risk_level == "CRITICAL"
        assert risk.fantasma > 30.0

    def test_moderate_conditions(self):
        risk = compute_fantasma(bz=-3.0, viento=350.0, sch_wpc=0.1)
        expected = (350 * 0.02) + (3.0 ** 2) + (0.1 * 1.5)
        assert abs(risk.fantasma - expected) < 0.01
        # 16,15 era HIGH con los umbrales de V32 (15). Recalibrados el
        # 2026-09-25 sobre 280.942 lecturas, esas condiciones son las de un día
        # CORRIENTE: caen en el tramo medio, no en el alto. Los viejos dejaban
        # el 69,8 % del histórico en amarillo y el verde en 6 horas de 280.942.
        assert risk.risk_level == "MODERATE"

    def test_is_elevated_property(self):
        low = compute_fantasma(bz=0, viento=0, sch_wpc=0)
        high = compute_fantasma(bz=-10, viento=500, sch_wpc=0.5)
        assert not low.is_elevated
        assert high.is_elevated


class TestPressureModifier:

    def test_normal_pressure_no_modifier(self):
        risk = compute_fantasma(bz=-2, viento=300, sch_wpc=0, pressure_hpa=1015.0)
        assert risk.pressure_modifier == 0.0

    def test_low_pressure_adds_risk(self):
        risk = compute_fantasma(bz=-2, viento=300, sch_wpc=0, pressure_hpa=1000.0)
        assert risk.pressure_modifier > 0.0
        expected_mod = (1008.0 - 1000.0) / 5.0
        assert abs(risk.pressure_modifier - expected_mod) < 0.01

    def test_very_low_pressure_capped(self):
        risk = compute_fantasma(bz=0, viento=0, sch_wpc=0, pressure_hpa=960.0)
        assert risk.pressure_modifier <= 3.0


class TestKpModifier:

    def test_low_kp_no_multiplier(self):
        risk = compute_fantasma(bz=-3, viento=300, sch_wpc=0, kp=2.0)
        assert risk.kp_modifier == 1.0

    def test_storm_kp_multiplies(self):
        r_base = compute_fantasma(bz=-3, viento=300, sch_wpc=0, kp=0.0)
        r_storm = compute_fantasma(bz=-3, viento=300, sch_wpc=0, kp=7.0)
        assert r_storm.fantasma > r_base.fantasma
        assert r_storm.kp_modifier > 1.0


class TestLodModifier:

    def test_normal_lod_no_modifier(self):
        risk = compute_fantasma(bz=0, viento=0, sch_wpc=0, lod_ms=0.1)
        assert risk.lod_modifier == 0.0

    def test_anomalous_lod_adds_risk(self):
        risk = compute_fantasma(bz=0, viento=0, sch_wpc=0, lod_ms=1.5)
        assert risk.lod_modifier > 0.0


class TestRiskClassification:

    def test_thresholds(self):
        """Umbrales recalibrados el 2026-09-25 a los percentiles 50/90/98 de la
        distribución real (11,5 / 28,6 / 77,7). Ver test_fantasma.py para la
        medición y por qué los de V32 no separaban nada."""
        assert classify_risk(0.0) == "LOW"
        assert classify_risk(11.4) == "LOW"
        assert classify_risk(11.5) == "MODERATE"
        assert classify_risk(28.5) == "MODERATE"
        assert classify_risk(28.6) == "HIGH"
        assert classify_risk(77.6) == "HIGH"
        assert classify_risk(77.7) == "CRITICAL"
        assert classify_risk(500.0) == "CRITICAL"


class TestComputeRiskFromSignals:

    def test_from_agent_dicts(self):
        signals = [
            {"bz_mean": -8.0, "plasma_speed": 500.0},
            {"schumann_activity_pct": 20.0, "kp_mean": 6.0},
        ]
        risk = compute_risk_from_signals(signals, atmospheric={"mean_pressure": 1005.0})
        assert risk.fantasma > 0
        assert risk.components["bz_nT"] == -8.0
        assert risk.components["wind_kms"] == 500.0

    def test_empty_signals_produce_low(self):
        risk = compute_risk_from_signals([])
        assert risk.risk_level == "LOW"


class TestFormatRiskReport:

    def test_contains_all_components(self):
        risk = compute_fantasma(bz=-5, viento=400, sch_wpc=0.3, pressure_hpa=1003, kp=6)
        report = format_risk_report(risk)
        assert "PRECURSOR RISK" in report
        assert "Fantasma Index" in report
        assert "Bz²" in report
        assert "Wind" in report
        assert "Schumann" in report
        assert "Pressure" in report
        assert "Kp" in report


# ── Assertivity Tracker (V46 lineage) ───────────────────────────────


class TestAssertivityTracker:

    def setup_method(self):
        self.tracker = AssertivityTracker(radius_degrees=5.0, window_days=30)

    def test_record_prediction(self):
        pred = self.tracker.record_prediction(
            latitude=17.0, longitude=-99.5,
            risk_level="HIGH", fantasma=25.0,
        )
        assert pred.latitude == 17.0
        assert pred.risk_level == "HIGH"
        assert self.tracker.prediction_count == 1

    def test_hit_within_radius(self):
        self.tracker.record_prediction(17.0, -99.5, "HIGH", 25.0)
        self.tracker.ingest_events([
            {"latitude": 16.5, "longitude": -99.0, "magnitude": 5.6, "time": time.time()},
        ])
        result = self.tracker.validate()  # D2: piso por defecto 5.5
        assert result.hits == 1
        assert result.false_alarms == 0
        assert result.hit_rate == 1.0

    def test_miss_outside_radius(self):
        self.tracker.record_prediction(17.0, -99.5, "HIGH", 25.0)
        self.tracker.ingest_events([
            {"latitude": 35.0, "longitude": -118.0, "magnitude": 6.0, "time": time.time()},
        ])
        result = self.tracker.validate(min_magnitude=4.5)
        assert result.hits == 0
        assert result.false_alarms == 1
        assert result.misses == 1

    def test_false_alarm_no_events(self):
        self.tracker.record_prediction(17.0, -99.5, "HIGH", 25.0)
        self.tracker.ingest_events([])
        result = self.tracker.validate()
        assert result.false_alarms == 1
        assert result.hits == 0

    def test_miss_no_predictions(self):
        self.tracker.ingest_events([
            {"latitude": 17.0, "longitude": -99.5, "magnitude": 5.6, "time": time.time()},
        ])
        result = self.tracker.validate()  # D2: piso por defecto 5.5
        assert result.misses == 1
        assert result.total_predictions == 0

    def test_euclidean_distance(self):
        dist = AssertivityTracker._euclidean_distance(0, 0, 3, 4)
        assert abs(dist - 5.0) < 0.01

    def test_multiple_predictions_and_events(self):
        self.tracker.record_prediction(17.0, -99.5, "HIGH", 25.0)
        self.tracker.record_prediction(15.0, -92.0, "MODERATE", 10.0)
        self.tracker.record_prediction(40.0, -120.0, "HIGH", 20.0)

        self.tracker.ingest_events([
            {"latitude": 16.8, "longitude": -99.2, "magnitude": 5.5, "time": time.time()},
            {"latitude": 14.5, "longitude": -91.5, "magnitude": 5.8, "time": time.time()},
        ])
        result = self.tracker.validate()  # D2: piso por defecto 5.5
        assert result.hits == 2
        assert result.false_alarms == 1

    def test_evento_bajo_el_piso_no_cuenta(self):
        # D2: con el piso en 5.5, un M5.2 no es evento (SISMO_M5_low):
        # no es hit, no es miss, no entra al total de eventos.
        self.tracker.record_prediction(17.0, -99.5, "HIGH", 25.0)
        self.tracker.ingest_events([
            {"latitude": 17.0, "longitude": -99.5, "magnitude": 5.2, "time": time.time()},
        ])
        result = self.tracker.validate()
        assert result.hits == 0
        assert result.total_events == 0
        assert result.misses == 0
        assert result.false_alarms == 1

    def test_min_magnitude_filter(self):
        # El umbral explicito sigue funcionando: un M3.0 no pasa ni con 4.5.
        self.tracker.record_prediction(17.0, -99.5, "HIGH", 25.0)
        self.tracker.ingest_events([
            {"latitude": 17.0, "longitude": -99.5, "magnitude": 3.0, "time": time.time()},
        ])
        result = self.tracker.validate(min_magnitude=4.5)
        assert result.hits == 0
        assert result.total_events == 0

    def test_format_report(self):
        result = AssertivityResult(
            total_predictions=10, total_events=8,
            hits=6, misses=2, false_alarms=4,
            hit_rate=0.6, miss_rate=0.25, false_alarm_rate=0.4,
            evaluation_window_days=30,
        )
        report = self.tracker.format_report(result)
        assert "ASSERTIVITY REPORT" in report
        assert "60%" in report
        assert "25%" in report


# ── Molchan Baseline (modelo nulo alertar-siempre) ───────────────────


class TestMolchanBaseline:

    def setup_method(self):
        from sentinel_omega.core.precursor.baseline import AlwaysAlertBaseline
        self.baseline = AlwaysAlertBaseline(radius_degrees=5.0, window_h=72)

    def test_no_locations_zero_base_rate(self):
        rate, hits, cells = self.baseline.base_rate([], [], window_days=30)
        assert rate == 0.0
        assert cells == 0

    def test_no_events_zero_base_rate(self):
        rate, hits, cells = self.baseline.base_rate(
            [(17.0, -99.5)], [], window_days=30,
        )
        assert rate == 0.0
        assert hits == 0
        assert cells == 10   # 30d * 24h / 72h = 10 slots

    def test_event_in_one_slot(self):
        now = time.time()
        events = [
            {"latitude": 17.0, "longitude": -99.5, "magnitude": 5.6,
             "time": now - 3600},   # último slot
        ]
        rate, hits, cells = self.baseline.base_rate(
            [(17.0, -99.5)], events, window_days=30, now=now,
        )
        assert hits == 1
        assert cells == 10
        assert abs(rate - 0.1) < 1e-9

    def test_usgs_milliseconds_accepted(self):
        now = time.time()
        events = [
            {"latitude": 17.0, "longitude": -99.5, "magnitude": 5.6,
             "time": (now - 3600) * 1000},   # ms estilo USGS FDSN
        ]
        rate, hits, _ = self.baseline.base_rate(
            [(17.0, -99.5)], events, window_days=30, now=now,
        )
        assert hits == 1

    def test_below_magnitude_ignored(self):
        now = time.time()
        events = [
            {"latitude": 17.0, "longitude": -99.5, "magnitude": 3.0,
             "time": now - 3600},
            # D2: un M5.2 tambien queda bajo el piso 5.5 (SISMO_M5_low).
            {"latitude": 17.0, "longitude": -99.5, "magnitude": 5.2,
             "time": now - 7200},
        ]
        rate, hits, _ = self.baseline.base_rate(
            [(17.0, -99.5)], events, window_days=30, now=now,
        )
        assert hits == 0

    def test_gain_computed(self):
        now = time.time()
        events = [
            {"latitude": 17.0, "longitude": -99.5, "magnitude": 5.6,
             "time": now - 3600},
        ]
        res = self.baseline.evaluate(
            [(17.0, -99.5)], events, system_hit_rate=0.5,
            window_days=30, now=now,
        )
        assert res.base_rate == pytest.approx(0.1)
        assert res.gain == pytest.approx(5.0)
        assert "GANANCIA REAL" in res.veredicto

    def test_gain_undefined_without_events(self):
        res = self.baseline.evaluate(
            [(17.0, -99.5)], [], system_hit_rate=0.5, window_days=30,
        )
        assert res.gain is None
        assert "indefinida" in res.veredicto

    def test_no_gain_verdict(self):
        now = time.time()
        # Zona que tiembla en cada slot: la tasa base es 1.0
        events = [
            {"latitude": 17.0, "longitude": -99.5, "magnitude": 5.6,
             "time": now - (s * 72 + 1) * 3600}
            for s in range(10)
        ]
        res = self.baseline.evaluate(
            [(17.0, -99.5)], events, system_hit_rate=0.9,
            window_days=30, now=now,
        )
        assert res.base_rate == pytest.approx(1.0)
        assert res.gain == pytest.approx(0.9)
        assert "SIN ganancia" in res.veredicto

    def test_tracker_hook(self):
        tracker = AssertivityTracker(radius_degrees=5.0, window_days=30)
        tracker.record_prediction(17.0, -99.5, "HIGH", 25.0)
        tracker.ingest_events([
            {"latitude": 16.5, "longitude": -99.0, "magnitude": 5.6,
             "time": time.time()},
        ])
        result, baseline = tracker.validate_with_baseline()  # D2: piso 5.5
        assert result.hit_rate == 1.0
        assert baseline.base_rate > 0
        assert baseline.gain is not None
        report = tracker.format_report(result, baseline)
        assert "Ganancia sobre modelo nulo" in report


# ── Integration: LayerRunner precursor risk ─────────────────────────


class TestGeodynamicPrecursorIntegration:

    def test_runner_computes_risk(self):
        from unittest.mock import patch, MagicMock
        from sentinel_omega.infrastructure.pipeline.layer_runners import GeodynamicLayerRunner

        runner = GeodynamicLayerRunner(enable_satellite=False)

        mock_alfa1 = {
            "omni_dataframe": pd.DataFrame({
                "bz_gsm": [-8.0, -7.0, -9.0],
                "plasma_speed": [500.0, 520.0, 480.0],
            }),
        }
        mock_beta1 = {
            "kp_series": np.array([3.0, 4.0, 5.0] * 20),
            "seismic_magnitudes": np.array([4.5, 5.0]),
            "schumann_activity": 25.0,
            "schumann_frequency": 7.83,
        }
        mock_delta = {
            "energetic_nodes": {"RegionA": 1e12, "RegionB": 5e11, "RegionC": 2e11},
            "psychosocial_index": 0.4,
            "pressure_gradient": {"mean_pressure": 1005.0, "pressure_spread": 8.0},
        }

        with (
            patch.object(runner.pipeline, "fetch_alfa1_data", return_value=mock_alfa1),
            patch.object(runner.pipeline, "fetch_beta1_data", return_value=mock_beta1),
            patch.object(runner.pipeline, "fetch_delta_data", return_value=mock_delta),
            patch.object(runner.pipeline, "fetch_space_weather_attention", return_value={}),
        ):
            consensus = runner.run()

        assert runner.last_risk is not None
        assert runner.last_risk.fantasma > 0
        assert runner.last_risk.components["bz_nT"] < 0
        assert consensus.precursor_risk is runner.last_risk

    def test_runner_risk_with_empty_data(self):
        from unittest.mock import patch
        from sentinel_omega.infrastructure.pipeline.layer_runners import GeodynamicLayerRunner

        runner = GeodynamicLayerRunner(enable_satellite=False)

        with (
            patch.object(runner.pipeline, "fetch_alfa1_data", return_value={}),
            patch.object(runner.pipeline, "fetch_beta1_data", return_value={}),
            patch.object(runner.pipeline, "fetch_delta_data", return_value={}),
            patch.object(runner.pipeline, "fetch_space_weather_attention", return_value={}),
        ):
            consensus = runner.run()

        assert runner.last_risk is not None
        assert runner.last_risk.fantasma == 0.0
        assert runner.last_risk.risk_level == "LOW"


# ── Precursor Types Registry ────────────────────────────────────────


class TestPrecursorTypes:

    def test_all_types_have_profiles(self):
        for pt in PrecursorType:
            assert pt in PRECURSOR_PROFILES

    def test_all_types_have_display_names(self):
        for pt in PrecursorType:
            assert pt in PRECURSOR_DISPLAY_NAMES

    def test_profile_has_required_fields(self):
        for pt, profile in PRECURSOR_PROFILES.items():
            assert profile.tipo == pt
            assert profile.validation_window_hours > 0
            assert len(profile.variables) > 0

    def test_get_profile(self):
        p = get_profile(PrecursorType.FANTASMA)
        assert p.tipo == PrecursorType.FANTASMA
        assert "bz_nT" in p.variables


class TestBlueJetDetection:
    """Condición favorable a Blue Jet desde GOES GLM (2026-12-14)."""

    def test_densidad_sobre_umbral(self):
        assert detect_blue_jet(densidad_rayos_s=2.0, umbral_p99=1.5) is True

    def test_densidad_bajo_umbral(self):
        assert detect_blue_jet(densidad_rayos_s=1.0, umbral_p99=1.5) is False

    def test_sin_umbral_calibrado_no_dispara(self):
        assert detect_blue_jet(densidad_rayos_s=50.0, umbral_p99=None) is False

    def test_sin_dato_no_dispara(self):
        assert detect_blue_jet(densidad_rayos_s=None, umbral_p99=1.5) is False

    def test_densidad_cero_no_dispara_aunque_umbral_sea_cero(self):
        assert detect_blue_jet(densidad_rayos_s=0.0, umbral_p99=0.0) is False


class TestNieblaTuleDetection:

    def test_dense_fog(self):
        assert detect_niebla_tule(humidity_pct=95.0, visibility_m=500.0) is True

    def test_normal_conditions(self):
        assert detect_niebla_tule(humidity_pct=60.0, visibility_m=10000.0) is False

    def test_high_humidity_good_visibility(self):
        assert detect_niebla_tule(humidity_pct=95.0, visibility_m=5000.0) is False

    def test_low_visibility_low_humidity(self):
        assert detect_niebla_tule(humidity_pct=50.0, visibility_m=500.0) is False


class TestSilentTriggerDetection:

    def test_all_low_kp(self):
        kp = [0.5, 1.0, 0.3, 1.2, 0.8, 0.5, 1.0, 0.3, 1.2, 0.8, 1.5, 0.7]
        assert detect_silent_trigger(kp) is True

    def test_one_high_kp(self):
        kp = [0.5, 1.0, 0.3, 1.2, 0.8, 0.5, 1.0, 3.5, 1.2, 0.8, 1.5, 0.7]
        assert detect_silent_trigger(kp) is False

    def test_insufficient_data(self):
        assert detect_silent_trigger([1.0, 0.5, 0.3]) is False


class TestSeismicClusterDetection:
    """Umbral p90 = 23 M4+/24h, calibrado sobre 11.934 días del backcast.

    El valor anterior (10) se superaba el 85% de los días: el detector no
    discriminaba nada (ganancia de Molchan ~1).
    """

    def test_cluster_detected(self):
        assert detect_seismic_cluster(30) is True

    def test_below_threshold(self):
        assert detect_seismic_cluster(5) is False

    def test_dia_normal_no_dispara(self):
        # la mediana real es 15 M4+/día: un día corriente NO es un enjambre
        assert detect_seismic_cluster(15) is False

    def test_exact_threshold(self):
        assert detect_seismic_cluster(23) is True


class TestVolcanicPrecursor:

    def test_volcanic_detected(self):
        assert detect_volcanic_precursor(so2_mass=150.0, seismic_count=5) is True

    def test_no_so2(self):
        assert detect_volcanic_precursor(so2_mass=20.0, seismic_count=5) is False

    def test_no_seismicity(self):
        assert detect_volcanic_precursor(so2_mass=150.0, seismic_count=1) is False


class TestSpriteRojoDetection:
    """Condición favorable a sprite desde energía GLM (2026-12-14)."""

    def test_energia_sobre_umbral(self):
        assert detect_sprite_rojo(energia_max_j=3e-12, umbral_p99=1e-12) is True

    def test_energia_bajo_umbral(self):
        assert detect_sprite_rojo(energia_max_j=5e-13, umbral_p99=1e-12) is False

    def test_sin_umbral_o_sin_dato(self):
        assert detect_sprite_rojo(energia_max_j=3e-12, umbral_p99=None) is False
        assert detect_sprite_rojo(energia_max_j=None, umbral_p99=1e-12) is False


class TestHurricaneDetection:

    def test_cat1_nearby(self):
        assert detect_hurricane_proximity(category=1, distance_deg=5.0) is True

    def test_tropical_storm_not_hurricane(self):
        assert detect_hurricane_proximity(category=0, distance_deg=5.0) is False

    def test_too_far(self):
        assert detect_hurricane_proximity(category=3, distance_deg=15.0) is False

    def test_cat5_in_range(self):
        assert detect_hurricane_proximity(category=5, distance_deg=2.0) is True


class TestTsunamiDetection:

    def test_m7_shallow(self):
        assert detect_tsunami_potential(magnitude=7.5, depth_km=20.0) is True

    def test_m6_shallow(self):
        assert detect_tsunami_potential(magnitude=6.8, depth_km=20.0) is False

    def test_m7_deep(self):
        assert detect_tsunami_potential(magnitude=7.5, depth_km=100.0) is False


class TestMuroCincoEventos:

    def _make_detection(self, tipo, confidence=0.8):
        from sentinel_omega.core.precursor.scanner import PrecursorDetection
        return PrecursorDetection(
            tipo=tipo,
            display_name="test",
            station="test",
            lat=None, lon=None,
            confidence=confidence,
        )

    def test_no_detections_no_breach(self):
        from sentinel_omega.core.precursor.muro_cinco_eventos import MuroCincoEventos
        muro = MuroCincoEventos()
        result = muro.evaluate([])
        assert result.walls_active == 0
        assert result.muro_breach is False
        assert result.risk_label == "NORMAL"

    def test_single_wall_no_breach(self):
        from sentinel_omega.core.precursor.muro_cinco_eventos import MuroCincoEventos
        muro = MuroCincoEventos()
        detections = [self._make_detection(PrecursorType.TORMENTA_SOLAR)]
        result = muro.evaluate(detections)
        assert result.walls_active == 1
        assert result.muro_breach is False
        assert result.risk_label == "BAJO"

    def test_two_walls_no_breach(self):
        from sentinel_omega.core.precursor.muro_cinco_eventos import MuroCincoEventos
        muro = MuroCincoEventos()
        detections = [
            self._make_detection(PrecursorType.TORMENTA_SOLAR),
            self._make_detection(PrecursorType.BLUE_JET),
        ]
        result = muro.evaluate(detections)
        assert result.walls_active == 2
        assert result.muro_breach is False
        assert result.risk_label == "MODERADO"

    def test_three_walls_breach(self):
        from sentinel_omega.core.precursor.muro_cinco_eventos import MuroCincoEventos
        muro = MuroCincoEventos()
        detections = [
            self._make_detection(PrecursorType.SEISMIC_CLUSTER),
            self._make_detection(PrecursorType.BLUE_JET),
            self._make_detection(PrecursorType.TORMENTA_SOLAR),
        ]
        result = muro.evaluate(detections)
        assert result.walls_active == 3
        assert result.muro_breach is True
        assert result.risk_label == "ALTO"

    def test_four_walls_critical(self):
        from sentinel_omega.core.precursor.muro_cinco_eventos import MuroCincoEventos
        muro = MuroCincoEventos()
        detections = [
            self._make_detection(PrecursorType.VOLCANICO),
            self._make_detection(PrecursorType.SPRITE_ROJO),
            self._make_detection(PrecursorType.HURACAN),
            self._make_detection(PrecursorType.SCHUMANN),
        ]
        result = muro.evaluate(detections)
        assert result.walls_active == 4
        assert result.muro_breach is True
        assert result.risk_label == "CRÍTICO"

    def test_four_walls_all_active(self):
        from sentinel_omega.core.precursor.muro_cinco_eventos import MuroCincoEventos
        muro = MuroCincoEventos()
        # Una señal por DOMINIO. Este test usaba FANTASMA para el frente
        # geofísico, pero el Fantasma se calcula con Bz, viento solar y
        # Schumann: es clima espacial. El 2026-09-26 se movió al frente SOLAR
        # (medido: el 40 % de las veces que el sistema decía «dominio geofísico
        # alterado», lo alterado era el Sol). Aquí va SEISMIC_CLUSTER, que sí
        # es de la Tierra.
        #
        # D11 (2026-11-12): el quinto muro (FINANCIERO/SOCIAL) se retiró —
        # 0 activaciones en 16.031 eventos. Antes este test metía 5 señales
        # (incluida CORRELACION_FINANCIERA) y exigía walls_active == 5; con
        # 4 muros, las 4 señales de los 4 dominios dan walls_active == 4 y
        # CRÍTICO (todos los dominios alterados).
        detections = [
            self._make_detection(PrecursorType.SEISMIC_CLUSTER),
            self._make_detection(PrecursorType.NIEBLA_TULE),
            self._make_detection(PrecursorType.TSUNAMI),
            self._make_detection(PrecursorType.SILENT_TRIGGER),
        ]
        result = muro.evaluate(detections)
        assert result.walls_active == 4
        assert result.total_walls == 4
        assert result.muro_breach is True
        assert result.risk_label == "CRÍTICO"

    def test_financiero_no_cuenta_tras_d11(self):
        """D11 (2026-11-12): CORRELACION_FINANCIERA ya no enciende ningún
        muro. La detección sigue llegando (el scanner la emite) y queda en
        active_precursor_types; el breach no la cuenta."""
        from sentinel_omega.core.precursor.muro_cinco_eventos import MuroCincoEventos
        muro = MuroCincoEventos()
        result = muro.evaluate([
            self._make_detection(PrecursorType.CORRELACION_FINANCIERA),
        ])
        assert result.walls_active == 0
        assert result.muro_breach is False
        assert "CORRELACION_FINANCIERA" in result.active_precursor_types

    def test_correlation_score(self):
        from sentinel_omega.core.precursor.muro_cinco_eventos import MuroCincoEventos
        muro = MuroCincoEventos()
        detections = [
            self._make_detection(PrecursorType.SEISMIC_CLUSTER, confidence=0.9),
            self._make_detection(PrecursorType.BLUE_JET, confidence=0.7),
        ]
        result = muro.evaluate(detections)
        assert result.correlation_score > 0
        assert result.correlation_score < 1.0

    def test_same_wall_multiple_precursors(self):
        from sentinel_omega.core.precursor.muro_cinco_eventos import MuroCincoEventos
        muro = MuroCincoEventos()
        detections = [
            self._make_detection(PrecursorType.TORMENTA_SOLAR, confidence=0.9),
            self._make_detection(PrecursorType.SCHUMANN, confidence=0.7),
            self._make_detection(PrecursorType.SILENT_TRIGGER, confidence=0.6),
        ]
        result = muro.evaluate(detections)
        assert result.walls_active == 1
        solar_wall = [w for w in result.wall_statuses if w.name == "SOLAR/GEOMAGNÉTICO"][0]
        assert solar_wall.precursor_count == 3
        assert solar_wall.max_confidence == 0.9

    def test_format_muro_report(self):
        from sentinel_omega.core.precursor.muro_cinco_eventos import MuroCincoEventos, format_muro_report
        muro = MuroCincoEventos()
        detections = [
            self._make_detection(PrecursorType.VOLCANICO),
            self._make_detection(PrecursorType.BLUE_JET),
            self._make_detection(PrecursorType.HURACAN),
        ]
        result = muro.evaluate(detections)
        report = format_muro_report(result)
        # D11 (2026-11-12): el muro es de 4, no de 5 — el título del reporte
        # dice 4. FINANCIERO/SOCIAL ya no aparece como muro.
        assert "MURO DE LOS 4 EVENTOS" in report
        assert "MURO DE LOS 5 EVENTOS" not in report
        assert "FINANCIERO" not in report
        assert "GEOFÍSICO" in report
        assert "ATMOSFÉRICO" in report
        assert "OCEÁNICO" in report


class TestPrecursorScanner:

    def _make_scanner(self):
        from sentinel_omega.core.precursor.scanner import PrecursorScanner
        return PrecursorScanner()

    def test_no_detections_on_calm_data(self):
        scanner = self._make_scanner()
        alfa1 = {}
        beta1 = {"kp_series": np.array([3.0] * 24), "schumann_frequency": 7.83, "schumann_activity": 100.0}
        delta = {"atmospheric_readings": [
            {"station": "tlaxcala", "lat": 19.31, "lon": -98.24,
             "temp_c": 20.0, "weather_id": 800, "pressure_hpa": 1015.0,
             "humidity_pct": 50.0, "visibility_m": 10000},
        ], "air_quality": {"so2": 5.0}}
        detections = scanner.scan(alfa1, beta1, delta)
        assert len(detections) == 0

    def test_blue_jet_detection(self):
        scanner = self._make_scanner()
        rayos = {"calibrado": True, "umbral_densidad": 1.0, "umbral_energia": 1e-11,
                 "nodos": {0: {"densidad": 2.5, "energia_max": 1e-13, "n_archivos": 12,
                               "lat": 19.3, "lon": -98.2}}}
        detections = scanner.scan({}, {}, {}, rayos_data=rayos)
        assert len(detections) == 1
        assert detections[0].tipo == PrecursorType.BLUE_JET
        assert detections[0].station == "nodo_0"
        assert detections[0].values["fuente"] == "GOES GLM L2 LCFA"

    def test_clima_owm_de_tormenta_ya_no_dispara_blue_jet(self):
        # La regla OWM se retiró (2026-12-14): sin GLM no hay condición.
        scanner = self._make_scanner()
        delta = {"atmospheric_readings": [
            {"station": "tlaxcala", "lat": 19.31, "lon": -98.24,
             "temp_c": 30.0, "weather_id": 211, "pressure_hpa": 1005.0,
             "humidity_pct": 60.0, "visibility_m": 8000},
        ]}
        detections = scanner.scan({}, {}, delta)
        assert not [d for d in detections if d.tipo == PrecursorType.BLUE_JET]

    def test_sin_calibrar_no_dispara(self):
        scanner = self._make_scanner()
        rayos = {"calibrado": False, "motivo": "faltan datos",
                 "nodos": {0: {"densidad": 99.0, "energia_max": 1.0, "n_archivos": 12}}}
        assert scanner.scan({}, {}, {}, rayos_data=rayos) == []

    def test_niebla_tule_detection(self):
        scanner = self._make_scanner()
        delta = {"atmospheric_readings": [
            {"station": "oaxaca", "lat": 17.07, "lon": -96.72,
             "temp_c": 15.0, "weather_id": 741, "pressure_hpa": 1012.0,
             "humidity_pct": 96.0, "visibility_m": 400},
        ]}
        detections = scanner.scan({}, {}, delta)
        assert len(detections) == 1
        assert detections[0].tipo == PrecursorType.NIEBLA_TULE
        assert detections[0].values["visibility_m"] == 400

    def test_silent_trigger_detection(self):
        scanner = self._make_scanner()
        beta1 = {"kp_series": np.array([0.5] * 24)}
        detections = scanner.scan({}, beta1, {})
        assert len(detections) == 1
        assert detections[0].tipo == PrecursorType.SILENT_TRIGGER

    def test_seismic_cluster_detection(self):
        scanner = self._make_scanner()
        # 25 sismos M4+ en 24 h: por encima del p90 (23) → es un enjambre
        beta1 = {
            "seismic_magnitudes": np.full(25, 4.5),
            "m4_count_24h": 25,
        }
        detections = scanner.scan({}, beta1, {})
        cluster = [d for d in detections if d.tipo == PrecursorType.SEISMIC_CLUSTER]
        assert len(cluster) == 1
        assert cluster[0].values["event_count"] >= 23

    def test_seismic_cluster_dia_normal(self):
        """Un día con actividad mediana no debe activar el precursor."""
        scanner = self._make_scanner()
        beta1 = {
            "seismic_magnitudes": np.full(15, 4.5),
            "m4_count_24h": 15,
        }
        detections = scanner.scan({}, beta1, {})
        assert not [d for d in detections if d.tipo == PrecursorType.SEISMIC_CLUSTER]

    def test_volcanic_detection(self):
        scanner = self._make_scanner()
        beta1 = {"seismic_magnitudes": np.array([3.5, 3.2, 4.0, 3.8, 3.1])}
        delta = {
            "air_quality": {"so2": 250.0},
            "atmospheric_readings": [
                {"station": "colima", "lat": 19.24, "lon": -103.72,
                 "temp_c": 22.0, "weather_id": 800, "pressure_hpa": 1010.0,
                 "humidity_pct": 60.0, "visibility_m": 5000},
            ],
        }
        detections = scanner.scan({}, beta1, delta)
        volcanic = [d for d in detections if d.tipo == PrecursorType.VOLCANICO]
        assert len(volcanic) == 1
        assert volcanic[0].values["so2_mass"] == 250.0

    def test_schumann_excitation(self, monkeypatch):
        # D4/ítem 19 (2026-11-12): la regla Schumann está deshabilitada
        # por defecto (SCHUMANN_RULE_ENABLED=False); este test prueba la
        # LÓGICA con Hz sintética, así que la enciende solo aquí.
        monkeypatch.setattr(
            "sentinel_omega.core.precursor.scanner.SCHUMANN_RULE_ENABLED", True
        )

        scanner = self._make_scanner()
        beta1 = {"schumann_frequency": 9.5, "schumann_activity": 250.0}
        detections = scanner.scan({}, beta1, {})
        sch = [d for d in detections if d.tipo == PrecursorType.SCHUMANN]
        assert len(sch) == 1
        assert sch[0].values["deviation_hz"] > 1.0

    def test_tormenta_solar_detection(self):
        scanner = self._make_scanner()
        omni_df = pd.DataFrame({
            "bz_gsm": [-25.0, -22.0, -28.0],
            "plasma_speed": [700.0, 680.0, 720.0],
        })
        alfa1 = {"omni_dataframe": omni_df}
        beta1 = {"kp_series": np.array([6.0, 7.0, 5.5, 6.5])}
        detections = scanner.scan(alfa1, beta1, {})
        storm = [d for d in detections if d.tipo == PrecursorType.TORMENTA_SOLAR]
        assert len(storm) == 1
        assert storm[0].confidence >= 0.7

    def test_perturbacion_geomagnetica_moderate(self):
        scanner = self._make_scanner()
        omni_df = pd.DataFrame({
            "bz_gsm": [-7.0, -6.0, -8.0],
            "plasma_speed": [400.0, 380.0, 420.0],
        })
        alfa1 = {"omni_dataframe": omni_df}
        beta1 = {"kp_series": np.array([4.0, 3.5, 4.5])}
        detections = scanner.scan(alfa1, beta1, {})
        geo = [d for d in detections if d.tipo == PrecursorType.PERTURBACION_GEOMAGNETICA]
        assert len(geo) == 1

    def test_perturbacion_excluded_when_tormenta(self):
        """If Bz <= -10 and Kp >= 5, it's a tormenta, not a perturbacion."""
        scanner = self._make_scanner()
        omni_df = pd.DataFrame({
            "bz_gsm": [-15.0, -12.0],
            "plasma_speed": [600.0, 580.0],
        })
        alfa1 = {"omni_dataframe": omni_df}
        beta1 = {"kp_series": np.array([5.5, 6.0])}
        detections = scanner.scan(alfa1, beta1, {})
        geo = [d for d in detections if d.tipo == PrecursorType.PERTURBACION_GEOMAGNETICA]
        assert len(geo) == 0
        storm = [d for d in detections if d.tipo == PrecursorType.TORMENTA_SOLAR]
        assert len(storm) == 1

    def test_tormenta_solar_ve_la_grieta_de_dos_horas(self):
        """La tormenta del 2026-10-10, recreada: 22 h de calma + 2 h de grieta.

        La media de la ventana es ~−3,6 nT: la compuerta VIEJA (medias,
        bz ≤ −10) no disparó ni aquí ni en ninguna de las 1.770 h vivas.
        La nueva lee el EXTREMO (bz_min ≤ −10 ∧ kp_max ≥ 5) y ve la tormenta
        que el sistema vivió sin registrar UNA detección solar.
        Regla 8 medida: 1.305 h (0,45 %) en 30 años de histórico.
        """
        scanner = self._make_scanner()
        # 22 lecturas de calma + 2 de grieta: la tormenta real duró ~2 h
        serie_bz = [-1.0] * 22 + [-12.0, -28.9]
        omni_df = pd.DataFrame({
            "bz_gsm": serie_bz,
            "plasma_speed": [400.0] * 22 + [800.0, 841.0],
        })
        alfa1 = {"omni_dataframe": omni_df}
        # kp medio ~3,9 (por debajo de 5): sólo el EXTREMO cruza la puerta
        beta1 = {"kp_series": np.array([2.0, 3.0, 4.0, 7.0])}
        detections = scanner.scan(alfa1, beta1, {})
        storm = [d for d in detections if d.tipo == PrecursorType.TORMENTA_SOLAR]
        assert len(storm) == 1
        # Lo que reporta es el EXTREMO, no la media que diluye
        assert storm[0].values["bz_min_nT"] == -28.9
        assert storm[0].values["kp_max"] == 7.0
        # La media de la ventana NO cruza la compuerta vieja: sin extremos,
        # esta tormenta era invisible (el motivo de la recalibración)
        assert float(np.mean(serie_bz)) > -10.0

    def test_tormenta_solar_sin_dato_no_dispara(self):
        """Sin magnetómetro o sin Kp: ausencia no es cero (regla 7)."""
        scanner = self._make_scanner()
        detections = scanner.scan({}, {}, {})
        storm = [d for d in detections if d.tipo == PrecursorType.TORMENTA_SOLAR]
        pert = [d for d in detections if d.tipo == PrecursorType.PERTURBACION_GEOMAGNETICA]
        assert len(storm) == 0
        assert len(pert) == 0

    def test_perturbacion_moderada_con_extremos(self):
        """Bz_min −7 con Kp_max 3,5 al FINAL de la ventana: perturbación AHORA."""
        scanner = self._make_scanner()
        serie_bz = [-1.0] * 20 + [-6.0, -7.0]  # media ~−1,8: la puerta vieja no la veía
        omni_df = pd.DataFrame({
            "bz_gsm": serie_bz,
            "plasma_speed": [400.0] * 22,
        })
        alfa1 = {"omni_dataframe": omni_df}
        beta1 = {"kp_series": np.array([2.0, 3.0, 3.5])}
        detections = scanner.scan(alfa1, beta1, {})
        pert = [d for d in detections if d.tipo == PrecursorType.PERTURBACION_GEOMAGNETICA]
        assert len(pert) == 1
        assert pert[0].values["bz_min_2h_nT"] == -7.0

    def test_perturbacion_no_arrastro_la_grieta_de_ayer(self):
        """EL contrato de los cortes de 2 h (2026-10-13, orden del operador).

        La grieta ocurrió hace 22 h y AHORA está calmo: la ventana de 24 h
        mantenía la detección encendida todo el día (1 hora de disturbio
        real → 93 % de los ciclos, medido el 13-oct). Con cortes de 2 h la
        perturbación fluctúa: se apaga cuando el disturbio se apaga.
        La TORMENTA sí conserva la memoria de 24 h — son semánticas
        distintas: la perturbación es un estado de horas.
        """
        scanner = self._make_scanner()
        serie_bz = [-8.0, -7.0] + [-1.0] * 120  # grieta hace 22 h, calma ahora
        omni_df = pd.DataFrame({
            "bz_gsm": serie_bz,
            "plasma_speed": [400.0] * len(serie_bz),
        })
        alfa1 = {"omni_dataframe": omni_df}
        # Ítem 22 (2026-11-12): la serie es GFZ a 3 h; el pico queda 2
        # bloques atrás (6 h) y el último bloque (3 h, el corte honesto más
        # cercano al de 2 h) ya está en calma: no es perturbación ACTIVA.
        beta1 = {"kp_series": np.array([4.0, 1.0, 1.0])}  # Kp alto hace 2 bloques, no ahora
        detections = scanner.scan(alfa1, beta1, {})
        pert = [d for d in detections if d.tipo == PrecursorType.PERTURBACION_GEOMAGNETICA]
        assert len(pert) == 0, "la grieta de ayer NO es perturbación ACTIVA"
        # y el mínimo de 24 h sigue viéndola — para TORMENTA (si cumpliera
        # su compuerta Kp), que es la memoria de días que sí debe existir
        assert float(np.min(serie_bz)) == -8.0

    def test_multiple_simultaneous_precursors(self, monkeypatch):
        # D4/ítem 19 (2026-11-12): la regla Schumann está deshabilitada
        # por defecto (SCHUMANN_RULE_ENABLED=False); este test prueba la
        # LÓGICA con Hz sintética, así que la enciende solo aquí.
        monkeypatch.setattr(
            "sentinel_omega.core.precursor.scanner.SCHUMANN_RULE_ENABLED", True
        )

        scanner = self._make_scanner()
        omni_df = pd.DataFrame({
            "bz_gsm": [-25.0, -22.0],
            "plasma_speed": [700.0, 680.0],
        })
        alfa1 = {"omni_dataframe": omni_df}
        beta1 = {
            "kp_series": np.array([6.0, 7.0, 5.5, 6.5]),
            "schumann_frequency": 9.5,
            "schumann_activity": 250.0,
        }
        delta = {"atmospheric_readings": [
            {"station": "tlaxcala", "lat": 19.31, "lon": -98.24,
             "temp_c": 30.0, "weather_id": 211, "pressure_hpa": 1005.0,
             "humidity_pct": 60.0, "visibility_m": 8000},
        ]}
        rayos = {"calibrado": True, "umbral_densidad": 1.0, "umbral_energia": 1e-11,
                 "nodos": {0: {"densidad": 2.5, "energia_max": 1e-13, "n_archivos": 12}}}
        detections = scanner.scan(alfa1, beta1, delta, rayos_data=rayos)
        types = {d.tipo for d in detections}
        assert PrecursorType.TORMENTA_SOLAR in types
        assert PrecursorType.SCHUMANN in types
        assert PrecursorType.BLUE_JET in types
        assert len(detections) >= 3


class TestScannerSpriteRojo:

    def _make_scanner(self):
        from sentinel_omega.core.precursor.scanner import PrecursorScanner
        return PrecursorScanner()

    def test_sprite_rojo_detected(self):
        scanner = self._make_scanner()
        rayos = {"calibrado": True, "umbral_densidad": 10.0, "umbral_energia": 1e-12,
                 "nodos": {88: {"densidad": 0.5, "energia_max": 3e-12, "n_archivos": 12}}}
        detections = scanner.scan({}, {}, {}, rayos_data=rayos)
        sprites = [d for d in detections if d.tipo == PrecursorType.SPRITE_ROJO]
        assert len(sprites) == 1
        assert sprites[0].station == "nodo_88"
        assert not [d for d in detections if d.tipo == PrecursorType.BLUE_JET]

    def test_sprite_not_detected_bajo_umbral(self):
        scanner = self._make_scanner()
        rayos = {"calibrado": True, "umbral_densidad": 10.0, "umbral_energia": 1e-12,
                 "nodos": {88: {"densidad": 0.5, "energia_max": 5e-13, "n_archivos": 12}}}
        detections = scanner.scan({}, {}, {}, rayos_data=rayos)
        sprites = [d for d in detections if d.tipo == PrecursorType.SPRITE_ROJO]
        assert len(sprites) == 0


class TestScannerHurricane:

    def _make_scanner(self):
        from sentinel_omega.core.precursor.scanner import PrecursorScanner
        return PrecursorScanner()

    def test_hurricane_detected(self):
        scanner = self._make_scanner()
        hurricane_data = {
            "active_cyclones": [{
                "name": "Otis", "category": 5, "lat": 16.0, "lon": -99.0,
                "max_wind_kt": 165, "pressure_mb": 923, "distance_deg": 3.0,
            }],
        }
        detections = scanner.scan({}, {}, {}, hurricane_data=hurricane_data)
        hurr = [d for d in detections if d.tipo == PrecursorType.HURACAN]
        assert len(hurr) == 1
        assert hurr[0].confidence >= 0.8

    def test_no_hurricane_data(self):
        scanner = self._make_scanner()
        detections = scanner.scan({}, {}, {}, hurricane_data={})
        hurr = [d for d in detections if d.tipo == PrecursorType.HURACAN]
        assert len(hurr) == 0


class TestScannerTsunami:

    def _make_scanner(self):
        from sentinel_omega.core.precursor.scanner import PrecursorScanner
        return PrecursorScanner()

    def test_tsunamigenic_quake(self):
        scanner = self._make_scanner()
        beta1 = {"seismic_magnitudes": np.array([7.8, 4.5, 5.2, 3.1])}
        delta = {"max_quake_depth_km": 15.0}
        detections = scanner.scan({}, beta1, delta)
        tsunami = [d for d in detections if d.tipo == PrecursorType.TSUNAMI]
        assert len(tsunami) == 1
        assert tsunami[0].values["magnitude"] == 7.8

    def test_no_tsunami_m6(self):
        scanner = self._make_scanner()
        beta1 = {"seismic_magnitudes": np.array([6.5, 5.2, 3.1])}
        delta = {"max_quake_depth_km": 15.0}
        detections = scanner.scan({}, beta1, delta)
        tsunami = [d for d in detections if d.tipo == PrecursorType.TSUNAMI]
        assert len(tsunami) == 0


class TestScannerFinancialCorrelation:

    def _make_scanner(self):
        from sentinel_omega.core.precursor.scanner import PrecursorScanner
        return PrecursorScanner()

    def test_extreme_fear_plus_vix(self):
        scanner = self._make_scanner()
        financial = {"fear_greed": 10, "vix": 40.0, "btc_change_pct": -2.0, "market_signal": "neutral"}
        detections = scanner.scan({}, {}, {}, financial_data=financial)
        fin = [d for d in detections if d.tipo == PrecursorType.CORRELACION_FINANCIERA]
        assert len(fin) == 1
        assert fin[0].values["fear_greed"] == 10

    def test_triple_signal(self):
        # F-DELTA-3 (2026-11-13): market_signal ya no se cuenta — el conteo
        # es de las 3 señales independientes (FGI, VIX, BTC). Con las 3
        # activas el conteo es 3, no 4; market_signal sigue en values.
        scanner = self._make_scanner()
        financial = {"fear_greed": 8, "vix": 45.0, "btc_change_pct": -15.0, "market_signal": "bearish"}
        detections = scanner.scan({}, {}, {}, financial_data=financial)
        fin = [d for d in detections if d.tipo == PrecursorType.CORRELACION_FINANCIERA]
        assert len(fin) == 1
        assert fin[0].values["active_financial_signals"] == 3
        assert fin[0].values["market_signal"] == "bearish"

    def test_calm_market_no_detection(self):
        scanner = self._make_scanner()
        financial = {"fear_greed": 50, "vix": 15.0, "btc_change_pct": 2.0, "market_signal": "bullish"}
        detections = scanner.scan({}, {}, {}, financial_data=financial)
        fin = [d for d in detections if d.tipo == PrecursorType.CORRELACION_FINANCIERA]
        assert len(fin) == 0


class TestTelegramPrecursorFormat:

    def test_format_precursor_alert(self):
        from sentinel_omega.infrastructure.api.telegram import format_precursor_alert
        msg = format_precursor_alert(
            precursor_type="BLUE_JET",
            display_name="Blue Jet (Fuga Ionosférica)",
            value=1.0,
            details="Thunderstorm detected at Tlaxcala node",
            lat=19.31, lon=-98.24,
            lugar="Tlaxcala",
        )
        assert "SENTINEL OMEGA — PRECURSOR" in msg
        assert "Blue Jet" in msg
        assert "72h" in msg
        assert "48h" in msg
        assert "Tlaxcala" in msg


# ── Precipitation potential (Schumann-modular formula) ───────────────────────


class TestPrecipitacionPotencial:
    """
    Formula: Π_i(t) = μ_i(t) · (Φ_i(t) mod Φ_S(t))
      μ_i  = humidity_pct / 100
      Φ_i  = temp_c * (clouds_pct / 100) + 273.15   (K-scale)
      Φ_S  = schumann_hz * 10.0                      (K-scale)
    Threshold: 30.0
    """

    def test_formula_clear_day_below_threshold(self):
        """Low humidity, few clouds → small residual × low μ → not triggered."""
        pi = compute_precipitacion_potencial(
            humidity_pct=50.0, temp_c=20.0, clouds_pct=10.0, schumann_hz=7.83
        )
        assert pi < 30.0
        assert not detect_precipitacion_potencial(50.0, 20.0, 10.0, 7.83)

    def test_formula_heavy_rain_triggered(self):
        """High humidity, heavy clouds, warm → large Π_i → triggered."""
        pi = compute_precipitacion_potencial(
            humidity_pct=85.0, temp_c=28.0, clouds_pct=90.0, schumann_hz=8.2
        )
        assert pi >= 30.0
        assert detect_precipitacion_potencial(85.0, 28.0, 90.0, 8.2)

    def test_formula_overcast_triggered(self):
        """Overcast rain scenario: humidity=90, clouds=95."""
        pi = compute_precipitacion_potencial(
            humidity_pct=90.0, temp_c=18.0, clouds_pct=95.0, schumann_hz=7.9
        )
        assert pi >= 30.0

    def test_dry_desert_not_triggered(self):
        """Very low humidity, minimal clouds → no precipitation."""
        assert not detect_precipitacion_potencial(15.0, 35.0, 5.0, 7.83)

    def test_zero_schumann_returns_zero(self):
        """Guard: Φ_S ≤ 0 must not raise and must return 0."""
        pi = compute_precipitacion_potencial(90.0, 25.0, 100.0, schumann_hz=0.0)
        assert pi == 0.0

    def test_custom_threshold(self):
        """detect_ respects the threshold parameter."""
        pi = compute_precipitacion_potencial(70.0, 22.0, 60.0, 7.83)
        assert detect_precipitacion_potencial(70.0, 22.0, 60.0, 7.83, threshold=pi - 0.01)
        assert not detect_precipitacion_potencial(70.0, 22.0, 60.0, 7.83, threshold=pi + 0.01)

    def test_profile_registered(self):
        """PRECIPITACION must appear in PRECURSOR_PROFILES and PRECURSOR_DISPLAY_NAMES."""
        assert PrecursorType.PRECIPITACION in PRECURSOR_PROFILES
        assert PrecursorType.PRECIPITACION in PRECURSOR_DISPLAY_NAMES
        profile = PRECURSOR_PROFILES[PrecursorType.PRECIPITACION]
        assert "humidity_pct" in profile.variables
        assert "schumann_hz" in profile.variables
        assert "pi_i" in profile.variables

    def test_humidity_drives_result(self):
        """Doubling humidity (below saturation) roughly doubles Π_i."""
        pi_low = compute_precipitacion_potencial(40.0, 25.0, 80.0, 7.83)
        pi_high = compute_precipitacion_potencial(80.0, 25.0, 80.0, 7.83)
        assert pi_low > 0, "baseline Π_i must be positive for this ratio test"
        assert abs(pi_high / pi_low - 2.0) < 0.01


class TestScannerPrecipitacion:

    def _make_scanner(self):
        from sentinel_omega.core.precursor.scanner import PrecursorScanner
        return PrecursorScanner()

    def _beta1_with_schumann(self, hz: float = 8.2) -> dict:
        return {"schumann_frequency": hz, "schumann_activity": 150.0}

    def test_heavy_rain_reading_detected(self, monkeypatch):
        # D4/ítem 19 (2026-11-12): la regla Schumann está deshabilitada
        # por defecto (SCHUMANN_RULE_ENABLED=False); este test prueba la
        # LÓGICA con Hz sintética, así que la enciende solo aquí.
        monkeypatch.setattr(
            "sentinel_omega.core.precursor.scanner.SCHUMANN_RULE_ENABLED", True
        )

        scanner = self._make_scanner()
        atm = [{"station": "Xalapa", "lat": 19.5, "lon": -96.9,
                "humidity_pct": 88.0, "temp_c": 26.0, "clouds_pct": 92.0,
                "pressure_hpa": 1010.0, "weather_id": 800}]
        delta = {"atmospheric_readings": atm, "air_quality": {}}
        detections = scanner.scan({}, self._beta1_with_schumann(8.2), delta)
        prec = [d for d in detections if d.tipo == PrecursorType.PRECIPITACION]
        assert len(prec) == 1
        assert prec[0].station == "Xalapa"
        assert prec[0].values["pi_i"] >= 30.0
        assert prec[0].confidence >= 0.5

    def test_clear_day_no_detection(self):
        scanner = self._make_scanner()
        atm = [{"station": "node_A", "humidity_pct": 45.0, "temp_c": 22.0,
                "clouds_pct": 10.0, "pressure_hpa": 1015.0, "weather_id": 800}]
        delta = {"atmospheric_readings": atm, "air_quality": {}}
        detections = scanner.scan({}, self._beta1_with_schumann(7.83), delta)
        prec = [d for d in detections if d.tipo == PrecursorType.PRECIPITACION]
        assert len(prec) == 0

    def test_missing_schumann_no_detection(self):
        """If beta1 does not supply schumann_frequency, no precipitation scan."""
        scanner = self._make_scanner()
        atm = [{"station": "node_B", "humidity_pct": 95.0, "temp_c": 28.0,
                "clouds_pct": 100.0, "pressure_hpa": 1005.0, "weather_id": 500}]
        delta = {"atmospheric_readings": atm, "air_quality": {}}
        detections = scanner.scan({}, {}, delta)
        prec = [d for d in detections if d.tipo == PrecursorType.PRECIPITACION]
        assert len(prec) == 0

    def test_multiple_readings_multiple_detections(self, monkeypatch):
        # D4/ítem 19 (2026-11-12): la regla Schumann está deshabilitada
        # por defecto (SCHUMANN_RULE_ENABLED=False); este test prueba la
        # LÓGICA con Hz sintética, así que la enciende solo aquí.
        monkeypatch.setattr(
            "sentinel_omega.core.precursor.scanner.SCHUMANN_RULE_ENABLED", True
        )

        """Each rainy reading produces its own PrecursorDetection."""
        scanner = self._make_scanner()
        atm = [
            {"station": "A", "humidity_pct": 90.0, "temp_c": 25.0, "clouds_pct": 90.0,
             "pressure_hpa": 1008.0, "weather_id": 500},
            {"station": "B", "humidity_pct": 85.0, "temp_c": 27.0, "clouds_pct": 88.0,
             "pressure_hpa": 1007.0, "weather_id": 500},
        ]
        delta = {"atmospheric_readings": atm, "air_quality": {}}
        detections = scanner.scan({}, self._beta1_with_schumann(8.0), delta)
        prec = [d for d in detections if d.tipo == PrecursorType.PRECIPITACION]
        assert len(prec) == 2

    def test_high_pi_boosts_confidence(self, monkeypatch):
        # D4/ítem 19 (2026-11-12): la regla Schumann está deshabilitada
        # por defecto (SCHUMANN_RULE_ENABLED=False); este test prueba la
        # LÓGICA con Hz sintética, así que la enciende solo aquí.
        monkeypatch.setattr(
            "sentinel_omega.core.precursor.scanner.SCHUMANN_RULE_ENABLED", True
        )

        """A very high Π_i (≥ 45) should push confidence above 0.7."""
        scanner = self._make_scanner()
        atm = [{"station": "Veracruz", "lat": 19.18, "lon": -96.14,
                "humidity_pct": 92.0, "temp_c": 30.0, "clouds_pct": 95.0,
                "pressure_hpa": 1005.0, "weather_id": 500}]
        delta = {"atmospheric_readings": atm, "air_quality": {}}
        detections = scanner.scan({}, self._beta1_with_schumann(8.2), delta)
        prec = [d for d in detections if d.tipo == PrecursorType.PRECIPITACION]
        if prec:
            assert prec[0].confidence >= 0.70


# ── lod_ms sin dato: NULL, nunca un 0 sintético (26-sep) ──────────────

def test_lod_none_no_aplica_modificador():
    risk = compute_fantasma(bz=0, viento=0, sch_wpc=0, lod_ms=None)
    assert risk.lod_modifier == 0.0
    assert risk.components["lod_ms"] is None


def test_lod_por_defecto_es_sin_dato():
    risk = compute_fantasma(bz=1.0, viento=300.0, sch_wpc=0.0)
    assert risk.components["lod_ms"] is None
    assert risk.lod_modifier == 0.0


def test_reporte_con_lod_none_dice_sin_dato():
    from sentinel_omega.core.precursor.risk_calculator import format_risk_report
    texto = format_risk_report(compute_fantasma(bz=0, viento=0, sch_wpc=0, lod_ms=None))
    assert "sin dato" in texto


def test_guardado_con_lod_none_queda_null(tmp_path):
    import sqlite3
    from sentinel_omega.infrastructure.database.repository import SentinelRepository
    db = tmp_path / "lod.db"
    repo = SentinelRepository(db_path=str(db))
    _init = getattr(repo, "init_schema", None) or getattr(repo, "initialize", None)
    if callable(_init):
        _init()
    risk = compute_fantasma(bz=2.0, viento=400.0, sch_wpc=0.1, lod_ms=None)
    rid = repo.insert_precursor_cosmico(
        bz=2.0, viento=400.0, lod_ms=risk.components["lod_ms"],
        fantasma=risk.fantasma, nivel_riesgo=risk.risk_level,
    )
    con = sqlite3.connect(db)
    try:
        val = con.execute(
            "SELECT lod_ms FROM TBL_PRECURSORES_COSMICOS WHERE rowid = ?", (rid,)
        ).fetchone()[0]
    finally:
        con.close()
    assert val is None


# ── bz_nT sin dato: NULL, nunca un 0 sintético (26-sep) ───────────────
# PREC 12047 y 12110 guardaron bz_nT=0.0 en ciclos en que falló el
# magnetómetro: la columna bz_gsm no venía y el ciclo ponía 0.

def test_bz_none_no_aporta_y_queda_none():
    risk = compute_fantasma(bz=None, viento=400.0, sch_wpc=0.1)
    assert risk.components["bz_nT"] is None
    assert risk.bz_contribution == 0.0
    assert risk.bz_es_norte is False
    assert risk.fantasma == pytest.approx(400.0 * 0.02 + 0.1 * 1.5)


def test_bz_nan_es_sin_dato():
    risk = compute_fantasma(bz=float("nan"), viento=400.0, sch_wpc=0.0)
    assert risk.components["bz_nT"] is None
    assert risk.bz_contribution == 0.0


def test_reporte_con_bz_none_dice_sin_dato():
    from sentinel_omega.core.precursor.risk_calculator import format_risk_report
    texto = format_risk_report(compute_fantasma(bz=None, viento=400.0, sch_wpc=0.0))
    assert "Bz=sin dato" in texto


def test_riesgo_desde_senales_sin_bz_es_none():
    from sentinel_omega.core.precursor.risk_calculator import compute_risk_from_signals
    risk = compute_risk_from_signals([{"plasma_speed": 450.0}])
    assert risk.components["bz_nT"] is None


@pytest.mark.parametrize("columnas", [
    {"plasma_speed": [450.0, 460.0]},                                   # falla el magnetómetro
    {"bz_gsm": [float("nan"), float("nan")], "plasma_speed": [450.0, 460.0]},
])
def test_runner_sin_bz_gsm_da_bz_none(columnas):
    import pandas as pd
    from types import SimpleNamespace
    omni = pd.DataFrame(columnas)
    from sentinel_omega.infrastructure.pipeline.layer_runners import GeodynamicLayerRunner
    risk = GeodynamicLayerRunner._compute_precursor_risk(
        SimpleNamespace(), {"omni_dataframe": omni}, {}, {})
    assert risk.components["bz_nT"] is None
    assert risk.components["wind_kms"] == pytest.approx(455.0)


def test_runner_con_bz_gsm_sigue_igual():
    import numpy as np
    import pandas as pd
    from types import SimpleNamespace
    from sentinel_omega.infrastructure.pipeline.layer_runners import GeodynamicLayerRunner
    omni = pd.DataFrame({"bz_gsm": [-2.0, np.nan, -4.0], "plasma_speed": [450.0, 460.0, 470.0]})
    risk = GeodynamicLayerRunner._compute_precursor_risk(
        SimpleNamespace(), {"omni_dataframe": omni}, {}, {})
    assert risk.components["bz_nT"] == pytest.approx(-3.0)


def test_launcher_guarda_bz_none_no_cero():
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    from sentinel_omega.launcher import _log_cycle_summary
    risk = compute_fantasma(bz=None, viento=400.0, sch_wpc=0.0)
    status = SimpleNamespace(last_precursor_risk=risk, active_precursors=[],
                             alerts_dispatched=0, uptime_s=1.0, last_muro=None)
    repo = MagicMock()
    try:
        _log_cycle_summary(status, {}, repo, None, runner=None)
    except Exception:
        pass  # lo que viene después del guardado no importa aquí
    assert repo.insert_precursor_cosmico.called
    assert repo.insert_precursor_cosmico.call_args.kwargs["bz"] is None


def test_guardado_con_bz_none_queda_null(tmp_path):
    import sqlite3
    from sentinel_omega.infrastructure.database.repository import SentinelRepository
    db = tmp_path / "bz.db"
    repo = SentinelRepository(db_path=str(db))
    _init = getattr(repo, "init_schema", None) or getattr(repo, "initialize", None)
    if callable(_init):
        _init()
    risk = compute_fantasma(bz=None, viento=400.0, sch_wpc=0.1)
    rid = repo.insert_precursor_cosmico(
        bz=risk.components["bz_nT"], viento=400.0,
        fantasma=risk.fantasma, nivel_riesgo=risk.risk_level,
    )
    con = sqlite3.connect(db)
    try:
        val = con.execute(
            "SELECT bz_nT FROM TBL_PRECURSORES_COSMICOS WHERE rowid = ?", (rid,)
        ).fetchone()[0]
    finally:
        con.close()
    assert val is None


# ── omni: ffill(limit=1), sin arrastre de huecos reales (26-sep) ──────

def test_alfa1_no_arrastra_huecos_de_viento():
    import pandas as pd
    from unittest.mock import patch
    from sentinel_omega.infrastructure.pipeline.data_pipeline import GeodynamicPipeline
    t = pd.date_range("2026-09-27 01:00", periods=6, freq="1min", tz="UTC")
    mag = pd.DataFrame({"time_tag": t, "bz_gsm": [-1.0, -2.0, -3.0, -4.0, -5.0, -6.0]})
    # viento: faltan 01:02, 01:03 y 01:04 (minutos sin SOLAR1 activa)
    wind = pd.DataFrame({"time_tag": t[[0, 1, 5]],
                         "proton_speed": [400.0, 410.0, 450.0],
                         "proton_density": [3.0, 3.1, 3.5]})
    mod = "sentinel_omega.infrastructure.pipeline.data_pipeline."
    with patch(mod + "fetch_mag_field", return_value=mag), \
         patch(mod + "fetch_solar_wind", return_value=wind), \
         patch(mod + "fetch_proton_flux", return_value=None), \
         patch(mod + "fetch_kp_history", return_value=None):
        omni = GeodynamicPipeline().fetch_alfa1_data()["omni_dataframe"].set_index("time_tag")
    v = omni["plasma_speed"]
    assert v[t[2]] == 410.0                      # 1 minuto: alineación
    assert pd.isna(v[t[3]]) and pd.isna(v[t[4]])  # hueco real: NaN, no 410
    assert v[t[5]] == 450.0
    assert omni["bz_gsm"].notna().all()
    # los agregados ignoran el hueco en vez de contarlo como 410 repetido
    from sentinel_omega.core.features_onnx import agregados_omni
    cols = list(omni.columns)
    ag = agregados_omni(cols, omni[cols].values)
    assert ag["viento_avg"] == pytest.approx((400.0 + 410.0 + 410.0 + 450.0) / 4)


# ── viento_km_s sin dato: NULL, nunca un 0 sintético (26-sep) ─────────
# Si falla el feed de plasma, la columna plasma_speed no viene y el ciclo
# guardaba viento_km_s = 0. Mismo trato que Bz.

def test_viento_none_no_aporta_y_queda_none():
    risk = compute_fantasma(bz=-2.0, viento=None, sch_wpc=0.1)
    assert risk.components["wind_kms"] is None
    assert risk.wind_contribution == 0.0
    assert risk.fantasma == pytest.approx(4.0 + 0.1 * 1.5)


def test_viento_nan_es_sin_dato():
    risk = compute_fantasma(bz=-2.0, viento=float("nan"), sch_wpc=0.0)
    assert risk.components["wind_kms"] is None
    assert risk.wind_contribution == 0.0


def test_reporte_con_viento_none_dice_sin_dato():
    from sentinel_omega.core.precursor.risk_calculator import format_risk_report
    texto = format_risk_report(compute_fantasma(bz=None, viento=None, sch_wpc=0.0))
    assert "viento=sin dato" in texto and "Bz=sin dato" in texto


def test_riesgo_desde_senales_sin_viento_es_none():
    from sentinel_omega.core.precursor.risk_calculator import compute_risk_from_signals
    risk = compute_risk_from_signals([{"bz_mean": -3.0}])
    assert risk.components["wind_kms"] is None
    assert risk.components["bz_nT"] == -3.0


@pytest.mark.parametrize("columnas", [
    {"bz_gsm": [-2.0, -4.0]},                                           # falla el plasma
    {"bz_gsm": [-2.0, -4.0], "plasma_speed": [float("nan"), float("nan")]},
])
def test_runner_sin_plasma_speed_da_viento_none(columnas):
    import pandas as pd
    from types import SimpleNamespace
    from sentinel_omega.infrastructure.pipeline.layer_runners import GeodynamicLayerRunner
    risk = GeodynamicLayerRunner._compute_precursor_risk(
        SimpleNamespace(), {"omni_dataframe": pd.DataFrame(columnas)}, {}, {})
    assert risk.components["wind_kms"] is None
    assert risk.components["bz_nT"] == pytest.approx(-3.0)


def test_runner_viento_media_de_finitos():
    import pandas as pd
    from types import SimpleNamespace
    from sentinel_omega.infrastructure.pipeline.layer_runners import GeodynamicLayerRunner
    omni = pd.DataFrame({"bz_gsm": [-1.0, -1.0, -1.0], "plasma_speed": [400.0, float("nan"), 500.0]})
    risk = GeodynamicLayerRunner._compute_precursor_risk(
        SimpleNamespace(), {"omni_dataframe": omni}, {}, {})
    assert risk.components["wind_kms"] == pytest.approx(450.0)


def test_launcher_guarda_viento_none_no_cero():
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    from sentinel_omega.launcher import _log_cycle_summary
    risk = compute_fantasma(bz=-2.0, viento=None, sch_wpc=0.0)
    status = SimpleNamespace(last_precursor_risk=risk, active_precursors=[],
                             alerts_dispatched=0, uptime_s=1.0, last_muro=None)
    repo = MagicMock()
    try:
        _log_cycle_summary(status, {}, repo, None, runner=None)
    except Exception:
        pass
    assert repo.insert_precursor_cosmico.call_args.kwargs["viento"] is None
    assert repo.insert_precursor_cosmico.call_args.kwargs["bz"] == -2.0


def test_guardado_con_viento_none_queda_null(tmp_path):
    import sqlite3
    from sentinel_omega.infrastructure.database.repository import SentinelRepository
    db = tmp_path / "viento.db"
    repo = SentinelRepository(db_path=str(db))
    _init = getattr(repo, "init_schema", None) or getattr(repo, "initialize", None)
    if callable(_init):
        _init()
    risk = compute_fantasma(bz=None, viento=None, sch_wpc=0.1)
    rid = repo.insert_precursor_cosmico(
        bz=risk.components["bz_nT"], viento=risk.components["wind_kms"],
        fantasma=risk.fantasma, nivel_riesgo=risk.risk_level,
    )
    con = sqlite3.connect(db)
    try:
        fila = con.execute(
            "SELECT bz_nT, viento_km_s FROM TBL_PRECURSORES_COSMICOS WHERE rowid = ?", (rid,)
        ).fetchone()
    finally:
        con.close()
    assert fila == (None, None)


def test_dashboard_waterfall_con_null_no_revienta():
    """app.py: Bz y viento NULL no deben romper la descomposición."""
    st = pytest.importorskip("streamlit")
    pytest.importorskip("plotly")
    from unittest.mock import MagicMock, patch
    from sentinel_omega.infrastructure.dashboard import app
    fila = {"timestamp": 1.0, "bz_nT": None, "viento_km_s": None, "schumann_hz": 7.83,
            "schumann_activity": 10.0, "kp": 2.0, "lod_ms": None, "presion_hpa": 1013.0,
            "fase_lunar": 0.5, "protones": 0.1, "fantasma": 0.15, "nivel_riesgo": "LOW"}
    repo = MagicMock()
    repo.fantasma_component_breakdown.return_value = [fila]
    with patch.object(app, "st") as fake_st, patch.object(app, "go") as fake_go:
        app._render_fantasma_waterfall(repo)
    y = fake_go.Waterfall.call_args.kwargs["y"]
    assert y[0] == 0.0 and y[1] == 0.0


# ── Schumann sin lectura viva: NULL en PREC, «sin dato» (26-sep) ──────
# 323 filas de PREC guardaron 7.83 / 0 inventados cuando Tomsk no dio
# lectura (launcher: `else 7.83` y `schumann_wpc` 0). Ahora PREC guarda
# NULL y el reporte dice «Schumann=sin dato»; el vector ONNX sigue
# recibiendo 0 = «no lo sé» (Loki y Beta-1 no aceptan NULL/NaN).

def test_schumann_none_no_aporta_y_queda_none():
    risk = compute_fantasma(bz=-2.0, viento=400.0, sch_wpc=None)
    assert risk.components["schumann_wpc"] is None
    assert risk.schumann_contribution == 0.0
    assert risk.fantasma == pytest.approx(4.0 + 400.0 * 0.02)


def test_schumann_nan_es_sin_dato():
    risk = compute_fantasma(bz=0.0, viento=0.0, sch_wpc=float("nan"))
    assert risk.components["schumann_wpc"] is None
    assert risk.schumann_contribution == 0.0
    assert risk.fantasma == 0.0


def test_schumann_vivo_pasa_igual():
    risk = compute_fantasma(bz=0.0, viento=0.0, sch_wpc=0.2146)
    assert risk.components["schumann_wpc"] == pytest.approx(0.2146)
    assert risk.schumann_contribution == pytest.approx(0.2146 * 1.5)


def test_reporte_con_schumann_none_dice_sin_dato():
    texto = format_risk_report(compute_fantasma(bz=-1.0, viento=400.0, sch_wpc=None))
    assert "Schumann=sin dato" in texto


def test_reporte_con_schumann_vivo_muestra_valor():
    texto = format_risk_report(compute_fantasma(bz=-1.0, viento=400.0, sch_wpc=0.2146))
    assert "Schumann=sin dato" not in texto
    assert "21% WPC" in texto


def test_riesgo_desde_senales_sin_schumann_es_none():
    risk = compute_risk_from_signals([{"bz_mean": -3.0}])
    assert risk.components["schumann_wpc"] is None
    risk = compute_risk_from_signals([{"schumann_activity_pct": 30.0}])
    assert risk.components["schumann_wpc"] == pytest.approx(0.3)


@pytest.mark.parametrize("beta1", [
    {},                                        # la API no respondió
    {"schumann_activity": None},
    {"schumann_activity": float("nan")},
])
def test_runner_sin_schumann_da_none(beta1):
    from types import SimpleNamespace
    from sentinel_omega.infrastructure.pipeline.layer_runners import GeodynamicLayerRunner
    risk = GeodynamicLayerRunner._compute_precursor_risk(SimpleNamespace(), {}, beta1, {})
    assert risk.components["schumann_wpc"] is None
    assert risk.schumann_contribution == 0.0


def test_runner_con_schumann_vivo_pasa():
    from types import SimpleNamespace
    from sentinel_omega.infrastructure.pipeline.layer_runners import GeodynamicLayerRunner
    risk = GeodynamicLayerRunner._compute_precursor_risk(
        SimpleNamespace(), {}, {"schumann_activity": 21.46, "schumann_frequency": 8.26}, {})
    assert risk.components["schumann_wpc"] == pytest.approx(0.2146)


def _kwargs_guardado(risk, runner=None):
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    from sentinel_omega.launcher import _log_cycle_summary
    status = SimpleNamespace(last_precursor_risk=risk, active_precursors=[],
                             alerts_dispatched=0, uptime_s=1.0, last_muro=None)
    repo = MagicMock()
    try:
        _log_cycle_summary(status, {}, repo, None, runner=runner)
    except Exception:
        pass  # lo que viene después del guardado no importa aquí
    assert repo.insert_precursor_cosmico.called
    return repo.insert_precursor_cosmico.call_args.kwargs


def test_launcher_guarda_schumann_none_no_783():
    kw = _kwargs_guardado(compute_fantasma(bz=-2.0, viento=400.0, sch_wpc=None))
    assert kw["schumann_hz"] is None
    assert kw["schumann_activity"] is None


def test_launcher_guarda_schumann_vivo():
    from types import SimpleNamespace
    runner = SimpleNamespace(pipeline=SimpleNamespace(_cache={
        "beta1": {"schumann_frequency": 8.26, "schumann_activity": 21.46},
        "alfa1": {},
    }))
    kw = _kwargs_guardado(compute_fantasma(bz=-2.0, viento=400.0, sch_wpc=0.2146), runner)
    assert kw["schumann_hz"] == pytest.approx(8.26)
    assert kw["schumann_activity"] == pytest.approx(21.46)


def test_guardado_con_schumann_none_queda_null(tmp_path):
    import sqlite3
    from sentinel_omega.infrastructure.database.repository import SentinelRepository
    db = tmp_path / "sch.db"
    repo = SentinelRepository(db_path=str(db))
    _init = getattr(repo, "init_schema", None) or getattr(repo, "initialize", None)
    if callable(_init):
        _init()
    rid1 = repo.insert_precursor_cosmico(bz=-1.0, viento=400.0,
                                         schumann_hz=None, schumann_activity=None)
    rid2 = repo.insert_precursor_cosmico(bz=-1.0, viento=400.0)   # sin argumentos
    rid3 = repo.insert_precursor_cosmico(schumann_hz=8.26, schumann_activity=21.46)
    con = sqlite3.connect(db)
    try:
        q = "SELECT schumann_hz, schumann_activity FROM TBL_PRECURSORES_COSMICOS WHERE rowid = ?"
        f1, f2, f3 = (con.execute(q, (r,)).fetchone() for r in (rid1, rid2, rid3))
    finally:
        con.close()
    assert f1 == (None, None)
    assert f2 == (None, None)
    assert f3 == (8.26, 21.46)


def test_onnx_schumann_ausente_sigue_en_cero():
    """El vector ONNX no cambia: Schumann ausente = 0.0, nunca NaN."""
    from sentinel_omega.core.features_onnx import FEATURE_ORDER, vector_para
    for bot in ("beta1", "omega", "loki"):
        for rasgos in ({"kp_mean": 3.0},
                       {"kp_mean": 3.0, "schumann_mean": None, "schumann_std": float("nan")}):
            vec = vector_para(bot, rasgos)
            assert np.isfinite(vec).all()
            for i, clave in enumerate(FEATURE_ORDER[bot][:len(vec)]):
                if clave.startswith("schumann"):
                    assert vec[i] == 0.0


def test_features_vivas_sin_schumann_no_inventan_valor():
    """_build_live_features no pone schumann_mean si no hubo lectura viva."""
    from types import SimpleNamespace
    from sentinel_omega.launcher import _build_live_features
    from sentinel_omega.core.features_onnx import vector_para
    runner = SimpleNamespace(pipeline=SimpleNamespace(_cache={
        "beta1": {"kp_series": np.array([2.0, 3.0, 4.0])}, "alfa1": {},
    }))
    feats = _build_live_features(runner, None) or {}
    assert "schumann_mean" not in feats
    assert vector_para("beta1", feats)[2] == 0.0


def test_el_vector_onnx_sin_schumann_sigue_con_cero():
    """El VECTOR ONNX guarda su 0 = «no lo sé»; no recibe NULL.

    Ajustado el 2026-09-26 por la auditoría. Antes afirmaba
    `b1._schumann_activity == 0.0`, que es el ATRIBUTO INTERNO del agente, no
    el vector. Son cosas distintas: `beta1/agent.py` no tiene rama ONNX ---
    su vector lo arma `vector_para()` en `_aplicar_modelos` desde los rasgos
    del ciclo ---, así que ese 0,0 interno no protegía al modelo de nada.
    Lo que sí hacía era matar en silencio tres de las cinco rutas de decisión
    de beta1: `schumann_excited` (>15 %), `schumann_strong` (>30 %) y
    `composite_vibration`, mientras publicaba 7,83 Hz al 0 % como medición.

    La condición de T --- «el vector ONNX sigue recibiendo 0 como no lo sé»,
    porque con eso se entrenaron los ocho modelos --- se comprueba aquí donde
    de verdad vive: en `vector_para`. Beta-1 en sí ahora dice «sin dato», que
    es lo honesto. Ver `tests/test_beta1_sin_schumann.py`.
    """
    from sentinel_omega.core.features_onnx import FEATURE_ORDER, vector_para
    from sentinel_omega.layers.geodynamic.beta1.agent import Beta1Agent
    from sentinel_omega.layers.geodynamic.loki.agent import LokiAgent

    # sin Schumann en los rasgos del ciclo, las dos posiciones quedan en 0.0
    vec = vector_para("beta1", {"kp_mean": 3.0, "kp_max": 4.0})
    orden = FEATURE_ORDER["beta1"]
    assert vec[orden.index("schumann_mean")] == 0.0
    assert vec[orden.index("schumann_std")] == 0.0

    # y beta1 ya no finge una medición
    b1 = Beta1Agent()
    b1.ingest({"kp_series": np.array([2.0, 3.0] * 30)})
    assert b1._schumann_activity is None
    assert b1._schumann_hz is None
    sig = b1.analyze()
    assert sig.data["schumann_sin_dato"] is True

    loki = LokiAgent()
    loki.ingest({})
    assert np.isfinite(loki._data_vector).all()
    assert loki._data_vector[2] == 0.0


def _fake_st():
    from unittest.mock import MagicMock
    st = MagicMock()
    st.columns.side_effect = lambda n, *a, **k: [MagicMock() for _ in range(n if isinstance(n, int) else len(n))]
    return st


def test_dashboard_waterfall_con_schumann_null_no_revienta():
    pytest.importorskip("streamlit")
    pytest.importorskip("plotly")
    from unittest.mock import MagicMock, patch
    from sentinel_omega.infrastructure.dashboard import app
    fila = {"timestamp": 1.0, "bz_nT": -2.0, "viento_km_s": 400.0, "schumann_hz": None,
            "schumann_activity": None, "kp": 2.0, "lod_ms": None, "presion_hpa": 1013.0,
            "fase_lunar": 0.5, "protones": 0.1, "fantasma": 12.0, "nivel_riesgo": "MODERATE"}
    repo = MagicMock()
    repo.fantasma_component_breakdown.return_value = [fila]
    with patch.object(app, "st", _fake_st()), patch.object(app, "go") as fake_go:
        app._render_fantasma_waterfall(repo)
    y = fake_go.Waterfall.call_args.kwargs["y"]
    assert y[2] == 0.0


def test_dashboard_precursor_y_monitor_con_schumann_null_dicen_sin_dato():
    pytest.importorskip("streamlit")
    pytest.importorskip("plotly")
    from unittest.mock import MagicMock, patch
    from sentinel_omega.infrastructure.dashboard import app
    fila = {"timestamp": 1.0, "bz_nT": -2.0, "viento_km_s": 400.0, "schumann_hz": None,
            "schumann_activity": None, "kp": 2.0, "lod_ms": None, "presion_hpa": 1013.0,
            "fase_lunar": 0.5, "protones": 0.1, "fantasma": 12.0, "nivel_riesgo": "MODERATE"}
    repo = MagicMock()
    repo.get_precursores_cosmicos.return_value = [fila, dict(fila, timestamp=2.0)]
    repo.fantasma_component_breakdown.return_value = [fila]
    repo.schumann_trend.return_value = [
        {"timestamp": 2.0, "schumann_hz": None, "schumann_activity": None},
        {"timestamp": 1.0, "schumann_hz": None, "schumann_activity": None},
    ]
    st = _fake_st()
    with patch.object(app, "st", st), patch.object(app, "go"), \
         patch.object(app, "make_subplots"), patch.object(app, "get_repo", return_value=repo), \
         patch.object(app, "_render_risk_distribution", create=True):
        app.render_precursor_risk()
        app.render_schumann_monitor()
    textos = [str(c.args[0]) for c in st.markdown.call_args_list if c.args]
    assert "- **Schumann**: sin dato" in textos
    assert app._sch_txt(8.26, 21.46) == "8.26 Hz (21%)"
    assert app._sch_txt(float("nan"), None) == "sin dato"
