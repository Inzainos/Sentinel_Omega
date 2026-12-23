"""agent_health debe reconocer un modelo instalado aunque la config use el
nombre corto (``nemotron-mini``) y Ollama lo reporte con tag
(``nemotron-mini:latest``). Falso positivo real: 2026-12-14, el watchdog de
Sentinel marcaba agent=False en cada ciclo con los dos modelos instalados."""
from sentinel_omega.infrastructure.messaging import agent_bridge as ab


def _ollama_falso(monkeypatch, tags, ps):
    def fake_get(url, timeout=5.0):
        if url.endswith("/api/tags"):
            return {"models": [{"name": n} for n in tags]}
        if url.endswith("/api/ps"):
            return {"models": [{"name": n} for n in ps]}
        raise AssertionError(url)
    monkeypatch.setattr(ab, "_http_get_json", fake_get)
    monkeypatch.setattr(ab, "SENTINEL_MODELS", {"ligero": "nemotron-mini", "pesado": "gemma3:4b"})


def test_nombre_corto_contra_tag_latest(monkeypatch):
    _ollama_falso(monkeypatch, ["nemotron-mini:latest", "gemma3:4b"], ["nemotron-mini:latest"])
    h = ab.agent_health()
    assert h["ok"] is True
    assert h["modelos_faltantes"] == []
    por_rol = {m["rol"]: m for m in h["modelos"]}
    assert por_rol["ligero"]["instalado"] is True and por_rol["ligero"]["cargado"] is True
    assert por_rol["pesado"]["instalado"] is True and por_rol["pesado"]["cargado"] is False
    assert por_rol["ligero"]["modelo"] == "nemotron-mini"  # contrato: nombre de la config


def test_faltante_real_sigue_detectado(monkeypatch):
    _ollama_falso(monkeypatch, ["gemma3:4b"], [])
    h = ab.agent_health()
    assert h["ok"] is False
    assert h["modelos_faltantes"] == ["nemotron-mini"]


def test_tag_distinto_no_cuenta_como_instalado(monkeypatch):
    _ollama_falso(monkeypatch, ["nemotron-mini:4b", "gemma3:latest"], [])
    h = ab.agent_health()
    assert set(h["modelos_faltantes"]) == {"nemotron-mini", "gemma3:4b"}


def test_con_tag():
    assert ab._con_tag("nemotron-mini") == "nemotron-mini:latest"
    assert ab._con_tag("gemma3:4b") == "gemma3:4b"
    assert ab._con_tag("registry.local:5000/foo") == "registry.local:5000/foo:latest"
