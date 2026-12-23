"""Contrato de la red UVG (A2, 2026-12-14): ficha, estado, intensidad y enlaces."""
import sqlite3

import numpy as np
import pytest

from sentinel_omega.infrastructure.pipeline import red_uvg as ru


def test_malla_rtc62_geometria():
    m = ru.malla_rtc62()
    assert len(m) == 62
    assert len({(round(a, 6), round(b, 6)) for a, b in m}) == 62
    assert (90.0, 0.0) in [(round(a, 6), round(b, 6)) for a, b in m]
    mm = np.array(m)
    vecino = [sorted(ru.haversine_km(p[0], p[1], mm[:, 0], mm[:, 1]))[1] for p in m]
    assert min(vecino) > 2000  # malla regular: nadie amontonado


def test_clase_geografica_definiciones():
    assert ru.clase_geografica(80, 100, False, None) == "polar"
    assert ru.clase_geografica(53.5, 449, True, None) == "lacustre"
    assert ru.clase_geografica(10, -4990, False, None) == "abisal"
    assert ru.clase_geografica(10, -1000, False, None) == "oceanico"
    assert ru.clase_geografica(10, 500, False, 50.0) == "volcanico"
    assert ru.clase_geografica(10, None, False, None) is None  # sin relieve → NULL


def test_estado_por_actividad():
    hist = [10, 12, 8, 11, 9, 10]
    assert ru.estado_por_actividad(hist, 0)[0] == "apagado_relativo"
    assert ru.estado_por_actividad(hist, 3)[0] == "atenuado"
    assert ru.estado_por_actividad(hist, 10)[0] == "activo"
    assert ru.estado_por_actividad([0, 0], 0)[0] == "sin_historial"
    assert ru.estado_por_actividad(hist, None)[0] is None


def test_intensidad_sin_historia_es_null_y_empates_no_inflan():
    assert ru.percentil_intensidad(np.zeros(400)) is None
    d = np.zeros(400)
    d[10] = 1e15  # una sola liberación antigua; hoy en calma
    p = ru.percentil_intensidad(d)
    assert p is not None and p < 0.6  # rango medio: la calma no sale al 100 %
    d2 = d.copy()
    d2[-1] = 1e18
    assert ru.percentil_intensidad(d2) == pytest.approx(1.0, abs=0.01)


def test_saltos_ventana_y_mismo_nodo():
    ts = np.array([0, 3600, 3600 * 60, 3600 * 61, 3600 * 62], dtype=float)
    nd = np.array([1, 2, 3, 3, 4])
    a, b = ru.saltos(ts, nd, 48)
    assert list(zip(a, b)) == [(1, 2), (3, 4)]  # 2→3 excede 48 h; 3→3 mismo nodo


def test_enlace_fuerte_exige_recurrencia_en_ambas_mitades():
    rng = np.random.default_rng(0)
    coords = {i: (0.0, i * 20.0) for i in range(1, 7)}
    ts, nd = [], []
    t = 0.0
    for k in range(3000):
        t += 3600 * 10
        n = int(rng.integers(1, 7))
        ts.append(t); nd.append(n)
        if k < 1500 and n == 1:  # 1→2 solo en la PRIMERA mitad
            t += 3600; ts.append(t); nd.append(2)
    filas = ru.clasificar_enlaces(np.array(ts), np.array(nd), coords)
    e12 = next(f for f in filas if f["nodo_a"] == 1 and f["nodo_b"] == 2)
    assert e12["lift"] > 2 and e12["clase"] != "fuerte"
    assert e12["lift_mitad1"] > 2 and e12["lift_mitad2"] < 2


def _db(tmp_path):
    c = sqlite3.connect(tmp_path / "t.db")
    c.execute("""CREATE TABLE TBL_NODOS_TOPOLOGIA (node_id INTEGER PRIMARY KEY, nombre TEXT, lat REAL,
                 lon REAL, tipo TEXT, conductividad_telurica REAL DEFAULT 0, energia_acumulada REAL DEFAULT 0,
                 saturacion REAL DEFAULT 0, region TEXT, activo INTEGER DEFAULT 1, updated_at TEXT)""")
    c.executemany("INSERT INTO TBL_NODOS_TOPOLOGIA (node_id,nombre,lat,lon,tipo,saturacion) VALUES (?,?,?,?,?,0.9)",
                  [(1, "A", 10.0, 10.0, "real"), (2, "B", -10.0, -10.0, "real")])
    c.execute("""CREATE TABLE tbl_eventos_sismicos_fuente (usgs_id TEXT, time_utc TEXT, lat REAL, lon REAL,
                 mag REAL, id_nodo INTEGER)""")
    filas = [(f"e{y}", f"{y}-06-01 00:00:00", 10.0, 10.0, 5.0, 1) for y in range(2000, 2027)]
    c.executemany("INSERT INTO tbl_eventos_sismicos_fuente VALUES (?,?,?,?,?,?)", filas)
    c.commit()
    return c


def test_actualizar_red_sin_red_deja_null_y_no_fosil(tmp_path):
    from datetime import datetime, timezone
    c = _db(tmp_path)
    st = ru.actualizar_red(c, con_red=False, ahora=datetime(2026, 12, 14, tzinfo=timezone.utc))
    fila = dict(zip(["rel", "clase", "est", "sat"], c.execute(
        "SELECT relieve_m, clase_geografica, estado_nodo, saturacion FROM TBL_NODOS_TOPOLOGIA WHERE node_id=2").fetchone()))
    assert fila["rel"] is None and fila["clase"] is None
    assert fila["est"] == "sin_historial"
    assert fila["sat"] is None  # el 0.9 fósil no sobrevive
    assert c.execute("SELECT estado_nodo FROM TBL_NODOS_TOPOLOGIA WHERE node_id=1").fetchone()[0] == "activo"
    assert st["nodos"] == 2


def test_upsert_de_nodos_conserva_ficha(tmp_path):
    from sentinel_omega.infrastructure.database.repository import SentinelRepository
    from sentinel_omega.infrastructure.database.schema import init_database
    db = str(tmp_path / "r.db")
    init_database(db)
    repo = SentinelRepository(db)
    repo.bulk_upsert_nodos([{"node_id": 1, "nombre": "A", "lat": 1.0, "lon": 1.0}])
    c = sqlite3.connect(db)
    ru.migrar(c)
    c.execute("UPDATE TBL_NODOS_TOPOLOGIA SET clase_geografica='abisal' WHERE node_id=1")
    c.commit()
    repo.bulk_upsert_nodos([{"node_id": 1, "nombre": "A2", "lat": 1.0, "lon": 1.0}])
    nombre, clase = c.execute("SELECT nombre, clase_geografica FROM TBL_NODOS_TOPOLOGIA").fetchone()
    assert nombre == "A2" and clase == "abisal"


def test_nodos_a2_activos_tras_la_ventana():
    from sentinel_omega.infrastructure.database import seed_nodos
    from sentinel_omega.core.shared.geometria_uvg import MATRIZ_UVG_125
    # Encendidos en la ventana controlada del 2026-12-14 (cascada + reentreno).
    assert seed_nodos.ACTIVAR_NODOS_A2 is True
    assert len(MATRIZ_UVG_125) == 130  # 129 + observación
    assert [n["node_id"] for n in seed_nodos.NODOS_A2] == [126, 127, 128, 129]
