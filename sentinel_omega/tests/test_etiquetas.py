"""Dimensiones de etiqueta: bot y clase de evento (3NF, 2026-12-22)."""
import sqlite3

import pytest

from sentinel_omega.core import clases_evento as ce
from sentinel_omega.infrastructure.database import etiquetas as E
from sentinel_omega.infrastructure.messaging import lenguaje_claro as lc


def _base():
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE TBL_FIRMAS (bot_name TEXT, event_class TEXT)")
    c.execute("CREATE TABLE TBL_JUEZ_AUDITORIA (bot_name TEXT)")
    return c


def test_crea_las_dos_dimensiones_desde_el_codigo():
    c = _base()
    E.asegurar(c)
    E.asegurar(c)                                   # idempotente
    bots = dict(c.execute("SELECT bot_name, activo FROM dim_bot"))
    assert bots == {"alfa1": 1, "alfa2": 1, "beta1": 1, "beta2": 1, "delta": 1,
                    "omega": 1, "loki": 1, "padre": 1, "jupiter": 0}
    assert c.execute("SELECT familia FROM dim_bot WHERE bot_name='padre'"
                     ).fetchone() == (None,)
    clases = {r[0] for r in c.execute("SELECT event_class FROM dim_clase_evento")}
    assert clases == set(lc._SISMOS) | set(lc._OTROS)


def test_los_umbrales_salen_del_clasificador():
    from sentinel_omega.infrastructure.pipeline.entrenamiento import MIN_MAGNITUD_FIRMA
    c = _base()
    E.asegurar(c)
    filas = {r[0]: r[1:] for r in c.execute(
        "SELECT event_class, umbral_min, umbral_max, exigible, prioridad "
        "FROM dim_clase_evento WHERE dominio='sismo'")}
    assert filas["SISMO_M5"][:2] == (MIN_MAGNITUD_FIRMA, 6.0)
    assert filas["SISMO_M5_low"][:2] == (5.0, MIN_MAGNITUD_FIRMA)
    assert filas["SISMO_M2_obs"][0] is None         # sin piso en el clasificador
    assert filas["SISMO_M7"][1] is None
    for clase, (vmin, vmax, exig, prio) in filas.items():
        if vmin is not None:
            assert ce._event_class(vmin) == clase
        if vmax is not None:
            assert ce._event_class(vmax - 0.01) == clase
            assert ce._event_class(vmax) != clase
        # exigible ⟺ sobre el piso de firma (lenguaje_claro y el código de acuerdo)
        assert exig == int(vmin is not None and vmin >= MIN_MAGNITUD_FIRMA)
        assert prio == int(ce.es_prioridad(clase))
    assert c.execute("SELECT umbral_min FROM dim_clase_evento "
                     "WHERE event_class='TORMENTA_Kp7'").fetchone() == (7.0,)


def test_la_vista_marca_la_etiqueta_que_no_existe():
    c = _base()
    c.executemany("INSERT INTO TBL_FIRMAS VALUES (?,?)",
                  [("padre", "SISMO_M6"), ("Padre", "SISMO_M6"),
                   ("beta1", "SISMO_M8"), ("beta1", None)])
    c.execute("INSERT INTO TBL_JUEZ_AUDITORIA VALUES ('jupiter')")
    E.asegurar(c)
    assert sorted(E.sin_dimension(c)) == [
        ("TBL_FIRMAS", "bot_name", "Padre", 1),
        ("TBL_FIRMAS", "event_class", "SISMO_M8", 1)]


def test_el_codigo_manda_y_no_se_borra_ningun_renglon():
    c = _base()
    E.asegurar(c)
    c.execute("UPDATE dim_bot SET activo=0, familia='x' WHERE bot_name='beta1'")
    c.execute("INSERT INTO dim_bot VALUES ('zeta', NULL, 0)")
    E.asegurar(c)
    assert c.execute("SELECT familia, activo FROM dim_bot WHERE bot_name='beta1'"
                     ).fetchone() == ("schumann_cymatics", 1)
    assert c.execute("SELECT 1 FROM dim_bot WHERE bot_name='zeta'").fetchone()


def test_sin_vista_no_dice_sano_y_el_check_no_se_traga():
    c = sqlite3.connect(":memory:")
    with pytest.raises(sqlite3.OperationalError):
        E.sin_dimension(c)
    E.asegurar(c)                    # sin ninguna tabla etiquetada: no hay vista
    with pytest.raises(sqlite3.OperationalError):
        E.sin_dimension(c)
    with pytest.raises(sqlite3.IntegrityError):
        c.execute("INSERT INTO dim_clase_evento VALUES "
                  "('X','luna','M',NULL,NULL,0,0,NULL,'x') "
                  "ON CONFLICT(event_class) DO NOTHING")


def test_init_database_las_crea(tmp_path):
    from sentinel_omega.infrastructure.database import schema as S
    ruta = str(tmp_path / "a.db")
    S.init_database(ruta).close()
    c = sqlite3.connect(ruta)
    assert c.execute("SELECT COUNT(*) FROM dim_bot").fetchone() == (9,)
    assert c.execute("SELECT COUNT(*) FROM dim_clase_evento").fetchone() == (14,)
    assert E.sin_dimension(c) == []
