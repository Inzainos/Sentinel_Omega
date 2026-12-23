"""
Sentinel Omega — Data Repository

CRUD operations for all tables. Thread-safe via per-call connections.
All timestamps are Unix epoch floats (time.time()).
"""

import json
import logging
import math
import sqlite3
import threading
import time
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from sentinel_omega.infrastructure.database.schema import get_connection

logger = logging.getLogger(__name__)


# ── Transacción por ciclo (Turno 2, 2026-11-10) ──────────────────────
# Antes: cada método de escritura hacía su propio commit() (~13 por
# ciclo, uno por insert + los LOCF). Ahora los métodos solo commitean
# fuera de un bloque defer_commit(); dentro del bloque, UN solo commit
# al final del ciclo. El estado es thread-local a nivel de MÓDULO (no
# de instancia) porque el ciclo escribe con DOS instancias en DOS
# hilos: el pipeline (worker "cycle-worker": LOCF + _persistir_operativa)
# y el launcher (hilo principal: _log_cycle_summary). Cada hilo tiene
# sus propias conexiones (threading.local), así que el ciclo hace
# exactamente 1 commit por hilo (2 en total), no 1 literal: un solo
# commit para los dos hilos exigiría compartir una conexión entre hilos
# y rompería check_same_thread.
_TX = threading.local()


def _defer_depth() -> int:
    return getattr(_TX, "depth", 0)


def _registrar_conn(conn: sqlite3.Connection) -> None:
    conns = getattr(_TX, "conns", None)
    if conns is None:
        conns = set()
        _TX.conns = conns
    conns.add(conn)


