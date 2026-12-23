"""SIGTERM a mitad de ciclo (hallazgo 2026-12-14 08:19: SIGKILL de systemd).

El join(420) de una pieza no atendía la bandera de apagado.
"""
import threading
import time

from sentinel_omega.launcher import esperar_worker


def _worker(segundos):
    t = threading.Thread(target=time.sleep, args=(segundos,), daemon=True)
    t.start()
    return t


def test_termina_normal():
    assert esperar_worker(_worker(0.1), 5, 1, lambda: False, paso_s=0.05) == "ok"


def test_timeout_sin_apagado():
    t0 = time.monotonic()
    assert esperar_worker(_worker(10), 0.3, 1, lambda: False, paso_s=0.05) == "timeout"
    assert time.monotonic() - t0 < 1.0


def test_apagado_respeta_gracia_y_no_espera_el_timeout():
    t0 = time.monotonic()
    r = esperar_worker(_worker(30), 20, 0.3, lambda: True, paso_s=0.05)
    dt = time.monotonic() - t0
    assert r == "apagado" and 0.3 <= dt < 2.0


def test_apagado_pero_worker_termina_en_la_gracia():
    assert esperar_worker(_worker(0.1), 20, 2, lambda: True, paso_s=0.05) == "ok"
