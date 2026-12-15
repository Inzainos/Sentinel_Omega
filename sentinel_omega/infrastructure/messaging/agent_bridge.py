"""Agent Bridge — puente entre Sentinel Omega y sus dos modelos Ollama.

Retiro del Concilio (2026-12-08): este módulo YA NO apunta al repo del
Concilio ni invoca nada de él como proceso externo. Los dos modelos viven dentro
de Sentinel vía Ollama directo (``http://127.0.0.1:11434``):

- ligero ``nemotron-mini`` — preguntas (Q&A con pack recortado, ventana 4k)
- pesado ``gemma3:4b``    — tareas y auditorías (ventana 131k, sin tools:
  el modelo razona/audita/sintetiza sobre texto dado; las operaciones
  sobre archivos las hace el llamador, no el modelo)

Plan: PLAN_IMPLEMENTACION_RETIRO_CONCILIO_DOS_MODELOS_2026-12-08.md §5-§6.
Decisión de almacén: D-VIG-1 (Vigía) — JSONL, no tabla en la DB viva.

Firmas públicas SIN CAMBIO (consumidores: ``api.py:619`` endpoint de salud
y ``network_watchdog.py:202`` chequeo de salud, que siguen llamando
``agent_health()`` igual):
- ``agent_health()``
- ``agent_run_audit(focus, timeout=600)`` / ``agent_run_task(prompt, timeout=400)``
- NUEVO ``agent_ask_qa(pregunta, pack="", timeout=120)``

Compatibilidad: el parámetro de timeout se llamaba ``timeout_s`` en la
versión del Concilio (así lo llama ``agent_tab.py``); se sigue aceptando
como alias. El sobre de retorno CAMBIA: antes ``{ok, returncode, stdout,
stderr}`` (proceso externo); ahora ``{ok, modelo, respuesta, duracion_s}``
(+ ``error`` cuando no ok). La pestaña del agente (``agent_tab.py``) debe
actualizarse a las claves nuevas — paso 5 del plan, fuera de este módulo.
"""
from __future__ import annotations

import json
import os
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional

try:  # import relativo (uso como paquete Sentinel) con fallback directo (scratch/tests)
    from . import task_store as _task_store
    from .roles import (
        MODELO_LIGERO,
        MODELO_PESADO,
        SENTINEL_MODELS,
        SYSTEM_PREGUNTAS,
        SYSTEM_TAREAS,
        recortar_pack,
    )
except ImportError:  # pragma: no cover - import como módulo suelto
    import task_store as _task_store  # type: ignore[no-redef]
    from roles import (  # type: ignore[no-redef]
        MODELO_LIGERO,
        MODELO_PESADO,
        SENTINEL_MODELS,
        SYSTEM_PREGUNTAS,
        SYSTEM_TAREAS,
        recortar_pack,
    )

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")

# Ruta del almacén JSONL (D-VIG-1): sentinel_omega/data/modelo_tareas.jsonl.
SENTINEL_TASK_STORE: Path = _task_store.DEFAULT_PATH

__all__ = [
    "SENTINEL_MODELS",
    "OLLAMA_URL",
    "SENTINEL_TASK_STORE",
    "agent_health",
    "agent_run_audit",
    "agent_run_task",
    "agent_ask_qa",
    "recortar_pack",
]


# --- Transporte HTTP ---------------------------------------------------------
# httpx si está disponible (era el cliente original), urllib como fallback
# (stdlib, siempre disponible). Las funciones se prueban con mock en
# test_bridge.py; el fallback urllib se prueba directo con urlopen mockeado.
#
# P-RET-3 (decisión del Vigía §9.6 / P-BRIDGE-1, revisión 2026-12-08):
# forzar no-proxy en las llamadas a Ollama (localhost). httpx honra
# HTTP_PROXY por defecto (trust_env=True) y urllib también (opener por
# defecto); una sola variable de entorno bastaría para tumbar las llamadas
# a Ollama en localhost y disparar el bucle de reinicio de P-RET-2 por la
# vía "Ollama caído". Por eso: httpx con trust_env=False y opener urllib
# con ProxyHandler({}) (sin proxies).

_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _http_get_json_httpx(url: str, timeout: float) -> Dict[str, Any]:
    import httpx

    with httpx.Client(timeout=timeout, trust_env=False) as client:
        resp = client.get(url)
        resp.raise_for_status()
        return resp.json()


