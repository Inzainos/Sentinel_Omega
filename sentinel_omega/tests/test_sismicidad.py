"""Tests para sentinel_omega.core.sismicidad — semántica grande/chico/repetido."""
import sqlite3
import tempfile
import pytest
import os
import numpy as np
from pathlib import Path

from sentinel_omega.core.sismicidad import (
    MAG_GRANDE,
    MAG_CHICO_MIN,
    REPETIDO_SEG,
    REPETIDO_KM,
    REPETIDO_DMAG,
    asegurar_columnas,
    refrescar_bloque,
    reconstruir_todo,
    marcar_repetidos,
    red_de,
    _parse_time_utc,
)


@pytest.fixture
def db_path():
    """Ruta a base de datos temporal con tablas mínimas (esquema real)."""
    fd, path = tempfile.mkstemp(suffix=".db")
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE tbl_eventos_sismicos_fuente (
            usgs_id TEXT PRIMARY KEY,
            time_utc TEXT NOT NULL,
            lat REAL NOT NULL,
            lon REAL NOT NULL,
            mag REAL,
            id_nodo INTEGER NOT NULL,
            topologia_version TEXT NOT NULL,
            updated_at TEXT DEFAULT (datetime('now')),
            depth_km REAL,
            mag_type TEXT,
            event_type TEXT,
            place TEXT,
            status TEXT,
            tsunami INTEGER,
            alert TEXT,
            mmi REAL,
            cdi REAL,
            felt INTEGER,
            sig INTEGER,
            segmento TEXT,
            duplicado_de TEXT
        );
        CREATE INDEX idx_eventos_sismicos_fuente_time ON tbl_eventos_sismicos_fuente(time_utc);
        CREATE INDEX idx_sismos_fuente_nodo_time ON tbl_eventos_sismicos_fuente(id_nodo, time_utc);

        CREATE TABLE tbl_historico_sismico_raw (
            timestamp_blk TEXT NOT NULL,
            id_nodo INTEGER NOT NULL,
            sismo_count INTEGER DEFAULT 0,
            chicos_count INTEGER,
            sismo_max_mag REAL,
            PRIMARY KEY (timestamp_blk, id_nodo)
        );
    """)
    conn.commit()
    conn.close()
    yield path
    os.unlink(path)


@pytest.fixture
def db(db_path):
    """Conexión a base de datos temporal."""
    conn = sqlite3.connect(db_path)
    yield conn
    conn.close()


def _insert_evento(conn, usgs_id, time_utc, lat, lon, mag, id_nodo=1, event_type=None):
    conn.execute(
        "INSERT INTO tbl_eventos_sismicos_fuente "
        "(usgs_id, time_utc, lat, lon, mag, id_nodo, topologia_version, event_type) "
        "VALUES (?,?,?,?,?,?, 'v1', ?)",
        (usgs_id, time_utc, lat, lon, mag, id_nodo, event_type),
    )
    conn.commit()


class TestConstantes:
    def test_constantes_magnitud(self):
        assert MAG_GRANDE == 4.5
        assert MAG_CHICO_MIN == 2.5

    def test_constantes_repetido(self):
        assert REPETIDO_SEG == 16.0
        assert REPETIDO_KM == 100.0
        assert REPETIDO_DMAG == 0.6


class TestRedDe:
    def test_red_de_us(self):
        assert red_de("us7000u5rr") == "us"

    def test_red_de_aka(self):
        assert red_de("aka2026ymx") == "aka"

    def test_red_de_ssnmx(self):
        assert red_de("ssnmx:2026abcd") == "ssnmx"

    def test_red_de_sin_letras(self):
        assert red_de("12345abc") == "12"


class TestParseTimeUtc:
    def test_con_microsegundos(self):
        ts = _parse_time_utc("2026-01-01 12:30:45.123456")
        assert ts == 1767270645.123456

    def test_sin_microsegundos(self):
        ts = _parse_time_utc("2026-01-01 12:30:45")
        assert ts == 1767270645.0


class TestAsegurarColumnas:
    def test_agrega_chicos_count_si_falta(self, db):
        # Tabla sin chicos_count
        db.execute("DROP TABLE tbl_historico_sismico_raw")
        db.execute("""
            CREATE TABLE tbl_historico_sismico_raw (
                timestamp_blk TEXT NOT NULL,
                id_nodo INTEGER NOT NULL,
                sismo_count INTEGER DEFAULT 0,
                sismo_max_mag REAL,
                PRIMARY KEY (timestamp_blk, id_nodo)
            )
        """)
        db.commit()
        asegurar_columnas(db)
        cols = {r[1] for r in db.execute("PRAGMA table_info(tbl_historico_sismico_raw)")}
        assert "chicos_count" in cols
        # Verificar que NO tiene DEFAULT 0
        info = db.execute("PRAGMA table_info(tbl_historico_sismico_raw)").fetchall()
        chicos_col = [c for c in info if c[1] == "chicos_count"][0]
        assert chicos_col[4] is None or chicos_col[4] == ""  # no default

    def test_agrega_duplicado_de_si_falta(self, db):
        db.execute("DROP TABLE tbl_eventos_sismicos_fuente")
        db.execute("""
            CREATE TABLE tbl_eventos_sismicos_fuente (
                usgs_id TEXT PRIMARY KEY,
                time_utc TEXT NOT NULL,
                lat REAL NOT NULL,
                lon REAL NOT NULL,
                mag REAL NOT NULL,
                id_nodo INTEGER NOT NULL,
                topologia_version TEXT NOT NULL
            )
        """)
        db.commit()
        asegurar_columnas(db)
        cols = {r[1] for r in db.execute("PRAGMA table_info(tbl_eventos_sismicos_fuente)")}
        assert "duplicado_de" in cols

    def test_indice_tiempo_existe_en_esquema(self, db):
        # El índice idx_eventos_sismicos_fuente_time ya existe en el esquema canónico
        # asegurar_columnas NO lo crea (regla: ya existe en schema_topologia_cascada.sql)
        indices = db.execute("PRAGMA index_list(tbl_eventos_sismicos_fuente)").fetchall()
        idx_names = [i[1] for i in indices]
        assert "idx_eventos_sismicos_fuente_time" in idx_names

    def test_no_rompe_si_tabla_no_existe(self, db):
        # No debe fallar si una tabla no existe
        db.execute("DROP TABLE tbl_historico_sismico_raw")
        db.execute("DROP TABLE tbl_eventos_sismicos_fuente")
        db.commit()
        # No debe lanzar excepción
        asegurar_columnas(db)


class TestRefrescarBloque:
    def test_grande_incrementa_sismo_count(self, db):
        _insert_evento(db, "g1", "2026-01-01 12:30:00.000000", 19.0, -99.0, 5.0)
        refrescar_bloque(db, "2026-01-01 12:00", 1)
        row = db.execute(
            "SELECT sismo_count, chicos_count, sismo_max_mag FROM mat_sismicidad_hora_nodo "
            "WHERE timestamp_blk='2026-01-01 12:00' AND id_nodo=1"
        ).fetchone()
        assert row[0] == 1  # sismo_count
        assert row[1] == 0  # chicos_count
        assert row[2] == 5.0

    def test_chico_incrementa_chicos_count(self, db):
        _insert_evento(db, "c1", "2026-01-01 12:30:00.000000", 19.0, -99.0, 3.5)
        refrescar_bloque(db, "2026-01-01 12:00", 1)
        row = db.execute(
            "SELECT sismo_count, chicos_count, sismo_max_mag FROM mat_sismicidad_hora_nodo "
            "WHERE timestamp_blk='2026-01-01 12:00' AND id_nodo=1"
        ).fetchone()
        assert row[0] == 0  # sismo_count
        assert row[1] == 1  # chicos_count
        assert row[2] == 3.5

    def test_grande_y_chico_mismo_bloque(self, db):
        _insert_evento(db, "g1", "2026-01-01 12:10:00.000000", 19.0, -99.0, 5.0)
        _insert_evento(db, "c1", "2026-01-01 12:40:00.000000", 19.0, -99.0, 3.5)
        refrescar_bloque(db, "2026-01-01 12:00", 1)
        row = db.execute(
            "SELECT sismo_count, chicos_count, sismo_max_mag FROM mat_sismicidad_hora_nodo "
            "WHERE timestamp_blk='2026-01-01 12:00' AND id_nodo=1"
        ).fetchone()
        assert row[0] == 1  # sismo_count
        assert row[1] == 1  # chicos_count
        assert row[2] == 5.0  # max mag

    def test_ignora_mag_menor_2_5(self, db):
        _insert_evento(db, "s1", "2026-01-01 12:30:00.000000", 19.0, -99.0, 2.0)
        refrescar_bloque(db, "2026-01-01 12:00", 1)
        row = db.execute(
            "SELECT sismo_count, chicos_count FROM mat_sismicidad_hora_nodo "
            "WHERE timestamp_blk='2026-01-01 12:00' AND id_nodo=1"
        ).fetchone()
        assert row is None or (row[0] == 0 and row[1] == 0)

    def test_ignora_mag_null(self, db):
        # Insertar con mag NULL (tabla lo permite ahora)
        db.execute(
            "INSERT INTO tbl_eventos_sismicos_fuente "
            "(usgs_id, time_utc, lat, lon, mag, id_nodo, topologia_version) "
            "VALUES (?,?,?,?,?,?,?)",
            ("n1", "2026-01-01 12:30:00.000000", 19.0, -99.0, None, 1, "v1"),
        )
        db.commit()
        refrescar_bloque(db, "2026-01-01 12:00", 1)
        row = db.execute(
            "SELECT sismo_count, chicos_count FROM mat_sismicidad_hora_nodo "
            "WHERE timestamp_blk='2026-01-01 12:00' AND id_nodo=1"
        ).fetchone()
        assert row is None or (row[0] == 0 and row[1] == 0)

    def test_ignora_duplicado_de(self, db):
        _insert_evento(db, "orig", "2026-01-01 12:30:00.000000", 19.0, -99.0, 5.0)
        _insert_evento(db, "dup", "2026-01-01 12:35:00.000000", 19.0, -99.0, 4.8)
        # Marcar dup como duplicado de orig
        db.execute(
            "UPDATE tbl_eventos_sismicos_fuente SET duplicado_de='orig' WHERE usgs_id='dup'"
        )
        db.commit()
        refrescar_bloque(db, "2026-01-01 12:00", 1)
        row = db.execute(
            "SELECT sismo_count FROM mat_sismicidad_hora_nodo "
            "WHERE timestamp_blk='2026-01-01 12:00' AND id_nodo=1"
        ).fetchone()
        assert row[0] == 1  # solo el original cuenta

    def test_ignora_event_type_no_earthquake(self, db):
        _insert_evento(db, "q1", "2026-01-01 12:30:00.000000", 19.0, -99.0, 5.0, event_type="quarry blast")
        _insert_evento(db, "e1", "2026-01-01 12:40:00.000000", 19.0, -99.0, 5.0, event_type="earthquake")
        refrescar_bloque(db, "2026-01-01 12:00", 1)
        row = db.execute(
            "SELECT sismo_count FROM mat_sismicidad_hora_nodo "
            "WHERE timestamp_blk='2026-01-01 12:00' AND id_nodo=1"
        ).fetchone()
        assert row[0] == 1  # solo earthquake cuenta

    def test_bloque_vacio_no_inserta(self, db):
        refrescar_bloque(db, "2026-01-01 12:00", 1)
        row = db.execute(
            "SELECT 1 FROM mat_sismicidad_hora_nodo WHERE timestamp_blk='2026-01-01 12:00' AND id_nodo=1"
        ).fetchone()
        assert row is None

    def test_bloque_que_queda_vacio_se_borra(self, db):
        """Desde el 2026-12-22 el bloque que se queda sin sismos se BORRA: es
        lo que da una reconstrucción. Antes quedaba en ceros (10 filas así en
        producción que la reconstrucción no produce)."""
        _insert_evento(db, "g1", "2026-01-01 12:30:00.000000", 19.0, -99.0, 5.0)
        refrescar_bloque(db, "2026-01-01 12:00", 1)
        # Borrar el evento
        db.execute("DELETE FROM tbl_eventos_sismicos_fuente WHERE usgs_id='g1'")
        db.commit()
        refrescar_bloque(db, "2026-01-01 12:00", 1)
        row = db.execute(
            "SELECT sismo_count, chicos_count, sismo_max_mag FROM mat_sismicidad_hora_nodo "
            "WHERE timestamp_blk='2026-01-01 12:00' AND id_nodo=1"
        ).fetchone()
        assert row is None

    def test_frontera_hora_59_59_999(self, db):
        _insert_evento(db, "g1", "2026-01-01 12:59:59.999000", 19.0, -99.0, 5.0)
        refrescar_bloque(db, "2026-01-01 12:00", 1)
        row = db.execute(
            "SELECT sismo_count FROM mat_sismicidad_hora_nodo "
            "WHERE timestamp_blk='2026-01-01 12:00' AND id_nodo=1"
        ).fetchone()
        assert row[0] == 1

    def test_frontera_hora_00_00_000(self, db):
        _insert_evento(db, "g1", "2026-01-01 13:00:00.000000", 19.0, -99.0, 5.0)
        refrescar_bloque(db, "2026-01-01 13:00", 1)
        row = db.execute(
            "SELECT sismo_count FROM mat_sismicidad_hora_nodo "
            "WHERE timestamp_blk='2026-01-01 13:00' AND id_nodo=1"
        ).fetchone()
        assert row[0] == 1
        # No debe estar en el bloque anterior
        row2 = db.execute(
            "SELECT sismo_count FROM mat_sismicidad_hora_nodo "
            "WHERE timestamp_blk='2026-01-01 12:00' AND id_nodo=1"
        ).fetchone()
        assert row2 is None or row2[0] == 0


class TestReconstruirTodo:
    def test_reconstruir_todo_igual_que_refrescar_bloque(self, db):
        _insert_evento(db, "g1", "2026-01-01 12:10:00.000000", 19.0, -99.0, 5.0)
        _insert_evento(db, "c1", "2026-01-01 12:40:00.000000", 19.0, -99.0, 3.5)
        _insert_evento(db, "g2", "2026-01-01 13:10:00.000000", 19.0, -99.0, 6.0)

        n = reconstruir_todo(db)
        assert n == 2  # dos bloques hora

        row1 = db.execute(
            "SELECT sismo_count, chicos_count, sismo_max_mag FROM mat_sismicidad_hora_nodo "
            "WHERE timestamp_blk='2026-01-01 12:00' AND id_nodo=1"
        ).fetchone()
        assert row1[0] == 1
        assert row1[1] == 1
        assert row1[2] == 5.0

        row2 = db.execute(
            "SELECT sismo_count, chicos_count, sismo_max_mag FROM mat_sismicidad_hora_nodo "
            "WHERE timestamp_blk='2026-01-01 13:00' AND id_nodo=1"
        ).fetchone()
        assert row2[0] == 1
        assert row2[1] == 0
        assert row2[2] == 6.0


class TestMarcarRepetidos:
    def test_marca_preliminar_como_duplicado(self, db):
        # Insertar el definitivo primero
        _insert_evento(db, "def", "2026-01-01 12:30:00.000000", 19.0, -99.0, 5.0)
        # Insertar el preliminar (más viejo, mismo lugar, mag similar)
        _insert_evento(db, "pre", "2026-01-01 12:29:50.000000", 19.0, -99.0, 4.9)
        db.commit()

        # Marcar repetidos del definitivo (recién llegado)
        marcados = marcar_repetidos(db, "def")
        assert len(marcados) == 1
        assert marcados[0][0] == "pre"

        # Verificar que pre tiene duplicado_de = def
        row = db.execute(
            "SELECT duplicado_de FROM tbl_eventos_sismicos_fuente WHERE usgs_id='pre'"
        ).fetchone()
        assert row[0] == "def"

    def test_no_marca_si_lejos_en_tiempo(self, db):
        _insert_evento(db, "a", "2026-01-01 12:00:00.000000", 19.0, -99.0, 5.0)
        _insert_evento(db, "b", "2026-01-01 12:30:00.000000", 19.0, -99.0, 5.0)  # 30 min > 16 seg
        db.commit()
        marcados = marcar_repetidos(db, "b")
        assert len(marcados) == 0

    def test_no_marca_si_lejos_en_distancia(self, db):
        _insert_evento(db, "a", "2026-01-01 12:30:00.000000", 19.0, -99.0, 5.0)
        _insert_evento(db, "b", "2026-01-01 12:30:10.000000", 30.0, -100.0, 5.0)  # > 100 km
        db.commit()
        marcados = marcar_repetidos(db, "b")
        assert len(marcados) == 0

    def test_no_marca_si_dmag_grande(self, db):
        _insert_evento(db, "a", "2026-01-01 12:30:00.000000", 19.0, -99.0, 5.0)
        _insert_evento(db, "b", "2026-01-01 12:30:10.000000", 19.0, -99.0, 3.0)  # dmag=2.0 > 0.6
        db.commit()
        marcados = marcar_repetidos(db, "b")
        assert len(marcados) == 0

    def test_no_marca_si_ya_tiene_duplicado_de(self, db):
        _insert_evento(db, "a", "2026-01-01 12:30:00.000000", 19.0, -99.0, 5.0)
        _insert_evento(db, "b", "2026-01-01 12:30:10.000000", 19.0, -99.0, 4.9)
        db.execute("UPDATE tbl_eventos_sismicos_fuente SET duplicado_de='x' WHERE usgs_id='b'")
        db.commit()
        marcados = marcar_repetidos(db, "a")
        assert len(marcados) == 0  # b ya está marcado, no se toca

    def test_no_marca_event_type_no_earthquake(self, db):
        _insert_evento(db, "a", "2026-01-01 12:30:00.000000", 19.0, -99.0, 5.0, event_type="earthquake")
        _insert_evento(db, "b", "2026-01-01 12:30:10.000000", 19.0, -99.0, 4.9, event_type="quarry blast")
        db.commit()
        marcados = marcar_repetidos(db, "a")
        assert len(marcados) == 0  # b no es earthquake

    def test_gana_recien_llegado(self, db):
        # Insertar preliminar primero
        _insert_evento(db, "pre", "2026-01-01 12:29:50.000000", 19.0, -99.0, 4.9)
        # Insertar definitivo después (gana el recién llegado)
        _insert_evento(db, "def", "2026-01-01 12:30:00.000000", 19.0, -99.0, 5.0)
        db.commit()
        marcados = marcar_repetidos(db, "def")
        assert len(marcados) == 1
        assert marcados[0][0] == "pre"
        row = db.execute("SELECT duplicado_de FROM tbl_eventos_sismicos_fuente WHERE usgs_id='pre'").fetchone()
        assert row[0] == "def"
        # El definitivo no debe estar marcado
        row2 = db.execute("SELECT duplicado_de FROM tbl_eventos_sismicos_fuente WHERE usgs_id='def'").fetchone()
        assert row2[0] is None

    # ── Nuevas pruebas según la tarea 1 ──
    
    def test_misma_red_no_marca(self, db):
        """Misma red (us) no marca: son réplicas reales."""
        _insert_evento(db, "us7000a", "2026-01-01 12:30:00.000000", 19.0, -99.0, 5.0)
        _insert_evento(db, "us7000b", "2026-01-01 12:30:10.000000", 19.0, -99.0, 4.9)
        db.commit()
        marcados = marcar_repetidos(db, "us7000b")
        assert len(marcados) == 0  # misma red → no marca

    def test_red_distinta_marca_aunque_nodo_distinto(self, db):
        """Red distinta marca aunque el nodo sea otro (filtra por tiempo, no por nodo)."""
        _insert_evento(db, "us7000a", "2026-01-01 12:30:00.000000", 19.0, -99.0, 5.0, id_nodo=1)
        _insert_evento(db, "aka2026b", "2026-01-01 12:30:10.000000", 19.01, -99.01, 4.9, id_nodo=2)  # nodo distinto
        db.commit()
        marcados = marcar_repetidos(db, "aka2026b")
        assert len(marcados) == 1
        assert marcados[0][0] == "us7000a"

    def test_ssnmx_pierde(self, db):
        """Excepción: si el recién llegado es ssnmx, gana el que ya estaba."""
        _insert_evento(db, "us7000a", "2026-01-01 12:30:00.000000", 19.0, -99.0, 5.0)
        _insert_evento(db, "ssnmx:2026b", "2026-01-01 12:30:10.000000", 19.0, -99.0, 4.9)
        db.commit()
        marcados = marcar_repetidos(db, "ssnmx:2026b")
        assert len(marcados) == 1
        # El ssnmx (recién llegado) se marca como duplicado del otro
        assert marcados[0][0] == "ssnmx:2026b"
        row = db.execute(
            "SELECT duplicado_de FROM tbl_eventos_sismicos_fuente WHERE usgs_id='ssnmx:2026b'"
        ).fetchone()
        assert row[0] == "us7000a"
        # El us7000a NO debe estar marcado
        row2 = db.execute(
            "SELECT duplicado_de FROM tbl_eventos_sismicos_fuente WHERE usgs_id='us7000a'"
        ).fetchone()
        assert row2[0] is None

    def test_recien_llegado_mag_null_no_marca(self, db):
        """Si el recién llegado trae magnitud NULL, no marca nada."""
        _insert_evento(db, "a", "2026-01-01 12:30:00.000000", 19.0, -99.0, 5.0)
        _insert_evento(db, "b", "2026-01-01 12:30:10.000000", 19.0, -99.0, None)
        db.commit()
        marcados = marcar_repetidos(db, "b")
        assert len(marcados) == 0


class TestPromoverEventosVivos:
    """Tests de integración con promover_eventos_vivos (mantenimiento.py)."""

    def test_promover_mete_sismo_mas_viejo_que_ultimo_guardado(self, db_path):
        from sentinel_omega.infrastructure.pipeline.mantenimiento import promover_eventos_vivos
        from sentinel_omega.core.shared.geometria_uvg import nodo_mas_cercano

        # Crear tabla TBL_HISTORICO_SISMICO
        conn = sqlite3.connect(db_path)
        conn.execute("DROP TABLE IF EXISTS TBL_HISTORICO_SISMICO")
        conn.execute("""
            CREATE TABLE TBL_HISTORICO_SISMICO (
                event_id TEXT, timestamp REAL, lat REAL, lon REAL,
                depth_km REAL, magnitude REAL, mag_type TEXT, region TEXT,
                source TEXT, created_at TEXT
            )
        """)
        conn.commit()

        # Fuente ya tiene un evento reciente
        nodo = nodo_mas_cercano(19.0, -99.0)
        id_nodo = int(nodo["id"])
        _insert_evento(conn, "nuevo", "2026-01-02 12:00:00.000000", 19.0, -99.0, 5.0, id_nodo=id_nodo)

        # Evento VIEJO en vivo (más viejo que el de la fuente)
        import time
        ts_viejo = time.mktime(time.strptime("2026-01-01 10:00:00", "%Y-%m-%d %H:%M:%S"))
        conn.execute(
            "INSERT INTO TBL_HISTORICO_SISMICO (event_id, timestamp, lat, lon, magnitude, source) "
            "VALUES (?,?,?,?,?,'USGS')",
            ("viejo", ts_viejo, 19.0, -99.0, 4.8)
        )
        conn.commit()
        conn.close()

        stats = promover_eventos_vivos(db_path)
        assert stats["eventos_nuevos"] >= 1

    def test_promover_actualiza_magnitud_revisada_y_refresca(self, db_path):
        from sentinel_omega.infrastructure.pipeline.mantenimiento import promover_eventos_vivos
        from sentinel_omega.core.shared.geometria_uvg import nodo_mas_cercano

        conn = sqlite3.connect(db_path)
        conn.execute("DROP TABLE IF EXISTS TBL_HISTORICO_SISMICO")
        conn.execute("""
            CREATE TABLE TBL_HISTORICO_SISMICO (
                event_id TEXT, timestamp REAL, lat REAL, lon REAL,
                depth_km REAL, magnitude REAL, mag_type TEXT, region TEXT,
                source TEXT, created_at TEXT
            )
        """)
        conn.commit()

        nodo = nodo_mas_cercano(19.0, -99.0)
        id_nodo = int(nodo["id"])

        # Evento en vivo con magnitud preliminar
        import time
        ts = time.mktime(time.strptime("2026-01-01 12:00:00", "%Y-%m-%d %H:%M:%S"))
        conn.execute(
            "INSERT INTO TBL_HISTORICO_SISMICO (event_id, timestamp, lat, lon, magnitude, source) "
            "VALUES (?,?,?,?,?,'USGS')",
            ("rev", ts, 19.0, -99.0, 4.5)
        )
        conn.commit()
        conn.close()

        # Primera pasada: inserta con mag 4.5
        stats1 = promover_eventos_vivos(db_path)
        assert stats1["eventos_nuevos"] == 1

        # Segunda pasada: magnitud revisada a 5.0 (delta >= 0.05)
        conn = sqlite3.connect(db_path)
        conn.execute("UPDATE TBL_HISTORICO_SISMICO SET magnitude=5.0 WHERE event_id='rev'")
        conn.commit()
        conn.close()
        stats2 = promover_eventos_vivos(db_path)
        assert stats2["actualizados"] == 1

        # Verificar que la fuente tiene la magnitud actualizada
        conn = sqlite3.connect(db_path)
        row = conn.execute("SELECT mag FROM tbl_eventos_sismicos_fuente WHERE usgs_id='rev'").fetchone()
        conn.close()
        assert row[0] == 5.0

    def test_promover_marca_preliminar(self, db_path):
        from sentinel_omega.infrastructure.pipeline.mantenimiento import promover_eventos_vivos
        from sentinel_omega.core.shared.geometria_uvg import nodo_mas_cercano

        conn = sqlite3.connect(db_path)
        conn.execute("DROP TABLE IF EXISTS TBL_HISTORICO_SISMICO")
        conn.execute("""
            CREATE TABLE TBL_HISTORICO_SISMICO (
                event_id TEXT, timestamp REAL, lat REAL, lon REAL,
                depth_km REAL, magnitude REAL, mag_type TEXT, region TEXT,
                source TEXT, created_at TEXT
            )
        """)
        conn.commit()

        nodo = nodo_mas_cercano(19.0, -99.0)
        id_nodo = int(nodo["id"])

        import time
        ts1 = time.mktime(time.strptime("2026-01-01 12:00:00", "%Y-%m-%d %H:%M:%S"))
        ts2 = time.mktime(time.strptime("2026-01-01 12:00:10", "%Y-%m-%d %H:%M:%S"))

        # Preliminar
        conn.execute(
            "INSERT INTO TBL_HISTORICO_SISMICO (event_id, timestamp, lat, lon, magnitude, source) "
            "VALUES (?,?,?,?,?,'USGS')",
            ("pre", ts1, 19.0, -99.0, 4.9)
        )
        # Definitivo
        conn.execute(
            "INSERT INTO TBL_HISTORICO_SISMICO (event_id, timestamp, lat, lon, magnitude, source) "
            "VALUES (?,?,?,?,?,'USGS')",
            ("def", ts2, 19.0, -99.0, 5.0)
        )
        conn.commit()
        conn.close()

        stats = promover_eventos_vivos(db_path)
        assert stats["eventos_nuevos"] == 2
        assert stats["repetidos"] >= 1

        # Verificar que pre está marcado como duplicado de def
        conn = sqlite3.connect(db_path)
        row = conn.execute("SELECT duplicado_de FROM tbl_eventos_sismicos_fuente WHERE usgs_id='pre'").fetchone()
        conn.close()
        assert row[0] == "def"

    def test_promover_dos_veces_no_cambia_nada(self, db_path):
        from sentinel_omega.infrastructure.pipeline.mantenimiento import promover_eventos_vivos
        from sentinel_omega.core.shared.geometria_uvg import nodo_mas_cercano

        conn = sqlite3.connect(db_path)
        conn.execute("DROP TABLE IF EXISTS TBL_HISTORICO_SISMICO")
        conn.execute("""
            CREATE TABLE TBL_HISTORICO_SISMICO (
                event_id TEXT, timestamp REAL, lat REAL, lon REAL,
                depth_km REAL, magnitude REAL, mag_type TEXT, region TEXT,
                source TEXT, created_at TEXT
            )
        """)
        conn.commit()

        nodo = nodo_mas_cercano(19.0, -99.0)
        id_nodo = int(nodo["id"])
        import time
        ts = time.mktime(time.strptime("2026-01-01 12:00:00", "%Y-%m-%d %H:%M:%S"))
        conn.execute(
            "INSERT INTO TBL_HISTORICO_SISMICO (event_id, timestamp, lat, lon, magnitude, source) "
            "VALUES (?,?,?,?,?,'USGS')",
            ("e1", ts, 19.0, -99.0, 5.0)
        )
        conn.commit()
        conn.close()

        stats1 = promover_eventos_vivos(db_path)
        assert stats1["eventos_nuevos"] == 1

        stats2 = promover_eventos_vivos(db_path)
        assert stats2["eventos_nuevos"] == 0
        assert stats2["actualizados"] == 0
        assert stats2["repetidos"] == 0

    def test_promover_dry_run_no_escribe(self, db_path):
        from sentinel_omega.infrastructure.pipeline.mantenimiento import promover_eventos_vivos
        from sentinel_omega.core.shared.geometria_uvg import nodo_mas_cercano

        conn = sqlite3.connect(db_path)
        conn.execute("DROP TABLE IF EXISTS TBL_HISTORICO_SISMICO")
        conn.execute("""
            CREATE TABLE TBL_HISTORICO_SISMICO (
                event_id TEXT, timestamp REAL, lat REAL, lon REAL,
                depth_km REAL, magnitude REAL, mag_type TEXT, region TEXT,
                source TEXT, created_at TEXT
            )
        """)
        conn.commit()

        nodo = nodo_mas_cercano(19.0, -99.0)
        id_nodo = int(nodo["id"])
        import time
        ts = time.mktime(time.strptime("2026-01-01 12:00:00", "%Y-%m-%d %H:%M:%S"))
        conn.execute(
            "INSERT INTO TBL_HISTORICO_SISMICO (event_id, timestamp, lat, lon, magnitude, source) "
            "VALUES (?,?,?,?,?,'USGS')",
            ("e1", ts, 19.0, -99.0, 5.0)
        )
        conn.commit()
        conn.close()

        stats = promover_eventos_vivos(db_path, dry_run=True)
        assert stats["eventos_nuevos"] == 1
        assert stats["bloques_refrescados"] == 1
        # No debe haber escrito nada
        conn = sqlite3.connect(db_path)
        count = conn.execute("SELECT COUNT(*) FROM tbl_eventos_sismicos_fuente").fetchone()[0]
        conn.close()
        assert count == 0

    def test_metadatos_vacios_no_pisan(self, db_path):
        from sentinel_omega.infrastructure.pipeline.mantenimiento import promover_eventos_vivos
        from sentinel_omega.core.shared.geometria_uvg import nodo_mas_cercano
        from datetime import datetime, timezone

        conn = sqlite3.connect(db_path)
        conn.execute("DROP TABLE IF EXISTS TBL_HISTORICO_SISMICO")
        conn.execute("""
            CREATE TABLE TBL_HISTORICO_SISMICO (
                event_id TEXT, timestamp REAL, lat REAL, lon REAL,
                depth_km REAL, magnitude REAL, mag_type TEXT, region TEXT,
                source TEXT, created_at TEXT
            )
        """)
        conn.commit()

        # Fuente ya tiene evento con metadatos
        nodo = nodo_mas_cercano(19.0, -99.0)
        id_nodo = int(nodo["id"])
        # Usar UTC explícito para evitar problemas de timezone
        time_utc = "2026-01-01 12:00:00.000000"
        ts = datetime.strptime(time_utc[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
        _insert_evento(conn, "e1", time_utc, 19.0, -99.0, 5.0, id_nodo=id_nodo)
        conn.execute("UPDATE tbl_eventos_sismicos_fuente SET depth_km=10.0, mag_type='mw', place='Mexico' WHERE usgs_id='e1'")
        conn.commit()

        # Vivo trae metadatos vacíos - mismo timestamp exacto
        conn.execute(
            "INSERT INTO TBL_HISTORICO_SISMICO (event_id, timestamp, lat, lon, magnitude, depth_km, mag_type, region, source) "
            "VALUES (?,?,?,?,?,?,?,?,'USGS')",
            ("e1", ts, 19.0, -99.0, 5.0, None, "", "")
        )
        conn.commit()
        conn.close()

        stats = promover_eventos_vivos(db_path)
        assert stats["actualizados"] == 0  # sin cambios significativos

        # Los metadatos originales deben conservarse
        conn = sqlite3.connect(db_path)
        row = conn.execute("SELECT depth_km, mag_type, place FROM tbl_eventos_sismicos_fuente WHERE usgs_id='e1'").fetchone()
        conn.close()
        assert row[0] == 10.0
        assert row[1] == 'mw'
        assert row[2] == 'Mexico'

    def test_no_promueve_red_preliminar_pt(self, db_path):
        """No promueve ids de centros de aviso de tsunami (pt, at)."""
        from sentinel_omega.infrastructure.pipeline.mantenimiento import promover_eventos_vivos
        from sentinel_omega.core.shared.geometria_uvg import nodo_mas_cercano

        conn = sqlite3.connect(db_path)
        conn.execute("DROP TABLE IF EXISTS TBL_HISTORICO_SISMICO")
        conn.execute("""
            CREATE TABLE TBL_HISTORICO_SISMICO (
                event_id TEXT, timestamp REAL, lat REAL, lon REAL,
                depth_km REAL, magnitude REAL, mag_type TEXT, region TEXT,
                source TEXT, created_at TEXT
            )
        """)
        conn.commit()

        import time
        ts = time.mktime(time.strptime("2026-01-01 12:00:00", "%Y-%m-%d %H:%M:%S"))
        # Evento con red 'pt' (Pacific Tsunami Warning Center)
        conn.execute(
            "INSERT INTO TBL_HISTORICO_SISMICO (event_id, timestamp, lat, lon, magnitude, source) "
            "VALUES (?,?,?,?,?,'USGS')",
            ("pt2026abcd", ts, 19.0, -99.0, 7.0)
        )
        conn.commit()
        conn.close()

        stats = promover_eventos_vivos(db_path)
        assert stats["eventos_nuevos"] == 0
        assert stats["omitidos"] == 1

        # Verificar que no se insertó en la fuente
        conn = sqlite3.connect(db_path)
        count = conn.execute("SELECT COUNT(*) FROM tbl_eventos_sismicos_fuente WHERE usgs_id='pt2026abcd'").fetchone()[0]
        conn.close()
        assert count == 0

    def test_no_promueve_red_preliminar_at(self, db_path):
        """No promueve ids de centros de aviso de tsunami (at)."""
        from sentinel_omega.infrastructure.pipeline.mantenimiento import promover_eventos_vivos
        from sentinel_omega.core.shared.geometria_uvg import nodo_mas_cercano

        conn = sqlite3.connect(db_path)
        conn.execute("DROP TABLE IF EXISTS TBL_HISTORICO_SISMICO")
        conn.execute("""
            CREATE TABLE TBL_HISTORICO_SISMICO (
                event_id TEXT, timestamp REAL, lat REAL, lon REAL,
                depth_km REAL, magnitude REAL, mag_type TEXT, region TEXT,
                source TEXT, created_at TEXT
            )
        """)
        conn.commit()

        import time
        ts = time.mktime(time.strptime("2026-01-01 12:00:00", "%Y-%m-%d %H:%M:%S"))
        # Evento con red 'at' (US National Tsunami Warning Center)
        conn.execute(
            "INSERT INTO TBL_HISTORICO_SISMICO (event_id, timestamp, lat, lon, magnitude, source) "
            "VALUES (?,?,?,?,?,'USGS')",
            ("at2026abcd", ts, 19.0, -99.0, 7.0)
        )
        conn.commit()
        conn.close()

        stats = promover_eventos_vivos(db_path)
        assert stats["eventos_nuevos"] == 0
        assert stats["omitidos"] == 1

        conn = sqlite3.connect(db_path)
        count = conn.execute("SELECT COUNT(*) FROM tbl_eventos_sismicos_fuente WHERE usgs_id='at2026abcd'").fetchone()[0]
        conn.close()
        assert count == 0

    def test_no_toca_duplicado_de_retiraado_usgs(self, db_path):
        """Una fila con duplicado_de='RETIRADO_USGS' no se toca nunca."""
        from sentinel_omega.infrastructure.pipeline.mantenimiento import promover_eventos_vivos
        from sentinel_omega.core.shared.geometria_uvg import nodo_mas_cercano

        conn = sqlite3.connect(db_path)
        conn.execute("DROP TABLE IF EXISTS TBL_HISTORICO_SISMICO")
        conn.execute("""
            CREATE TABLE TBL_HISTORICO_SISMICO (
                event_id TEXT, timestamp REAL, lat REAL, lon REAL,
                depth_km REAL, magnitude REAL, mag_type TEXT, region TEXT,
                source TEXT, created_at TEXT
            )
        """)
        conn.commit()

        # Insertar evento en fuente con duplicado_de = 'RETIRADO_USGS'
        _insert_evento(conn, "orig", "2026-01-01 12:30:00.000000", 19.0, -99.0, 5.0)
        _insert_evento(conn, "dup", "2026-01-01 12:30:10.000000", 19.0, -99.0, 4.9)
        conn.execute("UPDATE tbl_eventos_sismicos_fuente SET duplicado_de='RETIRADO_USGS' WHERE usgs_id='dup'")
        conn.commit()

        import time
        ts = time.mktime(time.strptime("2026-01-01 12:30:10", "%Y-%m-%d %H:%M:%S"))
        # Vivo trae el mismo evento 'dup' con magnitud distinta
        conn.execute(
            "INSERT INTO TBL_HISTORICO_SISMICO (event_id, timestamp, lat, lon, magnitude, source) "
            "VALUES (?,?,?,?,?,'USGS')",
            ("dup", ts, 19.0, -99.0, 5.5)
        )
        conn.commit()
        conn.close()

        stats = promover_eventos_vivos(db_path)
        # No debe actualizar porque duplicado_de no es NULL
        assert stats["actualizados"] == 0

        # Verificar que la magnitud original se conserva
        conn = sqlite3.connect(db_path)
        row = conn.execute("SELECT mag FROM tbl_eventos_sismicos_fuente WHERE usgs_id='dup'").fetchone()
        conn.close()
        assert row[0] == 4.9  # magnitud original, no la del vivo (5.5)


class TestChicosCountNullEnBloquesViejos:
    """chicos_count debe ser NULL en bloques viejos (no recalculados)."""

    def test_chicos_count_null_en_bloque_sin_recalcular(self, db):
        """Al crear la columna chicos_count sin DEFAULT, bloques existentes tienen NULL."""
        # Simular migración: tabla YA existe con datos, se añade columna sin DEFAULT
        db.execute("DROP TABLE tbl_historico_sismico_raw")
        db.execute("""
            CREATE TABLE tbl_historico_sismico_raw (
                timestamp_blk TEXT NOT NULL,
                id_nodo INTEGER NOT NULL,
                sismo_count INTEGER DEFAULT 0,
                chicos_count INTEGER,  -- sin DEFAULT
                sismo_max_mag REAL,
                PRIMARY KEY (timestamp_blk, id_nodo)
            )
        """)
        db.commit()
        
        # Insertar fila directamente (simulando dato existente ANTES de la migración)
        # Sin especificar chicos_count -> debe quedar NULL
        db.execute(
            "INSERT INTO tbl_historico_sismico_raw (timestamp_blk, id_nodo, sismo_count, sismo_max_mag) "
            "VALUES (?, ?, ?, ?)",
            ("2026-01-01 12:00", 1, 1, 5.0)
        )
        db.commit()
        
        # El bloque existente debe tener chicos_count = NULL (no 0)
        row = db.execute(
            "SELECT chicos_count FROM tbl_historico_sismico_raw "
            "WHERE timestamp_blk='2026-01-01 12:00' AND id_nodo=1"
        ).fetchone()
        assert row[0] is None  # NULL = no medido


class TestRasgosPorTamano:
    """Tests para rasgos_por_tamano."""

    @pytest.fixture
    def db_con_eventos(self, db):
        """Base con eventos sísmicos en diferentes rangos de tiempo y magnitud."""
        # Eventos para nodo 1
        # Grandes (M≥4.5) en últimos 7 días: 2 eventos (M5.0, M5.5)
        _insert_evento(db, "g1", "2026-01-05 12:00:00", 19.0, -99.0, 5.0, id_nodo=1)
        _insert_evento(db, "g2", "2026-01-03 12:00:00", 19.0, -99.0, 5.5, id_nodo=1)
        # Grandes en últimos 30 días: +3 eventos (M4.5, M6.0, M4.8) = 5 total
        _insert_evento(db, "g3", "2025-12-20 12:00:00", 19.0, -99.0, 4.5, id_nodo=1)
        _insert_evento(db, "g4", "2025-12-15 12:00:00", 19.0, -99.0, 6.0, id_nodo=1)
        _insert_evento(db, "g5", "2025-12-10 12:00:00", 19.0, -99.0, 4.8, id_nodo=1)
        # Grandes en anual (395-30 días antes): 10 eventos
        for i in range(10):
            _insert_evento(db, f"ga{i}", f"2025-06-{10+i:02d} 12:00:00", 19.0, -99.0, 4.5 + i*0.1, id_nodo=1)
        
        # Chicos (2.5≤M<4.5) en últimos 7 días: 3 eventos
        _insert_evento(db, "c1", "2026-01-05 12:00:00", 19.0, -99.0, 3.0, id_nodo=1)
        _insert_evento(db, "c2", "2026-01-04 12:00:00", 19.0, -99.0, 3.5, id_nodo=1)
        _insert_evento(db, "c3", "2026-01-02 12:00:00", 19.0, -99.0, 4.0, id_nodo=1)
        # Chicos en últimos 30 días: +7 eventos = 10 total
        for i in range(7):
            _insert_evento(db, f"c{i+4}", f"2025-12-{20+i:02d} 12:00:00", 19.0, -99.0, 2.5 + i*0.2, id_nodo=1)
        # Chicos en anual: 50 eventos
        for i in range(50):
            _insert_evento(db, f"ca{i}", f"2025-06-{10+i:02d} 12:00:00", 19.0, -99.0, 2.5 + i*0.01, id_nodo=1)
        
        # Eventos para nodo 2 (menos activos)
        _insert_evento(db, "g_n2", "2026-01-05 12:00:00", 20.0, -100.0, 5.0, id_nodo=2)
        _insert_evento(db, "c_n2", "2026-01-05 12:00:00", 20.0, -100.0, 3.0, id_nodo=2)
        
        db.commit()
        return db

    def test_rasgos_grandes_basicos(self, db_con_eventos):
        """Rasgos básicos para grandes: conteos y máximos en 7 y 30 días."""
        from sentinel_omega.core.sismicidad import rasgos_por_tamano
        
        # ts_evento = 2026-01-06 (después de todos los eventos de prueba)
        rasgos = rasgos_por_tamano(db_con_eventos, "2026-01-06 12:00", 1)
        
        # Grandes: 2 en 7d, 5 en 30d, 10 en anual (solo los 10 de junio, 395-30 días antes)
        assert rasgos["grandes_n7"] == 2.0
        assert rasgos["grandes_max7"] == pytest.approx(5.5)
        assert rasgos["grandes_n30"] == 5.0
        assert rasgos["grandes_max30"] == pytest.approx(6.0)
        assert rasgos["grandes_anual"] == 10.0  # solo los 10 de junio (395-30 días)

    def test_rasgos_chicos_basicos(self, db_con_eventos):
        """Rasgos básicos para chicos: conteos y máximos en 7 y 30 días."""
        from sentinel_omega.core.sismicidad import rasgos_por_tamano
        
        rasgos = rasgos_por_tamano(db_con_eventos, "2026-01-06 12:00", 1)
        
        # Chicos: 3 en 7d (max 4.0), 10 en 30d (max 4.0), 50 en anual (solo los 50 de junio)
        assert rasgos["chicos_n7"] == 3.0
        assert rasgos["chicos_max7"] == pytest.approx(4.0)
        assert rasgos["chicos_n30"] == 10.0
        assert rasgos["chicos_max30"] == pytest.approx(4.0)
        assert rasgos["chicos_anual"] == 50.0

    def test_rasgos_z_scores(self, db_con_eventos):
        """Z-scores para grandes y chicos."""
        from sentinel_omega.core.sismicidad import rasgos_por_tamano
        
        rasgos = rasgos_por_tamano(db_con_eventos, "2026-01-06 12:00", 1)
        
        for g, n7, n30, anual in (("grandes", 2, 5, 10), ("chicos", 3, 10, 50)):
            for n, d in ((n7, 7), (n30, 30)):
                e = anual * d / 365
                assert rasgos[f"{g}_z{d}"] == pytest.approx((n - e) / (e + 1) ** .5)

    def test_rasgos_aceleracion(self, db_con_eventos):
        """Aceleración para grandes y chicos."""
        from sentinel_omega.core.sismicidad import rasgos_por_tamano
        
        rasgos = rasgos_por_tamano(db_con_eventos, "2026-01-06 12:00", 1)
        
        for g, n7, n30 in (("grandes", 2, 5), ("chicos", 3, 10)):
            assert rasgos[f"{g}_acel"] == pytest.approx(
                np.log((n7 + .5) / 7) - np.log((n30 - n7 + .5) / 23))

    def test_lo_anterior_a_395_dias_no_cuenta(self, db_con_eventos):
        """El ritmo normal es el último año del nodo, no toda su historia."""
        from sentinel_omega.core.sismicidad import rasgos_por_tamano

        antes = rasgos_por_tamano(db_con_eventos, "2026-01-06 12:00", 1)
        for i in range(40):
            _insert_evento(db_con_eventos, f"v{i}", "2024-12-06 12:00:00", 19.0,
                           -99.0, 3.0 + (i % 2) * 2, id_nodo=1)
        assert rasgos_por_tamano(db_con_eventos, "2026-01-06 12:00", 1) == antes

    def test_nodo_callado_se_mide_en_cero(self, db_con_eventos):
        """Cero sismos es un dato; el máximo de cero sismos, no."""
        from sentinel_omega.core.sismicidad import rasgos_por_tamano

        r = rasgos_por_tamano(db_con_eventos, "2026-01-06 12:00", 99)
        assert r["chicos_medidos"] == 1.0
        assert r["grandes_n7"] == r["chicos_n336h"] == r["chicos_z30"] == 0.0
        assert not [k for k in r if "_max" in k]

    def test_rasgos_ventanas_extra_chicos(self, db_con_eventos):
        """Ventanas extra para chicos: 336h y 72h."""
        from sentinel_omega.core.sismicidad import rasgos_por_tamano
        
        rasgos = rasgos_por_tamano(db_con_eventos, "2026-01-06 12:00", 1)
        
        # Desde el 23-dic 12:00: los del 23 al 26 (4) y los 3 de enero.
        assert rasgos["chicos_n336h"] == 7.0
        assert rasgos["chicos_max336h"] == pytest.approx(4.0)
        assert rasgos["chicos_n72h"] == 2.0

    def test_chicos_medidos_cobertura(self, db_con_eventos):
        """chicos_medidos = 1.0 si ts_evento >= CHICOS_DESDE + 395 días."""
        from sentinel_omega.core.sismicidad import rasgos_por_tamano, CHICOS_DESDE
        from datetime import datetime, timedelta
        
        # Fecha bien posterior a 2013-01-01 + 395 días
        rasgos = rasgos_por_tamano(db_con_eventos, "2026-01-06 12:00", 1)
        assert rasgos["chicos_medidos"] == 1.0
        
        # Fecha ANTES de la cobertura (simular evento en 2013)
        # Necesitamos eventos en esa época
        db2 = db_con_eventos
        # Limpiar y poner eventos viejos
        db2.execute("DELETE FROM tbl_eventos_sismicos_fuente")
        _insert_evento(db2, "old1", "2013-02-01 12:00:00", 19.0, -99.0, 3.0, id_nodo=1)
        _insert_evento(db2, "old2", "2013-02-01 12:00:00", 19.0, -99.0, 4.0, id_nodo=1)
        db2.commit()
        
        # 2013-02-01 es ANTES de 2013-01-01 + 395 días (~2014-01-31)
        rasgos_viejos = rasgos_por_tamano(db2, "2013-02-01 12:00", 1)
        assert {k: v for k, v in rasgos_viejos.items() if "chicos" in k} == {
            "chicos_medidos": 0.0}
        assert rasgos_viejos["grandes_n7"] == 0.0

    def test_excluye_evento_mismo_tiempo(self, db_con_eventos):
        """El sismo a predecir (time_utc == ts_evento) NO entra en los conteos."""
        from sentinel_omega.core.sismicidad import rasgos_por_tamano
        
        # Evento exactamente a la hora del ts_evento
        db_con_eventos.execute(
            "INSERT INTO tbl_eventos_sismicos_fuente "
            "(usgs_id, time_utc, lat, lon, mag, id_nodo, topologia_version) "
            "VALUES (?,?,?,?,?,?,?)",
            ("exacto", "2026-01-06 12:00:00", 19.0, -99.0, 5.0, 1, "v1")
        )
        db_con_eventos.commit()
        
        rasgos = rasgos_por_tamano(db_con_eventos, "2026-01-06 12:00", 1)
        # El evento a las 12:00 NO debe contar (time_utc < ts_evento estricto)
        assert rasgos["grandes_n7"] == 2.0  # solo los 2 anteriores

    def test_ignora_duplicados_y_no_earthquake(self, db_con_eventos):
        """Ignora eventos con duplicado_de y event_type != earthquake."""
        from sentinel_omega.core.sismicidad import rasgos_por_tamano
        
        db = db_con_eventos
        # Marcar uno como duplicado
        db.execute("UPDATE tbl_eventos_sismicos_fuente SET duplicado_de='g1' WHERE usgs_id='g2'")
        # Cambiar uno a quarry blast
        db.execute("UPDATE tbl_eventos_sismicos_fuente SET event_type='quarry blast' WHERE usgs_id='g3'")
        db.commit()
        
        rasgos = rasgos_por_tamano(db, "2026-01-06 12:00", 1)
        # g2 (duplicado) y g3 (no earthquake) no deben contar
        assert rasgos["grandes_n7"] == 1.0  # solo g1
        assert rasgos["grandes_n30"] == 3.0  # g1, g4, g5 (g2 dup, g3 no earthquake)

    def test_fecha_con_segundos_y_microsegundos(self, db_con_eventos):
        """Normaliza timestamps con segundos y microsegundos."""
        from sentinel_omega.core.sismicidad import rasgos_por_tamano
        
        # Mismo test con diferentes formatos de fecha
        r1 = rasgos_por_tamano(db_con_eventos, "2026-01-06 12:00", 1)
        r2 = rasgos_por_tamano(db_con_eventos, "2026-01-06 12:00:00", 1)
        r3 = rasgos_por_tamano(db_con_eventos, "2026-01-06 12:00:00.123456", 1)
        
        assert r1 == r2 == r3

    def test_tabla_inexistente_devuelve_vacio(self, db):
        """Si falta la tabla, devuelve dict vacío."""
        from sentinel_omega.core.sismicidad import rasgos_por_tamano
        
        db.execute("DROP TABLE tbl_eventos_sismicos_fuente")
        db.commit()
        
        rasgos = rasgos_por_tamano(db, "2026-01-06 12:00", 1)
        assert rasgos == {}

    def test_sin_columna_duplicado_de_funciona(self, db):
        """Si falta columna duplicado_de, funciona sin ese filtro."""
        from sentinel_omega.core.sismicidad import rasgos_por_tamano
        
        db.execute("DROP TABLE tbl_eventos_sismicos_fuente")
        db.execute("""
            CREATE TABLE tbl_eventos_sismicos_fuente (
                usgs_id TEXT PRIMARY KEY,
                time_utc TEXT NOT NULL,
                lat REAL NOT NULL,
                lon REAL NOT NULL,
                mag REAL,
                id_nodo INTEGER NOT NULL,
                topologia_version TEXT NOT NULL,
                event_type TEXT
                -- SIN duplicado_de
            )
        """)
        _insert_evento(db, "e1", "2026-01-05 12:00:00", 19.0, -99.0, 5.0, id_nodo=1)
        _insert_evento(db, "e2", "2026-01-04 12:00:00", 19.0, -99.0, 3.0, id_nodo=1)
        db.commit()
        
        rasgos = rasgos_por_tamano(db, "2026-01-06 12:00", 1)
        assert rasgos["grandes_n7"] == 1.0
        assert rasgos["chicos_n7"] == 1.0