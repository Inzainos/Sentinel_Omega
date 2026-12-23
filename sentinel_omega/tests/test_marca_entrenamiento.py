"""Un entrenamiento cortado no puede dejar a Sentinel vigilando con media memoria.

Medido el 2026-12-14: reinicio de Windows con la Fase 1 al 99 %; el launcher
arrancó solo y despachó dos horas sobre firmas incompletas.
"""
import argparse
from types import SimpleNamespace

import pytest

from sentinel_omega import launcher
from sentinel_omega.core import marca_entrenamiento as M


def _args(**k):
    base = dict(backcast=False, entrenar=False, disciplina=False, barrido=False,
                reporte=False, once=False, dry_run=False, dashboard=False)
    base.update(k)
    return argparse.Namespace(**base)


class _Paso(Exception):
    """El launcher pasó el candado y llegó al banner."""


@pytest.fixture
def lanzador(tmp_path, monkeypatch):
    db = tmp_path / "x.db"
    cfg = SimpleNamespace(databases=SimpleNamespace(geodynamic_db=str(db)))
    monkeypatch.setattr("sentinel_omega.config.sentinel_config.load_config", lambda *a, **k: cfg)
    monkeypatch.setattr(launcher, "PIDFILE", tmp_path / "s.pid")
    monkeypatch.setattr(launcher.signal, "signal", lambda *a: None)

    def banner(_):
        raise _Paso
    monkeypatch.setattr(launcher, "_print_banner", banner)
    return db


def test_la_marca_existe_durante_y_se_retira_al_terminar(tmp_path):
    db = tmp_path / "x.db"
    visto = []

    @M.marca_de_entrenamiento
    def corre(db_path, n=1):
        visto.append(M.entrenamiento_incompleto(db_path))
        return n

    assert corre(str(db), n=7) == 7
    assert visto[0]["pid"] and visto[0]["inicio"]
    assert M.entrenamiento_incompleto(db) is None


def test_una_corrida_que_truena_deja_la_marca(tmp_path):
    @M.marca_de_entrenamiento
    def corre(db_path):
        raise RuntimeError("corte")
    with pytest.raises(RuntimeError):
        corre(tmp_path / "x.db")
    assert M.entrenamiento_incompleto(tmp_path / "x.db")


def test_marca_ilegible_cuenta_como_incompleto(tmp_path):
    M.ruta_marca(tmp_path / "x.db").write_text("")      # corte a media escritura
    assert "ilegible" in M.entrenamiento_incompleto(tmp_path / "x.db")


def test_el_entrenar_real_marca_su_base(tmp_path, monkeypatch):
    from sentinel_omega.infrastructure.pipeline import entrenamiento as E
    db = tmp_path / "x.db"

    def corte(*a, **k):
        assert M.entrenamiento_incompleto(db)
        raise KeyboardInterrupt
    monkeypatch.setattr(E, "entrenar_reconocimiento", corte)
    with pytest.raises(KeyboardInterrupt):
        E.entrenar(str(db))
    assert M.entrenamiento_incompleto(db)


@pytest.mark.parametrize("k", [{}, {"once": True}, {"disciplina": True},
                               {"barrido": True}, {"reporte": True, "barrido": True}])
def test_con_marca_no_corre_ni_toca_pid(lanzador, k):
    M.ruta_marca(lanzador).write_text('{"inicio": "2026-12-14T21:59:35"}')
    with pytest.raises(SystemExit) as e:
        launcher.run(_args(**k))
    assert e.value.code == 75
    assert not launcher.PIDFILE.exists() and not lanzador.exists()


@pytest.mark.parametrize("k", [{"entrenar": True}, {"entrenar": True, "once": True},
                               {"entrenar": True, "barrido": True}, {"reporte": True}, {"backcast": True}])
def test_con_marca_si_pasa_quien_la_rehace_o_no_la_toca(lanzador, k):
    M.ruta_marca(lanzador).write_text("{}")
    with pytest.raises(_Paso):
        launcher.run(_args(**k))


def test_sin_marca_el_ciclo_arranca(lanzador):
    with pytest.raises(_Paso):
        launcher.run(_args())


def test_la_unidad_no_reintenta_con_ese_codigo():
    from pathlib import Path
    u = Path(launcher.__file__).parents[1] / "deploy" / "sentinel-omega.service"
    assert f"RestartPreventExitStatus={M.SALIDA_MEMORIA_INCOMPLETA}" in u.read_text()
