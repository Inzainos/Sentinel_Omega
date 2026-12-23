"""Huracanes: ausencia de campos y error de fuente no se inventan."""
from unittest.mock import MagicMock, patch

from sentinel_omega.infrastructure.api import noaa_hazards
from sentinel_omega.infrastructure.pipeline.layer_runners import GeodynamicLayerRunner


def test_presion_viento_y_movimiento_ausentes_quedan_null():
    respuesta = MagicMock()
    respuesta.json.return_value = {
        "activeStorms": [{
            "id": "cp042026", "name": "Pena",
            "latitudeNumeric": 11.1, "longitudeNumeric": -164.7,
        }]
    }
    respuesta.raise_for_status.return_value = None
    with patch.object(
        noaa_hazards, "get_session",
        return_value=MagicMock(get=MagicMock(return_value=respuesta)),
    ):
        tormenta = noaa_hazards.fetch_active_hurricanes()[0]
    assert tormenta.max_wind_kt is None
    assert tormenta.category is None
    assert tormenta.pressure_mb is None
    assert tormenta.movement_speed_kt is None
    assert tormenta.movement_dir is None


def test_error_de_red_no_es_lista_vacia_sin_tormentas():
    with patch.object(
        noaa_hazards, "get_session",
        side_effect=ConnectionError("caída de red"),
    ):
        assert noaa_hazards.fetch_active_hurricanes() is None


def test_runner_distingue_error_de_cero_tormentas():
    runner = object.__new__(GeodynamicLayerRunner)
    with patch(
        "sentinel_omega.infrastructure.api.noaa_hazards.fetch_active_hurricanes",
        return_value=None,
    ):
        assert runner._fetch_hurricane_data()["status"] == "unavailable"
    with patch(
        "sentinel_omega.infrastructure.api.noaa_hazards.fetch_active_hurricanes",
        return_value=[],
    ):
        salida = runner._fetch_hurricane_data()
        assert salida["status"] == "no_active_storms"
        assert salida["active_cyclones"] == []
