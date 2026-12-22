"""
Sentinel Omega — FastAPI read-only dashboard API.

Never calls init_database. Opens SQLite with file:?mode=ro only.
DB path follows the tree that contains this file (dev/test/prod),
overridable with SENTINEL_DB.
"""
from __future__ import annotations

import hmac
import json
import logging
import os
import sqlite3
import contextlib
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger(__name__)
from typing import Any, Dict, List, Optional

from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

_DASH_DIR = Path(__file__).resolve().parent
_PKG_DIR = _DASH_DIR.parent.parent  # .../sentinel_omega (python package)
_REPO_ROOT = _PKG_DIR.parent  # workspaces-dev OR nested repo root
for _p in (_REPO_ROOT,):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from sentinel_omega.infrastructure.database.repository import SentinelRepository
from sentinel_omega.core.precursor.risk_calculator import classify_risk

from sentinel_omega.infrastructure.dashboard.ask_faq import answer_question
from sentinel_omega.core.precursor.baseline import veredicto_ganancia

PHI = 1.6180339887
TLAXCALA_LAT = 19.31
TLAXCALA_LON = -98.23
STALE_SECONDS = 600.0


def _resolve_db() -> Path:
    """Puerto compartido (infrastructure/database/ruta_db.py) desde el
    2026-10-20 — antes esta lógica vivía solo aquí y duplicada como default
    hardcodeado en consenso_vigilante y orchestrator."""
    from sentinel_omega.infrastructure.database.ruta_db import ruta_db_canonica
    return Path(ruta_db_canonica())



DB_PATH = _resolve_db()
DB_URI = f"file:{DB_PATH}?mode=ro"

# Bots RETIRADOS (decisión del operador sobre medición): no se muestran en
# las superficies ACTIVAS del tablero (voto, pesos de credibilidad), porque
# ya no forman parte de la arquitectura viva. Su historia se conserva
# append-only en la DB (TBL_PESOS_BOTS, TBL_FIRMAS, TBL_JUEZ_AUDITORIA):
# este filtro es de PRESENTACIÓN, no borra nada.
#   jupiter — retirado 2026-10-18: 0 alertas en 168 ciclos, 0 exigibles de
#   27 consolidadas; sus señales únicas se redistribuyeron (xray→alfa2,
#   trends→delta).
BOTS_RETIRADOS = {"jupiter"}

app = FastAPI(
    title="Sentinel Omega Dashboard API",
    version="0.2.0",
    description="Read-only command dashboard API (React). Defaults to Prod DB.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1:8128",
        "http://localhost:8128",
        "http://127.0.0.1:5173",
        "http://localhost:5173",
        "http://127.0.0.1:5174",
        "http://localhost:5174",
        "http://127.0.0.1:4173",
        "http://localhost:4173",
        "http://127.0.0.1:4174",
        "http://localhost:4174",
    ],
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)


class _CursorRO:
    """Cursor ro que ES DUEÑO de su conexión (7/D8, 2026-11-12).

    El diseño anterior cacheaba UNA conexión por hilo (thread-local) y no
    la cerraba jamás: ni método close, ni lifespan, ni middleware. El FD de
    la DB/-wal/-shm quedaba pinzado toda la vida del proceso y el API
    competía con el launcher por el checkpoint del WAL.

    ¿Por qué no un middleware que cierre por request? Porque los endpoints
    `def` corren en hilos del threadpool de Starlette y el `finally` del
    middleware corre en el hilo del event loop: un close() ahí cerraría el
    thread-local del hilo equivocado (vacío) y la conexión del worker
    seguiría abierta. La primera versión de este parche hacía justo eso;
    se descartó tras la revisión (ver reporte FASE 2).

    Aquí no hay caché: cada consulta abre su propia conexión ro
    (`_nueva_conexion`) y este cursor la cierra cuando se cierra el cursor
    (close(), `with`, o el GC al perder la última referencia — CPython lo
    ejecuta al salir del endpoint). Los llamadores solo usan
    fetchall/fetchone/iteración, así que el duck-type basta. El coste es
    un sqlite3.connect por consulta (~0.1-0.5 ms), despreciable frente al
    trabajo del endpoint.
    """

    def __init__(self, conn: sqlite3.Connection, sql: str, params: tuple = ()):
        self._conn = conn
        self._cur = None
        try:
            self._cur = conn.execute(sql, params)
        except Exception:
            try:
                conn.close()
            except Exception:
                pass
            self._conn = None
            raise
        self.description = self._cur.description

    def fetchall(self):
        return self._cur.fetchall()

    def fetchone(self):
        return self._cur.fetchone()

    def fetchmany(self, size=None):
        return self._cur.fetchmany() if size is None else self._cur.fetchmany(size)

    def __iter__(self):
        return iter(self._cur)

    def close(self) -> None:
        cur, conn = getattr(self, "_cur", None), getattr(self, "_conn", None)
        self._cur = self._conn = None
        for obj in (cur, conn):
            if obj is not None:
                try:
                    obj.close()
                except Exception:
                    pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass


class ReadOnlyRepository(SentinelRepository):
    """SentinelRepository with forced URI read-only connections."""

    def __init__(self, db_path: Optional[str] = None):
        # No llamamos a super().__init__ para evitar que get_connection()
        # dispare init_database() y bloquee la DB.
        self._db_path = db_path or str(DB_PATH)

    def _nueva_conexion(self) -> sqlite3.Connection:
        """Una conexión ro NUEVA por llamada (7/D8).

        Nunca se cachea: quien la pide es dueño de cerrarla (con
        `contextlib.closing` o vía `_CursorRO`). Las tres funciones
        externas que recibían la conexión cacheada (cargar_pesos,
        pesos_por_merito, resumen_nulo_lag) ahora la abren y la cierran
        en su propio `with`.
        """
        conn = sqlite3.connect(
            DB_URI,
            uri=True,
            timeout=30.0,
            check_same_thread=False,
            isolation_level=None,
        )
        try:
            conn.execute("PRAGMA query_only=ON")
            conn.execute("PRAGMA busy_timeout=30000")
            conn.row_factory = sqlite3.Row
        except Exception:
            pass
        return conn

    def _ro_execute(self, sql: str, params: tuple = ()) -> _CursorRO:
        return _CursorRO(self._nueva_conexion(), sql, params)

    def _execute(self, sql: str, params: tuple = ()) -> _CursorRO:
        return self._ro_execute(sql, params)

    def get_aciertos(self, limit: int = 100) -> Dict[str, Any]:
        pesos = [
            dict(r)
            for r in self._ro_execute(
                "SELECT bot_name, peso, aciertos, fallos, updated_at "
                "FROM view_pesos_bots ORDER BY aciertos DESC"
            ).fetchall()
        ]
        recent = [
            dict(r)
            for r in self._ro_execute(
                """SELECT id, timestamp, bot_name, prediccion, confianza,
                          verdad, resultado, fase, severidad, resuelto_at
                   FROM TBL_JUEZ_AUDITORIA
                   WHERE resultado IN ('ACIERTO','FALLO','FALSO_POSITIVO')
                     AND fase = 'viva'
                     AND COALESCE(en_vivo, 1) = 1
                   ORDER BY COALESCE(resuelto_at, created_at) DESC
                   LIMIT ?""",
                (limit,),
            ).fetchall()
        ]
        # `fase = 'viva'` NO es un detalle. Sin el filtro esto sumaba las
        # 982.775 filas de la fase de RECONOCIMIENTO (entrenamiento) a las de
        # operación real: medido el 2026-09-25 daba 1.002.747 aciertos y una
        # asertividad del 99,6 %, mientras el tablero lo rotulaba «fase viva».
        # La vara canónica del sistema es la vista viva_real.
        #
        # `COALESCE(en_vivo,1)=1` tampoco lo es: el 2026-09-27 hubo DOS Sentinel
        # escribiendo a la vez (usuario + root) y se marcaron 603 veredictos
        # duplicados con `en_vivo=0`. La vista `viva_real` sólo filtra por fase,
        # así que sin esta cláusula esos 603 vuelven a entrar en la cuenta.
        # La vara viene de la capa ETL (`v_out_vara_viva`, 2026-12-22): la misma
        # fila que leen /api/bots, el Dash, la MiniApp y el vigilante. Antes
        # los conteos de aquí no excluían las verdades vacías y su Molchan sí.
        v = self._ro_execute(
            "SELECT * FROM v_out_vara_viva WHERE alcance = 'todos'").fetchone()
        v = dict(v) if v else {}
        aciertos = int(v.get("aciertos") or 0)
        fallos = int(v.get("fallos") or 0)
        fps = int(v.get("falsos_positivos") or 0)
        return {
            "pesos": pesos,
            "recent": recent,
            "summary": {
                "aciertos": aciertos,
                "fallos": fallos,
                "falsos_positivos": fps,
                # Sin veredictos no hay asertividad: None, no 0.
                "asertividad": v.get("asertividad"),
                "total_resueltos": aciertos + fallos + fps,
                "asertividad_nota": (
                    "Cuenta como acierto cada silencio en el que no pasó nada; "
                    "la calma es el 98 % de las ventanas. Para saber si el "
                    "sistema aporta información, mirar ganancia_real."
                ),
                "ganancia_real": v.get("ganancia"),
                "precision_alarma": v.get("precision"),
                "tasa_base": v.get("tasa_base"),
                "asertividad_bot_mudo": v.get("asertividad_muda"),
                "veredicto_ganancia": veredicto_ganancia(v.get("ganancia")) if v else None,
                "eventos_detectados": v.get("detectados"),
                "eventos_totales": v.get("con_evento"),
                "fuente": "v_out_vara_viva",
            },
        }

    def get_alertas(self, limit: int = 50) -> Dict[str, Any]:
        cycles = self.get_ciclos(limit=limit)
        alert_cycles = [c for c in cycles if c.get("geo_signal") == "alert"]
        breaches = self.get_muro_breaches(limit=limit)
        dets = self.get_detecciones(limit=limit)
        hot = [d for d in dets if float(d.get("confidence") or 0) >= 0.5]
        precs = self.get_precursores_cosmicos(limit=20)
        hot_risk = [
            p
            for p in precs
            if str(p.get("nivel_riesgo", "")).upper() in ("HIGH", "CRITICAL")
            or classify_risk(float(p.get("fantasma") or 0)) in ("HIGH", "CRITICAL")
        ]
        # Fulguraciones GOES (Alfa-2): M/X class en últimas 24 h = alerta potencial
        # (Las alertas FULGURACION_X/M se despachan por Telegram vía consensus_vigilante;
        # aquí mostramos las condiciones que las disparan.)
        flare_alerts = []
        try:
            flare_rows = self._ro_execute(
                """SELECT timestamp_blk, flux_max, flux_avg
                   FROM tbl_xray_vivo
                   WHERE banda='0.1-0.8nm'
                     AND timestamp_blk >= datetime('now', '-24 hours')
                     AND flux_max >= 1e-5
                   ORDER BY timestamp_blk DESC LIMIT ?""",
                (limit,),
            ).fetchall()
            for r in flare_rows:
                flux = float(r[1] or 0)
                clase = "X" if flux >= 1e-4 else "M"
                flare_alerts.append({
                    "timestamp": r[0],
                    "flux_max": flux,
                    "flux_avg": float(r[2] or 0),
                    "flare_class": clase,
                    "source": "tbl_xray_vivo",
                    "note": f"GOES {clase}-class flare → Alfa-2 WATCH/ALERT",
                })
        except Exception:
            pass
        return {
            "geo_alerts": alert_cycles,
            "muro_breaches": breaches,
            "hot_detections": hot,
            "hot_fantasma": hot_risk,
            "flare_alerts": flare_alerts,
        }


_repo = ReadOnlyRepository()


def _jsonable(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_jsonable(v) for v in obj]
    if isinstance(obj, bytes):
        return obj.decode("utf-8", errors="replace")
    if isinstance(obj, (str, int, float, bool)) or obj is None:
        return obj
    return str(obj)


def _table_exists(name: str) -> bool:
    try:
        row = _repo._ro_execute(
            "SELECT 1 FROM sqlite_master WHERE type IN ('table','view') AND name=? LIMIT 1",
            (name,),
        ).fetchone()
        return bool(row)
    except Exception:
        return False


def _columnas(tabla: str) -> set:
    """Las columnas que una tabla tiene de verdad.

    Las mediciones del 2026-10-07/08 anadieron columnas a
    `tbl_sesgo_aprendizaje` (`falsa_alarma`, `ganancia`, `n_calma`) y a
    `TBL_FIRMAS` (`exigible`, `discriminacion`). Una base anterior a la
    migracion no las tiene, y el tablero tiene que seguir sirviendo en vez de
    devolver 500 --- pero diciendo que faltan, no fingiendo ceros (regla 3 del
    diseno: lo que no se midio se ve distinto de lo que midio cero).
    """
    try:
        with contextlib.closing(_repo._ro_execute(f"PRAGMA table_info({tabla})")) as cur:
            return {r[1] for r in cur}
    except Exception:
        return set()


def _rows(sql: str, params: tuple = ()) -> List[Dict[str, Any]]:
    try:
        with contextlib.closing(_repo._ro_execute(sql, params)) as cur:
            return [dict(r) for r in cur.fetchall()]
    except Exception:
        return []


def _scalar(sql: str, params: tuple = (), default: Any = 0) -> Any:
    try:
        with contextlib.closing(_repo._ro_execute(sql, params)) as cur:
            row = cur.fetchone()
        if row is None:
            return default
        return row[0]
    except Exception:
        return default


def _overview_payload() -> Dict[str, Any]:
    precs = _repo.get_precursores_cosmicos(limit=1) if _table_exists("TBL_PRECURSORES_COSMICOS") else []
    cycles = _repo.get_ciclos(limit=1) if _table_exists("TBL_CICLOS") else []
    muro = _repo.get_muro_all(limit=1) if _table_exists("TBL_MURO_EVENTOS") else []
    nodos = _repo.get_nodos() if _table_exists("TBL_NODOS_TOPOLOGIA") else []
    sismos_n = _repo.count_sismos(min_magnitude=4.5) if _table_exists("TBL_HISTORICO_SISMICO") else 0
    dets = _repo.get_detecciones(limit=1) if _table_exists("TBL_DETECCIONES") else []
    try:
        risk = _repo.risk_distribution()
    except Exception:
        risk = {}
    try:
        alert_rate = _repo.cycle_alert_rate()
    except Exception:
        alert_rate = {}
    latest_prec = precs[0] if precs else None
    latest_ciclo = cycles[0] if cycles else None
    latest_muro = muro[0] if muro else None
    # M7/D11: el denominador del muro lo define el modulo (WALL_MEMBERS,
    # 4 tras retirar el financiero), no el front. Import perezoso como
    # los demas de este archivo; si falla, total_walls queda None y el
    # front usa su fallback (4). /api/unificado reutiliza este mismo
    # dict (ov.get("muro")), asi que el campo llega a los dos endpoints.
    try:
        from sentinel_omega.core.precursor.muro_cinco_eventos import WALL_MEMBERS
        total_walls = len(WALL_MEMBERS)
    except Exception:
        total_walls = None
    last_cycle_ts = latest_ciclo.get("timestamp") if latest_ciclo else None
    now = time.time()
    stale = True if last_cycle_ts is None else (now - float(last_cycle_ts)) > STALE_SECONDS
    return {
        "ts": now,
        "fantasma": {
            "value": latest_prec.get("fantasma") if latest_prec else None,
            "nivel_riesgo": latest_prec.get("nivel_riesgo") if latest_prec else None,
            "schumann_hz": latest_prec.get("schumann_hz") if latest_prec else None,
            # La ACTIVIDAD es la señal medida desde el retiro del Hz
            # (2026-10-09); añadir la clave es forward-only.
            "schumann_activity": latest_prec.get("schumann_activity") if latest_prec else None,
            "kp": latest_prec.get("kp") if latest_prec else None,
            "bz_nT": latest_prec.get("bz_nT") if latest_prec else None,
            "viento_km_s": latest_prec.get("viento_km_s") if latest_prec else None,
        },
        "muro": {
            "walls_active": latest_muro.get("walls_active") if latest_muro else (
                latest_ciclo.get("muro_walls_active") if latest_ciclo else None
            ),
            "total_walls": total_walls,
            "muro_breach": bool(latest_muro.get("muro_breach")) if latest_muro else (
                bool(latest_ciclo.get("muro_breach")) if latest_ciclo else False
            ),
            "correlation_score": latest_muro.get("correlation_score") if latest_muro else None,
            "risk_label": latest_muro.get("risk_label") if latest_muro else None,
        },
        "ciclo": latest_ciclo,
        "counts": {
            "nodos": len(nodos),
            "sismos_m45": sismos_n,
            "detecciones_latest": bool(dets),
        },
        "risk_distribution": risk,
        "cycle_alert_rate": alert_rate,
        "health": {
            "last_cycle_ts": last_cycle_ts,
            "stale": stale,
            "stale_seconds": STALE_SECONDS,
        },
    }


