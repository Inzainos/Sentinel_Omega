"""Lag de anticipación normalizado (2026-12-22): sondeos guardados, agregados en vistas."""
import sqlite3

import pytest

from sentinel_omega.infrastructure.database import lags
from sentinel_omega.infrastructure.pipeline import entrenamiento as ent

EV = {1: ["2010-01-10 00:00|nodo5|a", "2010-02-10 00:00|nodo5|b"],
      2: ["2010-03-10 00:00|nodo6|c"],
      3: ["2010-04-10 00:00|nodo7|d"]}
# (firma, ts del evento) → lag; calma: solo la firma 2 empareja (no específica)
LAG_EVENTO = {(1, "2010-01-10 00:00"): 10.0, (1, "2010-02-10 00:00"): 30.0,
              (2, "2010-03-10 00:00"): 50.0, (3, "2010-04-10 00:00"): 100.0}


@pytest.fixture
def base(tmp_path, monkeypatch):
    from sentinel_omega.infrastructure.database.schema import init_database
    ruta = str(tmp_path / "l.db")
    c = init_database(ruta)
    for fid, bot, clase in [(1, "padre", "SISMO_M4"), (2, "padre", "SISMO_M4"),
                            (3, "omega", "SISMO_M5")]:
        c.execute("INSERT INTO TBL_FIRMAS (firma_id, bot_name, event_class, id_nodo, "
                  "features_json, estado) VALUES (?,?,?,5,'{}','consolidada')",
                  (fid, bot, clase))
        for i, ref in enumerate(EV[fid]):
            c.execute("INSERT INTO tbl_firma_eventos (firma_id, evento_ref, orden) "
                      "VALUES (?,?,?)", (fid, ref, i))
    for d in range(1, 28):                      # horas de clima para la calma
        c.execute("INSERT INTO fact_clima_legado (timestamp_blk, bz_promedio) "
                  "VALUES (?, -1)", (f"2011-06-{d:02d} 00:00",))
    # Un valor viejo en la tabla anterior: con corrida, no debe verse.
    c.execute("INSERT INTO tbl_lag_anticipacion (event_class, lag_promedio_h, lag_max_h, "
              "lag_min_h, n_eventos) VALUES ('SISMO_M4', 999, 999, 999, 9)")
    c.commit()
    c.close()

    def falso(conn, feats, t0, id_nodo, firma=None):
        ts = t0.strftime("%Y-%m-%d %H:%M")
        if ts.startswith("2011-06"):
            return 60.0 if firma["firma_id"] == 2 else None
        return LAG_EVENTO.get((firma["firma_id"], ts))

    monkeypatch.setattr(ent, "_lag_detectado", falso)
    monkeypatch.setattr(ent, "analizar_factores_lag", lambda p: {})
    return ruta


def test_la_corrida_guarda_sondeos_y_las_vistas_agregan(base):
    r = ent.calcular_lags_anticipacion(base)
    c = sqlite3.connect(base)
    # la firma 2 empareja en calma: fuera del agregado (regla de siempre)
    assert c.execute("SELECT event_class, lag_promedio_h, lag_max_h, lag_min_h, n_eventos "
                     "FROM view_lag_anticipacion ORDER BY 1").fetchall() == [
        ("SISMO_M4", 20.0, 30.0, 10.0, 2), ("SISMO_M5", 100.0, 100.0, 100.0, 1)]
    assert c.execute("SELECT bot_name, event_class, lag_promedio_h, n_eventos, n_firmas "
                     "FROM view_lag_anticipacion_bot ORDER BY 1").fetchall() == [
        ("omega", "SISMO_M5", 100.0, 1, 1), ("padre", "SISMO_M4", 20.0, 2, 1)]
    # lo que devuelve la función coincide con la vista
    assert r["SISMO_M4"]["n"] == 2 and r["SISMO_M5"]["n"] == 1
    # todos los sondeos se guardan, también los de la firma no específica
    assert c.execute("SELECT tipo, COUNT(*) FROM calc_lag_sondeo GROUP BY tipo "
                     "ORDER BY 1").fetchall() == [("calma", 1), ("evento", 4)]
    corrida = c.execute("SELECT fin IS NOT NULL, firmas_evaluadas, sondeos "
                        "FROM calc_lag_corrida").fetchall()
    assert corrida == [(1, 3, 5)]
    # la tabla vieja no recibe filas
    assert c.execute("SELECT lag_promedio_h FROM tbl_lag_anticipacion").fetchall() == [(999.0,)]


def test_la_vista_muestra_solo_la_ultima_corrida_terminada(base):
    ent.calcular_lags_anticipacion(base)
    c = sqlite3.connect(base)
    # una corrida a medias (sin `fin`) no se muestra
    cid = lags.abrir_corrida(c)
    lags.guardar_sondeos(c, cid, [(1, "evento", 5, 300.0)])
    c.commit()
    assert c.execute("SELECT lag_promedio_h FROM view_lag_anticipacion "
                     "WHERE event_class='SISMO_M4'").fetchone() == (20.0,)
    lags.cerrar_corrida(c, cid, 1, 1)
    c.commit()
    assert c.execute("SELECT event_class, lag_promedio_h FROM view_lag_anticipacion"
                     ).fetchall() == [("SISMO_M4", 300.0)]


def test_sin_corrida_la_tabla_vieja_y_el_bot_sin_extremos():
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE TBL_FIRMAS (firma_id INTEGER PRIMARY KEY, bot_name TEXT, "
              "event_class TEXT, lag_promedio_h REAL, lag_n INTEGER, lag_calma_n INTEGER, "
              "lag_medido_at TEXT)")
    c.executemany("INSERT INTO TBL_FIRMAS VALUES (?,?,?,?,?,?,?)", [
        (1, "omega", "SISMO_M4", 10.0, 1, 0, "t"),
        (2, "omega", "SISMO_M4", 40.0, 2, 0, "t"),
        (3, "omega", "SISMO_M4", 500.0, 3, 2, "t")])     # no específica
    lags.asegurar(c)
    c.execute("INSERT INTO tbl_lag_anticipacion VALUES ('SISMO_M4', 30, 336, 1, 3, 'x')")
    assert c.execute("SELECT * FROM view_lag_anticipacion").fetchall() == [
        ("SISMO_M4", 30.0, 336.0, 1.0, 3, "x")]
    # promedio ponderado exacto; los extremos no se inventan
    assert c.execute("SELECT bot_name, lag_promedio_h, lag_max_h, lag_min_h, n_eventos "
                     "FROM view_lag_anticipacion_bot").fetchall() == [
        ("omega", 30.0, None, None, 3)]


def test_un_sondeo_invalido_truena():
    c = sqlite3.connect(":memory:")
    lags.asegurar(c)
    cid = lags.abrir_corrida(c)
    with pytest.raises(sqlite3.IntegrityError):
        lags.guardar_sondeos(c, cid, [(1, "persistencia", 5, 3.0)])
    with pytest.raises(sqlite3.IntegrityError):
        lags.guardar_sondeos(c, cid, [(1, "evento", 5, -1.0)])


def test_el_rebuild_vacia_los_sondeos():
    """Los sondeos apuntan a firmas de la memoria: un entrenamiento completo
    que la vacía tiene que vaciarlos también."""
    from sentinel_omega.core import memoria_aprendida
    fuente = open(memoria_aprendida.__file__).read()
    assert '("calc_lag_sondeo", "")' in fuente
    assert '("calc_lag_corrida", "")' in fuente
