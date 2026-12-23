"""A5 — bloques temporales mezclados (diseño «sentinel Omega 2», GO 2026-12-14).

«El entrenamiento debe usar bloques temporales fragmentados y mezclados, por
ejemplo 3 meses de un año, 3 meses de otro … evita que el modelo aprenda la
narración lineal del histórico.» Se fija: la Fase 1 presenta los eventos en ese
orden, las vistas de la firma siguen siendo mínimo/máximo aunque lleguen
desordenadas, y la validación por bloques purga la vecindad de cada bloque de
prueba (si no, la misma réplica cae en entrenamiento y prueba).
"""
import sqlite3

import numpy as np
import pytest

from sentinel_omega.infrastructure.pipeline import entrenamiento as ent
from sentinel_omega.infrastructure.pipeline.entrenamiento import (
    MIN_MAGNITUD_OBSERVAR,
    entrenar_reconocimiento,
    mezclar_por_bloques,
)

EVENTOS = [(f"{a}-{m:02d}-{d:02d} 0{h}:00", 1, 4.0)
           for a in (2001, 2002, 2003, 2004) for m in range(1, 13)
           for d in (3, 17) for h in (1, 5)]


def _bloque(ts):
    return (int(ts[:4]), (int(ts[5:7]) - 1) // 3)


def test_mezcla_conserva_los_eventos_en_bloques_de_tres_meses_barajados():
    mezcla, n = mezclar_por_bloques(EVENTOS)
    assert n == 16 and sorted(mezcla) == sorted(EVENTOS)       # mismos datos, ninguno inventado
    claves = [_bloque(e[0]) for e in mezcla]
    vistos = []
    for c in claves:                                          # cada bloque es contiguo
        if not vistos or vistos[-1] != c:
            assert c not in vistos
            vistos.append(c)
    assert vistos != sorted(vistos)                            # el calendario NO va en orden
    for c in vistos:                                          # dentro del bloque, cronológico
        ts = [e[0] for e in mezcla if _bloque(e[0]) == c]
        assert ts == sorted(ts)
    assert mezclar_por_bloques(EVENTOS)[0] == mezcla           # reproducible (semilla)


@pytest.fixture
def db(tmp_path):
    ruta = tmp_path / "a5.db"
    conn = sqlite3.connect(ruta)
    conn.executescript("""
        CREATE TABLE mat_sismicidad_hora_nodo (
            timestamp_blk TEXT NOT NULL, id_nodo INTEGER NOT NULL,
            sismo_count INTEGER, sismo_max_mag REAL,
            PRIMARY KEY (timestamp_blk, id_nodo));
        CREATE TABLE tbl_firma_eventos (
            firma_id INTEGER, evento_ref TEXT, ts_evento TEXT, orden INTEGER);
        CREATE TABLE TBL_FIRMAS (
            firma_id INTEGER PRIMARY KEY AUTOINCREMENT, bot_name TEXT NOT NULL,
            event_class TEXT NOT NULL, id_nodo INTEGER, features_json TEXT NOT NULL,
            ventana_horas INTEGER DEFAULT 336, recurrencia INTEGER DEFAULT 1,
            estado TEXT DEFAULT 'nueva', primera_vista TEXT, ultima_vista TEXT,
            eventos_json TEXT DEFAULT '[]', created_at TEXT);
    """)
    mag = MIN_MAGNITUD_OBSERVAR + 1.0
    conn.executemany("INSERT INTO mat_sismicidad_hora_nodo VALUES (?,1,1,?)",
                     [(e[0], mag) for e in EVENTOS])
    from sentinel_omega.infrastructure.database import por_modelo as _pm
    _pm.asegurar(conn)   # vistas por modelo (2026-12-22)
    conn.commit()
    return str(ruta)


def test_la_fase1_presenta_los_eventos_en_bloques_mezclados(db, monkeypatch):
    vistos = []
    monkeypatch.setattr(ent, "extraer_features_ventana",
                        lambda c, ts, nodo: vistos.append(ts) or None)
    entrenar_reconocimiento(db)
    cronologico = sorted(e[0] for e in EVENTOS)
    assert sorted(vistos) == cronologico
    assert vistos != cronologico
    esperado, _ = mezclar_por_bloques([(t,) for t in cronologico])
    assert vistos == [e[0] for e in esperado]


def test_las_vistas_son_minimo_y_maximo_aunque_lleguen_desordenadas(tmp_path):
    from sentinel_omega.core.firmas.signature_engine import FirmaMemoria
    from sentinel_omega.infrastructure.database.schema import init_database

    conn = init_database(str(tmp_path / "v.db"))
    m = FirmaMemoria(conn)
    f = {"bz_mean": -3.0, "kp_mean": 3.0, "viento_avg": 420.0, "kp_max": 6.0}
    fid, _, nueva = m.registrar("alfa1", "SISMO_M5", 1, f, "e1", "2010-06-01 00:00")
    assert nueva
    for ts in ("2003-02-01 00:00", "2020-09-01 00:00", "2012-01-01 00:00"):
        fid2, _, n2 = m.registrar("alfa1", "SISMO_M5", 1, f, ts, ts)
        assert fid2 == fid and not n2
    pv, uv = conn.execute("SELECT primera_vista, ultima_vista FROM TBL_FIRMAS "
                          "WHERE firma_id=?", (fid,)).fetchone()
    assert (pv, uv) == ("2003-02-01 00:00", "2020-09-01 00:00")


def _serie_con_episodios(seed=0):
    """Horas de 2001→2004. Episodios de alarma de 400 h a caballo de cada
    frontera de trimestre, con un rasgo único por episodio (memorizable) y
    ruido en calma. El rasgo NO generaliza: solo «acierta» si el modelo vio
    el mismo episodio al otro lado de la frontera."""
    import pandas as pd
    rng = np.random.default_rng(seed)
    t = pd.date_range("2001-01-01", "2004-12-31 23:00", freq="h")
    y = np.zeros(len(t), dtype=int)
    x = rng.uniform(-50, 50, size=len(t))                  # calma: misma distribución
    for fr in pd.date_range("2001-04-01", "2004-10-01", freq="QS"):
        m = (t >= fr - pd.Timedelta(hours=200)) & (t < fr + pd.Timedelta(hours=200))
        y[m] = 1
        x[m] = rng.uniform(-50, 50)                         # firma única del episodio
    idx = np.arange(0, len(t), 6)                           # una ventana cada 6 h
    ts = t[idx].strftime("%Y-%m-%d %H:%M").to_numpy()
    return x[idx].reshape(-1, 1), y[idx].astype(float), y[idx], ts


def test_la_cv_por_bloques_purga_la_vecindad_y_no_premia_memorizar():
    from sentinel_omega.models.train_onnx_from_db import cv_por_bloques
    X, yc, y, ts = _serie_con_episodios()
    cv = cv_por_bloques(X, yc, y, None, ts)
    assert cv["pliegues"] >= 3 and cv["ventanas_purgadas"] > 0
    assert cv["auc_media"] < 0.75, cv          # sin purga, memorizar daría ≈ 1


def test_la_cv_por_bloques_si_ve_una_senal_real():
    from sentinel_omega.models.train_onnx_from_db import cv_por_bloques
    X, yc, y, ts = _serie_con_episodios()
    X_real = np.column_stack([X, y + np.random.default_rng(1).normal(0, 0.3, len(y))])
    cv = cv_por_bloques(X_real, yc, y, None, ts)
    assert cv["auc_media"] > 0.9


def test_por_defecto_el_entrenamiento_va_en_orden_cronologico():
    """Medido el 2026-12-15: mezclar empeoró a beta1. Solo se enciende a propósito."""
    import importlib
    from sentinel_omega.infrastructure.pipeline import entrenamiento
    fuente = importlib.util.find_spec(entrenamiento.__name__).origin
    assert "\nMEZCLAR_AL_ENTRENAR = False\n" in open(fuente, encoding="utf-8").read()


@pytest.fixture(autouse=True)
def _mezcla_encendida(monkeypatch):
    from sentinel_omega.infrastructure.pipeline import entrenamiento
    monkeypatch.setattr(entrenamiento, "MEZCLAR_AL_ENTRENAR", True)


def test_el_incremental_ignora_eventos_de_firmas_que_ya_no_existen(tmp_path):
    import sqlite3
    from sentinel_omega.infrastructure.pipeline.entrenamiento import ultimo_bloque_aprendido
    ruta = str(tmp_path / "h.db")
    with sqlite3.connect(ruta) as c:
        c.execute("CREATE TABLE TBL_FIRMAS (firma_id INTEGER PRIMARY KEY)")
        c.execute("CREATE TABLE tbl_firma_eventos (firma_id INTEGER, ts_evento TEXT)")
        from sentinel_omega.infrastructure.database import por_modelo as _pm
        _pm.asegurar(c)   # vistas por modelo (2026-12-22)
        c.execute("INSERT INTO TBL_FIRMAS VALUES (1)")
        c.executemany("INSERT INTO tbl_firma_eventos VALUES (?,?)",
                      [(1, "2026-12-14 04:00"), (9, "2026-12-15 06:00")])
    assert ultimo_bloque_aprendido(ruta) == "2026-12-14 04:00"