@app.get("/api/health")
def health() -> Dict[str, Any]:
    ok = DB_PATH.exists()
    last_cycle_ts = _scalar("SELECT timestamp FROM TBL_CICLOS ORDER BY timestamp DESC LIMIT 1", default=None)
    now = time.time()
    stale = True if last_cycle_ts is None else (now - float(last_cycle_ts)) > STALE_SECONDS
    # Contar total de filas de la fuente (como estaba antes)
    fuente = int(_scalar("SELECT COUNT(*) FROM tbl_eventos_sismicos_fuente", default=0) or 0)
    antiguedad = None if last_cycle_ts is None else max(0.0, now - float(last_cycle_ts))
    # El estado tiene que mirar si el sistema ESTÁ CORRIENDO, no solo si el
    # archivo de la base existe. Decía "ok" con el launcher parado desde hacía
    # casi cuatro días, y el front pinta verde con ese campo: un sistema muerto
    # se veía sano. El `stale: true` estaba al lado, en gris, fácil de pasar.
    if not ok:
        estado = "degraded"
    elif stale:
        estado = "stale"
    else:
        estado = "ok"
    detail: Dict[str, Any] = {
        "status": estado,
        "db_path": str(DB_PATH),
        "db_exists": ok,
        "mode": "ro",
        "ts": now,
        "last_cycle_ts": last_cycle_ts,
        "stale": stale,
        # OJO: stale_seconds es el UMBRAL, no lo transcurrido. Se conserva el
        # nombre por compatibilidad y se añade la antigüedad real, que era el
        # dato que cualquiera esperaba leer ahí.
        "stale_seconds": STALE_SECONDS,
        "antiguedad_s": antiguedad,
        "antiguedad_h": None if antiguedad is None else round(antiguedad / 3600.0, 1),
        "fuente_sismos": fuente,
        "remap_aplicado": fuente > 0,
        "tree": str(_REPO_ROOT),
    }
    if ok:
        try:
            row = _repo._ro_execute("SELECT COUNT(*) AS n FROM TBL_CICLOS").fetchone()
            detail["ciclos"] = int(row[0]) if row else 0
            detail["db_readable"] = True
        except Exception as exc:
            detail["status"] = "degraded"
            detail["db_readable"] = False
            detail["error"] = str(exc)
    if stale:
        h = detail.get("antiguedad_h")
        detail["lectura"] = (
            "no hay lectura reciente" if h is None
            else f"sin ciclos desde hace {h} h"
        )
    else:
        detail["lectura"] = "el sistema está leyendo ahora"
    return detail


@app.get("/api/overview")
def overview() -> Dict[str, Any]:
    return _jsonable(_overview_payload())


@app.get("/api/precursores")
def precursores(limit: int = Query(50, ge=1, le=500)) -> List[Dict[str, Any]]:
    if not _table_exists("TBL_PRECURSORES_COSMICOS"):
        return []
    return _jsonable(_repo.get_precursores_cosmicos(limit=limit))


@app.get("/api/muro")
def muro(
    limit: int = Query(50, ge=1, le=500),
    breaches_only: bool = Query(False),
) -> List[Dict[str, Any]]:
    if not _table_exists("TBL_MURO_EVENTOS"):
        return []
    data = _repo.get_muro_breaches(limit=limit) if breaches_only else _repo.get_muro_all(limit=limit)
    return _jsonable(data)


@app.get("/api/nodos")
def nodos(tipo: Optional[str] = Query(None)) -> List[Dict[str, Any]]:
    if not _table_exists("TBL_NODOS_TOPOLOGIA"):
        return []
    rows = _jsonable(_repo.get_nodos(tipo=tipo))
    # Overlay coords if a row is missing lat/lon (do not remap ids).
    for r in rows:
        if r.get("lat") is None or r.get("lon") is None:
            name = str(r.get("nombre") or "").lower()
            if "tlaxcala" in name:
                r["lat"] = TLAXCALA_LAT
                r["lon"] = TLAXCALA_LON
                r["coord_source"] = "spec-tlaxcala"
            else:
                r["coord_source"] = "missing"
        else:
            r["coord_source"] = "TBL_NODOS_TOPOLOGIA"
    return rows


@app.get("/api/sismos")
def sismos(
    min_magnitude: float = Query(4.5, ge=0.0),
    limit: int = Query(200, ge=1, le=2000),
    region: Optional[str] = Query(None),
) -> Dict[str, Any]:
    if not _table_exists("TBL_HISTORICO_SISMICO"):
        return {"min_magnitude": min_magnitude, "count": 0, "total_matching": 0, "items": []}
    rows = _repo.get_sismos(min_magnitude=min_magnitude, limit=limit, region=region)
    return _jsonable(
        {
            "min_magnitude": min_magnitude,
            "count": len(rows),
            "total_matching": _repo.count_sismos(min_magnitude=min_magnitude),
            "items": rows,
        }
    )


@app.get("/api/ciclos")
def ciclos(limit: int = Query(50, ge=1, le=500)) -> List[Dict[str, Any]]:
    if not _table_exists("TBL_CICLOS"):
        return []
    return _jsonable(_repo.get_ciclos(limit=limit))


@app.get("/api/detecciones")
def detecciones(
    limit: int = Query(100, ge=1, le=1000),
    tipo: Optional[str] = Query(None),
) -> List[Dict[str, Any]]:
    if not _table_exists("TBL_DETECCIONES"):
        return []
    return _jsonable(_repo.get_detecciones(limit=limit, tipo=tipo))


@app.get("/api/aciertos")
def aciertos(limit: int = Query(100, ge=1, le=500)) -> Dict[str, Any]:
    return _jsonable(_repo.get_aciertos(limit=limit))


@app.get("/api/alertas")
def alertas(limit: int = Query(50, ge=1, le=200)) -> Dict[str, Any]:
    return _jsonable(_repo.get_alertas(limit=limit))


@app.get("/api/agente")
def agente() -> Dict[str, Any]:
    """Salud del agente: los dos modelos Sentinel + Ollama + últimas tareas.

    Re-apuntado 2026-12-08: sigue llamando agent_health() sin cambio de
    interfaz, pero la respuesta expone SOLO el esquema nuevo (modelos /
    ollama / ultimas_tareas del almacén JSONL) y no propaga ningún campo
    del agente anterior. Dato ausente = null ("sin dato"), nunca 0.
    """
    try:
        from sentinel_omega.infrastructure.messaging.agent_bridge import agent_health

        data = agent_health() or {}
        return _jsonable(
            {
                "available": True,
                "ollama_ok": data.get("ollama_ok"),
                "ollama_models": data.get("ollama_models"),
                "ollama_error": data.get("ollama_error"),
                "modelos": data.get("modelos"),
                "ultimas_tareas": data.get("ultimas_tareas"),
                "task_store": data.get("task_store"),
            }
        )
    except Exception as exc:
        return {"available": False, "reason": str(exc)}


