"""Fase 1b incremental (hallazgo 2026-12-14).

El catálogo no sísmico solo se derivaba con la tabla vacía y la Fase 1b solo
corría en el rebuild completo: tormentas Kp>=6 posteriores al 2026-10-04
nunca entraron ni dejaron firma. Datos sintéticos de test (regla 2 no aplica).
"""
import sqlite3
from datetime import datetime, timedelta

from sentinel_omega.infrastructure.database.schema import init_database
from sentinel_omega.infrastructure.pipeline import entrenamiento as ent


def _db(tmp_path):
    path = str(tmp_path / "f1b.db")
    conn = init_database(path)
    ent.derivar_eventos_no_sismicos(conn)  # crea la tabla
    # catálogo "viejo": una tormenta ya derivada
    conn.execute("INSERT INTO tbl_eventos_no_sismicos VALUES "
                 "('2026-09-01 00:00', 0, 'TORMENTA_Kp6', 'tbl_clima_espacial_raw', 6.0)")
    t = datetime(2026, 11, 1)
    for h in range(48):
        kp = 7.0 if 10 <= h < 13 else 2.0  # una tormenta nueva (onset h=10)
        conn.execute("INSERT OR IGNORE INTO tbl_clima_espacial_raw (timestamp_blk, kp_max) VALUES (?, ?)",
                     ((t + timedelta(hours=h)).strftime("%Y-%m-%d %H:%M"), kp))
    conn.commit()
    conn.close()
    return path


def _capturar(monkeypatch):
    vistos = []
    monkeypatch.setattr(ent, "extraer_features_ventana",
                        lambda conn, ts, nodo: vistos.append((ts, nodo)) or None)
    return vistos


def test_catalogo_se_actualiza_aunque_no_este_vacio(tmp_path, monkeypatch):
    path = _db(tmp_path)
    _capturar(monkeypatch)
    ent.entrenar_reconocimiento_no_sismico(path)
    c = sqlite3.connect(path)
    filas = c.execute("SELECT timestamp_blk, event_class FROM tbl_eventos_no_sismicos "
                      "WHERE timestamp_blk >= '2026-11-01'").fetchall()
    c.close()
    assert filas == [("2026-11-01 10:00", "TORMENTA_Kp7")]


def test_desde_solo_procesa_lo_nuevo(tmp_path, monkeypatch):
    path = _db(tmp_path)
    vistos = _capturar(monkeypatch)
    st = ent.entrenar_reconocimiento_no_sismico(path, desde="2026-09-01 00:00")
    assert st["eventos"] == 1
    assert vistos == [("2026-11-01 10:00", 0)]


def test_incremental_usa_ultimo_no_sismico_aprendido(tmp_path, monkeypatch):
    path = _db(tmp_path)
    vistos = _capturar(monkeypatch)
    monkeypatch.setattr(ent, "ultimo_bloque_no_sismico_aprendido", lambda p: "2026-09-01 00:00")
    st = ent.entrenar_incremental_no_sismico(path)
    assert st["desde"] == "2026-09-01 00:00" and st["eventos"] == 1
