"""Un fallo real de la base no puede pasar por «todavía no hay datos»."""

import json
import sqlite3

import pytest

from sentinel_omega.core.errores_sql import falta_esquema
from sentinel_omega.core.firmas import bandas
from sentinel_omega.core.firmas import signature_engine as se
from sentinel_omega.core.juez import pesos
from sentinel_omega.infrastructure.messaging.alert_queue import AlertQueue
from sentinel_omega.infrastructure.pipeline import entrenamiento as ent


class BaseBloqueada:
    """Conexión que falla como una base ocupada por otro proceso."""

    def __init__(self, real=None, si_contiene=""):
        self.real, self.clave = real, si_contiene

    def execute(self, sql, *a):
        if self.clave in sql:
            raise sqlite3.OperationalError("database is locked")
        return self.real.execute(sql, *a)

    def close(self):
        pass


def test_solo_la_tabla_o_columna_ausente_es_benigna():
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE t (a)")
    for sql in ("SELECT * FROM nada", "SELECT b FROM t"):
        with pytest.raises(sqlite3.OperationalError) as e:
            c.execute(sql)
        assert falta_esquema(e.value)
    assert not falta_esquema(sqlite3.OperationalError("database is locked"))
    assert not falta_esquema(sqlite3.OperationalError("disk I/O error"))
    assert not falta_esquema(ValueError("no such table"))


LECTORES_PESOS = [
    pesos.cargar_pesos,
    pesos.bots_sin_evidencia,
    lambda c: pesos.merito_relativo(c, "beta1"),
    pesos.pesos_por_merito,
    pesos.competencia_por_clase,
    pesos.tendencia_competencia,
]


@pytest.mark.parametrize("leer", LECTORES_PESOS)
def test_pesos_con_base_bloqueada_no_devuelven_vacio(leer):
    with pytest.raises(sqlite3.OperationalError, match="locked"):
        leer(BaseBloqueada())


@pytest.mark.parametrize("leer", LECTORES_PESOS)
def test_pesos_en_base_nueva_siguen_sin_fallar(leer):
    assert not leer(sqlite3.connect(":memory:"))


@pytest.mark.parametrize("f", [ent.ultimo_bloque_aprendido,
                               ent.ultimo_bloque_no_sismico_aprendido])
def test_aprendizaje_diario_no_reinicia_con_base_bloqueada(monkeypatch, f):
    monkeypatch.setattr(ent, "conexion_de_lote", lambda p: BaseBloqueada())
    with pytest.raises(sqlite3.OperationalError, match="locked"):
        f("x.db")
    monkeypatch.setattr(ent, "conexion_de_lote", lambda p: sqlite3.connect(":memory:"))
    assert f("x.db") is None


def test_filtro_de_exigibles_no_lee_todas_si_falla():
    with pytest.raises(sqlite3.OperationalError, match="locked"):
        se._filtro_exigible(BaseBloqueada())
    assert se._filtro_exigible(sqlite3.connect(":memory:")) == ""


@pytest.mark.parametrize("tabla", [
    "AVG(vix)", "tbl_desgasificacion_raw", "tbl_cobertura_satelital",
    "FROM tbl_trends_vivo", "tbl_delta_cross", "tbl_xray_historico", "tbl_xray_vivo",
])
def test_rasgos_no_se_omiten_por_una_base_bloqueada(tmp_path, tabla):
    from sentinel_omega.infrastructure.database.schema import init_database
    ruta = str(tmp_path / "x.db")
    init_database(ruta)
    from sentinel_omega.infrastructure.pipeline.backcast import _init_backcast_tables
    real = sqlite3.connect(ruta)
    _init_backcast_tables(real)
    real.execute("INSERT INTO tbl_clima_espacial_raw (timestamp_blk, bz_promedio, "
                 "kp_promedio) VALUES ('2026-11-30 12:00', -1.0, 2.0)")
    assert se.extraer_features_ventana(real, "2026-12-01 00:00", 1)
    with pytest.raises(sqlite3.OperationalError, match="locked"):
        se.extraer_features_ventana(
            BaseBloqueada(real, tabla), "2026-12-01 00:00", 1)


def test_bandas_conservan_lo_cargado_si_la_base_falla(monkeypatch):
    monkeypatch.setattr(bandas, "_DOMINIOS", {"beta1": "previo"})
    monkeypatch.setattr(bandas, "UMBRAL_QUORUM", {"beta1": 0.7})
    monkeypatch.setattr(bandas, "_CARGADO", False)
    with pytest.raises(sqlite3.OperationalError):
        bandas.recalcular_dominios(BaseBloqueada())
    with pytest.raises(sqlite3.OperationalError):
        bandas.cargar_umbrales_quorum(BaseBloqueada())
    assert bandas._DOMINIOS == {"beta1": "previo"}
    assert bandas.UMBRAL_QUORUM == {"beta1": 0.7}
    assert bandas._CARGADO is False


def test_cola_ilegible_se_aparta_y_no_se_borra(tmp_path, caplog):
    ruta = tmp_path / "alert_queue.json"
    q = AlertQueue(str(ruta))
    ruta.write_text('[{"id": "1", "title": "aviso"', encoding="utf-8")
    assert q._read_all() == []
    aparte = list(tmp_path.glob("alert_queue.json.ilegible-*"))
    assert len(aparte) == 1 and "aviso" in aparte[0].read_text(encoding="utf-8")
    assert "ilegible" in caplog.text


def test_cola_que_no_se_puede_leer_no_se_sobrescribe(tmp_path, monkeypatch):
    ruta = tmp_path / "alert_queue.json"
    q = AlertQueue(str(ruta))
    ruta.write_text(json.dumps([{"id": "1"}]), encoding="utf-8")
    from pathlib import Path
    with monkeypatch.context() as m:
        def falla(self, *a, **k):
            raise PermissionError("sin permiso")
        m.setattr(Path, "read_text", falla)
        with pytest.raises(PermissionError):
            q._read_all()
    assert q._read_all() == [{"id": "1"}]


def test_protones_sin_dato_quedan_null(tmp_path):
    from sentinel_omega.infrastructure.database.repository import SentinelRepository
    from sentinel_omega.infrastructure.database.schema import get_connection, init_database
    ruta = str(tmp_path / "x.db")
    init_database(ruta)
    conn = get_connection(ruta)
    SentinelRepository(ruta).insert_precursor_cosmico(bz=1.0)
    assert conn.execute("SELECT protones FROM TBL_PRECURSORES_COSMICOS").fetchone()[0] is None
