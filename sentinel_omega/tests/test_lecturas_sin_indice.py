"""Las consultas repetidas de la ruta viva no leen tablas enteras.

Medido 2026-12-15: sin índice, cada sismo verificado leía 2,266 MB de
tbl_cimatica_patrones (~30 sismos = 66 GB) y Kali se trababa. Se captura el SQL
REAL que ejecuta cada función, no una copia escrita aquí.
"""
import sqlite3
import time

import pytest

from sentinel_omega.core.firmas import cimatica
from sentinel_omega.core.firmas.biblioteca_cimatica import integrar_evento_biblioteca
from sentinel_omega.core.juez.juez import Juez
from sentinel_omega.core.juez.pesos import competencia_por_clase
from sentinel_omega.infrastructure.database.schema import init_database


@pytest.fixture
def conn(tmp_path):
    c = init_database(str(tmp_path / "i.db"))
    cimatica._ensure_tabla(c)
    Juez._INDICES_LISTOS = False
    Juez(c).asegurar_indices()
    # Proporción de producción: casi todo es entrenamiento. Con ANALYZE, que es
    # lo que hacía al planificador preferir la lectura completa.
    c.executemany(
        "INSERT INTO TBL_JUEZ_AUDITORIA (timestamp, bot_name, prediccion, "
        "ventana_h, verdad, resultado, fase) VALUES (?,?,?,?,?,?,?)",
        [(i, "padre", "alert", 72, "M5.6", "ACIERTO",
          "viva" if i % 200 == 0 else "reconocimiento") for i in range(4000)])
    c.executemany(
        "INSERT INTO tbl_cimatica_patrones (clave, clave_h, event_class, ultima_vez) "
        "VALUES (?,?,?,'2026-12-01 00:00:00')",
        [(f"k{i}", cimatica.clave_hash(f"k{i}"), None if i % 50 == 0 else "SISMO_M5")
         for i in range(4000)])
    c.commit()
    c.execute("ANALYZE")
    yield c
    c.close()


EVENTOS = [{"epoch": time.time(), "magnitude": 6.1, "lat": 0.0, "lon": 0.0}]


@pytest.mark.parametrize("accion,tabla", [
    (lambda c: cimatica.retroetiquetar_patrones(c, EVENTOS), "tbl_cimatica_patrones"),
    (lambda c: integrar_evento_biblioteca(c, EVENTOS), "tbl_cimatica_patrones"),
    (lambda c: competencia_por_clase(c), "TBL_JUEZ_AUDITORIA"),
    (lambda c: Juez(c).resumen_por_bot(), "TBL_JUEZ_AUDITORIA"),
])
def test_no_lee_la_tabla_entera(conn, accion, tabla):
    vistas = []
    conn.set_trace_callback(vistas.append)
    accion(conn)
    conn.set_trace_callback(None)
    consultas = [s for s in vistas if tabla in s
                 and s.lstrip().upper().startswith(("SELECT", "UPDATE", "DELETE"))]
    assert consultas, "la función no consultó la tabla: la prueba no mide nada"
    for s in consultas:
        for fila in conn.execute("EXPLAIN QUERY PLAN " + s):
            plan = fila[3]
            if tabla in plan:
                assert plan.startswith("SEARCH") or "COVERING INDEX" in plan, (plan, s)
                if tabla == "tbl_cimatica_patrones":
                    assert "event_class=? AND ultima_vez" in plan, (plan, s)


def test_competencia_cuenta_lo_mismo(conn):
    assert competencia_por_clase(conn)["padre"]["M5"]["total"] == 20


