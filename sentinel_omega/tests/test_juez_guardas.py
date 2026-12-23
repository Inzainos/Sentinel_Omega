"""La fase viva del Juez, protegida en la base (decisión del Capitán, 2026-12-22)."""
import sqlite3

import pytest

from sentinel_omega.infrastructure.database import juez_guardas as G
from sentinel_omega.infrastructure.database import por_modelo


def _base(tmp_path):
    from sentinel_omega.infrastructure.database import schema as S
    ruta = str(tmp_path / "j.db")
    S.init_database(ruta).close()
    c = sqlite3.connect(ruta)
    filas = [("padre", "viva", "PENDIENTE"), ("padre", "viva", "ACIERTO"),
             ("beta1", "viva", "FALLO"), ("beta1", "reconocimiento", "ACIERTO")]
    for bot, fase, res in filas:
        c.execute("INSERT INTO TBL_JUEZ_AUDITORIA (timestamp, bot_name, prediccion, "
                  "confianza, ventana_h, resultado, severidad, fase) "
                  "VALUES (1, ?, 'WATCH', 0.5, 72, ?, 0, ?)", (bot, res, fase))
    c.commit()
    return c


def _id(c, bot, res):
    return c.execute("SELECT id FROM TBL_JUEZ_AUDITORIA WHERE bot_name=? AND resultado=?",
                     (bot, res)).fetchone()[0]


def test_una_fila_viva_no_se_borra_y_el_entrenamiento_si(tmp_path):
    c = _base(tmp_path)
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        c.execute("DELETE FROM TBL_JUEZ_AUDITORIA WHERE fase='viva'")
    # El rebuild borra solo las fases de entrenamiento: sigue funcionando.
    from sentinel_omega.core.memoria_aprendida import _DONDE_JUEZ
    assert c.execute(f"DELETE FROM TBL_JUEZ_AUDITORIA {_DONDE_JUEZ}").rowcount == 1
    assert c.execute("SELECT COUNT(*) FROM TBL_JUEZ_AUDITORIA WHERE fase='viva'"
                     ).fetchone() == (3,)


def test_se_resuelve_una_vez_y_no_dos(tmp_path):
    c = _base(tmp_path)
    pend = _id(c, "padre", "PENDIENTE")
    c.execute("UPDATE TBL_JUEZ_AUDITORIA SET resultado='FALLO', severidad=10, "
              "verdad='SISMO_M6' WHERE id=?", (pend,))           # primera vez: sí
    with pytest.raises(sqlite3.IntegrityError, match="no se vuelve a resolver"):
        c.execute("UPDATE TBL_JUEZ_AUDITORIA SET resultado='ACIERTO' WHERE id=?", (pend,))
    with pytest.raises(sqlite3.IntegrityError):
        c.execute("UPDATE TBL_JUEZ_AUDITORIA SET severidad=5 WHERE id=?",
                  (_id(c, "beta1", "FALLO"),))


def test_los_updates_legitimos_siguen(tmp_path):
    c = _base(tmp_path)
    hecho = _id(c, "padre", "ACIERTO")
    # mismo valor (no-op), ciclos del episodio, en_vivo y el cambio de fase a pre_*
    c.execute("UPDATE TBL_JUEZ_AUDITORIA SET resultado='ACIERTO' WHERE id=?", (hecho,))
    c.execute("UPDATE TBL_JUEZ_AUDITORIA SET detalles_json=json_set(COALESCE("
              "detalles_json,'{}'),'$.ciclos',2) WHERE id=?", (hecho,))
    c.execute("UPDATE TBL_JUEZ_AUDITORIA SET en_vivo=0 WHERE id=?", (hecho,))
    assert c.execute("UPDATE TBL_JUEZ_AUDITORIA SET fase='pre_x' WHERE fase='viva'"
                     ).rowcount == 3
    # y fuera de la fase viva no hay candado
    c.execute("UPDATE TBL_JUEZ_AUDITORIA SET resultado='FALLO' WHERE id=?", (hecho,))


def test_vistas_por_bot_del_juez(tmp_path):
    c = _base(tmp_path)
    v = por_modelo.vista("juez_auditoria", "padre")
    assert v == "view_juez_auditoria_padre"
    assert c.execute(f"SELECT COUNT(*) FROM {v}").fetchone() == (2,)
    assert c.execute("SELECT COUNT(*) FROM view_juez_auditoria").fetchone() == (4,)


def test_sin_tabla_del_juez_no_falla():
    c = sqlite3.connect(":memory:")
    assert G.asegurar(c) == 0
