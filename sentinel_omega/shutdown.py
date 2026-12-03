#!/usr/bin/env python3
"""
Sentinel Omega — Shutdown (F-SHUTDOWN-1 + F-SHUTDOWN-3, 2026-11-26)

Apaga el sistema en el orden R-SHUTDOWN-1 (orden de Elán 2026-11-26 06:24;
fuente: `deploy/DEPLOY.md`, sección 2026-11-26):
    1º el watchdog, 2º los timers, 3º Sentinel
por `systemctl --user`, verificando `inactive` antes de salir 0.

Por qué por units y no por PID: la unit `sentinel-omega.service` tiene
`Restart=always` + `RestartSec=10` — un SIGTERM al PID del pidfile NO apaga
nada (systemd revive el launcher a los 10 s) y el watchdog re-levanta el
sistema si sigue activo. El SIGTERM al PID solo sirve fuera de systemd
(launcher manual); bajo systemd no se usa.

Uso:
    python sentinel_omega/shutdown.py
    python sentinel_omega/shutdown.py --force    # SIGKILL si el PID manual no muere
"""

import argparse
import logging
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

PIDFILE = Path(__file__).parent / "data" / "sentinel_omega.pid"

# R-SHUTDOWN-1: orden de parada. Los timers se paran (stop, no disable):
# dejan de disparar ahora y vuelven con el próximo arranque (siguen enabled).
WATCHDOG_UNIT = "sentinel-omega-watchdog.service"
SENTINEL_UNIT = "sentinel-omega.service"
# Lista explícita, medida en vivo (systemctl --user list-timers, 2026-11-26):
# 7 timers sentinel-omega-*.timer. Si aparece un timer nuevo, hay que
# añadirlo aquí (la lista explícita es auditable; el glob no lo es).
TIMER_UNITS = [
    "sentinel-omega-autofix-full.timer",
    "sentinel-omega-autofix.timer",
    "sentinel-omega-d8-snapshots.timer",
    "sentinel-omega-mantenimiento.timer",
    "sentinel-omega-onnx-retrain.timer",
    "sentinel-omega-rebuild-watch.timer",
    "sentinel-omega-rutinas.timer",
]

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [SHUTDOWN] %(levelname)s %(message)s",
)
logger = logging.getLogger(__name__)


def _systemctl(*args: str) -> subprocess.CompletedProcess:
    """`systemctl --user` con XDG_RUNTIME_DIR garantizado."""
    env = dict(os.environ)
    env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    return subprocess.run(
        ["systemctl", "--user", *args],
        capture_output=True, text=True, env=env,
    )


def _is_active(unit: str) -> bool:
    """True solo si `systemctl is-active` dice `inactive`.

    `is-active` de una unit inexistente también dice `inactive` (rc 3) —
    eso cuenta como parada: no hay nada que parar.
    """
    r = _systemctl("is-active", unit)
    return r.stdout.strip() == "inactive"


def _stop_unit(unit: str) -> bool:
    r = _systemctl("stop", unit)
    if r.returncode != 0:
        logger.warning(f"systemctl stop {unit} devolvió rc={r.returncode}: {r.stderr.strip()}")
    return _is_active(unit)


def _read_pid() -> int:
    if not PIDFILE.exists():
        return 0
    try:
        return int(PIDFILE.read_text().strip())
    except (ValueError, OSError):
        return 0


def _process_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        # Proceso existe pero pertenece a otro usuario (ej. root) -> sí está vivo
        return True
    except ProcessLookupError:
        return False
    except OSError:
        return False


def _cmdline_is_launcher(pid: int) -> bool:
    """F-SHUTDOWN-3: el PID debe ser el launcher antes de señalizarlo.

    Un pidfile rancio con un PID reciclado por otro proceso NO se señaliza.
    """
    try:
        cmdline = Path(f"/proc/{pid}/cmdline").read_bytes().decode(errors="replace")
    except OSError:
        return False
    return "launcher.py" in cmdline


