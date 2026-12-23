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

    # TODOS los pasos, no una lista a mano: «Bandas por lugar» se añadió sin
    # tocar esta prueba y aquí corría de verdad contra la base de producción
    # (15 min, encontrado el 2026-12-16).
    for nombre, f in list(vars(mod).items()):
        if (getattr(f, "__module__", None) == mod.__name__ and callable(f)
                and nombre not in ("main", "_paso")):
            monkeypatch.setattr(mod, nombre, lambda *a, **k: "ok")
    monkeypatch.setattr(mod, "parar_launcher", parar)
    monkeypatch.setattr(mod, "respaldo_o_abortar", respaldo)
    monkeypatch.setattr(mod, "vaciar_memoria", vaciar)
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


def test_el_rebuild_arma_al_padre_con_sus_errores(monkeypatch):
    """El Padre ONNX se arma DENTRO del rebuild, después de entrenar y antes de
    los reportes (2026-12-16). Con el entrenamiento caído no se arma."""
    mod, _ = _run(monkeypatch, parar_falla=False)
    orden = []
    for paso in ("entrenar", "aprender_de_errores", "generar_reportes"):
        monkeypatch.setattr(mod, paso, lambda *a, _p=paso, **k: orden.append(_p))
    mod.main()
    assert orden == ["entrenar", "aprender_de_errores", "generar_reportes"]

    mod, _ = _run(monkeypatch, parar_falla=False)
    armado = []

    def truena(**k):
        raise RuntimeError("entrenamiento caído (simulado)")
    monkeypatch.setattr(mod, "entrenar", truena)
    monkeypatch.setattr(mod, "aprender_de_errores", lambda: armado.append(1))
    with pytest.raises(SystemExit):
        mod.main()
    assert not armado


def test_aprender_de_errores_no_calla_un_fallo(monkeypatch):
    import subprocess
    mod = _load()
    visto = {}

    def corre(cmd, **k):
        visto["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, visto["salida"])
    monkeypatch.setattr(subprocess, "run", corre)
    visto["salida"] = 0
    assert "Padre" in mod.aprender_de_errores()
    assert visto["cmd"][-1] == "--en-rebuild"      # si no, se saltaría a sí mismo
    visto["salida"] = 1
    with pytest.raises(RuntimeError):
        mod.aprender_de_errores()
