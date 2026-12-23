"""Tests de la figura de cimática dinámica (lógica V1 en los reportes).

Decisión de Elán 2026-11-13 ~02:01; diseño del Vigía
(DISENO_INTEGRACION_CIMATICA_V1_2026-11-13.md §§0-5).
"""

import hashlib
import importlib.util
import time
from datetime import datetime, timezone
from pathlib import Path

import cv2
import pytest

from sentinel_omega.core.firmas.cimatica import clave_hash
from sentinel_omega.infrastructure.database.schema import init_database
from sentinel_omega.infrastructure.messaging.charts import (
    _colores_cimatica_por_lag,
    _pie_cimatica_dinamica,
    cimatica_dinamica,
)

RAIZ = Path(__file__).resolve().parents[2]


@pytest.fixture
def charts_dir(tmp_path, monkeypatch):
    import sentinel_omega.infrastructure.messaging.charts as charts

    monkeypatch.setattr(charts, "CHARTS_DIR", tmp_path)
    return tmp_path


@pytest.fixture
def db(tmp_path):
    conn = init_database(str(tmp_path / "test_cimatica_dinamica.db"))
    conn.create_function("clave_hash", 1, clave_hash)
    yield conn
    conn.close()


def _cargar_reporte_periodico():
    spec = importlib.util.spec_from_file_location(
        "reporte_periodico", RAIZ / "deploy" / "reporte_periodico.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestColoresPorLag:

    def test_verde_desde_60(self):
        assert _colores_cimatica_por_lag(72)[0] == (0, 255, 0)
        assert _colores_cimatica_por_lag(60)[0] == (0, 255, 0)

    def test_amarillo_desde_36(self):
        assert _colores_cimatica_por_lag(48)[0] == (0, 255, 255)
        assert _colores_cimatica_por_lag(36)[0] == (0, 255, 255)

    def test_rojo_por_debajo(self):
        assert _colores_cimatica_por_lag(24)[0] == (0, 0, 255)
        assert _colores_cimatica_por_lag(0)[0] == (0, 0, 255)


class TestPie:

    def test_cuatro_lineas_en_orden(self):
        lineas = _pie_cimatica_dinamica("sismico", 48, "GLOBAL", 3.0)
        assert lineas[0] == "SENTINEL OMEGA | CIMATICA DINAMICA"
        assert lineas[1] == "Tono: sismico | Lag: 48h"
        assert lineas[2] == "Zona: GLOBAL"
        assert lineas[3] == "Indice Precursor: 3.0000"

    def test_zona_se_trunca_a_45(self):
        lineas = _pie_cimatica_dinamica("sismico", 48, "X" * 60, 3.0)
        assert lineas[2] == "Zona: " + "X" * 45

    def test_sin_frecuencia_en_el_pie(self):
        # Anti-P1: el pie lleva el tono medido, nunca "Frecuencia: ... Hz".
        lineas = _pie_cimatica_dinamica("sismico", 48, "GLOBAL", 3.0)
        assert not any("Frecuencia" in ln for ln in lineas)
        assert not any("Hz" in ln for ln in lineas)


class TestFigura:

    def test_genera_600x720_y_existe(self, charts_dir):
        ruta = cimatica_dinamica("sismico", 48, "GLOBAL", 3.0)
        assert ruta is not None
        assert ruta.exists()
        img = cv2.imread(str(ruta))
        assert img is not None
        assert img.shape[1] == 600 and img.shape[0] == 720

    def test_color_amarillo_para_lag_48(self, charts_dir):
        ruta = cimatica_dinamica("sismico", 48, "GLOBAL", 3.0)
        img = cv2.imread(str(ruta))
        # La línea divisoria (y=600) lleva el color base exacto: amarillo BGR.
        assert tuple(int(v) for v in img[600, 300]) == (0, 255, 255)

    def test_reproducible_mismo_sha256(self, charts_dir):
        ruta1 = cimatica_dinamica("sismico", 48, "GLOBAL", 3.0)
        h1 = hashlib.sha256(ruta1.read_bytes()).hexdigest()
        time.sleep(1.1)  # el nombre lleva el timestamp: otra corrida, otro archivo
        ruta2 = cimatica_dinamica("sismico", 48, "GLOBAL", 3.0)
        h2 = hashlib.sha256(ruta2.read_bytes()).hexdigest()
        assert h1 == h2

    def test_sin_familia_no_genera(self, charts_dir):
        assert cimatica_dinamica("", 48, "GLOBAL", 3.0) is None
        assert cimatica_dinamica(None, 48, "GLOBAL", 3.0) is None


class TestCableado:

    def test_patron_top_es_el_mas_frecuente(self, db):
        rp = _cargar_reporte_periodico()
        ahora = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        db.execute(
            "INSERT INTO tbl_cimatica_patrones "
            "(clave, clave_h, ambito, id_nodo, event_class, frecuencia, ultima_vez) "
            "VALUES ('VIEJO', clave_hash('VIEJO'), 'general', NULL, 'SISMO_M3', 5, ?)",
            (ahora,),
        )
        db.execute(
            "INSERT INTO tbl_cimatica_patrones "
            "(clave, clave_h, ambito, id_nodo, event_class, frecuencia, ultima_vez) "
            "VALUES ('TOP', clave_hash('TOP'), 'general', NULL, 'SISMO_M3', 147, ?)",
            (ahora,),
        )
        db.execute(
            "INSERT INTO tbl_cimatica_patrones "
            "(clave, clave_h, ambito, id_nodo, event_class, frecuencia, ultima_vez) "
            "VALUES ('CHICO', clave_hash('CHICO'), 'general', NULL, 'SISMO_M3', 1, ?)",
            (ahora,),
        )
        db.commit()
        top = rp._patron_top_cimatica(db)
        assert top is not None
        assert top[1] == "TOP" and top[5] == 147

    def test_sin_patron_con_frecuencia_minima(self, db):
        rp = _cargar_reporte_periodico()
        ahora = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        db.execute(
            "INSERT INTO tbl_cimatica_patrones "
            "(clave, clave_h, ambito, id_nodo, event_class, frecuencia, ultima_vez) "
            "VALUES ('SOLO1', clave_hash('SOLO1'), 'general', NULL, 'SISMO_M3', 1, ?)",
            (ahora,),
        )
        db.commit()
        assert rp._patron_top_cimatica(db) is None

    def test_zona_general_y_nodo(self, db):
        rp = _cargar_reporte_periodico()
        assert rp._zona_patron(db, "general", None) == "GLOBAL"
        db.execute(
            "INSERT INTO TBL_NODOS_TOPOLOGIA (node_id, nombre, lat, lon, tipo) "
            "VALUES (19, 'Tlaxcala', 19.3, -98.2, 'real')"
        )
        db.commit()
        assert rp._zona_patron(db, "nodo", 19) == "Tlaxcala"
        assert rp._zona_patron(db, "nodo", 999) == "NODO 999"

    def test_sin_tono_no_hay_figura(self, db):
        # DB temporal sin centroides: tono_actual() da None -> sin figura,
        # el reporte sigue (None visible, no fabricado).
        rp = _cargar_reporte_periodico()
        ahora = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        db.execute(
            "INSERT INTO tbl_cimatica_patrones "
            "(clave, clave_h, ambito, id_nodo, event_class, frecuencia, ultima_vez) "
            "VALUES ('TOP', clave_hash('TOP'), 'general', NULL, 'SISMO_M3', 147, ?)",
            (ahora,),
        )
        db.commit()
        assert rp._figura_cimatica_dinamica(db) is None