def _finito_o_none(x: Any) -> Optional[float]:
    """float finito o None: NaN/+-inf nunca se persisten (T-2, 2026-11-10)."""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _sin_nan(o: Any) -> Any:
    """NaN/+-inf -> None, recursivo (listas/dicts/tuplas)."""
    if isinstance(o, float):
        return o if math.isfinite(o) else None
    if isinstance(o, dict):
        return {k: _sin_nan(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_sin_nan(v) for v in o]
    return o


class SentinelRepository:

    def __init__(self, db_path: Optional[str] = None):
        self._db_path = db_path
        # Conexión SQLite POR HILO: una sqlite3.Connection solo es válida en el
        # hilo que la creó (check_same_thread). El launcher usa varios hilos
        # (ciclo + scheduler + dashboard), y una conexión compartida provocaba
        # "database is locked". threading.local da a cada hilo la suya.
        self._local = threading.local()

    @property
    def _conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = get_connection(self._db_path)
            self._local.conn = conn
            _registrar_conn(conn)
        return conn

    def _execute(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        return self._conn.execute(sql, params)

    def _executemany(self, sql: str, params_list: List[tuple]) -> None:
        self._conn.executemany(sql, params_list)
        self._commit()

    def commit(self) -> None:
        """Commit explícito de la conexión de este hilo (p. ej. scripts)."""
        self._conn.commit()

    def _commit(self) -> None:
        """Commit de un método de escritura, salvo dentro de defer_commit().

        Fuera del ciclo se comporta como antes (cada escritura persiste
        al momento: scripts, API, mantenimiento). Dentro del ciclo el
        commit se difiere al final del bloque.
        """
        if _defer_depth() == 0:
            self._conn.commit()

    @classmethod
    @contextmanager
    def defer_commit(cls):
        """Agrupa las escrituras del ciclo en un solo commit por hilo.

        Al salir del bloque commitea TODAS las conexiones registradas
        en este hilo (la del launcher y la del pipeline son distintas).
        Anidable: solo commitea al salir del bloque exterior.
        Commitea también si el bloque sale por excepción: hoy las
        escrituras parciales ya persistían método a método, así que
        hacer rollback cambiaría la semántica de fallo; lo que cambia
        aquí es el número de fsyncs, no qué sobrevive a un fallo.
        Si el commit falla (p. ej. candado), se loguea y no se enmascara
        la excepción original.
        """
        _TX.depth = _defer_depth() + 1
        try:
            yield
        finally:
            _TX.depth = max(0, _defer_depth() - 1)
            if _TX.depth == 0:
                cls.commit_all()

    @classmethod
    def commit_all(cls) -> None:
        """Un commit por cada conexión registrada en este hilo."""
        conns = getattr(_TX, "conns", None) or ()
        for conn in list(conns):
            try:
                conn.commit()
            except Exception as exc:  # noqa: BLE001 — no tumbar el ciclo por el commit
                logger.warning("commit_all: no se pudo commitear una conexión (%s)", exc)

    # ── Precursores Cósmicos ──────────────────────────────────────

    def insert_precursor_cosmico(
        self,
        bz: Optional[float] = None,
        viento: Optional[float] = None,
        protones: Optional[float] = None,
        kp: float = 0.0,
        lod_ms: Optional[float] = None,
        schumann_hz: Optional[float] = None,
        schumann_activity: Optional[float] = None,
        fase_lunar: float = 0.0,
        presion_hpa: float = 1013.0,
        fantasma: float = 0.0,
        nivel_riesgo: str = "LOW",
        timestamp: Optional[float] = None,
        escala_version: str = "motor",  # D1 2026-11-12: escala con la que se escribio nivel_riesgo
    ) -> int:
        ts = timestamp or time.time()
        cur = self._execute(
            """INSERT INTO TBL_PRECURSORES_COSMICOS
            (timestamp, bz_nT, viento_km_s, protones, kp, lod_ms,
             schumann_hz, schumann_activity, fase_lunar,
             presion_hpa, fantasma, nivel_riesgo, escala_version)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (ts, bz, viento, protones, kp, lod_ms,
             schumann_hz, schumann_activity, fase_lunar,
             presion_hpa, fantasma, nivel_riesgo, escala_version),
        )
        self._commit()
        return cur.lastrowid

    def get_precursores_cosmicos(
        self, limit: int = 100, min_riesgo: Optional[str] = None
    ) -> List[Dict]:
        if min_riesgo:
            rows = self._execute(
                """SELECT * FROM TBL_PRECURSORES_COSMICOS
                WHERE nivel_riesgo = ? ORDER BY timestamp DESC LIMIT ?""",
                (min_riesgo, limit),
            ).fetchall()
        else:
            rows = self._execute(
                "SELECT * FROM TBL_PRECURSORES_COSMICOS ORDER BY timestamp DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(zip(self._col_names("TBL_PRECURSORES_COSMICOS"), r)) for r in rows]

    def get_ultima_prediccion_por_bot(self) -> List[Dict]:
        """Última predicción real (fase='viva') de cada bot, incluido 'padre'.
        Fuente: viva_real (vista sobre TBL_JUEZ_AUDITORIA, solo fase='viva'),
        alimentada por register_cycle_predictions() en cada ciclo del launcher.
        """
        rows = self._execute(
            """SELECT bot_name, prediccion, confianza, timestamp, detalles_json
               FROM viva_real
               WHERE (bot_name, timestamp) IN (
                   SELECT bot_name, MAX(timestamp) FROM viva_real GROUP BY bot_name
               )
               ORDER BY bot_name"""
        ).fetchall()
        cols = ["bot_name", "prediccion", "confianza", "timestamp", "detalles_json"]
        return [dict(zip(cols, r)) for r in rows]

    # ── Nodos Topología ───────────────────────────────────────────

    def upsert_nodo(
        self,
        node_id: int,
        nombre: str,
        lat: float,
        lon: float,
        tipo: str = "real",
        conductividad: float = 0.0,
        energia: float = 0.0,
        saturacion: float = 0.0,
        region: str = "",
    ) -> None:
        self._execute(
            """INSERT INTO TBL_NODOS_TOPOLOGIA
            (node_id, nombre, lat, lon, tipo, conductividad_telurica,
             energia_acumulada, saturacion, region, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
            ON CONFLICT(node_id) DO UPDATE SET
              nombre=excluded.nombre, lat=excluded.lat, lon=excluded.lon,
              tipo=excluded.tipo, conductividad_telurica=excluded.conductividad_telurica,
              energia_acumulada=excluded.energia_acumulada, saturacion=excluded.saturacion,
              region=excluded.region, updated_at=excluded.updated_at""",
            (node_id, nombre, lat, lon, tipo, conductividad,
             energia, saturacion, region),
        )
        self._commit()

    def bulk_upsert_nodos(self, nodos: List[Dict]) -> int:
        self._executemany(
            """INSERT INTO TBL_NODOS_TOPOLOGIA
            (node_id, nombre, lat, lon, tipo, conductividad_telurica,
             energia_acumulada, saturacion, region, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
            ON CONFLICT(node_id) DO UPDATE SET
              nombre=excluded.nombre, lat=excluded.lat, lon=excluded.lon,
              tipo=excluded.tipo, conductividad_telurica=excluded.conductividad_telurica,
              energia_acumulada=excluded.energia_acumulada, saturacion=excluded.saturacion,
              region=excluded.region, updated_at=excluded.updated_at""",
            [
                (n["node_id"], n["nombre"], n["lat"], n["lon"],
                 n.get("tipo", "real"), n.get("conductividad", 0.0),
                 n.get("energia", 0.0), n.get("saturacion", 0.0),
                 n.get("region", ""))
                for n in nodos
            ],
        )
        return len(nodos)

    def get_nodos(self, tipo: Optional[str] = None) -> List[Dict]:
        if tipo:
            rows = self._execute(
                "SELECT * FROM TBL_NODOS_TOPOLOGIA WHERE tipo = ? ORDER BY node_id",
                (tipo,),
            ).fetchall()
        else:
            rows = self._execute(
                "SELECT * FROM TBL_NODOS_TOPOLOGIA ORDER BY node_id"
            ).fetchall()
        return [dict(zip(self._col_names("TBL_NODOS_TOPOLOGIA"), r)) for r in rows]

    def update_nodo_energy(self, node_id: int, energia: float, saturacion: float) -> None:
        self._execute(
            """UPDATE TBL_NODOS_TOPOLOGIA
            SET energia_acumulada = ?, saturacion = ?, updated_at = datetime('now')
            WHERE node_id = ?""",
            (energia, saturacion, node_id),
        )
        self._commit()

    # ── Histórico Sísmico ─────────────────────────────────────────

    def insert_sismo(
        self,
        event_id: str,
        timestamp: float,
        lat: float,
        lon: float,
        magnitude: float,
        depth_km: Optional[float] = None,
        mag_type: Optional[str] = None,
        region: Optional[str] = None,
        source: str = "USGS",
    ) -> None:
        # depth_km, mag_type, region: None = no medido (NULL), no 0 ni ""
        self._execute(
            """INSERT INTO TBL_HISTORICO_SISMICO
            (event_id, timestamp, lat, lon, depth_km, magnitude,
             mag_type, region, source)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(event_id) DO UPDATE SET
                timestamp = COALESCE(excluded.timestamp, timestamp),
                lat = COALESCE(excluded.lat, lat),
                lon = COALESCE(excluded.lon, lon),
                depth_km = COALESCE(excluded.depth_km, depth_km),
                magnitude = COALESCE(excluded.magnitude, magnitude),
                mag_type = COALESCE(excluded.mag_type, mag_type),
                region = COALESCE(excluded.region, region),
                source = COALESCE(excluded.source, source)
            WHERE
                (excluded.timestamp IS NOT NULL AND excluded.timestamp IS NOT timestamp)
                OR (excluded.lat IS NOT NULL AND excluded.lat IS NOT lat)
                OR (excluded.lon IS NOT NULL AND excluded.lon IS NOT lon)
                OR (excluded.depth_km IS NOT NULL AND excluded.depth_km IS NOT depth_km)
                OR (excluded.magnitude IS NOT NULL AND excluded.magnitude IS NOT magnitude)
                OR (excluded.mag_type IS NOT NULL AND excluded.mag_type IS NOT mag_type)
                OR (excluded.region IS NOT NULL AND excluded.region IS NOT region)
                OR (excluded.source IS NOT NULL AND excluded.source IS NOT source)""",
            (event_id, timestamp, lat, lon, depth_km, magnitude,
             mag_type, region, source),
        )
        self._commit()

    def bulk_insert_sismos(self, sismos: List[Dict]) -> int:
        # Turno 2: total_changes en vez de 2x COUNT(*) (mismo patrón que
        # insert_frp_detecciones). total_changes cuenta también los
        # cambios sin commitear, así que el delta es exacto dentro y
        # fuera de defer_commit().
        # ON CONFLICT DO UPDATE con COALESCE y WHERE solo cambia si hay diferencia real.
        antes = self._conn.total_changes
        self._executemany(
            """INSERT INTO TBL_HISTORICO_SISMICO
            (event_id, timestamp, lat, lon, depth_km, magnitude,
             mag_type, region, source)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(event_id) DO UPDATE SET
                timestamp = COALESCE(excluded.timestamp, timestamp),
                lat = COALESCE(excluded.lat, lat),
                lon = COALESCE(excluded.lon, lon),
                depth_km = COALESCE(excluded.depth_km, depth_km),
                magnitude = COALESCE(excluded.magnitude, magnitude),
                mag_type = COALESCE(excluded.mag_type, mag_type),
                region = COALESCE(excluded.region, region),
                source = COALESCE(excluded.source, source)
            WHERE
                (excluded.timestamp IS NOT NULL AND excluded.timestamp IS NOT timestamp)
                OR (excluded.lat IS NOT NULL AND excluded.lat IS NOT lat)
                OR (excluded.lon IS NOT NULL AND excluded.lon IS NOT lon)
                OR (excluded.depth_km IS NOT NULL AND excluded.depth_km IS NOT depth_km)
                OR (excluded.magnitude IS NOT NULL AND excluded.magnitude IS NOT magnitude)
                OR (excluded.mag_type IS NOT NULL AND excluded.mag_type IS NOT mag_type)
                OR (excluded.region IS NOT NULL AND excluded.region IS NOT region)
                OR (excluded.source IS NOT NULL AND excluded.source IS NOT source)""",
            [
                (s["event_id"], s["timestamp"], s["lat"], s["lon"],
                 s.get("depth_km"), s["magnitude"],
                 s.get("mag_type") if s.get("mag_type") and str(s.get("mag_type")).strip() != "" else None,
                 s.get("region") if s.get("region") and str(s.get("region")).strip() != "" else None,
                 s.get("source", "USGS"))
                for s in sismos
            ],
        )
        return self._conn.total_changes - antes

    def get_sismos(
        self,
        min_magnitude: float = 0.0,
        limit: int = 1000,
        region: Optional[str] = None,
    ) -> List[Dict]:
        # Excluir duplicado_de IS NOT NULL (repetidos/retirados)
        where_base = "WHERE magnitude >= ? AND (duplicado_de IS NULL OR duplicado_de = '')"
        if region:
            rows = self._execute(
                f"""SELECT * FROM TBL_HISTORICO_SISMICO
                {where_base} AND region LIKE ?
                ORDER BY timestamp DESC LIMIT ?""",
                (min_magnitude, f"%{region}%", limit),
            ).fetchall()
        else:
            rows = self._execute(
                f"""SELECT * FROM TBL_HISTORICO_SISMICO
                {where_base} ORDER BY timestamp DESC LIMIT ?""",
                (min_magnitude, limit),
            ).fetchall()
        return [dict(zip(self._col_names("TBL_HISTORICO_SISMICO"), r)) for r in rows]

    def count_sismos(self, min_magnitude: float = 0.0) -> int:
        return self._execute(
            "SELECT COUNT(*) FROM TBL_HISTORICO_SISMICO WHERE magnitude >= ? AND (duplicado_de IS NULL OR duplicado_de = '')",
            (min_magnitude,),
        ).fetchone()[0]

    # ── Detecciones ───────────────────────────────────────────────

    def insert_deteccion(
        self,
        tipo: str,
        display_name: str,
        confidence: float,
        station: str = "",
        lat: Optional[float] = None,
        lon: Optional[float] = None,
        values: Optional[Dict] = None,
        wall_name: str = "",
        cycle_id: Optional[int] = None,
        timestamp: Optional[float] = None,
    ) -> int:
        ts = timestamp or time.time()
        cur = self._execute(
            """INSERT INTO TBL_DETECCIONES
            (timestamp, cycle_id, tipo, display_name, station, lat, lon,
             confidence, values_json, wall_name)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (ts, cycle_id, tipo, display_name, station, lat, lon,
             confidence, json.dumps(values or {}), wall_name),
        )
        self._commit()
        return cur.lastrowid

    def get_detecciones(
        self, limit: int = 100, tipo: Optional[str] = None
    ) -> List[Dict]:
        if tipo:
            rows = self._execute(
                """SELECT * FROM TBL_DETECCIONES
                WHERE tipo = ? ORDER BY timestamp DESC LIMIT ?""",
                (tipo, limit),
            ).fetchall()
        else:
            rows = self._execute(
                "SELECT * FROM TBL_DETECCIONES ORDER BY timestamp DESC LIMIT ?",
                (limit,),
            ).fetchall()
        result = []
        for r in rows:
            d = dict(zip(self._col_names("TBL_DETECCIONES"), r))
            d["values"] = json.loads(d.pop("values_json", "{}"))
            result.append(d)
        return result

    # ── Ciclos ────────────────────────────────────────────────────

    def insert_ciclo(
        self,
        geo_signal: str = "no_signal",
        geo_confidence: float = 0.0,
        geo_consensus: bool = False,
        fantasma: float = 0.0,
        nivel_riesgo: str = "LOW",
        precursors_count: int = 0,
        precursor_types: Optional[List[str]] = None,
        muro_walls_active: int = 0,
        muro_breach: bool = False,
        alerts_dispatched: int = 0,
        timestamp: Optional[float] = None,
        escala_version: str = "motor",  # D1 2026-11-12: escala con la que se escribio nivel_riesgo
    ) -> int:
        ts = timestamp or time.time()
        types_json = json.dumps(precursor_types or [])
        cur = self._execute(
            """INSERT INTO TBL_CICLOS
            (timestamp, geo_signal, geo_confidence, geo_consensus,
             fantasma, nivel_riesgo, escala_version, precursors_count, precursor_types,
             muro_walls_active, muro_breach, alerts_dispatched)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (ts, geo_signal, geo_confidence, int(geo_consensus),
             fantasma, nivel_riesgo, escala_version, precursors_count, types_json,
             muro_walls_active, int(muro_breach), alerts_dispatched),
        )
        self._commit()
        return cur.lastrowid

    def get_ciclos(self, limit: int = 50) -> List[Dict]:
        rows = self._execute(
            "SELECT * FROM TBL_CICLOS ORDER BY timestamp DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(zip(self._col_names("TBL_CICLOS"), r)) for r in rows]

    # ── Muro de los 5 Eventos ────────────────────────────────────

    def insert_muro_evento(
        self,
        walls_active: int,
        correlation_score: float,
        muro_breach: bool,
        risk_label: str,
        wall_states: Dict[str, bool],
        active_types: List[str],
        cycle_id: Optional[int] = None,
        timestamp: Optional[float] = None,
    ) -> int:
        ts = timestamp or time.time()
        cur = self._execute(
            """INSERT INTO TBL_MURO_EVENTOS
            (timestamp, cycle_id, walls_active, correlation_score,
             muro_breach, risk_label,
             wall_geofisico, wall_atmosferico, wall_oceanico,
             wall_solar, wall_financiero, active_types_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (ts, cycle_id, walls_active, correlation_score,
             int(muro_breach), risk_label,
             int(wall_states.get("GEOFÍSICO", False)),
             int(wall_states.get("ATMOSFÉRICO", False)),
             int(wall_states.get("OCEÁNICO", False)),
             int(wall_states.get("SOLAR/GEOMAGNÉTICO", False)),
             int(wall_states.get("FINANCIERO/SOCIAL", False)),
             json.dumps(active_types)),
        )
        self._commit()
        return cur.lastrowid

    def get_muro_breaches(self, limit: int = 50) -> List[Dict]:
        rows = self._execute(
            """SELECT * FROM TBL_MURO_EVENTOS
            WHERE muro_breach = 1 ORDER BY timestamp DESC LIMIT ?""",
            (limit,),
        ).fetchall()
        result = []
        for r in rows:
            d = dict(zip(self._col_names("TBL_MURO_EVENTOS"), r))
            d["active_types"] = json.loads(d.pop("active_types_json", "[]"))
            result.append(d)
        return result

    def get_muro_all(self, limit: int = 100) -> List[Dict]:
        rows = self._execute(
            "SELECT * FROM TBL_MURO_EVENTOS ORDER BY timestamp DESC LIMIT ?",
            (limit,),
        ).fetchall()
        result = []
        for r in rows:
            d = dict(zip(self._col_names("TBL_MURO_EVENTOS"), r))
            d["active_types"] = json.loads(d.pop("active_types_json", "[]"))
            result.append(d)
        return result

    # ── Analytics ─────────────────────────────────────────────────

    def fantasma_component_breakdown(self, limit: int = 50) -> List[Dict]:
        rows = self._execute(
            """SELECT timestamp, bz_nT, viento_km_s, schumann_hz,
                      schumann_activity, kp, lod_ms, presion_hpa,
                      fase_lunar, protones, fantasma, nivel_riesgo
               FROM TBL_PRECURSORES_COSMICOS
               ORDER BY timestamp DESC LIMIT ?""",
            (limit,),
        ).fetchall()
        cols = ["timestamp", "bz_nT", "viento_km_s", "schumann_hz",
                "schumann_activity", "kp", "lod_ms", "presion_hpa",
                "fase_lunar", "protones", "fantasma", "nivel_riesgo"]
        return [dict(zip(cols, r)) for r in rows]

    def risk_distribution(self) -> Dict[str, int]:
        rows = self._execute(
            """SELECT nivel_riesgo, COUNT(*) as cnt
               FROM TBL_PRECURSORES_COSMICOS
               GROUP BY nivel_riesgo"""
        ).fetchall()
        return {r[0]: r[1] for r in rows}

    def precursor_type_frequency(self) -> Dict[str, int]:
        rows = self._execute(
            """SELECT tipo, COUNT(*) as cnt
               FROM TBL_DETECCIONES
               GROUP BY tipo ORDER BY cnt DESC"""
        ).fetchall()
        return {r[0]: r[1] for r in rows}

    def precursor_confidence_stats(self) -> Dict[str, Dict[str, float]]:
        rows = self._execute(
            """SELECT tipo, AVG(confidence), MIN(confidence), MAX(confidence), COUNT(*)
               FROM TBL_DETECCIONES
               GROUP BY tipo"""
        ).fetchall()
        return {
            r[0]: {"avg": r[1], "min": r[2], "max": r[3], "count": r[4]}
            for r in rows
        }

    def wall_activation_history(self, limit: int = 100) -> List[Dict]:
        rows = self._execute(
            """SELECT timestamp, wall_geofisico, wall_atmosferico,
                      wall_oceanico, wall_solar, wall_financiero,
                      walls_active, correlation_score, muro_breach
               FROM TBL_MURO_EVENTOS
               ORDER BY timestamp DESC LIMIT ?""",
            (limit,),
        ).fetchall()
        cols = ["timestamp", "wall_geofisico", "wall_atmosferico",
                "wall_oceanico", "wall_solar", "wall_financiero",
                "walls_active", "correlation_score", "muro_breach"]
        return [dict(zip(cols, r)) for r in rows]

    def seismic_magnitude_distribution(self, bins: int = 20) -> List[Dict]:
        rows = self._execute(
            """SELECT CAST(magnitude * 2 AS INT) / 2.0 AS mag_bin,
                      COUNT(*) as cnt
               FROM TBL_HISTORICO_SISMICO
               WHERE (duplicado_de IS NULL OR duplicado_de = '')
               GROUP BY mag_bin ORDER BY mag_bin"""
        ).fetchall()
        return [{"magnitude": r[0], "count": r[1]} for r in rows]

    def seismic_by_region(self, min_magnitude: float = 4.0, limit: int = 20) -> List[Dict]:
        rows = self._execute(
            """SELECT region, COUNT(*) as cnt, AVG(magnitude) as avg_mag,
                      MAX(magnitude) as max_mag
               FROM TBL_HISTORICO_SISMICO
               WHERE magnitude >= ? AND region != ''
               AND (duplicado_de IS NULL OR duplicado_de = '')
               GROUP BY region ORDER BY cnt DESC LIMIT ?""",
            (min_magnitude, limit),
        ).fetchall()
        return [
            {"region": r[0], "count": r[1], "avg_magnitude": r[2], "max_magnitude": r[3]}
            for r in rows
        ]

    def seismic_depth_vs_magnitude(
        self,
        min_magnitude: float = 4.0,
        limit: int = 500,
    ) -> List[Dict]:
        rows = self._execute(
            """SELECT depth_km, magnitude, lat, lon, region
               FROM TBL_HISTORICO_SISMICO
               WHERE magnitude >= ?
               AND (duplicado_de IS NULL OR duplicado_de = '')
               ORDER BY timestamp DESC LIMIT ?""",
            (min_magnitude, limit),
        ).fetchall()
        return [
            {"depth_km": r[0], "magnitude": r[1], "lat": r[2], "lon": r[3], "region": r[4]}
            for r in rows
        ]

    def node_saturation_ranking(
        self,
        limit: int = 25,
        region: Optional[str] = None,
    ) -> List[Dict]:
        if region:
            rows = self._execute(
                """SELECT node_id, nombre, tipo, saturacion, energia_acumulada,
                          conductividad_telurica, region
                   FROM TBL_NODOS_TOPOLOGIA
                   WHERE saturacion > 0 AND region = ?
                   ORDER BY saturacion DESC LIMIT ?""",
                (region, limit),
            ).fetchall()
        else:
            rows = self._execute(
                """SELECT node_id, nombre, tipo, saturacion, energia_acumulada,
                          conductividad_telurica, region
                   FROM TBL_NODOS_TOPOLOGIA
                   WHERE saturacion > 0
                   ORDER BY saturacion DESC LIMIT ?""",
                (limit,),
            ).fetchall()
        return [
            {"node_id": r[0], "nombre": r[1], "tipo": r[2], "saturacion": r[3],
             "energia": r[4], "conductividad": r[5], "region": r[6]}
            for r in rows
        ]

    def cycle_alert_rate(self) -> Dict[str, Any]:
        total = self._execute("SELECT COUNT(*) FROM TBL_CICLOS").fetchone()[0]
        alerts = self._execute(
            "SELECT COUNT(*) FROM TBL_CICLOS WHERE geo_signal = 'alert'"
        ).fetchone()[0]
        breaches = self._execute(
            "SELECT COUNT(*) FROM TBL_CICLOS WHERE muro_breach = 1"
        ).fetchone()[0]
        avg_fantasma = self._execute(
            "SELECT AVG(fantasma) FROM TBL_CICLOS"
        ).fetchone()[0]
        return {
            "total_cycles": total,
            "alert_cycles": alerts,
            "breach_cycles": breaches,
            "alert_rate": alerts / max(total, 1),
            "breach_rate": breaches / max(total, 1),
            "avg_fantasma": avg_fantasma or 0.0,
        }

    def schumann_trend(self, limit: int = 100) -> List[Dict]:
        rows = self._execute(
            """SELECT timestamp, schumann_hz, schumann_activity
               FROM TBL_PRECURSORES_COSMICOS
               ORDER BY timestamp DESC LIMIT ?""",
            (limit,),
        ).fetchall()
        return [
            {"timestamp": r[0], "schumann_hz": r[1], "schumann_activity": r[2]}
            for r in rows
        ]

    # ── H-STREAMLIT (2026-11-13): los 3 métodos que dashboard/app.py
    # ya llamaba (render_cimatica y _render_fantasma_timeline_plotly)
    # y que no existían en el repo: la pestaña de Cimática del
    # Streamlit caía en AttributeError. Solo se implementan (no se
    # quita nada). Las consultas siguen la forma que ya usan
    # plantillas_concilio.py (cimatica_total/top y serie_fantasma) y
    # la DDL de tbl_cimatica_patrones / TBL_CICLOS del schema v11.
    # Sin tabla (DB vieja o sin entrenar_cimatica), devuelven el
    # vacío que app.py ya sabe mostrar ("Sin patrones aun" /
    # "Sin historial fantasma") en vez de reventar. Grupo FINAL del
    # orden (dashboard al final).

    def cimatica_stats(self) -> Dict[str, Any]:
        try:
            total = self._execute(
                "SELECT COUNT(*) FROM tbl_cimatica_patrones"
            ).fetchone()[0]
            consistentes = self._execute(
                "SELECT COUNT(*) FROM tbl_cimatica_patrones WHERE frecuencia >= 3"
            ).fetchone()[0]
            por_clase = [
                {"event_class": r[0], "n": r[1]}
                for r in self._execute(
                    "SELECT event_class, COUNT(*) FROM tbl_cimatica_patrones "
                    "GROUP BY event_class ORDER BY COUNT(*) DESC"
                ).fetchall()
            ]
        except sqlite3.Error:
            return {"total": 0, "consistentes": 0, "por_clase": []}
        return {
            "total": total,
            "consistentes": consistentes,
            "por_clase": por_clase,
        }

    def cimatica_top_patrones(self, limit: int = 20) -> List[Dict]:
        try:
            rows = self._execute(
                """SELECT patron_id, clave, frecuencia, event_class, ambito,
                          id_nodo, ultima_vez
                   FROM tbl_cimatica_patrones
                   ORDER BY frecuencia DESC, ultima_vez DESC LIMIT ?""",
                (limit,),
            ).fetchall()
        except sqlite3.Error:
            return []
        return [
            {"patron_id": r[0], "clave": r[1], "frecuencia": r[2],
             "event_class": r[3], "ambito": r[4], "id_nodo": r[5],
             "ultima_vez": r[6]}
            for r in rows
        ]

    def fantasma_timeline(self, limit: int = 50) -> List[Dict]:
        try:
            rows = self._execute(
                """SELECT timestamp, fantasma, nivel_riesgo FROM TBL_CICLOS
                   ORDER BY id DESC LIMIT ?""",
                (limit,),
            ).fetchall()
        except sqlite3.Error:
            return []
        return [
            {"ts": r[0], "fantasma": r[1], "nivel": r[2]}
            for r in rows
        ]

    # ── v5: Cobertura Satelital alfa2 ────────────────────────────────

    def insert_cobertura_satelital(
        self,
        timestamp_blk: str,
        zona: str,
        coverage_score: float = 0.0,
        thermal_anomalies: Optional[int] = None,
        clear_passes: int = 0,
        total_passes: int = 0,
        revisit_days: float = 0.0,
    ) -> None:
        """Persiste datos de cobertura ESA Sentinel para una zona y ciclo.

        `thermal_anomalies` por defecto es **None**, no 0. Hasta el 2026-09-26
        era 0 y nadie lo sobreescribía nunca: la columna llegó a 2.817 filas con
        un único valor distinto, y el entrenamiento lo leía como «aquí nunca hay
        anomalías térmicas». Cero es un valor medido; lo que no se midió va NULL.
        """
        self._execute(
            "INSERT OR REPLACE INTO tbl_cobertura_satelital "
            "(timestamp_blk, zona, coverage_score, thermal_anomalies, "
            " clear_passes, total_passes, revisit_days) "
            "VALUES (?,?,?,?,?,?,?)",
            (timestamp_blk, zona, coverage_score, thermal_anomalies,
             clear_passes, total_passes, revisit_days),
        )
        self._commit()

    # ── alfa2: detecciones FRP completas (Sentinel-3 SLSTR L2) ──────

    FRP_COLUMNAS = (
        "producto_id", "zona", "fuente", "archivo", "idx", "ts_utc",
        "lat", "lon", "frp_mwir", "frp_mwir_unc", "frp_swir", "frp_swir_unc",
        "confidence_mwir", "used_channel", "n_swir_fire",
        "transmittance_mwir", "transmittance_swir",
        "frp_swir_500m", "frp_swir_500m_unc", "confidence_swir_saa",
    )

    def _asegurar_tbl_frp(self) -> None:
        """Tabla aditiva: CREATE ... IF NOT EXISTS, no toca ninguna otra."""
        if getattr(self._local, "frp_ok", False):
            return
        self._execute(
            "CREATE TABLE IF NOT EXISTS tbl_frp_detecciones ("
            " id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " producto_id TEXT NOT NULL, zona TEXT, fuente TEXT NOT NULL,"
            " archivo TEXT, idx INTEGER NOT NULL, ts_utc TEXT,"
            " lat REAL, lon REAL,"
            " frp_mwir REAL, frp_mwir_unc REAL, frp_swir REAL, frp_swir_unc REAL,"
            " confidence_mwir REAL, used_channel INTEGER, n_swir_fire INTEGER,"
            " transmittance_mwir REAL, transmittance_swir REAL,"
            " frp_swir_500m REAL, frp_swir_500m_unc REAL,"
            " confidence_swir_saa REAL,"
            " insertado_en TEXT NOT NULL DEFAULT (datetime('now')),"
            " UNIQUE(producto_id, fuente, idx, zona))"
        )
        self._execute(
            "CREATE INDEX IF NOT EXISTS idx_frp_det_zona_ts "
            "ON tbl_frp_detecciones(zona, ts_utc)"
        )
        self._commit()
        self._local.frp_ok = True

    def insert_frp_detecciones(self, detecciones: List[Dict[str, Any]]) -> int:
        """Guarda cada detección de FRP (todas las variables). Devuelve cuántas
        eran nuevas; las repetidas (mismo producto/fuente/idx/zona) se ignoran.
        Una variable que el producto no trajo va NULL, nunca 0 ni -1."""
        if not detecciones:
            return 0
        self._asegurar_tbl_frp()
        cols = self.FRP_COLUMNAS
        # zona NULL rompería la UNIQUE (en SQLite NULL != NULL): va "".
        filas = [tuple((d.get(c) or "") if c == "zona" else d.get(c)
                       for c in cols) for d in detecciones]
        antes = self._conn.total_changes
        self._conn.executemany(
            f"INSERT OR IGNORE INTO tbl_frp_detecciones ({', '.join(cols)}) "
            f"VALUES ({', '.join('?' * len(cols))})",
            filas,
        )
        self._commit()
        return self._conn.total_changes - antes

    def _asegurar_tbl_delta_cross(self) -> None:
        """Crea tbl_delta_cross si no existe; agrega trends_stress/spy_close
        si faltan (migracion forward-only H06 (3), idempotente). No toca
        ninguna columna existente."""
        if getattr(self._local, "delta_cross_ok", False):
            return
        self._execute(
            "CREATE TABLE IF NOT EXISTS tbl_delta_cross ("
            " timestamp_blk TEXT PRIMARY KEY,"
            " cross_coupling REAL DEFAULT 0.0,"
            " geomagnetic_coupling REAL DEFAULT 0.0,"
            " schumann_coupling REAL DEFAULT 0.0,"
            " sentiment_coupling REAL DEFAULT 0.0,"
            " composite_score REAL DEFAULT 0.0,"
            " regime_label TEXT DEFAULT '',"
            " confidence REAL DEFAULT 0.0,"
            " data_completeness REAL DEFAULT 0.0,"
            " geo_kp_max_3d REAL,"
            " geo_storm_active INTEGER DEFAULT 0,"
            " geo_schumann_deviation REAL,"
            " trends_stress REAL,"
            " spy_close REAL)"
        )
        _cols = self._col_names("tbl_delta_cross")
        for _col in ("trends_stress", "spy_close"):
            if _col not in _cols:
                self._execute(f"ALTER TABLE tbl_delta_cross ADD COLUMN {_col} REAL")
        self._commit()
        self._local.delta_cross_ok = True

    def insert_delta_cross(
        self,
        timestamp_blk: str,
        cross_coupling: float = 0.0,
        geomagnetic_coupling: float = 0.0,
        schumann_coupling: float = 0.0,
        sentiment_coupling: float = 0.0,
        composite_score: float = 0.0,
        regime_label: str = "",
        confidence: float = 0.0,
        data_completeness: float = 0.0,
        geo_kp_max_3d: float = None,
        geo_storm_active: int = 0,
        geo_schumann_deviation: float = None,
        trends_stress: float = None,
        spy_close: float = None,
    ) -> None:
        """Persiste el resultado delta_enriched de un ciclo."""
        self._asegurar_tbl_delta_cross()
        # 2026-09-10: refuse completeness==0 OR all-coupling-zero junk / fake EQUILIBRIUM
        try:
            _comp = float(data_completeness or 0.0)
        except (TypeError, ValueError):
            _comp = 0.0
        if not math.isfinite(_comp):
            _comp = 0.0
        # T-2 (2026-11-10): filtro anti-basura con math.isnan explicito.
        # `abs(nan) < 1e-12` es False, asi que un NaN pasaba el filtro y
        # llegaba a la tabla / al LOCF (delta guardaba "cross_coupling": NaN).
        # NaN/+-inf -> None: el acoplamiento sin dato va NULL, nunca NaN.
        _couplings = [
            _finito_o_none(cross_coupling),
            _finito_o_none(geomagnetic_coupling),
            _finito_o_none(schumann_coupling),
        ]
        if _comp <= 0.0 or (all(c is None or abs(c) < 1e-12 for c in _couplings) and _comp < 0.5):
            import logging as _logging
            _logging.getLogger(__name__).warning(
                "refusing junk delta_cross insert completeness=%s couplings=%s ts=%s",
                data_completeness, _couplings, timestamp_blk,
            )
            return
        if _comp < 0.5 and (regime_label or "") == "EQUILIBRIUM":
            regime_label = "INCOMPLETE"
            confidence = min(_finito_o_none(confidence) or 0.0, 0.2)
        self._execute(
            "INSERT OR REPLACE INTO tbl_delta_cross "
            "(timestamp_blk, cross_coupling, geomagnetic_coupling, "
            " schumann_coupling, sentiment_coupling, composite_score, "
            " regime_label, confidence, data_completeness, "
            " geo_kp_max_3d, geo_storm_active, geo_schumann_deviation, "
            " trends_stress, spy_close) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (timestamp_blk, _couplings[0], _couplings[1],
             _couplings[2], _finito_o_none(sentiment_coupling),
             _finito_o_none(composite_score),
             regime_label, _finito_o_none(confidence),
             _finito_o_none(data_completeness),
             _finito_o_none(geo_kp_max_3d), geo_storm_active,
             _finito_o_none(geo_schumann_deviation),
             _finito_o_none(trends_stress), _finito_o_none(spy_close)),
        )
        self._commit()

    # ── Helpers ───────────────────────────────────────────────────

    def _col_names(self, table: str) -> List[str]:
        cur = self._execute(f"PRAGMA table_info({table})")
        return [row[1] for row in cur.fetchall()]


    # ── LOCF persistente (tbl_locf_cache) ──────────────────────────────
    # Nombres EXACTOS que invoca data_pipeline_locf_patch: save_locf /
    # load_locf. El patch los llama dentro de try/except, así que si no
    # existen el fallo se traga en silencio y la cache queda vacía.

    @staticmethod
    def _locf_default(o: Any) -> Any:
        """numpy array/escalar → tipo nativo. Preserva el valor real."""
        if hasattr(o, "tolist"):
            return _sin_nan(o.tolist())
        if hasattr(o, "item"):
            return _sin_nan(o.item())
        raise TypeError(f"no serializable: {type(o).__name__}")

    def save_locf(self, source_key: str, payload: Dict[str, Any]) -> None:
        """Guarda el último snapshot REAL de una fuente. Cero sintético:
        solo persiste lo que el fetch trajo; omite lo no serializable
        (p.ej. DataFrames) sin inventar sustitutos."""
        if not payload:
            return
        limpio: Dict[str, Any] = {}
        omitidos: List[str] = []
        for k, v in payload.items():
            try:
                # T-2 (2026-11-10): NaN -> None ANTES de serializar;
                # allow_nan=False abajo impide que un NaN vuelva a colarse.
                v_limpio = _sin_nan(v)
                json.dumps(v_limpio, default=self._locf_default, allow_nan=False)
                limpio[k] = v_limpio
            except (TypeError, ValueError):
                omitidos.append(str(k))
        if not limpio:
            return
        self._execute(
            """INSERT INTO tbl_locf_cache (source_key, payload_json, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(source_key) DO UPDATE SET
                payload_json = excluded.payload_json,
                updated_at   = excluded.updated_at""",
            (source_key, json.dumps(limpio, default=self._locf_default, allow_nan=False), time.time()),
        )
        self._commit()
        if omitidos:
            logger.debug("LOCF %s: omitidas no serializables %s", source_key, omitidos)

    def load_locf(self, source_key: str) -> Optional[Dict[str, Any]]:
        """Último snapshot real de la fuente, con `_locf_updated_at`."""
        row = self._execute(
            "SELECT payload_json, updated_at FROM tbl_locf_cache WHERE source_key = ?",
            (source_key,),
        ).fetchone()
        if not row:
            return None
        try:
            data = json.loads(row[0])
        except (TypeError, ValueError) as exc:
            logger.warning("LOCF %s: payload corrupto (%s)", source_key, exc)
            return None
        if not isinstance(data, dict):
            return None
        data["_locf_updated_at"] = float(row[1])
        return data

    def close(self) -> None:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            conns = getattr(_TX, "conns", None)
            if conns is not None:
                conns.discard(conn)
            conn.close()
            self._local.conn = None