def test_la_historia_lleva_su_fecha_y_no_la_de_hoy(tmp_path):
    """Con la fecha del entrenamiento, el siguiente sismo real sumaba 1 a TODAS
    las figuras de su clase en la biblioteca."""
    c = init_database(str(tmp_path / "f.db"))
    cimatica._preparar_reentrenamiento(c)
    f = {"kp_mean": 3.0, "bz_mean": -2.0}
    for ts in ("2011-03-11 05:00", "2004-12-26 00:00", "2010-02-27 06:00"):
        cimatica.registrar_snapshot(c, f, event_class="SISMO_M6", silencioso=True,
                                    entrenamiento=True, cuando=ts)
    assert c.execute("SELECT primera_vez, ultima_vez, frecuencia FROM "
                     "tbl_cimatica_patrones").fetchall() == [
        ("2004-12-26 00:00:00", "2011-03-11 05:00:00", 3)]
    assert integrar_evento_biblioteca(c, EVENTOS)["figuras"] == 0
    # En vivo sigue siendo ahora, y entonces sí es víspera.
    cimatica.registrar_snapshot(c, f, event_class="SISMO_M6", silencioso=True)
    assert c.execute("SELECT ultima_vez >= datetime('now', '-1 minute') FROM "
                     "tbl_cimatica_patrones").fetchone()[0] == 1
    c.close()


def test_entrenar_cimatica_pasa_la_fecha_del_evento():
    import inspect
    assert "cuando=ts" in inspect.getsource(cimatica.entrenar_cimatica)


def test_la_racha_no_ordena_todas_las_filas_del_bot():
    """Corre en cada evento: debe leer las últimas por id, sin ordenar."""
    import sqlite3

    from sentinel_omega.core.juez.juez import Juez
    from sentinel_omega.infrastructure.database.schema import init_database
    import tempfile, os
    with tempfile.TemporaryDirectory() as d:
        conn = init_database(os.path.join(d, "t.db"))
        Juez._INDICES_LISTOS = False
        vistas = []
        juez = Juez(conn)
        juez.asegurar_indices()
        # Como la base real el 2026-12-15: sin los duplicados, y con estadísticas
        # viejas que no conocen el índice (bot_name, resultado, severidad).
        conn.execute("DROP INDEX IF EXISTS idx_juez_bot")
        conn.execute("DROP INDEX IF EXISTS idx_juez_ts")
        conn.execute("ANALYZE")
        conn.execute("DELETE FROM sqlite_stat1 WHERE tbl='TBL_JUEZ_AUDITORIA'")
        conn.executemany(
            "INSERT INTO sqlite_stat1(tbl, idx, stat) VALUES ('TBL_JUEZ_AUDITORIA', ?, ?)",
            [("idx_juez_discrimina", "6376 2126 638 96 34"),
             ("idx_juez_ts_resultado", "6376 1 1"), ("idx_juez_ts_bot", "6376 1 1"),
             ("idx_juez_bot_id", "6376 709 1"), ("idx_juez_fase", "6376 2126"),
             ("idx_juez_resultado", "6376 1594")])
        conn.execute("ANALYZE sqlite_master")
        conn.set_trace_callback(vistas.append)
        juez.reincidencia("beta1")
        conn.set_trace_callback(None)
        consulta = next(q for q in vistas if "ORDER BY id DESC" in q)
        plan = " ".join(str(f[3]) for f in conn.execute("EXPLAIN QUERY PLAN " + consulta))
        conn.close()
    assert "TEMP B-TREE" not in plan, plan


def test_los_pendientes_no_leen_toda_la_fase():
    """Corre en cada evento: debe usar el índice parcial de pendientes."""
    import os
    import tempfile

    from sentinel_omega.core.juez.juez import Juez
    from sentinel_omega.infrastructure.database.schema import init_database
    with tempfile.TemporaryDirectory() as d:
        conn = init_database(os.path.join(d, "t.db"))
        Juez._INDICES_LISTOS = False
        juez = Juez(conn)
        juez.asegurar_indices()
        vistas = []
        conn.set_trace_callback(vistas.append)
        juez.evaluar_pendientes(evento_ocurrido=True, verdad="x", fase="reconocimiento")
        conn.set_trace_callback(None)
        consulta = next(q for q in vistas if "'PENDIENTE'" in q and q.lstrip().startswith("SELECT"))
        plan = " ".join(str(f[3]) for f in conn.execute("EXPLAIN QUERY PLAN " + consulta))
        conn.close()
    assert "idx_juez_pendientes" in plan, plan
