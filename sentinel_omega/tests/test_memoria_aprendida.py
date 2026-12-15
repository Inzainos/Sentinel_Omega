"""Un entrenamiento completo parte de cero (regla del Capitán, 2026-12-15).

A2/A5 entrenaron encima de los pesos y patrones anteriores, y el rebuild habría
borrado 6,352 predicciones en vivo apartadas como fase 'pre_*'.
"""
import importlib.util
import sqlite3
import sys
from pathlib import Path

import pytest

from sentinel_omega.core import memoria_aprendida as ma
from sentinel_omega.core.marca_entrenamiento import (
    entrenamiento_incompleto, marca_de_entrenamiento,
)

REPO = Path(__file__).resolve().parents[2]
REALES = ("viva", "pre_pre_3ba862b45a4a54ce_20261214_155016",
          "pre_memoria_parcial_20261215")


def _db(tmp_path, sin=()):
    ruta = tmp_path / "m.db"
    c = sqlite3.connect(ruta)
    for tabla, _ in ma.MEMORIA:
        if tabla not in sin:
            c.execute(f"CREATE TABLE {tabla} (id INTEGER PRIMARY KEY, fase TEXT)")
            c.execute(f"INSERT INTO {tabla} (fase) VALUES ('reconocimiento')")
    c.executemany("INSERT INTO TBL_JUEZ_AUDITORIA (fase) VALUES (?)",
                  [(f,) for f in REALES + ("backtest", "trasfondo")])
    c.execute("CREATE TABLE tbl_historico_sismico_raw (id INTEGER)")
    c.execute("INSERT INTO tbl_historico_sismico_raw VALUES (1)")
    c.commit()
    return ruta, c


def test_vacia_todo_lo_aprendido_y_conserva_lo_real(tmp_path):
    _, c = _db(tmp_path)
    borradas = ma.vaciar(c)
    assert borradas["TBL_PESOS_BOTS"] == 1
    assert borradas["tbl_cimatica_patrones"] == 1
    assert borradas["TBL_JUEZ_AUDITORIA"] == 3
    assert ma.restos(c) == {}
    quedan = {r[0] for r in c.execute("SELECT fase FROM TBL_JUEZ_AUDITORIA")}
    assert quedan == set(REALES)
    assert c.execute("SELECT COUNT(*) FROM tbl_historico_sismico_raw").fetchone()[0] == 1


def test_na_es_solo_tabla_inexistente(tmp_path):
    _, c = _db(tmp_path, sin=("tbl_bandas_dominio",))
    assert ma.vaciar(c)["tbl_bandas_dominio"] == "n/a"


def test_base_ocupada_levanta_y_no_borra_a_medias(tmp_path):
    ruta, c = _db(tmp_path)
    otra = sqlite3.connect(ruta)
    otra.execute("BEGIN IMMEDIATE")
    con = sqlite3.connect(ruta, timeout=0.1)
    with pytest.raises(sqlite3.OperationalError):
        ma.vaciar(con)
    otra.rollback()
    assert len(ma.restos(c)) == len(ma.MEMORIA)


def test_fallo_a_la_mitad_revierte_todo(tmp_path):
    _, c = _db(tmp_path)
    c.execute("CREATE TRIGGER t BEFORE DELETE ON tbl_lag_anticipacion "
              "BEGIN SELECT RAISE(ABORT, 'no'); END")
    with pytest.raises(sqlite3.DatabaseError):
        ma.vaciar(c)
    assert len(ma.restos(c)) == len(ma.MEMORIA)


def test_entrenar_se_niega_encima_de_memoria_y_no_deja_marca(tmp_path):
    ruta, c = _db(tmp_path)
    corrio = []
    f = ma.exige_memoria_vacia(marca_de_entrenamiento(lambda db: corrio.append(db)))
    with pytest.raises(ma.MemoriaNoVacia, match="TBL_PESOS_BOTS"):
        f(ruta)
    assert corrio == [] and entrenamiento_incompleto(ruta) is None
    f(ruta, continuar=True)
    assert len(corrio) == 1
    ma.vaciar(c)
    f(ruta)
    assert len(corrio) == 2


def test_el_entrenar_de_verdad_lleva_la_guardia(tmp_path):
    from sentinel_omega.infrastructure.pipeline.entrenamiento import entrenar
    ruta, _ = _db(tmp_path)
    with pytest.raises(ma.MemoriaNoVacia):
        entrenar(str(ruta))
    assert entrenamiento_incompleto(ruta) is None


def _rebuild(monkeypatch):
    spec = importlib.util.spec_from_file_location(
        "rebuild_memoria", REPO / "deploy" / "rebuild_completo.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    m.resumen["pasos"] = []
    for n in ("parar_launcher", "respaldo_o_abortar", "vaciar_memoria",
              "inicializar", "generar_reportes", "escribir_reporte_rebuild"):
        monkeypatch.setattr(m, n, lambda: "ok")
    monkeypatch.setattr(m, "tuning", lambda vacuum: "ok")
    monkeypatch.setattr(sys, "argv", ["rebuild_completo.py"])
    return m


def _falla(*a, **k):
    raise RuntimeError("simulado")


@pytest.mark.parametrize("paso,siguiente", [
    ("vaciar_memoria", "entrenar"), ("entrenar", "disciplina_y_barrido")])
def test_rebuild_aborta_si_falla_borrar_o_entrenar(monkeypatch, paso, siguiente):
    m = _rebuild(monkeypatch)
    corrio = []
    monkeypatch.setattr(m, "entrenar", lambda **k: "ok")
    monkeypatch.setattr(m, "disciplina_y_barrido", lambda: "ok")
    monkeypatch.setattr(m, siguiente, lambda **k: corrio.append(siguiente))
    monkeypatch.setattr(m, paso, _falla)
    with pytest.raises(SystemExit):
        m.main()
    assert corrio == []


def test_rebuild_usa_la_misma_lista(monkeypatch):
    m = _rebuild(monkeypatch)
    assert [t for t, _ in m.WIPE] == [t for t, _ in ma.MEMORIA]


def test_cascada_vacia_pesos_y_patrones_antes_de_entrenar(tmp_path, monkeypatch):
    from sentinel_omega.infrastructure.pipeline import entrenamiento as E
    from sentinel_omega.infrastructure.pipeline import topologia_cascada as T
    ruta, c = _db(tmp_path)
    visto = []
    monkeypatch.setattr(E, "entrenar", lambda db: visto.append(ma.restos(c)))
    T.relanzar_entrenamiento(str(ruta), dry_run=False)
    assert visto == [{}]
    copias = [r[0] for r in c.execute(
        "SELECT name FROM sqlite_master WHERE name LIKE '%_pre_entreno_%'")]
    assert len(copias) == 2