def _stop_pid_manual(pid: int, force: bool = False) -> bool:
    """SIGTERM al PID solo si es el launcher y solo fuera de systemd.

    Se llama DESPUÉS de parar las units: si el launcher lo gestiona systemd,
    ya está muerto y esto no hace nada. Solo cubre un launcher manual.
    """
    if not _process_alive(pid):
        return True
    if not _cmdline_is_launcher(pid):
        logger.error(
            f"PID {pid} NO es el launcher (cmdline no contiene launcher.py) — "
            f"no se señaliza (pidfile rancio o PID reciclado)."
        )
        return False
    # Si el proceso es de otro usuario (root), no podremos signalearlo
    try:
        os.kill(pid, 0)
    except PermissionError:
        logger.error(f"PID {pid} pertenece a otro usuario (root?). No se puede señalear sin sudo.")
        logger.error(f"Ejecuta: sudo kill -TERM {pid}  &&  sudo rm {PIDFILE}")
        return False

    logger.info(f"Sending SIGTERM to Sentinel Omega (PID {pid})...")
    os.kill(pid, signal.SIGTERM)

    for i in range(30):
        time.sleep(1)
        if not _process_alive(pid):
            logger.info(f"Sentinel Omega (PID {pid}) terminated gracefully.")
            try:
                PIDFILE.unlink(missing_ok=True)
            except PermissionError:
                logger.warning(f"Pidfile pertenece a otro usuario — no se puede borrar sin sudo: {PIDFILE}")
            return True
        if i % 5 == 4:
            logger.info(f"Waiting for shutdown... ({i + 1}s)")

    if force:
        logger.warning(f"SIGTERM timeout — sending SIGKILL to PID {pid}...")
        os.kill(pid, signal.SIGKILL)
        time.sleep(2)
        if not _process_alive(pid):
            logger.info(f"Sentinel Omega (PID {pid}) killed.")
            try:
                PIDFILE.unlink(missing_ok=True)
            except PermissionError:
                logger.warning(f"Pidfile pertenece a otro usuario — no se puede borrar sin sudo: {PIDFILE}")
            return True
        logger.error(f"Failed to kill PID {pid}.")
        return False
    logger.warning(
        f"Sentinel Omega (PID {pid}) did not stop within 30s. "
        f"Use --force to send SIGKILL."
    )
    return False


def shutdown(force: bool = False):
    # 1º watchdog (si sigue activo, re-levanta el sistema)
    logger.info(f"Stopping watchdog ({WATCHDOG_UNIT})...")
    if not _stop_unit(WATCHDOG_UNIT):
        logger.error(f"El watchdog no quedó inactive — apagado abortado.")
        sys.exit(1)
    # 2º timers (que nada dispare durante el apagado)
    logger.info(f"Stopping {len(TIMER_UNITS)} timers...")
    for timer in TIMER_UNITS:
        if not _stop_unit(timer):
            logger.error(f"El timer {timer} no quedó inactive — apagado abortado.")
            sys.exit(1)
    # 3º Sentinel
    logger.info(f"Stopping Sentinel ({SENTINEL_UNIT})...")
    if not _stop_unit(SENTINEL_UNIT):
        logger.error(f"Sentinel no quedó inactive — apagado abortado.")
        sys.exit(1)

    logger.info("Watchdog, timers y Sentinel están inactive (R-SHUTDOWN-1).")

    # PID residual: solo si hay un launcher manual fuera de systemd.
    pid = _read_pid()
    if pid == 0:
        logger.info("No PID file found — Sentinel Omega is not running.")
        sys.exit(0)
    if not _process_alive(pid):
        logger.info(f"PID {pid} is not running (stale pidfile). Cleaning up.")
        try:
            PIDFILE.unlink(missing_ok=True)
        except PermissionError:
            logger.warning(f"Stale pidfile pertenece a otro usuario — no se puede borrar sin sudo: {PIDFILE}")
        sys.exit(0)
    if not _stop_pid_manual(pid, force=force):
        sys.exit(1)
    sys.exit(0)


def parse_args():
    parser = argparse.ArgumentParser(
        description="Sentinel Omega — Graceful Shutdown (R-SHUTDOWN-1)",
    )
    parser.add_argument(
        "--force", action="store_true",
        help="Send SIGKILL if graceful shutdown times out (30s, solo PID manual)",
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    shutdown(force=args.force)
