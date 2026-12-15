"""Almacén JSONL de tareas/auditorías/preguntas de los modelos Sentinel.

Decisión del Vigía D-VIG-1 (REVISION_VIGIA_RETIRO_CONCILIO_DOS_MODELOS_2026-12-08.md
§5): JSONL append-only, NO tabla nueva en la DB viva.

Archivo: ``sentinel_omega/data/modelo_tareas.jsonl`` (un registro por línea).
Campos por registro: id, modelo, rol (pregunta/tarea/auditoría), prompt
(recortado), respuesta, duracion_s, created_at.

Escritura concurrente segura con candado de archivo (fcntl.flock exclusivo,
mismo patrón que alert_queue.py: ESPERA_CANDADO_S = 5.0). En plataformas sin
fcntl (no-POSIX) se degrada a append simple sin candado.
"""
from __future__ import annotations

import json
import os
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    import fcntl
except ImportError:  # pragma: no cover - plataformas no-POSIX
    fcntl = None  # type: ignore[assignment]

# sentinel_omega/data/modelo_tareas.jsonl, resuelto desde este módulo
# (este módulo vive en sentinel_omega/infrastructure/messaging/).
DEFAULT_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "modelo_tareas.jsonl"
)

# Recortes de almacenamiento (el JSONL es un registro operativo, no un
# archivo de las respuestas completas): el prompt se guarda recortado y la
# respuesta se capa para acotar el crecimiento del archivo.
MAX_PROMPT_CHARS = 2000
MAX_RESPUESTA_CHARS = 8000

ROLES_VALIDOS = ("pregunta", "tarea", "auditoría")

ESPERA_CANDADO_S = 5.0


def task_store_path() -> Path:
    """Ruta del almacén; el entorno SENTINEL_TASK_STORE la sobreescribe.

    La sobreescritura por entorno existe para los tests en scratch y para
    despliegues que reubiquen ``sentinel_omega/data/``; en vivo no se fija.
    """
    override = os.environ.get("SENTINEL_TASK_STORE", "")
    return Path(override) if override else DEFAULT_PATH


def _recortar(texto: str, max_chars: int) -> str:
    if len(texto) <= max_chars:
        return texto
    return texto[:max_chars] + "…[recortado]"


def append_registro(
    modelo: str,
    rol: str,
    prompt: str,
    respuesta: str,
    duracion_s: float,
    path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Añade un registro al JSONL y lo devuelve. Crea el directorio si falta."""
    if rol not in ROLES_VALIDOS:
        raise ValueError(f"rol inválido: {rol!r} (válidos: {ROLES_VALIDOS})")
    destino = Path(path) if path is not None else task_store_path()
    destino.parent.mkdir(parents=True, exist_ok=True)
    registro: Dict[str, Any] = {
        "id": uuid.uuid4().hex,
        "modelo": modelo,
        "rol": rol,
        "prompt": _recortar(prompt or "", MAX_PROMPT_CHARS),
        "respuesta": _recortar(respuesta or "", MAX_RESPUESTA_CHARS),
        "duracion_s": round(float(duracion_s), 3),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    linea = json.dumps(registro, ensure_ascii=False) + "\n"
    with open(destino, "a", encoding="utf-8") as fh:
        if fcntl is not None:
            deadline = time.monotonic() + ESPERA_CANDADO_S
            while True:
                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError(
                            f"no se pudo adquirir el candado de {destino} "
                            f"en {ESPERA_CANDADO_S}s"
                        )
                    time.sleep(0.05)
            try:
                fh.write(linea)
                fh.flush()
            finally:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        else:  # pragma: no cover - sin fcntl
            fh.write(linea)
            fh.flush()
    return registro


def leer_ultimas(n: int = 5, path: Optional[Path] = None) -> List[Dict[str, Any]]:
    """Lee las últimas ``n`` líneas válidas (orden cronológico ascendente).

    Las líneas corruptas se ignoran (se registra el hecho en stderr, sin
    romper la lectura): un append interrumpido no debe tumbar el health.
    """
    import sys

    origen = Path(path) if path is not None else task_store_path()
    if not origen.exists():
        return []
    try:
        lineas = origen.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    registros: List[Dict[str, Any]] = []
    for linea in lineas[-n:]:
        linea = linea.strip()
        if not linea:
            continue
        try:
            registros.append(json.loads(linea))
        except json.JSONDecodeError:
            print(f"task_store: línea corrupta ignorada en {origen}", file=sys.stderr)
    return registros


def contar(path: Optional[Path] = None) -> int:
    """Número de líneas no vacías del almacén (0 si no existe)."""
    origen = Path(path) if path is not None else task_store_path()
    if not origen.exists():
        return 0
    try:
        return sum(1 for l in origen.read_text(encoding="utf-8").splitlines() if l.strip())
    except OSError:
        return 0