@app.post("/api/ask")
def ask(payload: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
    q = str(payload.get("question") or "")
    live = _overview_payload()
    return answer_question(q, live)


@app.get("/api/cimatica")
def cimatica(
    limit: int = Query(50, ge=1, le=200),
    ambito: Optional[str] = Query(None),
) -> Dict[str, Any]:
    if not _table_exists("tbl_cimatica_patrones"):
        return {"total": 0, "limit": limit, "ambito": ambito, "by_ambito": [], "items": []}
    total = int(_scalar("SELECT COUNT(*) FROM tbl_cimatica_patrones") or 0)
    by_ambito = _rows(
        "SELECT ambito, COUNT(*) AS n, SUM(frecuencia) AS freq FROM tbl_cimatica_patrones GROUP BY ambito"
    )
    if ambito:
        items = _rows(
            """SELECT c.patron_id, substr(c.clave,1,120) AS clave, c.ambito, c.id_nodo, c.event_class,
                      c.frecuencia, c.primera_vez, c.ultima_vez,
                      n.nombre AS nodo_nombre
               FROM tbl_cimatica_patrones c
               LEFT JOIN TBL_NODOS_TOPOLOGIA n ON c.id_nodo = n.node_id
               WHERE c.ambito=?
               ORDER BY c.ultima_vez DESC LIMIT ?""",
            (ambito, limit),
        )
    else:
        items = _rows(
            """SELECT c.patron_id, substr(c.clave,1,120) AS clave, c.ambito, c.id_nodo, c.event_class,
                      c.frecuencia, c.primera_vez, c.ultima_vez,
                      n.nombre AS nodo_nombre
               FROM tbl_cimatica_patrones c
               LEFT JOIN TBL_NODOS_TOPOLOGIA n ON c.id_nodo = n.node_id
               ORDER BY c.ultima_vez DESC LIMIT ?""",
            (limit,),
        )
    return _jsonable({"total": total, "limit": limit, "ambito": ambito, "by_ambito": by_ambito, "items": items})


@app.get("/api/correlaciones")
def correlaciones() -> Dict[str, Any]:
    def pack(table: str) -> Dict[str, Any]:
        if not _table_exists(table):
            return {"table": table, "present": False, "items": [], "patrones": [], "event_classes": []}
        items = _rows(
            f"SELECT patron, event_class, n, fuerza, actualizada_at FROM {table} ORDER BY fuerza DESC"
        )
        patrones = sorted({str(r["patron"]) for r in items})
        events = sorted({str(r["event_class"]) for r in items})
        return {
            "table": table,
            "present": True,
            "items": items,
            "patrones": patrones,
            "event_classes": events,
        }

    return _jsonable({"padre": pack("tbl_correlaciones_padre"), "omega": pack("tbl_correlaciones_omega")})


@app.get("/api/bots")
def bots() -> Dict[str, Any]:
    rows = _rows("SELECT bot_name, peso, aciertos, fallos, updated_at FROM view_pesos_bots ORDER BY bot_name")
    # Los RETIRADOS no se sirven en las superficies activas (ver BOTS_RETIRADOS
    # arriba): su peso congelado junto a los vivos se lee como «todavía vota».
    rows = [r for r in rows if str(r.get("bot_name") or "").lower() not in BOTS_RETIRADOS]

    # ── El MARCADOR no es el VOTO (2026-10-08) ──────────────────────────────
    #
    # `TBL_PESOS_BOTS.peso` es el paseo multiplicativo, y se alimenta de
    # `aciertos/fallos`, que estan al 95-100 % en los nueve bots porque el
    # 98,9 % de los «aciertos» son silencio en calma. Medido tras el rebuild
    # del 8-oct: beta2 en 1,5 (el techo) con CERO firmas exigibles.
    #
    # Lo que el Padre VOTA de verdad sale de `cargar_pesos(por_merito=True)` al
    # arrancar el launcher, que compara contra callarse siempre. La bitacora del
    # 25-sep §4 ya lo avisaba: «el castigo diferenciado llega al marcador pero
    # no llega al voto». El tablero mostraba solo el marcador, que es el que
    # engana.
    #
    # Y hoy el merito esta ENCENDIDO y APLICA: pide >=50 ventanas de fase viva
    # por bot y hay 585 (minimo por bot, fase='viva' con veredicto; medido
    # 2026-11-26), asi que `meritos_aplicados = 8` y el voto es por merito.
    # (Antes: "hay 36" — cifra del 2026-09-25, stale desde el rebuild.)
    # C-B15: voto y mérito comparten UNA sola conexión (snapshot atómico).
    # Se abre una vez aquí; si no se puede abrir, los dos bloques caen por
    # su vía fail-soft de siempre (voto no disponible / merito_error) y el
    # endpoint sigue respondiendo 200 (C-M16: el 200 no cambia sin GO).
    # Se cierra en el finally del bloque del mérito (abajo).
    try:
        _con_bots = _repo._nueva_conexion()
        _error_con_bots = None
    except Exception as _e_con:  # noqa: BLE001
        _con_bots = None
        _error_con_bots = f"{type(_e_con).__name__}: {_e_con}"
    voto: Dict[str, float] = {}
    voto_meta: Dict[str, Any] = {"disponible": False}
    try:
        from sentinel_omega.config.sentinel_config import load_config
        from sentinel_omega.core.juez.pesos import cargar_pesos
        _cfg = load_config()
        _juez = getattr(_cfg, "juez", None)
        _por_merito = bool(getattr(_juez, "peso_por_merito", False))
        _minimo = int(getattr(_juez, "minimo_ventanas", 50))
        if _con_bots is None:
            raise RuntimeError(_error_con_bots or "sin conexión a la DB")
        _p = cargar_pesos(_con_bots, por_merito=_por_merito,
                          minimo_ventanas=_minimo)
        _aplic = int(_p.pop("_meritos_aplicados", 0) or 0)
        _comp = int(_p.pop("_competencias_aplicadas", 0) or 0)
        voto = {str(k).lower(): float(v) for k, v in _p.items()}
        # Un retirado no vota: fuera del dict del voto también, o el front lo
        # volvería a dibujar si algún día itera `voto` en vez de `items`.
        voto = {k: v for k, v in voto.items() if k not in BOTS_RETIRADOS}
        voto_meta = {
            "disponible": True,
            "por_merito_pedido": _por_merito,
            "meritos_aplicados": _aplic,
            "competencias_aplicadas": _comp,
            "minimo_ventanas": _minimo,
            "origen": ("merito contra el silencio" if _aplic else
                       ("competencia por clase" if _comp else
                        "el marcador almacenado --- el merito no tiene evidencia")),
        }
    except Exception as e:  # noqa: BLE001 — el tablero sirve igual
        logger.warning("No se pudo calcular el voto por mérito: %s", e)
        voto_meta = {"disponible": False, "error": str(e)[:160]}

    # Cuanta memoria de cada bot es EXIGIBLE: consolidada Y que discrimina.
    exigibles: Dict[str, Dict[str, int]] = {}
    if "exigible" in _columnas("TBL_FIRMAS"):
        for r in _rows(
            "SELECT bot_name, "
            " SUM(CASE WHEN estado='consolidada' THEN 1 ELSE 0 END) consolidadas, "
            " SUM(CASE WHEN estado='consolidada' AND COALESCE(exigible,1)=1 "
            "          THEN 1 ELSE 0 END) exigibles "
            "FROM view_firmas GROUP BY bot_name"
        ):
            exigibles[str(r.get("bot_name") or "").lower()] = {
                "consolidadas": int(r.get("consolidadas") or 0),
                "exigibles": int(r.get("exigibles") or 0),
            }

    # La vara canónica por bot (capa ETL, 2026-12-22), AL LADO de la
    # asertividad del marcador: esa sigue saliendo de TBL_PESOS_BOTS (sin
    # falsas alarmas) porque la SPA la dibuja; cambiar qué significa ese
    # campo es decisión del Capitán. Estos campos sí son la vara viva.
    vara_bot = {str(v.get("bot_name") or "").lower(): v for v in _rows(
        "SELECT bot_name, ventanas, asertividad, asertividad_muda, ganancia "
        "FROM v_out_vara_viva WHERE alcance = 'bot'")} if _table_exists("v_out_vara_viva") else {}
    enriched = []
    sum_a = sum_f = 0
    padre = None
    for r in rows:
        a = int(r.get("aciertos") or 0)
        f = int(r.get("fallos") or 0)
        den = a + f
        rate = (a / den) if den else None
        nombre_l = str(r.get("bot_name") or "").lower()
        mem = exigibles.get(nombre_l) or {}
        cons = mem.get("consolidadas")
        exig = mem.get("exigibles")
        item = {
            **r,
            "asertividad_viva_individual": rate,
            "n": den,
            "vara_asertividad": vara_bot.get(nombre_l, {}).get("asertividad"),
            "vara_asertividad_muda": vara_bot.get(nombre_l, {}).get("asertividad_muda"),
            "vara_ganancia": vara_bot.get(nombre_l, {}).get("ganancia"),
            "vara_ventanas": vara_bot.get(nombre_l, {}).get("ventanas"),
            # El voto, al lado del marcador. None cuando no se pudo calcular:
            # no se rellena con el marcador para que no parezcan lo mismo.
            "peso_voto": voto.get(nombre_l),
            "firmas_consolidadas": cons,
            "firmas_exigibles": exig,
            "pct_exigibles": (exig / cons) if (cons and exig is not None) else None,
        }
        enriched.append(item)
        sum_a += a
        sum_f += f
        if str(r.get("bot_name") or "").lower() == "padre":
            padre = item
    den = sum_a + sum_f

    # Bots que operan en el ciclo vivo pero NO tienen peso porque no forman
    # firmas. Sin esto simplemente no aparecían, y quien mira el tablero
    # concluye que faltan o que se rompieron. alfa2 es el caso: lleva sensores
    # casi en tiempo real y sirve como AVISO TEMPRANO para revisar, no como
    # voto con firma; se integrará cuando acumule señales suficientes.
    con_peso = {str(r.get("bot_name") or "").lower() for r in rows}
    for r in _rows(
        "SELECT bot_name, "
        "SUM(resultado='ACIERTO') aciertos, SUM(resultado='FALLO') fallos, "
        "SUM(resultado='FALSO_POSITIVO') falsos_positivos, COUNT(*) n, "
        "MAX(timestamp) updated_at "
        "FROM TBL_JUEZ_AUDITORIA WHERE ventana_h > 0 GROUP BY bot_name"
    ):
        nombre = str(r.get("bot_name") or "").lower()
        if nombre in con_peso:
            continue
        # Los retirados tampoco entran por la vía de notificador: su historia
        # en TBL_JUEZ_AUDITORIA sigue viva (append-only), pero el tablero de
        # estado activo no los lista.
        if nombre in BOTS_RETIRADOS:
            continue
        a = int(r.get("aciertos") or 0)
        f = int(r.get("fallos") or 0)
        d = a + f
        enriched.append({
            **r,
            "peso": None,              # no vota: no tiene peso que aplicar
            "rol": "notificador",
            "nota": ("Aviso temprano — opera en el ciclo vivo pero aún no forma "
                     "firmas. Sus detecciones son para revisar, no un voto."),
            "asertividad_viva_individual": (a / d) if d else None,
        })
    enriched.sort(key=lambda x: str(x.get("bot_name") or ""))

    # Y el peso tampoco: es un paseo multiplicativo topado en 1.0 que la calma
    # refuerza cada ventana, así que los bots se pegan al techo (8 de 9 el
    # 2026-09-25) y dejan de informar. `merito` mide lo otro: cuánto ahorra cada
    # bot frente a callarse siempre, en la moneda del Juez.
    # 7/D8 2026-11-12: la conexión ya NO es una @property cacheada:
    # cada llamada abre la suya (`_nueva_conexion`) y la cierra en el
    # `with`. (El 2026-10-08 la vieja `_conn_safe` se confundió con un
    # método, se le puso `()` "arreglándola" y se rompió --- `sqlite3.
    # Connection` es invocable y el error sale raro, `function takes
    # exactly 1 argument`. Ese comentario vivía aquí; la lección queda.)
    #
    # El merito YA NO sale vacio: `pesos_por_merito` pide >=50 ventanas de
    # `fase='viva'` por bot y hoy hay 585 (minimo por bot, con veredicto;
    # medido 2026-11-26), asi que aplica 8/8. Si algun dia vuelve a salir
    # vacio es porque un bot no llega al minimo, no por un fallo: un fallo
    # de verdad se distingue de «no hay evidencia todavia», y las dos cosas
    # se sirven al front en vez de dejar un hueco indistinguible (regla 3
    # del diseno del tablero). (Antes: "hay 36" — cifra del 2026-09-25.)
    merito: Dict[str, Dict[str, Any]] = {}
    merito_error = None
    try:
        from sentinel_omega.core.juez.pesos import pesos_por_merito
        if _con_bots is None:
            raise RuntimeError(_error_con_bots or "sin conexión a la DB")
        merito = pesos_por_merito(_con_bots)
    except Exception as e:  # noqa: BLE001 — el endpoint responde igual
        merito_error = f"{type(e).__name__}: {e}"
        logger.warning("No se pudo calcular el merito de los bots: %s",
                       merito_error)
    finally:
        if _con_bots is not None:
            _con_bots.close()
    # Unidades del mérito (C-M7): `merito`/`merito_ahorro` son por EPISODIO
    # (peso = 1 + ahorro; ahorro = (coste_mudo - coste) / coste_mudo);
    # `merito_detectados`/`merito_eventos`/`merito_falsos_positivos` son
    # por VENTANA (descriptivos de evaluar_veredictos); los cinco campos
    # `merito_coste*` / `merito_episodios*` / `merito_eventos_perdidos`
    # son por EPISODIO (coste_por_episodio). Nada se renombra ni se quita:
    # lo que dibuja el tablero sigue igual (aditivo).
    for item in enriched:
        m = merito.get(str(item.get("bot_name") or "").lower())
        if m:
            item["merito"] = m["peso"]
            item["merito_ahorro"] = m["ahorro"]
            item["merito_detectados"] = m["detectados"]
            item["merito_eventos"] = m["eventos"]
            item["merito_falsos_positivos"] = m["falsos_positivos"]
            item["merito_coste"] = m["coste"]
            item["merito_coste_mudo"] = m["coste_mudo"]
            item["merito_episodios"] = m["episodios"]
            item["merito_episodios_falsa_alarma"] = m["episodios_falsa_alarma"]
            item["merito_eventos_perdidos"] = m["eventos_perdidos"]

    # La asertividad de arriba NO SE LEE SOLA. Es aciertos/(aciertos+fallos) de
    # TBL_PESOS_BOTS, así que (a) cuenta como acierto cada «dije calma y hubo
    # calma», que es el 98 % de las ventanas, y (b) deja los FALSOS POSITIVOS
    # fuera del denominador. Medido el 2026-09-25: daba 97,7 %, con los 1.086
    # falsos positivos habría sido 96,9 %, y la ganancia real era 1,04×. El campo
    # se mantiene para no romper lo que ya lo dibuja, pero al lado va la
    # ganancia honesta, que es la que dice si el sistema aporta algo.
    molchan = None
    falsos_positivos_total = None
    veredictos_sistema = None
    if _table_exists("v_out_vara_viva"):
        # Capa ETL (2026-12-22): la misma fila que el resumen, el Dash, la
        # MiniApp y el vigilante. Los conteos y el Molchan salen del MISMO
        # universo (antes los conteos no excluían las verdades vacías).
        from sentinel_omega.infrastructure.etl.vara import a_resultado
        fila = next(iter(_rows("SELECT * FROM v_out_vara_viva WHERE alcance = 'todos'")), None)
        molchan = a_resultado(fila)
        # Los falsos positivos se exponen explícitamente porque la asertividad
        # los deja FUERA del denominador. Sin este número el tablero no puede
        # dibujar la proporción real de veredictos, y 1.651 falsas alarmas
        # desaparecen detrás de un 98,6 % que suena impecable.
        if fila:
            veredictos_sistema = {
                "aciertos": int(fila["aciertos"]),
                "falsos_positivos": int(fila["falsos_positivos"]),
                "fallos": int(fila["fallos"]),
                "fuente": "v_out_vara_viva (viva_real, en_vivo=1, con verdad)",
            }
            falsos_positivos_total = int(fila["falsos_positivos"])

    # C-M16: bandera de degradado (el 200 NO cambia sin GO de Elán).
    # True cuando el núcleo (voto por mérito y/o mérito) no se pudo
    # calcular: el tablero y el concilio la leen en vez de inferir la
    # rotura de un 200 silencioso. `_rows` sigue devolviendo [] en
    # fallo (fail-soft); una rotura total de la DB también pone
    # degradado=true porque voto y mérito usan la misma conexión
    # (C-B15) y caen los dos.
    degradado = (not voto_meta.get("disponible")) or (merito_error is not None)

    return _jsonable(
        {
            "source": "TBL_PESOS_BOTS + TBL_JUEZ_AUDITORIA (notificadores)",
            # El marcador y el voto son DOS cosas, y el tablero mostraba solo
            # el marcador --- que es el que engana. `voto_meta` dice de donde
            # sale el voto y, si el merito no se pudo aplicar, por que.
            "pesos_nota": (
                "`peso` es el MARCADOR (paseo multiplicativo: refuerzo x1,02 "
                "topado en 1,0, castigo x0,95). Se alimenta de aciertos/fallos, "
                "que estan al 95-100 % en los nueve porque el 98,9 % de los "
                "«aciertos» son silencio en calma. `peso_voto` es lo que el "
                "Padre aplica de verdad. Si los dos coinciden, el merito no se "
                "pudo calcular y el voto cayo al marcador."),
            "voto": voto_meta,
            "merito_error": merito_error,
            "degradado": degradado,
            "firmas_nota": (
                "`firmas_consolidadas` es recurrencia; `firmas_exigibles` son "
                "las que emparejan eventos MAS que calma. Son dos cosas "
                "distintas desde el 2026-10-07: la promocion va por "
                "recurrencia, asi que un patron que reaparece en calma se "
                "consolidaba igual."),
            "snapshot": True,
            "caption": "TBL_PESOS_BOTS es un SNAPSHOT (no serie temporal). Curva de aprendizaje: /api/aprendizaje desde TBL_JUEZ_AUDITORIA fase=viva. Los bots con rol=notificador operan sin peso: avisan, no votan.",
            "items": enriched,
            "asertividad_viva_global": (sum_a / den) if den else None,
            # La vara canónica de todos los veredictos (capa ETL, 2026-12-22):
            # la que la SPA muestra desde ese día; la de arriba sale del
            # marcador y excluye las falsas alarmas.
            "vara_asertividad_global": molchan.asertividad if molchan else None,
            "vara_asertividad_muda_global": molchan.asertividad_muda if molchan else None,
            "vara_ventanas_global": molchan.ventanas if molchan else None,
            "asertividad_excluye_falsos_positivos": True,
            "asertividad_nota": (
                "Cuenta como acierto cada silencio en el que no pasó nada (la "
                "calma es el 98 % de las ventanas) y NO incluye los falsos "
                "positivos en el denominador. Para saber si el sistema aporta "
                "información, mirar ganancia_real."
            ),
            "aciertos_total": sum_a,
            "fallos_total": sum_f,
            "totales_son_por_bot": True,
            "totales_nota": (
                "aciertos_total/fallos_total son la SUMA POR BOT de TBL_PESOS_BOTS: "
                "cada ventana se cuenta una vez por cada bot que opinó, así que no "
                "son comparables con los conteos de viva_real. Para la proporción "
                "real de veredictos del sistema usar veredictos_sistema."
            ),
            # Los tres del MISMO universo (viva_real, en_vivo=1), que es lo único
            # con lo que se puede dibujar una proporción honesta. Mezclar la suma
            # por bot con los falsos positivos del sistema daba una barra sin
            # sentido: 138.068 contra 1.651 son escalas distintas.
            "veredictos_sistema": veredictos_sistema,
            "falsos_positivos_total": falsos_positivos_total,
            # Molchan honesto: de las ventanas en que el sistema SE MOJA, qué
            # fracción tenía evento, contra la tasa base. 1× = no aporta nada.
            "ganancia_real": molchan.ganancia if molchan else None,
            "precision_alarma": molchan.precision if molchan else None,
            "tasa_base": molchan.tasa_base if molchan else None,
            "asertividad_bot_mudo": molchan.asertividad_muda if molchan else None,
            "veredicto_ganancia": molchan.veredicto if molchan else None,
            "umbral_alarma_rentable": molchan.umbral_rentable if molchan else None,
            "padre": padre,
            "updated_at": rows[0]["updated_at"] if rows else None,
        }
    )


@app.get("/api/sesgo")
def sesgo() -> Dict[str, Any]:
    if not _table_exists("view_sesgo_aprendizaje"):
        return {"present": False, "items": [], "source": "tbl_sesgo_aprendizaje"}
    # `falsa_alarma` y `ganancia` entraron el 2026-10-07. Sin ellas este
    # endpoint servia «causal 0,95» como si fuera un logro, cuando la falsa
    # alarma era 0,945 y la ganancia +0,005: reconocer todo emparejando todo.
    cols = _columnas("tbl_sesgo_aprendizaje")
    tiene_ganancia = {"falsa_alarma", "ganancia"} <= cols
    campos = ["bot", "n", "recon_insample", "recon_causal", "sesgo", "castigos",
              "evaluada_at"]
    if tiene_ganancia:
        campos += ["n_calma", "falsa_alarma", "ganancia"]
    # `n=0` significa DOS cosas y hasta el 2026-10-09 se veían iguales: «este
    # bot no tiene memoria» y «tiene memoria y ninguna discrimina». El segundo
    # es el peor estado y además deja al bot inmune al castigo.
    if "consolidadas_sin_exigir" in cols:
        campos += ["consolidadas_sin_exigir"]
    items = _rows(
        f"SELECT {', '.join(campos)} FROM view_sesgo_aprendizaje ORDER BY bot")
    caption = (
        "`causal` son los eventos que la memoria reconoce; `falsa_alarma`, "
        "cuanta CALMA empareja igual. La GANANCIA es la resta, y es el numero "
        "que decide: reconocer el 95 % emparejando el 94,5 % es ganancia 0,005, "
        "o sea alarmismo, no aprendizaje. `sesgo` (insample-causal) solo mide "
        "memorizacion."
    ) if tiene_ganancia else (
        "Asertividad HISTORICA de entrenamiento. insample=dentro del set; "
        "causal=fuera. sesgo=insample-causal. OJO: esta base no tiene medida la "
        "falsa alarma, asi que `causal` NO se puede leer como acierto."
    )
    return _jsonable(
        {
            "present": True,
            "source": "tbl_sesgo_aprendizaje",
            "tiene_ganancia": tiene_ganancia,
            "umbral_ganancia_sospechosa": 0.02,
            "caption": caption,
            "items": items,
        }
    )


@app.get("/api/aprendizaje")
def aprendizaje() -> Dict[str, Any]:
    """Honest per-bot learning curve from Juez viva daily buckets. No interpolation."""
    if not _table_exists("TBL_JUEZ_AUDITORIA"):
        return {"present": False, "series": [], "source": None}
    daily = _rows(
        """SELECT bot_name,
                  date(timestamp, 'unixepoch') AS dia,
                  SUM(CASE WHEN resultado='ACIERTO' THEN 1 ELSE 0 END) AS aciertos,
                  SUM(CASE WHEN resultado IN ('FALLO','FALSO_POSITIVO') THEN 1 ELSE 0 END) AS no_aciertos,
                  COUNT(*) AS n
           FROM TBL_JUEZ_AUDITORIA
           WHERE fase='viva' AND COALESCE(en_vivo, 1) = 1
             AND resultado IN ('ACIERTO','FALLO','FALSO_POSITIVO')
           GROUP BY bot_name, dia
           ORDER BY dia, bot_name"""
    )
    if not daily:
        return {
            "present": False,
            "series": [],
            "source": "TBL_JUEZ_AUDITORIA",
            "caption": "no hay historial por ciclo aún",
        }
    cum: Dict[str, List[int]] = {}
    series: Dict[str, List[Dict[str, Any]]] = {}
    for r in daily:
        bot = str(r["bot_name"])
        a, n = int(r["aciertos"] or 0), int(r["n"] or 0)
        ca, cn = cum.get(bot, [0, 0])
        ca += a
        cn += n
        cum[bot] = [ca, cn]
        series.setdefault(bot, []).append(
            {
                "dia": r["dia"],
                "aciertos_dia": a,
                "n_dia": n,
                "aciertos_cum": ca,
                "n_cum": cn,
                "asertividad_cum": (ca / cn) if cn else None,
            }
        )
    return _jsonable(
        {
            "present": True,
            "source": "TBL_JUEZ_AUDITORIA WHERE fase='viva' (vista viva_real)",
            "caption": "Curva REAL diaria (sin interpolar). TBL_PESOS_BOTS es solo snapshot.",
            "series": series,
        }
    )


@app.get("/api/firmas")
def firmas() -> Dict[str, Any]:
    if not _table_exists("view_firmas"):
        return {"present": False, "by_clase": [], "total": 0}
    by_clase = _rows("SELECT event_class AS clase, COUNT(*) AS n FROM view_firmas GROUP BY event_class ORDER BY n DESC")
    total = int(_scalar("SELECT COUNT(*) FROM view_firmas") or 0)
    return _jsonable({"present": True, "source": "TBL_FIRMAS", "total": total, "by_clase": by_clase})


@app.get("/api/firmas-espacio")
def firmas_espacio(
    limit: int = Query(2000, ge=1, le=10000),
    bot: Optional[str] = Query(None),
    estado: Optional[str] = Query(None),
) -> Dict[str, Any]:
    """Espacio de firmas: vectores features_json listos para proyección MDS/PCA.

    Devuelve cada firma con sus features numéricos parseados, metadatos
    (bot, clase, recurrencia, estado, discriminación, exigible) y la lista
    de todas las claves de feature encontradas. El front aplica MDS/PCA
    para proyectar a 2D/3D y colorear por clase de evento.

    Regla de diseño 3: un .onnx en disco no es un modelo que acierte;
    aquí una firma en disco no es conocimiento demostrado — `exigible` y
    `discriminacion` son los campos que deciden.
    """
    if not _table_exists("view_firmas"):
        return {"present": False, "firmas": [], "feature_keys": [], "total": 0}

    where = "WHERE 1=1"
    params: list = []
    if bot:
        where += " AND lower(bot_name) = lower(?)"
        params.append(bot)
    if estado:
        where += " AND lower(estado) = lower(?)"
        params.append(estado)

    rows = _rows(
        f"""SELECT firma_id, bot_name, event_class, id_nodo, features_json,
                   ventana_horas, recurrencia, estado, primera_vista, ultima_vista,
                   discriminacion, exigible, discrimina_lift
            FROM view_firmas {where}
            ORDER BY firma_id DESC LIMIT ?""",
        tuple(params + [limit]),
    )

    if not rows:
        return {"present": False, "firmas": [], "feature_keys": [], "total": 0}

    # Recopilar todas las claves de feature numérico presentes en cualquier firma.
    all_keys: set = set()
    parsed: list = []
    for r in rows:
        try:
            feats = json.loads(r.get("features_json") or "{}")
        except (json.JSONDecodeError, TypeError):
            feats = {}
        num_feats = {k: v for k, v in feats.items() if isinstance(v, (int, float))}
        all_keys.update(num_feats.keys())
        parsed.append({**r, "features": num_feats})

    feature_keys = sorted(all_keys)

    # Construir matriz de features (firma × feature) con 0 para faltantes.
    firmas_out = []
    for r in parsed:
        feats = r["features"]
        vector = [float(feats.get(k, 0) or 0) for k in feature_keys]
        firmas_out.append({
            "firma_id": r.get("firma_id"),
            "bot_name": r.get("bot_name"),
            "event_class": r.get("event_class"),
            "id_nodo": r.get("id_nodo"),
            "recurrencia": r.get("recurrencia"),
            "estado": r.get("estado"),
            "discriminacion": r.get("discriminacion"),
            "exigible": r.get("exigible"),
            "discrimina_lift": r.get("discrimina_lift"),
            "primera_vista": r.get("primera_vista"),
            "ultima_vista": r.get("ultima_vista"),
            "features": vector,
            "feature_keys": feature_keys,  # mismo orden para todo el lote
        })

    return _jsonable({
        "present": True,
        "source": "TBL_FIRMAS",
        "total": len(firmas_out),
        "feature_keys": feature_keys,
        "firmas": firmas_out,
        "nota": "Cada firma tiene un vector de features del mismo orden que feature_keys. " +
                "Valores faltantes = 0. Aplicar MDS/PCA sobre la matriz features×firmas " +
                "para proyectar a 2D/3D. UMBRAL 0,80 = distancia mínima de similitud.",
    })


@app.get("/api/modelos")
def modelos() -> Dict[str, Any]:
    """Los ONNX con su HABILIDAD MEDIDA, no con un ✅ por existir el archivo.

    Hasta el 2026-10-08 ninguna superficie del tablero decía si un modelo pasó
    la compuerta (`models/train_onnx_from_db.py: medir_habilidad`). El digesto
    de Telegram ponía una paloma verde por `os.path.exists`, y aquí no había
    nada. Medido ese día: los ocho `.onnx` en disco son del 2 al 4 de octubre y
    `models_meta.json` no trae la clave `habilidad` --- son anteriores a la
    compuerta, así que su habilidad es DESCONOCIDA, no buena.

    `medido: false` es por tanto un estado de primera clase: el tablero lo
    pinta distinto de aprobado y distinto de negado (regla de diseño 3, «lo que
    no se midió se ve distinto de lo que midió cero»).
    """
    from datetime import datetime as _dt
    from datetime import timezone as _tz

    from sentinel_omega.infrastructure.messaging.consenso_vigilante import (
        MODELS_DIR,
        NOMBRES_ONNX,
        _habilidad_por_bot,
    )

    por_bot, medido_at = _habilidad_por_bot()
    filas: List[Dict[str, Any]] = []
    for bot, nombre in NOMBRES_ONNX.items():
        ruta = MODELS_DIR / nombre
        existe = ruta.exists()
        hab = (por_bot.get(bot) or {}).get("habilidad")
        hab = hab if isinstance(hab, dict) else {}
        auc = hab.get("auc")
        filas.append(
            {
                "bot": bot,
                "archivo": nombre,
                "existe": existe,
                "kb": (ruta.stat().st_size // 1024) if existe else None,
                "mtime": (
                    _dt.fromtimestamp(ruta.stat().st_mtime, tz=_tz.utc).isoformat()
                    if existe
                    else None
                ),
                "medido": auc is not None,
                "auc": auc,
                "auc_inferior": hab.get("auc_inferior"),
                "auc_nulo_por_nodo": hab.get("auc_nulo_por_nodo"),
                "ganancia_sobre_nulo": hab.get("ganancia_sobre_nulo"),
                "aprueba": hab.get("aprueba"),
                "origen": hab.get("origen"),
                # Un bot al que la compuerta ni llegó a medir no tiene
                # `habilidad.motivo`: su razón vive en `source`, donde el
                # entrenador escribe «NO se reentrena: 38 muestras (<50)».
                # Leer solo `motivo` perdía la razón de alfa2 y lo dejaba
                # indistinguible de «nunca evaluado». El respaldo se aplica
                # SOLO sin AUC: en un bot aprobado, `source` es «db-only
                # (7000)» y aparecería como un «motivo» que no lo es.
                "motivo": hab.get("motivo") or (
                    (por_bot.get(bot) or {}).get("source")
                    if auc is None else None),
                "n": (por_bot.get(bot) or {}).get("n"),
                "reentrenado": (por_bot.get(bot) or {}).get("reentrenado"),
            }
        )

    sin_medir = [f["bot"] for f in filas if f["existe"] and not f["medido"]]
    # Dos razones distintas para no tener AUC, y la nota las confundía: un bot
    # que PASÓ por la compuerta y no alcanzó la muestra (`motivo` medido) no es
    # lo mismo que uno que nunca fue evaluado. Corregido el 2026-10-08 al ver
    # el metadato real: alfa2 (38 muestras) es del primer caso (sin evidencia).
    sin_evidencia = [f["bot"] for f in filas
                     if f["existe"] and not f["medido"] and f["motivo"]]
    sin_metadato = [b for b in sin_medir if b not in sin_evidencia]
    partes = []
    if sin_metadato:
        partes.append(
            f"{len(sin_metadato)} no aparecen en el metadato: son anteriores a "
            f"la compuerta y su AUC nunca se calculó")
    if sin_evidencia:
        partes.append(
            f"{len(sin_evidencia)} pasaron por la compuerta y no hubo muestra "
            f"suficiente para medirlos: es falta de evidencia, no una mala nota")
    nota = (
        ". ".join(partes) + ". Un .onnx en disco no es un modelo que acierte: "
        "el sistema los usa con habilidad desconocida."
        if partes
        else "Todos los modelos en disco traen su AUC medida por la compuerta."
    )
    return _jsonable(
        {
            "medido_at": medido_at,
            "modelos": filas,
            "sin_medir": sin_medir,
            "nota": nota,
        }
    )


@app.get("/api/lag")
def lag() -> Dict[str, Any]:
    """Anticipación por clase, Y EL NULO que decide si significa algo.

    El agregado de `tbl_lag_anticipacion` cambió de significado el 2026-10-08
    y el tablero lo seguía pintando igual --- que es el vicio exacto que este
    proyecto persigue. Antes promediaba el lag de TODAS las firmas; ahora solo
    el de las ESPECÍFICAS, las que no emparejan en ventanas de calma de su
    propio nodo. `SISMO_M4` pasó de 8,8 d (n=1.402) a 8,4 d (n=448) sin que
    nada en la pantalla lo dijera.

    El reparto va al lado porque es la cifra que manda: de 982 firmas
    exigibles, 315 anticipan de verdad y 663 solo persisten --- su «lag» mide
    cuánto DURA el patrón, no cuánto avisa.
    """
    from sentinel_omega.core.firmas.signature_engine import resumen_nulo_lag

    # La consulta vive en `signature_engine` porque este mismo número lo pintan
    # cuatro superficies; cuatro copias serían cuatro sitios donde volver a
    # desincronizarse, que es justo lo que pasó hoy.
    with contextlib.closing(_repo._nueva_conexion()) as _con:
        _res = resumen_nulo_lag(_con)
    nulo: Dict[str, Any] = {"disponible": False}
    if _res is not None:
        nulo = dict(_res)
        nulo["disponible"] = True
        nulo["nota"] = (
            "«Específica» = el patrón NO se reconoce en ventanas de calma del "
            "mismo nodo, así que su lag es tiempo de aviso. «Persiste» = "
            "también aparece en calma, con vida igual o mayor: su lag mide "
            "cuánto DURA el patrón, no cuánto anticipa. «Sin nulo» = tiene lag "
            "de una corrida anterior y aún no se le midió el comparador."
        )

    return _jsonable(
        {
            "factores": _rows("SELECT feature, media_rapidas, media_lentas, diferencia_norm, updated_at FROM tbl_factores_lag ORDER BY ABS(diferencia_norm) DESC")
            if _table_exists("tbl_factores_lag")
            else [],
            "anticipacion": _rows(
                "SELECT event_class, lag_promedio_h, lag_max_h, lag_min_h, n_eventos, updated_at FROM view_lag_anticipacion ORDER BY lag_promedio_h DESC"
            )
            if _table_exists("view_lag_anticipacion")
            else [],
            "nulo": nulo,
            "anticipacion_solo_especificas": nulo.get("disponible", False),
            "anticipacion_nota": (
                "Promedio SOLO de las firmas específicas: las que también "
                "emparejan en calma quedan fuera, porque contaminarían el "
                "número al que cae el aviso cuando una firma no tiene el suyo."
                if nulo.get("disponible")
                else "Promedio de todas las firmas con lag: esta base aún no "
                     "tiene medido el comparador contra calma."
            ),
        }
    )


@app.get("/api/muro_lags")
def muro_lags() -> Dict[str, Any]:
    """Ventana temporal activa (muro de lags) con countdown que decrementa."""
    if not _table_exists("tbl_muro_lags_estado"):
        return {"activo": False}
    rows = _rows(
        "SELECT activo, firmas_ids, clases, detectado_en, fecha_inicio, fecha_fin, "
        "ventana_ini, ventana_fin, similitud_max, actualizado "
        "FROM tbl_muro_lags_estado WHERE id=1"
    )
    if not rows or not rows[0].get("activo"):
        return {"activo": False}
    r = dict(rows[0])
    import json as _json
    from datetime import datetime as _dt
    try:
        r["clases"] = _json.loads(r.get("clases") or "[]")
        r["firmas_ids"] = _json.loads(r.get("firmas_ids") or "[]")
    except Exception:
        pass
    try:
        hoy = _dt.utcnow().date()
        dini = _dt.strptime(r["fecha_inicio"], "%Y-%m-%d").date()
        dfin = _dt.strptime(r["fecha_fin"], "%Y-%m-%d").date()
        t0 = _dt.strptime(r["detectado_en"], "%Y-%m-%d %H:%M")
        r["dias_restantes"] = [max(0, (dini - hoy).days), max(0, (dfin - hoy).days)]
        r["dias_transcurridos"] = max(0, (_dt.utcnow() - t0).days)
    except Exception:
        pass
    return _jsonable(r)


@app.get("/api/juez")
def juez(
    limit: int = Query(100, ge=1, le=500),
    bot: Optional[str] = Query(None),
    fase: str = Query("viva"),
) -> Dict[str, Any]:
    if not _table_exists("TBL_JUEZ_AUDITORIA"):
        return {"items": [], "counts": {}, "source": "TBL_JUEZ_AUDITORIA"}
    counts = _rows(
        "SELECT fase, resultado, COUNT(*) AS n FROM TBL_JUEZ_AUDITORIA GROUP BY fase, resultado"
    )
    if bot:
        items = _rows(
            """SELECT id, timestamp, bot_name, prediccion, confianza, verdad, resultado,
                      fase, severidad, resuelto_at
               FROM TBL_JUEZ_AUDITORIA WHERE fase=? AND bot_name=?
               ORDER BY timestamp DESC LIMIT ?""",
            (fase, bot, limit),
        )
    else:
        items = _rows(
            """SELECT id, timestamp, bot_name, prediccion, confianza, verdad, resultado,
                      fase, severidad, resuelto_at
               FROM TBL_JUEZ_AUDITORIA WHERE fase=?
               ORDER BY timestamp DESC LIMIT ?""",
            (fase, limit),
        )
    return _jsonable({"source": "TBL_JUEZ_AUDITORIA", "fase": fase, "counts": counts, "items": items})


@app.get("/api/layers")
def layers() -> Dict[str, Any]:
    try:
        filas = _repo.get_ultima_prediccion_por_bot()
    except Exception as exc:
        return {"present": False, "reason": str(exc), "agents": [], "padre": None}
    DISPLAY = {
        "alfa1": "Alfa-1 (Bz/OMNI)",
        "alfa2": "Alfa-2 (Satellite+GOES)",
        "beta1": "Beta-1 (Kp/FFT+Schumann)",
        "beta2": "Beta-2 (Atmospheric)",
        "delta": "Delta (Financial+Trends)",
        "omega": "Omega (Dual-Ask)",
        "loki": "Loki (Campo Unificado)",
        "padre": "Padre",
    }
    agents = []
    padre = None
    for fila in filas:
        bot = str(fila.get("bot_name") or "").lower()
        rec = {
            "bot": bot,
            "label": DISPLAY.get(bot, bot),
            "prediccion": fila.get("prediccion"),
            "confianza": fila.get("confianza"),
            "timestamp": fila.get("timestamp"),
        }
        if bot == "padre":
            padre = rec
        else:
            agents.append(rec)
    return _jsonable(
        {
            "present": bool(filas),
            "source": "viva_real / TBL_JUEZ_AUDITORIA última predicción por bot",
            "agents": agents,
            "padre": padre,
        }
    )


@app.get("/api/reportes")
def reportes(name: Optional[str] = Query(None), limit: int = Query(25, ge=1, le=80)) -> Dict[str, Any]:
    estado = _REPO_ROOT / "estado"
    if not estado.is_dir():
        return {"present": False, "dir": str(estado), "files": [], "content": None}
    files = sorted(
        [p for p in estado.glob("*.md") if p.is_file()],
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    listing = [{"name": p.name, "bytes": p.stat().st_size, "mtime": p.stat().st_mtime} for p in files[:limit]]
    content = None
    chosen = None
    if name:
        safe = Path(name).name
        target = estado / safe
        if target.is_file() and target.suffix == ".md":
            chosen = safe
            raw = target.read_text(encoding="utf-8", errors="replace")
            content = raw[:12000]
    return {"present": True, "dir": str(estado), "files": listing, "name": chosen, "content": content}



def _fmt_ts(v):
    if v is None or v == "":
        return None
    try:
        fv = float(v)
        if fv > 1e9:
            return fv
    except (TypeError, ValueError):
        pass
    return str(v)


def _src(sid, label, inbound_table, inbound_ts, inbound_count, processed_table, processed_value, note, inbound_status=None):
    ts = _fmt_ts(inbound_ts)
    if inbound_status is None:
        if inbound_count == 0:
            inbound_status = "tabla vacía"
        elif ts is None:
            inbound_status = "sin marca de tiempo"
        else:
            inbound_status = "ok"
    locf_n = int(_scalar("SELECT COUNT(*) FROM tbl_locf_cache WHERE source_key=?", (sid,), default=0) or 0) if _table_exists("tbl_locf_cache") else 0
    return {
        "id": sid,
        "label": label,
        "inbound": {
            "table": inbound_table,
            "ts": ts,
            "count": inbound_count,
            "status": inbound_status,
            "locf": "LOCF" if locf_n else "sin LOCF cacheado",
        },
        "processed": {
            "table": processed_table,
            "value": processed_value,
            "note": note,
        },
    }


@app.get("/api/telemetry")
def telemetry() -> Dict[str, Any]:
    """Así entra de la API vs así lo usa Sentinel. Sin relojes inventados."""
    prec = _rows(
        "SELECT timestamp, bz_nT, viento_km_s, protones, kp, lod_ms, schumann_hz, schumann_activity, fantasma, nivel_riesgo "
        "FROM TBL_PRECURSORES_COSMICOS ORDER BY timestamp DESC LIMIT 1"
    )
    p0 = prec[0] if prec else {}
    ciclo = _rows("SELECT timestamp, geo_signal, fantasma, muro_walls_active FROM TBL_CICLOS ORDER BY timestamp DESC LIMIT 1")
    c0 = ciclo[0] if ciclo else {}

    usgs_ts = _scalar("SELECT MAX(timestamp) FROM TBL_HISTORICO_SISMICO", default=None)
    usgs_n = int(_scalar("SELECT COUNT(*) FROM TBL_HISTORICO_SISMICO WHERE (duplicado_de IS NULL OR duplicado_de = '')", default=0) or 0)
    usgs_m45 = int(_scalar("SELECT COUNT(*) FROM TBL_HISTORICO_SISMICO WHERE magnitude>=4.5 AND (duplicado_de IS NULL OR duplicado_de = '')", default=0) or 0)

    clima_ts = _scalar("SELECT MAX(timestamp_blk) FROM view_clima_espacial", default=None) if _table_exists("view_clima_espacial") else None
    clima_n = int(_scalar("SELECT COUNT(*) FROM view_clima_espacial", default=0) or 0) if _table_exists("view_clima_espacial") else 0
    clima_last = _rows("SELECT timestamp_blk, bz_promedio, viento_solar_avg, kp_max, proton_flux_10mev FROM view_clima_espacial ORDER BY timestamp_blk DESC LIMIT 1") if clima_n else []
    cl0 = clima_last[0] if clima_last else {}

    sch_ts = _scalar("SELECT MAX(timestamp_blk) FROM tbl_schumann_vivo", default=None) if _table_exists("tbl_schumann_vivo") else None
    sch_n = int(_scalar("SELECT COUNT(*) FROM tbl_schumann_vivo", default=0) or 0) if _table_exists("tbl_schumann_vivo") else 0
    sch_last = _rows("SELECT timestamp_blk, schumann_hz, schumann_activity FROM tbl_schumann_vivo ORDER BY timestamp_blk DESC LIMIT 1") if sch_n else []
    s0 = sch_last[0] if sch_last else {}

    astro_ts = _scalar("SELECT MAX(timestamp_blk) FROM view_astronomia_cinematica", default=None) if _table_exists("view_astronomia_cinematica") else None
    astro_n = int(_scalar("SELECT COUNT(*) FROM view_astronomia_cinematica", default=0) or 0) if _table_exists("view_astronomia_cinematica") else 0

    cob_ts = _scalar("SELECT MAX(timestamp_blk) FROM tbl_cobertura_satelital", default=None) if _table_exists("tbl_cobertura_satelital") else None
    cob_n = int(_scalar("SELECT COUNT(*) FROM tbl_cobertura_satelital", default=0) or 0) if _table_exists("tbl_cobertura_satelital") else 0
    cob_last = _rows("SELECT timestamp_blk, coverage_score, thermal_anomalies, clear_passes FROM tbl_cobertura_satelital ORDER BY timestamp_blk DESC LIMIT 1") if cob_n else []
    cob0 = cob_last[0] if cob_last else {}

    delta_ts = _scalar("SELECT MAX(timestamp_blk) FROM tbl_delta_cross", default=None) if _table_exists("tbl_delta_cross") else None
    delta_n = int(_scalar("SELECT COUNT(*) FROM tbl_delta_cross", default=0) or 0) if _table_exists("tbl_delta_cross") else 0

    psi_ts = _scalar("SELECT MAX(timestamp_blk) FROM view_psique_financiera", default=None) if _table_exists("view_psique_financiera") else None
    psi_n = int(_scalar("SELECT COUNT(*) FROM view_psique_financiera", default=0) or 0) if _table_exists("view_psique_financiera") else 0

    locf_n = int(_scalar("SELECT COUNT(*) FROM tbl_locf_cache", default=0) or 0) if _table_exists("tbl_locf_cache") else 0
    locf_items = _rows("SELECT source_key, updated_at FROM tbl_locf_cache ORDER BY source_key") if locf_n else []
    salud = _rows("SELECT ts, version, fantasma, viva, aciertos, fallos, pendientes, creada_at FROM tbl_salud_sistema ORDER BY ts DESC LIMIT 1") if _table_exists("tbl_salud_sistema") else []
    volcado = _rows("SELECT id, ejecutado_at, corte_blk, schumann_movidos, delta_movidos, cobertura_movidos, cascada_ok FROM tbl_volcado_vivo_log ORDER BY id DESC LIMIT 1") if _table_exists("tbl_volcado_vivo_log") else []

    bz2 = None
    try:
        if p0.get("bz_nT") is not None:
            bz2 = abs(float(p0["bz_nT"])) ** 2
    except (TypeError, ValueError):
        pass
    viento_term = None
    try:
        if p0.get("viento_km_s") is not None:
            viento_term = float(p0["viento_km_s"]) * 0.02
    except (TypeError, ValueError):
        pass
    sch_term = None
    try:
        if p0.get("schumann_activity") is not None:
            sch_term = (float(p0["schumann_activity"]) / 100.0) * 1.5
    except (TypeError, ValueError):
        pass

    sources = [
        _src(
            "usgs", "USGS sismos",
            "TBL_HISTORICO_SISMICO", usgs_ts, usgs_n,
            "TBL_HISTORICO_SISMICO magnitud>=4.5",
            usgs_m45,
            "Entra el catálogo USGS. Sentinel ALERTA solo desde M4.5 (el Padre). Mide desde M3.3.",
        ),
        _src(
            "noaa_bz_viento", "NOAA Bz / viento solar",
            "view_clima_espacial (OMNI2/backcast)", clima_ts, clima_n,
            "TBL_PRECURSORES_COSMICOS.bz_nT + viento_km_s",
            {"bz_nT": p0.get("bz_nT"), "viento_km_s": p0.get("viento_km_s"), "bz2": bz2, "viento_term": viento_term, "precursor_ts": p0.get("timestamp")},
            "Crudo histórico en clima_espacial_raw. Lo que usa Fantasma es Bz² y viento×0.02 del último precursor. Si el crudo termina en 2025, es backcast, no el loop vivo.",
        ),
        _src(
            "kp", "Kp (NOAA / GFZ Potsdam)",
            "view_clima_espacial.kp_max", clima_ts, clima_n,
            "TBL_PRECURSORES_COSMICOS.kp",
            {"kp_precursor": p0.get("kp"), "kp_max_raw": cl0.get("kp_max")},
            "GFZ se consulta en el loop (Kp histórico) pero no tiene tabla propia: no hay reloj GFZ persistido. El Kp que usa Sentinel está en precursores.",
        ),
        _src(
            "schumann", "Schumann (Tomsk / vivo)",
            "tbl_schumann_vivo", sch_ts, sch_n,
            "TBL_PRECURSORES_COSMICOS.schumann_hz",
            {"hz_vivo": s0.get("schumann_hz"), "activity_vivo": s0.get("schumann_activity"), "hz_precursor": p0.get("schumann_hz"), "sch_term": sch_term},
            "Así entra: tbl_schumann_vivo. La FRECUENCIA no se mide desde el "
            "2026-10-09 --- de un conteo de píxeles no sale Hz, y la «fórmula» "
            "7,83+act×0,02 se retiró --- así que hz llega NULL y NULL se "
            "muestra. Lo que Fantasma usa de verdad es la ACTIVIDAD "
            "(término ≈ activity/100×1,5). 7,83 queda solo como valor nominal "
            "de la fundamental, no como lectura.",
        ),
        _src(
            "goes", "GOES X-ray (NOAA SWPC)",
            "tbl_xray_vivo",
            _scalar("SELECT MAX(timestamp_blk) FROM tbl_xray_vivo", default=None) if _table_exists("tbl_xray_vivo") else None,
            int(_scalar("SELECT COUNT(*) FROM tbl_xray_vivo", default=0) or 0) if _table_exists("tbl_xray_vivo") else 0,
            "tbl_xray_vivo.flux_max",
            {"flux_max": _scalar("SELECT MAX(flux_max) FROM tbl_xray_vivo WHERE banda='0.1-0.8nm' AND timestamp_blk >= datetime('now', '-24 hours')", default=None) if _table_exists("tbl_xray_vivo") else None,
             "flux_class": ("X" if (_scalar("SELECT MAX(flux_max) FROM tbl_xray_vivo WHERE banda='0.1-0.8nm' AND timestamp_blk >= datetime('now', '-24 hours')", default=0) or 0) >= 1e-4
                           else "M" if (_scalar("SELECT MAX(flux_max) FROM tbl_xray_vivo WHERE banda='0.1-0.8nm' AND timestamp_blk >= datetime('now', '-24 hours')", default=0) or 0) >= 1e-5
                           else "C" if (_scalar("SELECT MAX(flux_max) FROM tbl_xray_vivo WHERE banda='0.1-0.8nm' AND timestamp_blk >= datetime('now', '-24 hours')", default=0) or 0) >= 1e-6
                           else "none")},
            "Fulguraciones GOES persistidas por hora desde 2026-09-17. Desde el "
            "2026-10-18 alimentan a ALFA-2 (jupiter retirado): umbral físico NOAA "
            "--- M-class (≥1e-5 W/m²) WATCH, X-class (≥1e-4) ALERT.",
        ),
        _src(
            "lod", "LOD / cinemática terrestre",
            "view_astronomia_cinematica", astro_ts, astro_n,
            "TBL_PRECURSORES_COSMICOS.lod_ms",
            p0.get("lod_ms"),
            "LOD entra por astronomía (backcast) y se copia al precursor. Si el crudo para en 2025, no inventamos un reloj vivo.",
        ),
        _src(
            "copernicus", "Copernicus Sentinel-1/2 (Alfa-2)",
            "tbl_cobertura_satelital", cob_ts, cob_n,
            "tbl_cobertura_satelital.coverage_score",
            {"coverage_score": cob0.get("coverage_score"), "thermal_anomalies": cob0.get("thermal_anomalies"), "clear_passes": cob0.get("clear_passes"),
             "zones_with_anomalies": _rows("SELECT zona, thermal_anomalies, coverage_score, clear_passes, total_passes FROM tbl_cobertura_satelital WHERE timestamp_blk = (SELECT MAX(timestamp_blk) FROM tbl_cobertura_satelital) AND thermal_anomalies > 0 ORDER BY thermal_anomalies DESC") if cob_n else []},
            "Así entra la cobertura satelital; Alfa-2 usa coverage_score / anomalías térmicas por precedente de zona. ≥1 zona sin precedente → WATCH; ≥3 → ALERT.",
        ),
        # Una tarjeta por API, cada una de SU tabla (2026-12-22): antes las
        # dos compartían tbl_trends_vivo y la fila de Wikipedia tapaba la de
        # Trends del mismo día. La muestra sale de la vista por día.
        _src(
            "trends", "Atención solar — Google Trends (Delta)",
            "fact_atencion_trends",
            _scalar("SELECT MAX(fecha) FROM fact_atencion_trends", default=None) if _table_exists("fact_atencion_trends") else None,
            int(_scalar("SELECT COUNT(*) FROM fact_atencion_trends", default=0) or 0) if _table_exists("fact_atencion_trends") else 0,
            "view_atencion_diaria.trends",
            (_rows(
                "SELECT fecha, trends, wiki FROM view_atencion_diaria "
                "ORDER BY fecha DESC LIMIT 5"
            ) if _table_exists("view_atencion_diaria") else None),
            "Interés de búsqueda diario de Google Trends (escala 0–100, "
            "relativa a la ventana pedida). Es lo único que entra al rasgo "
            "`trends_mean` de DELTA: media de los 14 días previos.",
        ),
        _src(
            "wiki", "Atención solar — Wikipedia (referencia)",
            "fact_atencion_wiki",
            _scalar("SELECT MAX(fecha) FROM fact_atencion_wiki", default=None) if _table_exists("fact_atencion_wiki") else None,
            int(_scalar("SELECT COUNT(*) FROM fact_atencion_wiki", default=0) or 0) if _table_exists("fact_atencion_wiki") else 0,
            "view_atencion_diaria.wiki",
            None,
            "Vistas diarias de artículos de Wikipedia sobre clima espacial "
            "(cifras crudas, NO comparables con Trends). Se guardan aparte "
            "y no entran a ningún rasgo.",
        ),
        _src(
            "delta", "Delta / acoplamiento geo-financiero",
            "tbl_delta_cross", delta_ts, delta_n,
            "tbl_delta_cross.composite_score",
            delta_n,
            "Cross-coupling ya procesado. Psique BTC en view_psique_financiera (histórico).",
        ),
        _src(
            "btc", "BTC / psique financiera",
            "view_psique_financiera", psi_ts, psi_n,
            "tbl_delta_cross.sentiment_coupling",
            psi_n,
            "Precio/volatilidad crudos vs acoplamiento que usa Delta.",
        ),
    ]
    return _jsonable({
        "caption_in": "así entra de la API",
        "caption_out": "así lo usa Sentinel",
        "locf_cache_n": locf_n,
        "locf_items": locf_items,
        "salud": salud[0] if salud else None,
        "volcado": volcado[0] if volcado else None,
        "ciclo": c0 or None,
        "precursor": {"timestamp": p0.get("timestamp"), "fantasma": p0.get("fantasma"), "nivel_riesgo": p0.get("nivel_riesgo")} if p0 else None,
        "sources": sources,
    })


@app.get("/api/telemetry/history")
def telemetry_history(limit: int = Query(48, ge=1, le=168)) -> Dict[str, Any]:
    """Serie histórica de telemetría para gráficas: 48h por defecto."""
    if not _table_exists("TBL_PRECURSORES_COSMICOS"):
        return {"history": []}
    rows = _rows(
        "SELECT timestamp as ts, bz_nT as bz, viento_km_s as viento, kp, schumann_hz as schumann, "
        "fantasma, nivel_riesgo, schumann_activity as schumann_act "
        "FROM TBL_PRECURSORES_COSMICOS ORDER BY timestamp DESC LIMIT ?",
        (limit,),
    )
    # GOES X-ray
    goes_rows = []
    if _table_exists("tbl_xray_vivo"):
        goes_rows = _rows(
            "SELECT timestamp_blk as ts, flux_max, flux_avg, banda "
            "FROM tbl_xray_vivo WHERE banda='0.1-0.8nm' ORDER BY timestamp_blk DESC LIMIT ?",
            (limit,),
        )
    # Alfa-2 térmico
    alfa2_rows = []
    if _table_exists("tbl_cobertura_satelital"):
        alfa2_rows = _rows(
            "SELECT timestamp_blk as ts, SUM(thermal_anomalies) as zones_anom, "
            "AVG(coverage_score) as avg_coverage "
            "FROM tbl_cobertura_satelital "
            "WHERE timestamp_blk >= datetime((SELECT MAX(timestamp_blk) FROM tbl_cobertura_satelital), ?) "
            "GROUP BY timestamp_blk ORDER BY timestamp_blk DESC LIMIT ?",
            (f"-{limit} hours", limit),
        )
# Merge by timestamp: convert epoch (TBL_PRECURSORES_COSMICOS) to datetime string
    # to match tbl_xray_vivo/tbl_cobertura_satelital format "YYYY-MM-DD HH:00"
    goes_map = {r["ts"]: r for r in goes_rows}
    # Normalize Alfa-2 timestamps to "YYYY-MM-DD HH:00" format
    alfa2_map = {}
    for r in alfa2_rows:
        ts_raw = r["ts"]
        # Normalize "YYYY-MM-DD HH:MM:SS" or "YYYY-MM-DD HH:MM" to "YYYY-MM-DD HH:00"
        if " " in ts_raw:
            parts = ts_raw.split(" ")
            if len(parts) == 2:
                date_part, time_part = parts
                hour = time_part.split(":")[0]
                ts_norm = f"{date_part} {hour}:00"
            else:
                ts_norm = ts_raw
        else:
            ts_norm = ts_raw
        alfa2_map[ts_norm] = r
    history = []
    for r in rows:
        ts = r["ts"]
        # Convert epoch to "YYYY-MM-DD HH:00" format for matching
        try:
            ts_dt = datetime.fromtimestamp(float(ts), tz=timezone.utc)
            ts_str = ts_dt.strftime("%Y-%m-%d %H:00")
        except (TypeError, ValueError, OSError):
            ts_str = str(ts)
        goes = goes_map.get(ts_str)
        alfa2 = alfa2_map.get(ts_str)
        history.append({
            "ts": ts,
            "bz": r.get("bz"),
            "viento": r.get("viento"),
            "kp": r.get("kp"),
            "schumann": r.get("schumann"),
            "schumann_act": r.get("schumann_act"),
            "fantasma": r.get("fantasma"),
            "nivel_riesgo": r.get("nivel_riesgo"),
            "goes_flux_max": goes.get("flux_max") if goes else None,
            "goes_flux_avg": goes.get("flux_avg") if goes else None,
            "goes_flux_class": (
                "X" if goes and goes.get("flux_max", 0) >= 1e-4
                else "M" if goes and goes.get("flux_max", 0) >= 1e-5
                else "C" if goes and goes.get("flux_max", 0) >= 1e-6
                else "none"
            ) if goes else None,
            "alfa2_zones_anom": alfa2.get("zones_anom") if alfa2 else 0,
            "alfa2_avg_coverage": alfa2.get("avg_coverage") if alfa2 else None,
        })
    return _jsonable({"history": history})


@app.get("/api/unificado")
def unificado() -> Dict[str, Any]:
    ov = _overview_payload()
    nodos = _rows(
        "SELECT node_id, nombre, lat, lon, tipo, region FROM TBL_NODOS_TOPOLOGIA "
        "WHERE lower(nombre) LIKE '%tlaxcala%' OR node_id=0 OR node_id=11"
    )
    tlax = None
    for n in nodos:
        if "tlaxcala" in str(n.get("nombre") or "").lower() and str(n.get("tipo") or "") == "real":
            tlax = n
            break
    if tlax is None and nodos:
        tlax = nodos[0]
    cim_n = int(_scalar("SELECT COUNT(*) FROM tbl_cimatica_patrones", default=0) or 0)

    # ── Loki (rediseñado 2026-10-12): Resonancia del Ciclo Mayor ──────────
    # La resonancia se calcula con la MISMA función del runner (una sola
    # fuente de verdad), contra la misma tabla horaria medida.
    from sentinel_omega.infrastructure.pipeline.layer_runners import estado_resonancia
    from sentinel_omega.layers.geodynamic.loki.agent import LokiAgent

    def _exec_ro(sql: str, params: tuple = ()):
        return _repo._ro_execute(sql, params)

    resonancia = estado_resonancia(_exec_ro)
    loki_ultimo = None
    try:
        fila = _repo._ro_execute(
            "SELECT prediccion, confianza, timestamp, detalles_json FROM viva_real "
            "WHERE LOWER(bot_name)='loki' ORDER BY timestamp DESC LIMIT 1"
        ).fetchone()
    except Exception:
        fila = None
    if fila is not None:
        razon = None
        try:
            dets = json.loads(fila[3] or "{}")
            razon = dets.get("reasoning")
        except Exception:
            razon = None
        loki_ultimo = {
            "prediccion": fila[0],
            "confianza": fila[1],
            "timestamp": fila[2],
            "reasoning": razon,
        }
    loki_estado = {
        "identidad": "Resonancia del Ciclo Mayor (rotación de Carrington)",
        "rotacion_carrington_d": LokiAgent.ROTACION_CARRINGTON_D,
        "resonancia": resonancia,
        # Posteriores MEDIDOS (deploy/medir_loki_teoria.py, 1994-2025);
        # no son parámetros de diseño: cambiarlos exige volver a medir.
        "posterior": {
            "base": LokiAgent.P_BASE,
            "resonancia": LokiAgent.P_RESONANCIA,
            "colapso": LokiAgent.P_COLAPSO,
            "nota": "P(tormenta Kp>=5) medida 1994-2025; colapso con n=13 días: frágil",
        },
        "ultimo": loki_ultimo,
    }

    sch = ov.get("fantasma", {}).get("schumann_hz")
    return _jsonable(
        {
            "phi": PHI,
            # La frecuencia NO se mide desde el 2026-10-09; lo que existe es
            # la actividad. El campo se conserva por compatibilidad de los
            # consumidores, y delta sale solo con Hz real.
            "schumann_ref_hz": 7.83,
            "schumann_hz": sch,
            "schumann_delta": (float(sch) - 7.83) if sch is not None else None,
            "schumann_activity": ov.get("fantasma", {}).get("schumann_activity"),
            "loki": loki_estado,
            "fantasma": ov.get("fantasma"),
            "muro": ov.get("muro"),
            "ciclo": ov.get("ciclo"),
            "tlaxcala": {
                "spec_lat": TLAXCALA_LAT,
                "spec_lon": TLAXCALA_LON,
                "spec_note": "Nodo de observación Sentinel (spec 19.31 N, 98.23 W). En TBL_NODOS_TOPOLOGIA Tlaxcala es node_id=11; no hay fila id=0 y no se inventa.",
                "row": tlax,
            },
            "cimatica_total": cim_n,
            "engine_in_prod": False,
            "caption": (
                "Loki detecta la resonancia entre el sistema menor (tormentas "
                "geomagnéticas) y el ciclo mayor (rotación de Carrington, 27,275 d): "
                "ganancia 3,4× medida 1994-2025. φ queda como constante de la "
                "teoría, no como dato vivo."
            ),
        }
    )




@app.get("/api/cimatica/ahora")
def cimatica_ahora() -> Dict[str, Any]:
    """Current cymatic state. Uses historical lookup when helper module exists."""
    try:
        from sentinel_omega.core.firmas.biblioteca_cimatica import consultar, ensure_biblioteca
        lookup_available = True
    except Exception:
        consultar = None
        ensure_biblioteca = None
        lookup_available = False

    # C-B14: la conexión ro sale de `_repo._nueva_conexion()` (timeout 30 +
    # busy_timeout=30000 + query_only), no de un `sqlite3.connect` propio
    # (timeout=8). Se sigue cerrando en el `finally` de abajo.
    con = _repo._nueva_conexion()
    try:
        n_pat = con.execute("SELECT COUNT(*) FROM tbl_cimatica_patrones").fetchone()[0] if _table_exists("tbl_cimatica_patrones") else 0
        latest_pat = None
        if _table_exists("v_out_cimatica_ciclo"):
            latest_pat = con.execute(
                """SELECT patron_id, clave, ambito, id_nodo, event_class, frecuencia, primera_vez, ultima_vez, telemetria_json
                   FROM v_out_cimatica_ciclo"""
            ).fetchone()

        # `biblioteca_n` distingue AUSENTE de VACÍA. Antes ambos casos daban 0 y
        # el tablero pintaba «BIBLIOTECA 0» junto a «PATRONES 296.818», que se
        # lee como una biblioteca vaciada cuando en realidad la tabla nunca se
        # creó en esta DB. Regla dura 8: faltante = NULL, no un cero plausible.
        n_lib: Optional[int] = None
        by_ec = []
        if lookup_available and ensure_biblioteca is not None:
            try:
                ensure_biblioteca(con)
            except Exception:
                pass
        biblioteca_presente = _table_exists("tbl_cimatica_biblioteca")
        if biblioteca_presente:
            n_lib = int(con.execute("SELECT COUNT(*) FROM tbl_cimatica_biblioteca").fetchone()[0] or 0)
            by_ec = _rows(
                "SELECT event_class, COUNT(*) n, SUM(COALESCE(n_eventos,0)) eventos "
                "FROM tbl_cimatica_biblioteca GROUP BY 1 ORDER BY 3 DESC LIMIT 20"
            ) if n_lib else []

        # Intento de lookup live. La figura viva REAL es el último snapshot
        # cimático (clave + telemetría completa): el veredicto de beta1 NO
        # lleva figura — medido el 2026-10-25, sus detalles_json no tienen
        # clave_figura/figura/factores, y este bloque machacaba la clave
        # buena del patrón con vacío → el lookup daba 0 hits SIEMPRE.
        figura, factores, clave_fig = {}, {}, ""
        if latest_pat is not None:
            try:
                clave_fig = str(latest_pat["clave"] or "")
                figura = json.loads(str(latest_pat["telemetria_json"] or "{}"))
            except Exception:
                figura = {}
        if lookup_available:
            try:
                row = con.execute(
                    "SELECT detalles_json FROM TBL_JUEZ_AUDITORIA "
                    "WHERE bot_name='beta1' AND fase='viva' ORDER BY timestamp DESC LIMIT 1"
                ).fetchone()
                if row and row[0]:
                    det = json.loads(row[0])
                    # beta1 sólo manda si su veredicto TRAE figura; si no,
                    # el snapshot del patrón es la fuente.
                    if det.get("clave_figura"):
                        figura = det.get("figura") or figura
                        factores = det.get("factores") or {}
                        clave_fig = str(det["clave_figura"])
            except Exception:
                pass

        hit = {
            "similares": [],
            "n_hits": 0,
            "best_similarity": 0,
            "live_train": False,
            "lookup_available": lookup_available,
        }
        if lookup_available and consultar is not None and (figura or clave_fig):
            try:
                hit = consultar(con, figura, factores, clave_figura=clave_fig)
                hit["lookup_available"] = True
            except Exception as exc:
                hit = {
                    "similares": [],
                    "n_hits": 0,
                    "best_similarity": 0,
                    "live_train": False,
                    "lookup_available": True,
                    "reason": str(exc),
                }

        current_clave = clave_fig or (str(latest_pat["clave"]) if latest_pat else "")
        return _jsonable({
            "present": True,
            "live_train": False,
            "biblioteca_n": n_lib,
            "biblioteca_presente": biblioteca_presente,
            "patrones_n": n_pat,
            "current_figura": figura,
            "current_clave": current_clave,
            "latest_pattern": dict(latest_pat) if latest_pat else None,
            "library": hit,
            "by_event_class": by_ec,
            "caption": (
                "Live lookup of (figure + factors) against historical library. No live training."
                if lookup_available
                else "biblioteca_cimatica module unavailable: showing live pattern counts only."
            ),
        })
    finally:
        con.close()


_STATIC_DIR = Path(__file__).resolve().parent / "static"



@app.get("/api/heatmaps")
def heatmaps() -> Dict[str, Any]:
    """Padre+Juez heatmaps from real tables. Empty cells stay empty — no invented metrics."""
    # --- models × models: daily asertividad co-presence (last 30d viva) ---
    models = {"present": False, "bots": [], "matrix": [], "caption": "", "source": "TBL_JUEZ_AUDITORIA"}
    if _table_exists("TBL_JUEZ_AUDITORIA"):
        daily = _rows(
            """SELECT bot_name,
                      date(timestamp, 'unixepoch') AS dia,
                      SUM(CASE WHEN resultado='ACIERTO' THEN 1 ELSE 0 END) * 1.0
                        / NULLIF(SUM(CASE WHEN resultado IN ('ACIERTO','FALLO','FALSO_POSITIVO') THEN 1 ELSE 0 END), 0)
                        AS rate
               FROM TBL_JUEZ_AUDITORIA
               WHERE fase='viva'
                 AND resultado IN ('ACIERTO','FALLO','FALSO_POSITIVO')
                 AND timestamp >= strftime('%s','now','-30 days')
               GROUP BY bot_name, dia"""
        )
        by_bot: Dict[str, Dict[str, float]] = {}
        for r in daily:
            b = str(r.get("bot_name") or "")
            if not b or r.get("rate") is None:
                continue
            by_bot.setdefault(b, {})[str(r["dia"])] = float(r["rate"])
        bots = sorted(by_bot.keys())
        # Retirados fuera de las superficies activas (BOTS_RETIRADOS, ver
        # arriba): jupiter se retiró 2026-10-18 pero su historia sigue en
        # TBL_JUEZ_AUDITORIA, así que sin este filtro reaparece aquí.
        bots = [b for b in bots if b.lower() not in BOTS_RETIRADOS]
        matrix = []
        for a in bots:
            row = []
            days_a = by_bot[a]
            for b in bots:
                if a == b:
                    vals = list(days_a.values())
                    row.append(round(sum(vals) / len(vals), 4) if vals else None)
                    continue
                days_b = by_bot[b]
                common = [days_a[d] for d in days_a if d in days_b]
                common_b = [days_b[d] for d in days_a if d in days_b]
                if len(common) < 3:
                    row.append(None)
                    continue
                # Pearson-lite on shared days
                n = len(common)
                ma = sum(common) / n
                mb = sum(common_b) / n
                num = sum((x - ma) * (y - mb) for x, y in zip(common, common_b))
                da = sum((x - ma) ** 2 for x in common) ** 0.5
                db = sum((y - mb) ** 2 for y in common_b) ** 0.5
                row.append(round(num / (da * db), 4) if da and db else None)
            matrix.append(row)
        models = {
            "present": bool(bots),
            "bots": bots,
            "matrix": matrix,
            "caption": "Correlación de asertividad diaria entre bots (Juez viva, 30 días). Diagonal = media propia. Celdas vacías = <3 días en común.",
            "source": "TBL_JUEZ_AUDITORIA",
        }

    # --- telemetry × telemetry via tbl_patrones_correlacion (feature×event ratios) ---
    telemetry = {"present": False, "features": [], "events": [], "matrix": [], "caption": "", "source": "tbl_patrones_correlacion"}
    if _table_exists("tbl_patrones_correlacion"):
        items = _rows(
            "SELECT event_class, feature, ratio, n_firmas FROM tbl_patrones_correlacion ORDER BY feature, event_class"
        )
        features = sorted({str(r["feature"]) for r in items})
        events = sorted({str(r["event_class"]) for r in items})
        lookup = {(str(r["feature"]), str(r["event_class"])): r.get("ratio") for r in items}
        matrix = [[lookup.get((f, e)) for e in events] for f in features]
        telemetry = {
            "present": bool(items),
            "features": features,
            "events": events,
            "matrix": matrix,
            "caption": "Ratio media(feature|clase) / media global. >1 = elevado antes de esa clase. Fuente tbl_patrones_correlacion.",
            "source": "tbl_patrones_correlacion",
            "n": len(items),
        }

    # --- climatic factors: lag features matching kp/schumann/atmosphere + ciclo KPIs ---
    climatic = {"present": False, "items": [], "caption": "", "source": "tbl_factores_lag + TBL_CICLOS"}
    lag_items = []
    if _table_exists("tbl_factores_lag"):
        lag_items = _rows(
            "SELECT feature, media_rapidas, media_lentas, diferencia_norm, updated_at "
            "FROM tbl_factores_lag ORDER BY ABS(diferencia_norm) DESC"
        )
    keys = ("kp", "schumann", "bz", "wind", "viento", "atm", "press", "temp", "humid", "omni", "dst")
    clim_rows = [
        r for r in lag_items
        if any(k in str(r.get("feature") or "").lower() for k in keys)
    ]
    ciclo_clim = []
    if _table_exists("TBL_CICLOS"):
        # recent fantasma vs muro / precursors — real columns only
        ciclo_clim = _rows(
            """SELECT timestamp, fantasma, nivel_riesgo, muro_walls_active, precursors_count
               FROM TBL_CICLOS ORDER BY timestamp DESC LIMIT 40"""
        )
    climatic = {
        "present": bool(clim_rows or ciclo_clim),
        "lag_climatic": clim_rows,
        "lag_all_n": len(lag_items),
        "ciclos_recent": ciclo_clim,
        "caption": (
            "Factores climáticos/espaciales desde tbl_factores_lag (kp/schumann/bz/viento/atm…) "
            "y últimos ciclos (fantasma/muro). Si lag_climatic está vacío, no hay features con esos nombres."
        ),
        "source": "tbl_factores_lag + TBL_CICLOS",
    }

    # padre/omega correlaciones (may be empty)
    padre_corr = []
    omega_corr = []
    if _table_exists("tbl_correlaciones_padre"):
        padre_corr = _rows(
            "SELECT patron, event_class, n, fuerza FROM tbl_correlaciones_padre ORDER BY fuerza DESC LIMIT 40"
        )
    if _table_exists("tbl_correlaciones_omega"):
        omega_corr = _rows(
            "SELECT patron, event_class, n, fuerza FROM tbl_correlaciones_omega ORDER BY fuerza DESC LIMIT 40"
        )

    return _jsonable(
        {
            "models_x_models": models,
            "telemetry_x_events": telemetry,
            "climatic": climatic,
            "padre_corr": {"present": bool(padre_corr), "items": padre_corr, "source": "tbl_correlaciones_padre"},
            "omega_corr": {"present": bool(omega_corr), "items": omega_corr, "source": "tbl_correlaciones_omega"},
        }
    )




@app.get("/api/consenso")
def consenso(limit: int = Query(50, ge=1, le=500)) -> Dict[str, Any]:
    """Consensus state: recent cycles + bot weights + latest layer signals."""
    if not _table_exists("TBL_CICLOS"):
        return {"present": False, "cycles": [], "bots": [], "latest": None}

    cycles = _rows("""SELECT id, timestamp, geo_signal, geo_confidence, geo_consensus,
                          fantasma, nivel_riesgo, precursors_count, precursor_types,
                          muro_walls_active, muro_breach, alerts_dispatched
                   FROM TBL_CICLOS ORDER BY timestamp DESC LIMIT ?""", (limit,))

    bots = _rows("SELECT bot_name, peso, aciertos, fallos, updated_at FROM view_pesos_bots ORDER BY bot_name")
    # Retirados fuera de las superficies activas (BOTS_RETIRADOS, ver arriba).
    bots = [r for r in bots if str(r.get("bot_name") or "").lower() not in BOTS_RETIRADOS]

    # La asertividad viva de cada bot viene de la capa ETL (2026-12-22): era
    # aciertos/(aciertos+fallos) de TBL_PESOS_BOTS —contadores del
    # aprendizaje, no veredictos vivos, y sin las falsas alarmas—. Va con la
    # del bot mudo y la ganancia al lado; `n` son sus ventanas juzgadas.
    vara = {str(v.get("bot_name")): v for v in _rows(
        "SELECT bot_name, ventanas, asertividad, asertividad_muda, ganancia "
        "FROM v_out_vara_viva WHERE alcance = 'bot'")} if _table_exists("v_out_vara_viva") else {}
    enriched_bots = []
    for r in bots:
        v = vara.get(str(r.get("bot_name")), {})
        enriched_bots.append({**r, 'asertividad_viva': v.get("asertividad"),
                              'asertividad_muda': v.get("asertividad_muda"),
                              'ganancia_real': v.get("ganancia"),
                              'n': v.get("ventanas")})

    latest = cycles[0] if cycles else None

    return _jsonable({
        'present': True,
        'cycles': cycles,
        'bots': enriched_bots,
        'latest': latest,
        'source': 'TBL_CICLOS + TBL_PESOS_BOTS',
        'caption': 'Consenso jerárquico: ciclos recientes + pesos de credibilidad por bot.'
    })


@app.get("/api/telegram/status")
def telegram_status() -> Dict[str, Any]:
    """Telegram bot configuration and connectivity status."""
    import os
    token = os.environ.get('TELEGRAM_BOT_TOKEN', '').strip()
    chat_id = os.environ.get('TELEGRAM_CHAT_ID', '').strip()
    webapp_url = os.environ.get('TELEGRAM_WEBAPP_URL', '').strip()

    configured = bool(token and chat_id and 'TU_TOKEN' not in token and not token.startswith('REPLACE'))

    return _jsonable({
        'configured': configured,
        'has_token': bool(token),
        'has_chat_id': bool(chat_id),
        'has_webapp_url': bool(webapp_url),
        'webapp_url': webapp_url if webapp_url else None,
        'dry_run': os.environ.get('SENTINEL_DRY_RUN', '').lower() in ('1', 'true', 'yes'),
        'cooldown_s': int(os.environ.get('TELEGRAM_COOLDOWN_S', '1800')),
        'heartbeat_s': int(os.environ.get('TELEGRAM_HEARTBEAT_S', '14400')),
    })


# H-API-AUTH 2026-11-13: este endpoint enviaba un mensaje de Telegram
# a cualquiera que hiciera POST, sin autenticación (la API no tiene auth
# en ningún endpoint; este es el único que ESCRIBE hacia afuera, por
# eso es el único que se protege aquí — el resto son GET de solo
# lectura). Protección con token por header, fail-closed: sin
# SENTINEL_API_TOKEN configurado en el entorno del servicio, el
# endpoint responde 503; con token configurado, exige el header
# X-Sentinel-Token igual al valor del entorno (comparación en tiempo
# constante). El valor lo pone ELÁN en el entorno del servicio; NUNCA
# va en el código ni en el repo. Hasta que lo configure, el endpoint
# queda cerrado (503) y ningún llamador interno se rompe: no existe
# llamador interno de /api/telegram/test en el repo. Grupo FINAL del
# orden (dashboard al final).
def _require_api_token(request: Request) -> None:
    esperado = os.environ.get("SENTINEL_API_TOKEN", "").strip()
    if not esperado:
        raise HTTPException(
            status_code=503,
            detail="SENTINEL_API_TOKEN no configurado en el servicio",
        )
    recibido = request.headers.get("x-sentinel-token", "")
    if not hmac.compare_digest(recibido, esperado):
        raise HTTPException(status_code=401, detail="token inválido")


@app.post("/api/telegram/test")
def telegram_test(request: Request, payload: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
    """Send a test Telegram message (protegido: ver _require_api_token)."""
    _require_api_token(request)
    from sentinel_omega.infrastructure.api.telegram import send_alert

    message = payload.get('message', '🧪 Test desde Sentinel Omega Dashboard')
    ok = send_alert(message)

    return _jsonable({
        'sent': ok,
        'message': message,
    })



@app.get("/mini", response_class=HTMLResponse)
@app.get("/mini.html", response_class=HTMLResponse)
def mini_app():
    """Telegram Mini App — Estado. Requires HTTPS public URL (TELEGRAM_WEBAPP_URL)."""
    page = _STATIC_DIR / "mini.html"
    if not page.exists():
        return HTMLResponse("<h1>mini.html missing</h1>", status_code=404)
    return FileResponse(page, media_type="text/html; charset=utf-8")



# === 6-tab dashboard API extensions (RO, capped) ===

@app.get("/api/schumann_vivo")
def schumann_vivo(limit: int = Query(120, ge=1, le=500)) -> Dict[str, Any]:
    """Serie Schumann vivo desde tbl_schumann_vivo."""
    if not _table_exists("tbl_schumann_vivo"):
        return {"present": False, "items": [], "latest": None, "source": "tbl_schumann_vivo", "caption": "Tabla ausente en esta DB."}
    items = _rows(
        "SELECT timestamp_blk, schumann_hz, schumann_activity, creada_at "
        "FROM tbl_schumann_vivo ORDER BY timestamp_blk DESC LIMIT ?",
        (limit,),
    )
    return _jsonable({
        "present": bool(items),
        "items": items,
        "latest": items[0] if items else None,
        "n": len(items),
        "source": "tbl_schumann_vivo",
        "caption": "Hz y actividad WPC vivos. Limite capped. Solo lectura.",
    })


@app.get("/api/delta")
def delta_family(limit: int = Query(80, ge=1, le=400)) -> Dict[str, Any]:
    """Delta cross + psique financiera para Familias/Delta."""
    delta_items = []
    psi_items = []
    sources = []
    if _table_exists("tbl_delta_cross"):
        delta_items = _rows(
            "SELECT timestamp_blk, cross_coupling, geomagnetic_coupling, schumann_coupling, "
            "sentiment_coupling, composite_score, regime_label, confidence, data_completeness, "
            "geo_kp_max_3d, geo_storm_active, geo_schumann_deviation "
            "FROM tbl_delta_cross ORDER BY timestamp_blk DESC LIMIT ?",
            (limit,),
        )
        sources.append("tbl_delta_cross")
    if _table_exists("view_psique_financiera"):
        psi_items = _rows(
            "SELECT timestamp_blk, btc_precio_usd, volatilidad_24h, vix, fear_greed, "
            "yield_spread, btc_dominance, fetch_flags "
            "FROM view_psique_financiera ORDER BY timestamp_blk DESC LIMIT ?",
            (limit,),
        )
        sources.append("view_psique_financiera")
    return _jsonable({
        "present": bool(delta_items or psi_items),
        "delta": delta_items,
        "psique": psi_items,
        "latest_delta": delta_items[0] if delta_items else None,
        "latest_psique": psi_items[0] if psi_items else None,
        "source": " + ".join(sources) if sources else "none",
        "caption": "Cross-coupling + VIX/Fear&Greed/BTC. No es consejo financiero.",
    })


@app.get("/api/clima_espacial")
def clima_espacial(limit: int = Query(80, ge=1, le=400)) -> Dict[str, Any]:
    """Muestras Bz/Kp/viento para Alfa."""
    if not _table_exists("view_clima_espacial"):
        return {"present": False, "items": [], "latest": None, "source": "view_clima_espacial", "caption": "Tabla ausente."}
    items = _rows(
        "SELECT timestamp_blk, bz_promedio, bz_derivada, bz_min, bz_max, "
        "viento_solar_avg, viento_solar_max, kp_max, kp_promedio, proton_flux_10mev "
        "FROM view_clima_espacial ORDER BY timestamp_blk DESC LIMIT ?",
        (limit,),
    )
    return _jsonable({
        "present": bool(items),
        "items": items,
        "latest": items[0] if items else None,
        "n": len(items),
        "source": "view_clima_espacial",
        "caption": "OMNI-ish Bz/Kp/viento/protones. Solo lectura.",
    })



def _leer_snapshot_miniapp() -> Dict[str, Any]:
    """Lee el snapshot que el launcher refresca cada ciclo (miniapp_estado.json).

    Una sola lectura, compartida por /api/estado-vivo y
    /api/estado-sistema-unificado (llamada directa, sin TestClient).
    """
    import time as _t
    ruta = Path("/home/deamon/Sentinel_Omega/estado/miniapp_estado.json")
    if not ruta.is_file():
        return {"ok": False, "error": "snapshot ausente (launcher sin correr)",
                "edad_s": None}
    try:
        data = json.loads(ruta.read_text(encoding="utf-8"))
    except Exception as e:
        return {"ok": False, "error": f"snapshot ilegible: {e}",
                "edad_s": None}
    data["ok"] = True
    try:
        data["edad_s"] = round(_t.time() - float(data.get("ts", 0)), 0)
    except (TypeError, ValueError):
        data["edad_s"] = None
    return data


@app.get("/api/estado-vivo")
def estado_vivo() -> Dict[str, Any]:
    """El snapshot unificado del launcher (fresco ≤5 min) — UNA llamada.

    Reestructuración del tablero (2026-10-20, libros de KPIs/UX): las
    señales vivas con countdown, la auditoría con ganancia, la serie de
    fantasma, cimática y sismos viajan JUNTAS en el JSON que el launcher
    refresca cada ciclo con el código del paquete (core/nodos,
    baseline) — el tablero pasa de 9 polls a 1 por esta parte. La edad
    se sirve explícita: frescura visible, no disfrazada (regla 7/8).
    """
    return _leer_snapshot_miniapp()


@app.get("/api/health/apis")
def _health_apis() -> Dict[str, Any]:
    """Estado de las fuentes: LOCF cache + tablas vivas.

    Implementación compartida por /api/health/apis y
    /api/estado-sistema-unificado (llamada directa, sin TestClient).

    Reglas que este endpoint aprendió a golpes:

    - `tbl_locf_cache.updated_at` es REAL (epoch), no TEXT. El `strptime` que
      había aquí lanzaba TypeError para las CINCO fuentes y un `except: pass`
      se las tragaba: el strip del dashboard mostraba solo `usgs` y `beta1`
      (las dos ramas que no pasan por el cache) y nadie veía que faltaban
      alfa1/alfa2/beta2/delta. Regla dura 10: un descarte silencioso esconde
      el fallo indefinidamente. Ahora `_edad_horas` acepta ambos tipos y lo
      que no se pueda leer sale como `DESCONOCIDO`, nunca omitido.
    - Frescura no es lo mismo que validez. Tomsk sirvió una imagen estática
      durante días: el registro se reescribía cada hora (parecía LIVE) con el
      MISMO valor. Por eso beta1 se marca `CONGELADO` cuando la serie no
      cambia en toda la ventana. Ver CHANGELOG 2026-09-27 (Schumann WPC).
    """
    import time
    from datetime import datetime, timezone

    health: Dict[str, Any] = {}
    now = time.time()

    def _edad_horas(valor: Any) -> Optional[float]:
        """Epoch REAL o texto 'YYYY-MM-DD HH:MM:SS' / 'YYYY-MM-DD HH:MM' → horas de antigüedad."""
        if valor is None:
            return None
        if isinstance(valor, (int, float)):
            return (now - float(valor)) / 3600.0
        s = str(valor).strip()
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
            try:
                dt = datetime.strptime(s, fmt).replace(tzinfo=timezone.utc)
                return (now - dt.timestamp()) / 3600.0
            except (TypeError, ValueError):
                continue
        return None

    # --- LOCF cache: alfa1/alfa2/beta1/beta2/delta ---
    if _table_exists("tbl_locf_cache"):
        for r in _rows("SELECT source_key, updated_at FROM tbl_locf_cache"):
            clave = str(r["source_key"])
            edad = _edad_horas(r["updated_at"])
            if edad is None:
                # Explícito, no omitido: que se vea que no se pudo leer.
                health[clave] = {
                    "status": "DESCONOCIDO",
                    "age_h": None,
                    "nota": f"updated_at ilegible (tipo {type(r['updated_at']).__name__})",
                }
                continue
            health[clave] = {
                "status": "STALE" if edad > 24 else "LOCF_ACTIVE",
                "age_h": round(edad, 1),
                "last_data_ts": now - edad * 3600.0,
            }

    # --- USGS directo ---
    if _table_exists("TBL_HISTORICO_SISMICO"):
        usgs_ts = _scalar("SELECT MAX(timestamp) FROM TBL_HISTORICO_SISMICO")
        edad = _edad_horas(usgs_ts)
        if edad is not None:
            health["usgs"] = {
                "status": "LIVE" if edad < 24 else "STALE",
                "age_h": round(edad, 1),
                "last_data_ts": usgs_ts,
            }

    # --- Schumann: CORTE DIARIO (2026-10-26) ---
    # El fetch por ciclo se retiró (288 descargas/día de un valor que Tomsk
    # reescribe igual cada hora, 212 fallos medidos). La fuente ahora es
    # view_schumann_diario (antes tbl_schumann_diario): 1 corte/día → LIVE si el corte es de hoy
    # (≤30 h por el margen de reintento), CONGELADO si varios días repiten
    # el MISMO valor (la fuente pegada), STALE si no hay corte reciente.
    # Tabla diaria VACÍA (Tomsk caído todo el día, corte aún sin éxito):
    # cae a la serie viva histórica — el chip no desaparece.
    _sch_diario = (
        _rows(
            "SELECT fecha, actividad, tomado_en FROM view_schumann_diario "
            "ORDER BY fecha DESC LIMIT 5"
        )
        if _table_exists("view_schumann_diario")
        else []
    )
    if _sch_diario:
        sch = _sch_diario
        edad = _edad_horas(sch[0]["tomado_en"])
        distintos_act = len({
            r["actividad"] for r in sch if r["actividad"] is not None
        })
        congelado = len(sch) >= 3 and distintos_act <= 1
        if congelado:
            estado, nota = "CONGELADO", (
                f"{len(sch)} cortes diarios con un solo valor "
                f"({sch[0]['actividad']}). La fuente sirve lo mismo "
                "cada día: se refresca pero no mide."
            )
        elif edad is None:
            estado, nota = "DESCONOCIDO", "tomado_en ilegible"
        elif edad <= 30:
            estado, nota = "LIVE", "corte diario (una descarga/día)"
        else:
            estado, nota = "STALE", f"último corte: {sch[0]['fecha']}"
        health["beta1"] = {
            "status": estado,
            "age_h": round(edad, 1) if edad is not None else None,
            "valores_distintos": distintos_act,
            "cadencia": "diaria",
            "nota": nota,
            "last_data_ts": sch[0]["tomado_en"],
        }
    elif _table_exists("tbl_schumann_vivo"):
        sch = _rows(
            "SELECT schumann_hz, schumann_activity, creada_at "
            "FROM tbl_schumann_vivo ORDER BY timestamp_blk DESC LIMIT 48"
        )
        if sch:
            edad = _edad_horas(sch[0]["creada_at"])
            distintos_hz = len({r["schumann_hz"] for r in sch if r["schumann_hz"] is not None})
            distintos_act = len({r["schumann_activity"] for r in sch if r["schumann_activity"] is not None})
            congelado = len(sch) >= 3 and distintos_hz <= 1 and distintos_act <= 1
            if congelado:
                estado = "CONGELADO"
                nota = (
                    f"{len(sch)} lecturas con un solo valor "
                    f"({sch[0]['schumann_hz']} Hz / {sch[0]['schumann_activity']}). "
                    "La fuente reescribe el mismo dato: se refresca pero no mide."
                )
            elif edad is None:
                estado, nota = "DESCONOCIDO", "creada_at ilegible"
            elif edad < 6:
                estado, nota = "LIVE", None
            else:
                estado, nota = "STALE", None
            health["beta1"] = {
                "status": estado,
                "age_h": round(edad, 1) if edad is not None else None,
                "valores_distintos": distintos_hz,
                "muestras": len(sch),
                **({"nota": nota} if nota else {}),
            }

    # --- GOES X-ray (Alfa-2 solar) ---
    if _table_exists("tbl_xray_vivo"):
        xray = _rows(
            "SELECT flux_max, flux_avg, timestamp_blk "
            "FROM tbl_xray_vivo WHERE banda='0.1-0.8nm' ORDER BY timestamp_blk DESC LIMIT 24"
        )
        if xray:
            edad = _edad_horas(xray[0]["timestamp_blk"])
            max_flux = max((r["flux_max"] or 0) for r in xray)
            if max_flux >= 1e-4:
                flare_class = "X"
            elif max_flux >= 1e-5:
                flare_class = "M"
            elif max_flux >= 1e-6:
                flare_class = "C"
            else:
                flare_class = "none"
            if edad is not None and edad < 6:
                estado = "LIVE"
            elif edad is not None and edad < 24:
                estado = "STALE"
            else:
                estado = "DESCONOCIDO"
            health["goes"] = {
                "status": estado,
                "age_h": round(edad, 1) if edad is not None else None,
                "flare_class_24h": flare_class,
                "flux_max_24h": max_flux,
                "muestras": len(xray),
            }

    # --- Copernicus Sentinel (Alfa-2 térmico) ---
    if _table_exists("tbl_cobertura_satelital"):
        cob = _rows(
            "SELECT zona, thermal_anomalies, coverage_score, timestamp_blk "
            "FROM tbl_cobertura_satelital "
            "WHERE timestamp_blk = (SELECT MAX(timestamp_blk) FROM tbl_cobertura_satelital)"
        )
        if cob:
            total_zones = len(cob)
            zones_anom = sum(1 for r in cob if r["thermal_anomalies"] and r["thermal_anomalies"] > 0)
            max_anom = max((r["thermal_anomalies"] or 0) for r in cob)
            edad = _edad_horas(cob[0]["timestamp_blk"])
            if max_anom >= 3:
                estado = "ALERT"
            elif zones_anom > 0:
                estado = "WATCH"
            else:
                estado = "NEUTRAL"
            if edad is not None and edad < 24:
                estado = estado + "_LIVE"
            elif edad is not None:
                estado = estado + "_STALE"
            else:
                estado = "DESCONOCIDO"
            health["copernicus"] = {
                "status": estado,
                "age_h": round(edad, 1) if edad is not None else None,
                "zones_total": total_zones,
                "zones_with_anomalies": zones_anom,
                "max_anomalies": max_anom,
                "muestras": total_zones,
            }

    return _jsonable(health)


@app.get("/api/health/apis")
def api_health() -> Dict[str, Any]:
    """Estado de las fuentes: LOCF cache + tablas vivas (vía _health_apis)."""
    return _health_apis()


@app.get("/api/estado-sistema-unificado")
def estado_sistema_unificado() -> Dict[str, Any]:
    """Estado unificado del sistema: agrega salud general, APIs, overview
    y snapshot vivo en una sola respuesta.

    Estados por fuente:
      - ok: LIVE / LOCF_ACTIVE / saludable
      - stale: STALE / datos con rezago > umbral
      - congelado: CONGELADO (refresca pero no mide)
      - desconocido: DESCONOCIDO / sin lectura válida
      - degradado: error de lectura o DB inaccesible
    """
    import time as _t

    now = _t.time()

    # ── Salud general ────────────────────────────────────────────────
    salud = {}
    try:
        salud = _rows(
            "SELECT ts, version, fantasma, viva, aciertos, fallos, pendientes, creada_at "
            "FROM tbl_salud_sistema ORDER BY ts DESC LIMIT 1"
        )
    except Exception:
        salud = []

    # ── Salud de APIs ────────────────────────────────────────────────
    # Llamada directa a la implementación (sin TestClient: el handler
    # anterior instanciaba 3 clientes HTTP contra sí mismo).
    try:
        apis = _health_apis()
    except Exception:
        apis = {}

    # ── Overview ─────────────────────────────────────────────────────
    # _overview_payload() ya existía: /api/overview es solo su envoltorio.
    try:
        ov = _jsonable(_overview_payload())
    except Exception:
        ov = {}

    # ── Estado vivo ──────────────────────────────────────────────────
    try:
        ev = _leer_snapshot_miniapp()
    except Exception:
        ev = {}

    # ── Estado global agregado ───────────────────────────────────────
    fuentes_congeladas = 0
    fuentes_stale = 0
    fuentes_desconocidas = 0
    fuentes_ok = 0
    fuentes_desconocidas_lista: list = []

    for _k, _v in apis.items():
        if not isinstance(_v, dict):
            continue
        _st = str(_v.get("status", "")).upper()
        if _st == "CONGELADO":
            fuentes_congeladas += 1
        elif _st == "STALE":
            fuentes_stale += 1
        elif _st in ("DESCONOCIDO", ""):
            fuentes_desconocidas += 1
            fuentes_desconocidas_lista.append(_k)
        else:
            fuentes_ok += 1

    salud_snapshot = salud[0] if salud else {}
    # `fantasma` viene del snapshot de salud (tbl_salud_sistema, cadencia
    # 6 h): es el valor AGREGADO del corte, no el último precursor. Para el
    # valor fresco se prefiere `overview` / `estado-vivo` (incluidos abajo
    # tal cual en la respuesta).
    fantasma_val = (
        salud_snapshot.get("fantasma")
        or (ov.get("fantasma", {}) or {}).get("value")
        or None
    )
    # N-1 (2026-11-10): `nivel_riesgo` NUNCA sale de `viva` — `viva` es la
    # asertividad (float 0–1) de tbl_salud_sistema, no un nivel. El nivel
    # viene del precursor fresco (overview) o, en su defecto, del ciclo del
    # snapshot vivo; si no hay ninguno, None (no un float disfrazado).
    nivel_riesgo = (
        (ov.get("fantasma", {}) or {}).get("nivel_riesgo")
        or (ev.get("ciclo", {}) or {}).get("nivel_riesgo")
        or None
    )

    estado_global = "ok"
    if fuentes_desconocidas > 0 or fuentes_congeladas > 0:
        estado_global = "congelado"
    elif fuentes_stale > 0:
        estado_global = "stale"
    elif fuentes_ok == 0 and (fuentes_congeladas + fuentes_stale + fuentes_desconocidas) > 0:
        estado_global = "degradado"

    edad_s = None
    if ev.get("edad_s") is not None:
        edad_s = ev["edad_s"]
    elif salud_snapshot.get("ts"):
        try:
            edad_s = round(now - float(salud_snapshot["ts"]), 0)
        except (TypeError, ValueError):
            edad_s = None

    return _jsonable({
        "ok": estado_global == "ok",
        "estado": estado_global,
        "edad_s": edad_s,
        "fantasma": fantasma_val,
        "nivel_riesgo": nivel_riesgo,
        # La asertividad viva (float 0–1) se sirve aparte: antes ocupaba
        # `nivel_riesgo` por el `or` de arriba (N-1).
        "asertividad_viva": salud_snapshot.get("viva"),
        "fuentes": {
            "ok": fuentes_ok,
            "stale": fuentes_stale,
            "congelado": fuentes_congeladas,
            "desconocido": fuentes_desconocidas,
            "desconocidas_lista": fuentes_desconocidas_lista,
        },
        "salud": salud_snapshot,
        "apis": apis,
        "overview": ov,
        "estado_vivo": ev,
        "ts": now,
    })


@app.get("/api/reportes/export")
def reportes_export(
    formato: str = Query("json", pattern="^(json|csv)$"),
    nombre: Optional[str] = Query(None),
) -> Dict[str, Any]:
    """Exporta veredictos del Juez en JSON o CSV para análisis externo.

    Fuente: TBL_JUEZ_AUDITORIA (fase viva, en_vivo=1).
    """
    if not _table_exists("TBL_JUEZ_AUDITORIA"):
        return {"present": False, "formato": formato, "rows": [], "csv": ""}

    where = "WHERE fase='viva' AND COALESCE(en_vivo, 1) = 1 AND resultado IN ('ACIERTO','FALLO','FALSO_POSITIVO')"
    params: list = []
    if nombre:
        where += " AND lower(bot_name) = lower(?)"
        params.append(nombre)

    rows = _rows(
        f"""SELECT id, timestamp, bot_name, prediccion, confianza, verdad, resultado,
                  fase, severidad, resuelto_at
           FROM TBL_JUEZ_AUDITORIA {where}
           ORDER BY COALESCE(resuelto_at, created_at) DESC LIMIT 5000""",
        tuple(params),
    )

    csv_lines = [
        "id,timestamp,bot_name,prediccion,confianza,verdad,resultado,fase,severidad,resuelto_at"
    ]
    for r in rows:
        csv_lines.append(
            ",".join(
                str(r.get(c, "") or "").replace('"', '""') for c in [
                    "id", "timestamp", "bot_name", "prediccion", "confianza",
                    "verdad", "resultado", "fase", "severidad", "resuelto_at",
                ]
            )
        )
    csv_text = "\n".join(csv_lines)

    return _jsonable({
        "present": bool(rows),
        "formato": formato,
        "total": len(rows),
        "rows": rows,
        "csv": csv_text if formato == "csv" else None,
        "caption": "Veredictos fase viva del Juez (en_vivo=1). Export: 5000 filas máx.",
    })


@app.exception_handler(Exception)
async def _unhandled(request, exc):  # type: ignore[no-untyped-def]
    return JSONResponse(
        status_code=500,
        content={"error": str(exc), "path": str(request.url.path)},
    )