def _http_get_json_urllib(url: str, timeout: float) -> Dict[str, Any]:
    req = urllib.request.Request(url, method="GET")
    with _NO_PROXY_OPENER.open(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _http_get_json(url: str, timeout: float = 5.0) -> Dict[str, Any]:
    try:
        return _http_get_json_httpx(url, timeout)
    except ImportError:
        return _http_get_json_urllib(url, timeout)


def _http_post_json_httpx(url: str, payload: Dict[str, Any], timeout: float) -> Dict[str, Any]:
    import httpx

    with httpx.Client(timeout=timeout, trust_env=False) as client:
        resp = client.post(url, json=payload)
        resp.raise_for_status()
        return resp.json()


def _http_post_json_urllib(url: str, payload: Dict[str, Any], timeout: float) -> Dict[str, Any]:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json"}, method="POST"
    )
    with _NO_PROXY_OPENER.open(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _http_post_json(url: str, payload: Dict[str, Any], timeout: float) -> Dict[str, Any]:
    try:
        return _http_post_json_httpx(url, payload, timeout)
    except ImportError:
        return _http_post_json_urllib(url, payload, timeout)


def _ollama_generate(modelo: str, system: str, prompt: str, timeout: float) -> str:
    """POST /api/generate (stream=False). Devuelve el texto de ``response``.

    Lanza excepción (HTTPError / timeout / conexión) si Ollama falla; el
    llamador la convierte en sobre ``{ok: False, error: ...}``.
    """
    payload = {
        "model": modelo,
        "system": system,
        "prompt": prompt,
        "stream": False,
    }
    data = _http_post_json(f"{OLLAMA_URL}/api/generate", payload, timeout)
    respuesta = data.get("response", "")
    if not isinstance(respuesta, str):
        raise ValueError("respuesta de Ollama sin campo 'response' de texto")
    return respuesta


def _resolver_timeout(timeout: float, timeout_s: Optional[float]) -> float:
    """Alias de compatibilidad: ``timeout_s`` (nombre viejo) manda si se da."""
    return float(timeout_s) if timeout_s is not None else float(timeout)


def _registrar(modelo: str, rol: str, prompt: str, respuesta: str, duracion_s: float) -> None:
    """Escribe en el JSONL; un fallo del almacén nunca tumba la llamada."""
    try:
        _task_store.append_registro(modelo, rol, prompt, respuesta, duracion_s)
    except Exception:
        pass


# --- Salud -------------------------------------------------------------------

def _con_tag(nombre: str) -> str:
    """Nombre canónico de Ollama: sin tag explícito, Ollama usa ``:latest``.

    ``/api/tags`` y ``/api/ps`` devuelven siempre el nombre con tag
    (``nemotron-mini:latest``), mientras la config usa el corto
    (``nemotron-mini``). Comparar sin normalizar daba "no instalado" para un
    modelo instalado y el watchdog fallaba agent_ok en cada ciclo (C-SNT
    2026-12-14: 397 FAIL agent=False en un día, 0 OK).
    """
    nombre = str(nombre or "").strip()
    return nombre if ":" in nombre.rsplit("/", 1)[-1] else f"{nombre}:latest"


def agent_health() -> Dict[str, Any]:
    """Salud de los dos modelos Sentinel (sin Concilio, sin su DB).

    Reporta: los dos modelos Sentinel (desde la config de este módulo, no
    del Concilio) como lista de dicts {rol, modelo, instalado, cargado}
    (contrato con agent_tab.py y /api/agente), Ollama ``/api/tags`` (qué
    modelos hay) y ``/api/ps`` (cuál está cargado), y las últimas 5
    tareas/auditorías/preguntas del almacén JSONL (en vez de
    ``blackboards``). Nunca lanza excepciones: si Ollama no responde,
    ``ollama_ok`` es False con el error registrado.
    """
    info: Dict[str, Any] = {
        "ollama_url": OLLAMA_URL,
        "task_store": str(_task_store.task_store_path()),
    }
    # Ollama: /api/tags (modelos instalados) + /api/ps (modelo cargado).
    try:
        tags = _http_get_json(f"{OLLAMA_URL}/api/tags", timeout=5.0)
        modelos = [m.get("name", "") for m in tags.get("models", []) if isinstance(m, dict)]
        info["ollama_models"] = modelos
        info["ollama_ok"] = True
    except Exception as exc:  # Ollama caído / sin red local / timeout
        info["ollama_models"] = []
        info["ollama_ok"] = False
        info["ollama_error"] = str(exc)[:200]
    try:
        ps = _http_get_json(f"{OLLAMA_URL}/api/ps", timeout=5.0)
        info["ollama_loaded"] = [
            m.get("name", "") for m in ps.get("models", []) if isinstance(m, dict)
        ]
    except Exception:
        info["ollama_loaded"] = []
    instalados = {_con_tag(n) for n in info.get("ollama_models", [])}
    cargados = {_con_tag(n) for n in info.get("ollama_loaded", [])}
    # Lista de dicts (contrato con agent_tab.py / /api/agente): cada modelo
    # con rol, nombre, instalado (en /api/tags) y cargado (en /api/ps).
    # IN-1 (integración 2026-12-08): antes era dict {rol: nombre}; el tab
    # esperaba lista de dicts y mostraba "sin dato" en instalado/cargado.
    info["modelos"] = [
        {
            "rol": rol,
            "modelo": nombre,
            "instalado": _con_tag(nombre) in instalados,
            "cargado": _con_tag(nombre) in cargados,
        }
        for rol, nombre in SENTINEL_MODELS.items()
    ]
    info["modelos_instalados"] = {
        rol: modelo for rol, modelo in SENTINEL_MODELS.items() if _con_tag(modelo) in instalados
    }
    info["modelos_faltantes"] = [
        modelo for modelo in SENTINEL_MODELS.values() if _con_tag(modelo) not in instalados
    ]
    # Almacén JSONL: últimas 5 (D-VIG-1), en vez de blackboards del Concilio.
    try:
        info["ultimas_tareas"] = _task_store.leer_ultimas(5)
        info["task_store_exists"] = _task_store.task_store_path().exists()
        info["total_registros"] = _task_store.contar()
    except Exception as exc:
        info["ultimas_tareas"] = []
        info["task_store_exists"] = False
        info["task_store_error"] = str(exc)[:200]
    info["ok"] = bool(info.get("ollama_ok")) and not info.get("modelos_faltantes")
    return info


# --- Pesado: tareas y auditorías (gemma3:4b) ---------------------------------

def _run_pesado(
    rol: str, system: str, prompt: str, timeout: float
) -> Dict[str, Any]:
    inicio = time.monotonic()
    try:
        respuesta = _ollama_generate(MODELO_PESADO, system, prompt, timeout)
    except Exception as exc:
        duracion = time.monotonic() - inicio
        _registrar(MODELO_PESADO, rol, prompt, "", duracion)
        return {
            "ok": False,
            "modelo": MODELO_PESADO,
            "respuesta": "",
            "error": str(exc)[:500],
            "duracion_s": round(duracion, 3),
        }
    duracion = time.monotonic() - inicio
    _registrar(MODELO_PESADO, rol, prompt, respuesta, duracion)
    return {
        "ok": True,
        "modelo": MODELO_PESADO,
        "respuesta": respuesta,
        "duracion_s": round(duracion, 3),
    }


def agent_run_audit(
    focus: str = "", timeout: float = 600, timeout_s: Optional[float] = None
) -> Dict[str, Any]:
    """Auditoría por el modelo pesado (gemma3:4b) vía Ollama.

    ``focus`` es el texto a auditar (o el foco de la auditoría). El modelo
    solo razona/audita/sintetiza sobre el texto dado; las operaciones sobre
    archivos las hace el llamador. Devuelve ``{ok, modelo, respuesta,
    duracion_s}`` (y ``error`` cuando no ok).
    """
    timeout = _resolver_timeout(timeout, timeout_s)
    prompt = focus or "Auditoría general de Sentinel Omega con el texto disponible."
    return _run_pesado("auditoría", SYSTEM_TAREAS, prompt, timeout)


def agent_run_task(
    prompt: str, timeout: float = 400, timeout_s: Optional[float] = None
) -> Dict[str, Any]:
    """Tarea por el modelo pesado (gemma3:4b) vía Ollama.

    El llamador hace las operaciones sobre archivos (leer/escribir) y le
    pasa el texto al modelo; el modelo devuelve el razonamiento / la
    auditoría / la síntesis. Mismo sobre de retorno que ``agent_run_audit``.
    """
    timeout = _resolver_timeout(timeout, timeout_s)
    return _run_pesado("tarea", SYSTEM_TAREAS, prompt, timeout)


# --- Ligero: preguntas y respuestas (nemotron-mini) ---------------------------

def agent_ask_qa(
    pregunta: str,
    pack: str = "",
    timeout: float = 120,
    timeout_s: Optional[float] = None,
) -> Dict[str, Any]:
    """Pregunta al modelo ligero (nemotron-mini) con pack recortado.

    ``pack`` es el pack de Sentinel (texto); se recorta a lo relevante para
    la pregunta con presupuesto ~3.000 tokens (``roles.recortar_pack``).
    Devuelve ``{ok, modelo, respuesta, pack_recortado, duracion_s}`` (+
    ``aviso`` cuando el contexto excede la ventana). Sin equivalente en la
    versión del Concilio.
    """
    timeout = _resolver_timeout(timeout, timeout_s)
    recorte = recortar_pack(pack or "", pregunta)
    pack_recortado = recorte["pack"]
    prompt = f"Pack de contexto:\n{pack_recortado}\n\nPregunta: {pregunta}"
    if recorte["aviso"]:
        prompt += f"\n\nNota del llamador: {recorte['aviso']}"
    inicio = time.monotonic()
    try:
        respuesta = _ollama_generate(MODELO_LIGERO, SYSTEM_PREGUNTAS, prompt, timeout)
    except Exception as exc:
        duracion = time.monotonic() - inicio
        _registrar(MODELO_LIGERO, "pregunta", prompt, "", duracion)
        return {
            "ok": False,
            "modelo": MODELO_LIGERO,
            "respuesta": "",
            "pack_recortado": pack_recortado,
            "error": str(exc)[:500],
            "duracion_s": round(duracion, 3),
        }
    duracion = time.monotonic() - inicio
    _registrar(MODELO_LIGERO, "pregunta", prompt, respuesta, duracion)
    resultado: Dict[str, Any] = {
        "ok": True,
        "modelo": MODELO_LIGERO,
        "respuesta": respuesta,
        "pack_recortado": pack_recortado,
        "duracion_s": round(duracion, 3),
    }
    if recorte["aviso"]:
        resultado["aviso"] = recorte["aviso"]
    return resultado
