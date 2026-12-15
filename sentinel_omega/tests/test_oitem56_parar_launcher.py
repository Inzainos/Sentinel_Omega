"""O-ITEM5-6 — main() aborta si "Parar launcher" falla.

Defecto: _paso (:87) captura la excepción, loguea [X] FALLO, pone ok=False y
SIGUE; main() (:475) pasa al wipe aunque el launcher no se haya parado (con
Restart=always + watchdog, el launcher revive en medio del wipe).

El test carga el módulo por ruta, hace fallar parar_launcher y espía si
vaciar_memoria se llamó. main() se corre con argv por defecto (sin --no-wipe,
así que el wipe es el siguiente paso). El resto de los pasos se neutralizan.
"""

import importlib.util
import sys
from pathlib import Path

import pytest

_MOD_PATH = Path(__file__).resolve().parents[2] / "deploy" / "rebuild_completo.py"


def _load():
    spec = importlib.util.spec_from_file_location(
        "rebuild_completo_oitem56", _MOD_PATH
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _run(monkeypatch, parar_falla):
    mod = _load()
    # Resumen global del módulo: empieza limpio en cada test.
    mod.resumen["pasos"] = []
    mod.resumen["inicio"] = None
    mod.resumen["fin"] = None
    llamadas = {"vaciar": False, "respaldo": False}

    def parar():
        if parar_falla:
            raise RuntimeError("systemctl stop falló (simulado)")
        return "PID limpio"

    def respaldo():
        llamadas["respaldo"] = True

    def vaciar():
        llamadas["vaciar"] = True
        return {}

    monkeypatch.setattr(mod, "parar_launcher", parar)
    monkeypatch.setattr(mod, "respaldo_o_abortar", respaldo)
    monkeypatch.setattr(mod, "vaciar_memoria", vaciar)
    monkeypatch.setattr(mod, "inicializar", lambda: "ok")
    monkeypatch.setattr(mod, "tuning", lambda vacuum: "ok")
    monkeypatch.setattr(mod, "entrenar", lambda **k: "ok")
    monkeypatch.setattr(mod, "disciplina_y_barrido", lambda: {})
    monkeypatch.setattr(mod, "generar_reportes", lambda: "ok")
    monkeypatch.setattr(mod, "escribir_reporte_rebuild", lambda: "ok")
    monkeypatch.setattr(sys, "argv", ["rebuild_completo.py"])
    return mod, llamadas


def test_oitem56_aborta_si_parar_launcher_falla(monkeypatch):
    mod, llamadas = _run(monkeypatch, parar_falla=True)
    with pytest.raises(SystemExit) as exc:
        mod.main()
    assert exc.value.code == 1
    assert llamadas["vaciar"] is False, (
        "el wipe NO debe correr si el launcher no se paró"
    )
    assert llamadas["respaldo"] is False


def test_oitem56_sigue_si_parar_launcher_ok(monkeypatch):
    mod, llamadas = _run(monkeypatch, parar_falla=False)
    mod.main()  # no debe abortar
    assert llamadas["vaciar"] is True, (
        "con el launcher parado, el wipe sí corre"
    )
    assert llamadas["respaldo"] is True
