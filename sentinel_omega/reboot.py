#!/usr/bin/env python3
"""
Sentinel Omega — Reboot (F-REBOOT-1 + F-REBOOT-2, 2026-11-26)

Reinicia el launcher por systemd (`systemctl --user restart
sentinel-omega.service`) en vez de relanzarlo a mano con `Popen` fuera de
systemd. El relanzado manual tenía dos defectos: corría con otro venv
(`/home/deamon/Sentinel_Omega/.venv`, distinto del `.venv_unified` de la
unit) y, como la unit tiene `Restart=always` + `RestartSec=10`, systemd
revivía el launcher de la unit Y el manual levantaba el suyo — dos
launchers peleando por el pidfile y la DB (evidencia histórica 2026-11-03:
decenas de "already running. Use shutdown.py first." en
`sentinel_omega.log.5`). Además dejaba un fd abierto al log (heredado por
el hijo) y el fallback `sys.executable` podía ser un intérprete sin
dependencias. Todo eso desaparece: no hay `Popen`, no hay fd, no hay
fallback — el reinicio lo hace systemd con el venv de la unit.

Uso:
    python sentinel_omega/reboot.py
    python sentinel_omega/reboot.py --force    # hoy sin efecto bajo systemd (lo gobierna la unit)

Los flags `--dashboard` y `--dry-run` YA NO SE ADMITEN: el `ExecStart` de
la unit (`/home/deamon/.venv_unified/bin/python sentinel_omega/launcher.py`,
sin flags) es el que manda. Si se pasan, el script aborta con error
explícito en vez de ignorarlos en silencio (un `--dry-run` ignorado
mandaría alertas de Telegram cuando el operador pidió que no).
"""

import argparse
import logging
import os
import subprocess
import sys
import time
from pathlib import Path

SENTINEL_UNIT = "sentinel-omega.service"
# El venv de la unit (verificado en vivo: 19 units lo usan). Si no existe,
# abortar con error explícito — nunca relanzar con `sys.executable`
# (F-REBOOT-2: ese intérprete puede no tener las dependencias).
VENV_UNIFIED = Path("/home/deamon/.venv_unified/bin/python")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [REBOOT] %(levelname)s %(message)s",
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
    r = _systemctl("is-active", unit)
    return r.stdout.strip() == "active"


def _main_pid(unit: str) -> int:
    r = _systemctl("show", unit, "-p", "MainPID")
    for line in r.stdout.splitlines():
        if line.startswith("MainPID="):
            try:
                return int(line.split("=", 1)[1])
            except ValueError:
                return 0
    return 0


def _cmdline_is_launcher(pid: int) -> bool:
    try:
        cmdline = Path(f"/proc/{pid}/cmdline").read_bytes().decode(errors="replace")
    except OSError:
        return False
    return "launcher.py" in cmdline


def reboot(args):
    logger.info("=" * 50)
    logger.info("  SENTINEL OMEGA — REBOOT")
    logger.info("=" * 50)

    if args.dashboard or args.dry_run:
        logger.error(
            "--dashboard/--dry-run ya no se admiten: el reinicio es por systemd "
            "y el ExecStart de la unit no lleva flags. Para arrancar con flags, "
            "corre el launcher a mano (fuera de systemd)."
        )
        sys.exit(2)
    if args.force:
        logger.warning(
            "--force hoy no tiene efecto: bajo systemd el timeout de parada y "
            "el SIGKILL los gobierna la unit (TimeoutStopSec/KillMode)."
        )

    if not VENV_UNIFIED.exists():
        logger.error(
            f"El venv de la unit no existe: {VENV_UNIFIED} — reboot abortado. "
            f"No se relanza con sys.executable (podría no tener las dependencias)."
        )
        sys.exit(1)

    logger.info(f"Restarting {SENTINEL_UNIT} por systemd...")
    r = _systemctl("restart", SENTINEL_UNIT)
    if r.returncode != 0:
        logger.error(f"systemctl restart devolvió rc={r.returncode}: {r.stderr.strip()}")
        sys.exit(1)

    for i in range(30):
        time.sleep(1)
        if _is_active(SENTINEL_UNIT):
            break
        if i % 5 == 4:
            logger.info(f"Waiting for restart... ({i + 1}s)")
    else:
        logger.error(f"{SENTINEL_UNIT} no quedó active tras 30s.")
        sys.exit(1)

    pid = _main_pid(SENTINEL_UNIT)
    if pid == 0 or not _cmdline_is_launcher(pid):
        logger.error(
            f"El MainPID de la unit ({pid}) no es el launcher — reboot no verificado."
        )
        sys.exit(1)

    logger.info(f"Sentinel Omega reiniciado por systemd (MainPID {pid}).")
    logger.info("Reboot complete.")


def parse_args():
    parser = argparse.ArgumentParser(
        description="Sentinel Omega — Reboot (stop + relaunch por systemd)",
    )
    parser.add_argument(
        "--force", action="store_true",
        help="Sin efecto bajo systemd (el timeout de parada lo gobierna la unit)",
    )
    parser.add_argument(
        "--dashboard", action="store_true",
        help="YA NO ADMITIDO: el ExecStart de la unit no lleva flags (aborta con error)",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="YA NO ADMITIDO: el ExecStart de la unit no lleva flags (aborta con error)",
    )
    return parser.parse_args()


if __name__ == "__main__":
    reboot(parse_args())
