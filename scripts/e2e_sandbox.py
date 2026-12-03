#!/usr/bin/env python3
"""E2E real de Sentinel Omega sobre una copia desechable de código y SQLite.

No escribe en la base ni en el estado de producción. El ciclo usa fuentes reales,
pero Telegram queda en dry-run y con una trampa de transporte. El informe distingue
`verified`, `degraded` (fuente ausente/stale/incompatible) y `failed`.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB_NAME = "SENTINEL_OMEGA_PRO.db"
BOTS = {"alfa1", "alfa2", "beta1", "beta2", "delta", "omega", "loki", "padre"}


def parse_env_file(path: Path) -> dict[str, str]:
    """Lee KEY=VALUE sin ejecutar shell ni emitir secretos por stdout."""
    valores: dict[str, str] = {}
    if not path.exists():
        return valores
    for linea in path.read_text(encoding="utf-8").splitlines():
        linea = linea.strip()
        if not linea or linea.startswith("#") or "=" not in linea:
            continue
        if linea.startswith("export "):
            linea = linea[7:].lstrip()
        clave, valor = linea.split("=", 1)
        clave = clave.strip()
        if not clave or any(c.isspace() for c in clave):
            continue
        valor = valor.strip()
        if len(valor) >= 2 and valor[0] == valor[-1] and valor[0] in "'\"":
            valor = valor[1:-1]
        valores[clave] = valor
    return valores


def backup_database(source: Path, destination: Path) -> None:
    """SQLite Online Backup; nunca sobrescribe una imagen previa."""
    source = Path(source).resolve()
    destination = Path(destination).resolve()
    if destination.exists():
        raise FileExistsError(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    dst = sqlite3.connect(destination)
    try:
        src.backup(dst)
        dst.commit()
        check = dst.execute("PRAGMA integrity_check").fetchone()[0]
        if check != "ok":
            raise RuntimeError(f"integrity_check={check}")
    finally:
        dst.close()
        src.close()


def _ignore_copy(directory: str, names: list[str]):
    ignorar = {"__pycache__", ".pytest_cache", "node_modules"}
    if Path(directory).name == "sentinel_omega":
        ignorar.add("data")
    return shutil.ignore_patterns(*ignorar)(directory, names)


def prepare_sandbox(source_root: Path, work_dir: Path) -> dict[str, Path]:
    source_root = source_root.resolve()
    work_dir = work_dir.resolve()
    if work_dir == source_root or source_root in work_dir.parents:
        raise ValueError("El sandbox no puede vivir dentro del árbol de producción")
    src = work_dir / "src"
    state = work_dir / "state"
    guard = work_dir / "guard"
    src.mkdir(parents=True, exist_ok=True)
    state.mkdir(parents=True, exist_ok=True)
    guard.mkdir(parents=True, exist_ok=True)
    for nombre in ("sentinel_omega", "scripts", "deploy", "archive"):
        origen = source_root / nombre
        if origen.exists():
            shutil.copytree(origen, src / nombre, ignore=_ignore_copy, dirs_exist_ok=True)
    data = src / "sentinel_omega" / "data"
    data.mkdir(parents=True, exist_ok=True)
    db = data / DB_NAME
    if not db.exists():
        backup_database(source_root / "sentinel_omega" / "data" / DB_NAME, db)
    (guard / "sitecustomize.py").write_text(_GUARD, encoding="utf-8")
    return {"source": source_root, "work": work_dir, "src": src,
            "state": state, "guard": guard, "db": db}


def _parse_time(valor):
    if valor is None:
        return None
    if isinstance(valor, (int, float)):
        return float(valor)
    texto = str(valor).strip()
    if not texto:
        return None
    try:
        return float(texto)
    except ValueError:
        pass
    try:
        dt = datetime.fromisoformat(texto.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return None


def _evidence(conn, sql, params=()):
    try:
        return conn.execute(sql, params).fetchone()
    except sqlite3.Error:
        return None


def _fresh(valor, max_age_s, ahora):
    ts = _parse_time(valor)
    return ts is not None and 0 <= ahora - ts <= max_age_s


def _domain(status, **evidence):
    return {"status": status, **evidence}


def validate_database(db_path: Path, previous_cycle_id: int, ahora=None) -> dict:
    """Valida datos recientes; no confunde `NEUTRAL` con cobertura verificada."""
    ahora = time.time() if ahora is None else float(ahora)
    conn = sqlite3.connect(f"file:{Path(db_path).resolve()}?mode=ro", uri=True)
    try:
        ciclo = _evidence(conn, "SELECT id,timestamp FROM TBL_CICLOS ORDER BY id DESC LIMIT 1")
        cycle_id = int(ciclo[0]) if ciclo else None
        clima = _evidence(conn, "SELECT MAX(timestamp_blk) FROM tbl_clima_espacial_raw")
        esa = _evidence(conn, "SELECT MAX(timestamp_blk) FROM tbl_cobertura_satelital")
        rot = _evidence(conn, "SELECT MAX(medido_at) FROM tbl_alfa2_cobertura_zona")
        xray = _evidence(conn, "SELECT timestamp_blk,flux_max,banda FROM tbl_xray_vivo ORDER BY timestamp_blk DESC LIMIT 1")
        space_ok = all((
            clima and _fresh(clima[0], 3 * 3600, ahora),
            esa and _fresh(esa[0], 3 * 3600, ahora),
            rot and _fresh(rot[0], 2 * 3600, ahora),
            xray and xray[2] == "0.1-0.8nm" and _fresh(xray[0], 3 * 3600, ahora),
        ))
        domains = {
            "space": _domain(
                "verified" if space_ok else "degraded",
                reason="clima/ESA/rotación recientes y GOES 0.1-0.8nm" if space_ok else "frescura incompleta o banda distinta de 0.1-0.8nm",
                clima=clima[0] if clima else None,
                esa=esa[0] if esa else None,
                rotacion=rot[0] if rot else None,
                goes={"timestamp": xray[0], "banda": xray[2], "flux": xray[1]} if xray else None,
            )
        }
        sismo = _evidence(conn, "SELECT event_id,created_at FROM TBL_HISTORICO_SISMICO ORDER BY created_at DESC LIMIT 1")
        earth_ok = bool(sismo and _fresh(sismo[1], 3 * 3600, ahora))
        domains["earth"] = _domain(
            "verified" if earth_ok else "degraded",
            reason="USGS persistido recientemente" if earth_ok else "sin alta USGS reciente",
            ultimo=dict(zip(("event_id", "created_at"), sismo)) if sismo else None,
        )
        beta2 = _evidence(conn, "SELECT updated_at,payload_json FROM tbl_locf_cache WHERE source_key='beta2'")
        medicion = None
        if beta2:
            try:
                payload = json.loads(beta2[1])
                presion = (payload.get("pressure_gradient") or {}).get("mean_pressure")
                so2 = (payload.get("air_quality") or {}).get("so2")
                medicion = {"pressure": presion, "so2": so2}
            except (TypeError, json.JSONDecodeError):
                medicion = None
        atmosphere_ok = bool(
            beta2 and _fresh(beta2[0], 3 * 3600, ahora)
            and medicion and any(v is not None for v in medicion.values())
        )
        domains["atmosphere"] = _domain(
            "verified" if atmosphere_ok else "degraded",
            reason="OWM reciente con medición" if atmosphere_ok else "OWM ausente/stale o sin medición",
            actualizado=beta2[0] if beta2 else None,
            medicion=medicion,
        )
        fin = _evidence(conn, "SELECT timestamp_blk,fetch_flags FROM tbl_psique_financiera ORDER BY timestamp_blk DESC LIMIT 1")
        flags = {}
        if fin:
            try:
                flags = json.loads(fin[1] or "{}")
            except json.JSONDecodeError:
                flags = {}
        financial_ok = bool(fin and _fresh(fin[0], 2 * 3600, ahora) and any(flags.values()))
        domains["financial"] = _domain(
            "verified" if financial_ok else "degraded",
            reason="fila financiera reciente con fuente medida" if financial_ok else "sin fila reciente o fuente medida",
            timestamp=fin[0] if fin else None,
            fetch_flags=flags,
        )
        bots = {
            r[0] for r in conn.execute(
                "SELECT DISTINCT bot_name FROM TBL_JUEZ_AUDITORIA "
                "WHERE fase='viva' AND COALESCE(en_vivo,1)=1"
            ).fetchall()
        } if _evidence(conn, "SELECT 1 FROM TBL_JUEZ_AUDITORIA LIMIT 1") else set()
        consensus_ok = bool(
            cycle_id is not None and cycle_id > previous_cycle_id
            and ciclo and _fresh(ciclo[1], 3600, ahora) and BOTS <= bots
        )
        domains["consensus"] = _domain(
            "verified" if consensus_ok else "degraded",
            reason="ciclo nuevo y ocho bots registrados" if consensus_ok else "sin ciclo nuevo, fresco o bots completos",
            bots=sorted(bots),
        )
        return {
            "overall": "verified" if all(d["status"] == "verified" for d in domains.values()) else "degraded",
            "cycle_id": cycle_id,
            "previous_cycle_id": previous_cycle_id,
            "domains": domains,
        }
    finally:
        conn.close()


def _subprocess_env(paths, interpreter):
    env = os.environ.copy()
    for clave, valor in parse_env_file(Path.home() / ".env.deamon").items():
        env.setdefault(clave, valor)
    env.update({
        "PYTHONPATH": os.pathsep.join((str(paths["guard"]), str(paths["src"]))),
        "SENTINEL_DB": str(paths["db"]),
        "SENTINEL_DATA_DIR": str(paths["db"].parent),
        "SENTINEL_OMEGA_ROOT": str(paths["src"] / "sentinel_omega"),
        "CONSENSUS_EXPERT_AGENT_ROOT": str(paths["state"] / "consensus-expert-agent"),
        "TG_DIGEST_STATE": str(paths["state"] / "estado_digesto.json"),
        "ALERT_QUEUE_PATH": str(paths["state"]),
        "SENTINEL_DRY_RUN": "1",
        "SENTINEL_SANDBOX_STATE": str(paths["state"]),
        "PYTHONDONTWRITEBYTECODE": "1",
        "TMPDIR": "/tmp/opencode",
    })
    for clave in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "TELEGRAM_WEBAPP_URL"):
        env.pop(clave, None)
    return env


def _run_logged(command, cwd, env, log_path, timeout):
    with Path(log_path).open("w", encoding="utf-8") as log:
        return subprocess.run(
            command, cwd=cwd, env=env, stdout=log,
            stderr=subprocess.STDOUT, timeout=timeout, check=False,
        )


def run_e2e(source_root=ROOT, work_dir=None, with_nasa=False, timeout=480, report_path=None):
    paths = prepare_sandbox(
        Path(source_root),
        Path(work_dir or tempfile.mkdtemp(prefix="sentinel-e2e.", dir="/tmp/opencode")),
    )
    conn_prev = sqlite3.connect(f"file:{paths['db']}?mode=ro", uri=True)
    try:
        previous = _evidence(
            conn_prev, "SELECT COALESCE(MAX(id),0) FROM TBL_CICLOS",
        )[0]
    finally:
        conn_prev.close()
    env = _subprocess_env(paths, Path(sys.executable))
    launcher_log = paths["state"] / f"launcher_{int(time.time())}.log"
    resultado = _run_logged(
        [sys.executable, "-B", str(paths["src"] / "sentinel_omega" / "launcher.py"), "--once", "--dry-run"],
        paths["src"], env, launcher_log, timeout,
    )
    salida = validate_database(paths["db"], previous)
    if resultado.returncode != 0:
        salida["overall"] = "failed"
    salida["launcher"] = {"returncode": resultado.returncode, "log": str(launcher_log)}
    if resultado.returncode == 0:
        codigo_verificacion = f'''
import sqlite3
from sentinel_omega.infrastructure.pipeline.verificacion import verificar_juez
from sentinel_omega.infrastructure.messaging.plantillas_concilio import snapshot_2h, snapshot_miniapp
p = {str(paths["db"])!r}
conn = sqlite3.connect(p)
print(verificar_juez(conn, forzar=True))
conn.close()
conn = sqlite3.connect(f"file:{{p}}?mode=ro", uri=True)
conn.row_factory = sqlite3.Row
p2h = snapshot_2h(conn)
mini = snapshot_miniapp(conn)
assert "ts" in p2h and "ts" in mini and "auditoria" in mini
print({{"snapshots": "verified", "goes_clase": p2h.get("goes_clase")}})
conn.close()
'''
        ver_log = paths["state"] / f"verificacion_{int(time.time())}.log"
        verificacion = _run_logged(
            [sys.executable, "-B", "-c", codigo_verificacion],
            paths["src"], env, ver_log, timeout,
        )
        salida["verification"] = {
            "returncode": verificacion.returncode, "log": str(ver_log),
        }
        if verificacion.returncode != 0 and salida["overall"] == "verified":
            salida["overall"] = "degraded"
    if with_nasa and resultado.returncode == 0:
        codigo = (
            "from sentinel_omega.infrastructure.pipeline.backcast import run_backfill_secundario; "
            f"print(run_backfill_secundario({str(paths['db'])!r}))"
        )
        nasa_log = paths["state"] / f"nasa_{int(time.time())}.log"
        nasa = _run_logged(
            [sys.executable, "-B", "-c", codigo], paths["src"], env, nasa_log, timeout,
        )
        conn_nasa = sqlite3.connect(f"file:{paths['db']}?mode=ro", uri=True)
        try:
            fila = _evidence(
                conn_nasa, "SELECT MAX(timestamp_blk),COUNT(*) FROM tbl_desgasificacion_raw",
            )
        finally:
            conn_nasa.close()
        salida["nasa"] = {
            "returncode": nasa.returncode, "log": str(nasa_log),
            "max_fecha": fila[0] if fila else None,
            "filas": fila[1] if fila else None,
        }
        if nasa.returncode != 0 and salida["overall"] == "verified":
            salida["overall"] = "degraded"
    salida["sandbox"] = str(paths["work"])
    salida["created_utc"] = datetime.now(timezone.utc).isoformat()
    destino = Path(report_path) if report_path else paths["state"] / f"e2e_report_{int(time.time() * 1000)}.json"
    if destino.exists():
        raise FileExistsError(destino)
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(json.dumps(salida, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    salida["report"] = str(destino)
    return salida


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-root", type=Path, default=ROOT)
    parser.add_argument("--work-dir", type=Path)
    parser.add_argument("--with-nasa", action="store_true")
    parser.add_argument("--timeout", type=int, default=480)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    salida = run_e2e(
        source_root=args.source_root, work_dir=args.work_dir,
        with_nasa=args.with_nasa, timeout=args.timeout, report_path=args.report,
    )
    print(json.dumps(salida, ensure_ascii=False, indent=2))
    return {"verified": 0, "degraded": 2}.get(salida["overall"], 1)


_GUARD = r'''"""Guardas E2E: redirige estado y bloquea producción; la red científica sí opera."""
import builtins, io, os, sqlite3
from pathlib import Path

PROD = "/home/deamon/"
_open, _io_open, _os_open, _connect = builtins.open, io.open, os.open, sqlite3.connect

def _write_home(path, flags=0, mode="r"):
    if not path or isinstance(path, int):
        return False
    texto = os.fspath(path)
    if not texto.startswith(PROD):
        return False
    if isinstance(flags, int) and flags & (os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC):
        return True
    return any(c in str(mode) for c in "wax+")

def open_guard(path, mode="r", *a, **kw):
    if _write_home(path, mode=mode):
        raise RuntimeError(f"E2E: escritura producción prohibida: {path}")
    return _open(path, mode, *a, **kw)

def io_open_guard(path, mode="r", *a, **kw):
    if _write_home(path, mode=mode):
        raise RuntimeError(f"E2E: escritura producción prohibida: {path}")
    return _io_open(path, mode, *a, **kw)

def os_open_guard(path, flags, *a, **kw):
    if _write_home(path, flags=flags):
        raise RuntimeError(f"E2E: open producción prohibido: {path}")
    return _os_open(path, flags, *a, **kw)

def sqlite_guard(path, *a, **kw):
    texto = os.fspath(path)
    if texto.startswith(PROD) or texto.startswith("file:" + PROD):
        raise RuntimeError(f"E2E: SQLite producción prohibido: {texto}")
    return _connect(path, *a, **kw)

builtins.open, io.open, os.open, sqlite3.connect = open_guard, io_open_guard, os_open_guard, sqlite_guard

import sentinel_omega.infrastructure.messaging.plantillas_concilio as pc
state = Path(os.environ["SENTINEL_SANDBOX_STATE"])
pc.DIR_PLANTILLAS = state / "plantillas"
pc.MINIAPP_JSON = state / "miniapp_estado.json"

from sentinel_omega.infrastructure.api import telegram as tg
def telegram_prohibido(*a, **kw):
    raise RuntimeError("TELEGRAM_PROHIBIDO_EN_E2E")
class TransporteProhibido:
    def get(self, *a, **kw): telegram_prohibido()
    def post(self, *a, **kw): telegram_prohibido()
if getattr(tg, "ALERT_QUEUE_AVAILABLE", False):
    tg.queue_alert = telegram_prohibido
tg.get_session = lambda: TransporteProhibido()
'''


if __name__ == "__main__":
    raise SystemExit(main())
