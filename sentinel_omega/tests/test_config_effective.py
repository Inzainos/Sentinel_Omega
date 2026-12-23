"""La configuración declara el mismo estado que ejecuta el pipeline."""
from pathlib import Path

import yaml

from sentinel_omega.config.sentinel_config import load_config


def test_yaml_y_configuracion_efectiva_coinciden():
    ruta = Path("sentinel_omega/config/sentinel.yaml")
    data = yaml.safe_load(ruta.read_text(encoding="utf-8"))
    assert data["pipeline"]["enable_satellite"] is True
    assert data["pipeline"]["enable_jupiter"] is False
    assert data["models"]["enabled"] is False
    assert data["models"]["fallback_to_mock"] is False

    cfg = load_config(str(ruta))
    assert cfg.onnx.enabled is False
    assert cfg.onnx.fallback_to_mock is False
