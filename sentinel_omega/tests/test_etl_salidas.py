"""Capa ETL, números 3 a 6: sismos, muro, cimática del ciclo y resumen por día."""
import sqlite3
import time

import pytest

from sentinel_omega.infrastructure import etl


@pytest.fixture
def c(tmp_path):
    from sentinel_omega.infrastructure.database.schema import init_database
    conn = init_database(str(tmp_path / "s.db"))
    yield conn
    conn.close()


def test_la_base_nueva_trae_todas_las_salidas(c):
    nombres = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='view'")}
    for v in ("v_out_vara_viva", "v_out_vara_viva_7d", "v_out_vara_viva_30d",
              "v_out_sismos_vivos", "v_out_muro_ultimo", "v_out_cimatica_ciclo", "viva_real"):
        assert v in nombres, v


def test_sismos_un_solo_filtro(c):
    c.executemany("INSERT INTO TBL_HISTORICO_SISMICO (event_id, timestamp, lat, lon, magnitude, "
                  "duplicado_de) VALUES (?,?,0,0,?,?)",
                  [("a", 1.0, 5.0, None), ("b", 2.0, 6.0, "a"), ("c", 3.0, 7.0, "RETIRADO_USGS")])
    assert [r[0] for r in c.execute("SELECT event_id FROM v_out_sismos_vivos")] == ["a"]


def test_catalogo_sin_no_sismos(tmp_path):
    from pathlib import Path
    from sentinel_omega.core import sismicidad
    esquema = (Path(sismicidad.__file__).resolve().parents[1] / "infrastructure" / "pipeline"
               / "schema_topologia_cascada.sql").read_text(encoding="utf-8")
    conn = sqlite3.connect(":memory:")
    conn.executescript(esquema)
    conn.executemany("INSERT INTO tbl_eventos_sismicos_fuente (usgs_id, time_utc, lat, lon, mag, "
                     "id_nodo, topologia_version, event_type, duplicado_de) VALUES (?,?,0,0,5,1,'v',?,?)",
                     [("a", "t", "earthquake", None), ("b", "t", "quarry blast", None),
                      ("c", "t", None, None), ("d", "t", "earthquake", "a")])
    etl.asegurar(conn)
    assert sorted(r[0] for r in conn.execute("SELECT usgs_id FROM v_out_sismos_catalogo")) == ["a", "c"]


def test_muro_cuenta_los_cuatro_frentes_y_el_ultimo_por_tiempo(c):
    cols = {r[1] for r in c.execute("PRAGMA table_info(TBL_MURO_EVENTOS)")}
    assert {"wall_financiero", "wall_solar"} <= cols
    c.execute("INSERT INTO TBL_MURO_EVENTOS (id, timestamp, walls_active, wall_geofisico, "
              "wall_atmosferico, wall_oceanico, wall_solar, wall_financiero, muro_breach, "
              "active_types_json) VALUES (2, 100, 1, 1, 0, 0, 0, 1, 0, '[]')")
    c.execute("INSERT INTO TBL_MURO_EVENTOS (id, timestamp, walls_active, wall_geofisico, "
              "wall_atmosferico, wall_oceanico, wall_solar, wall_financiero, muro_breach, "
              "active_types_json) VALUES (1, 50, 3, 1, 1, 1, 0, 0, 1, '[]')")
    c.execute("INSERT INTO TBL_MURO_EVENTOS (id, timestamp, walls_active, wall_geofisico, "
              "wall_atmosferico, wall_oceanico, wall_solar, wall_financiero, muro_breach, "
              "active_types_json) VALUES (3, 10, 0, 0, 0, 0, 0, 0, 0, '[]')")   # id mayor, más viejo
    fila = c.execute("SELECT id, frentes_activos FROM v_out_muro_ultimo").fetchone()
    assert fila == (2, 1)        # el más reciente por tiempo; el financiero no cuenta


def test_resumen_usa_ciclos_en_alert_y_no_el_total_corrido(c):
    # La crea el mantenimiento al compactar; al crearla asegura su vista.
    c.execute("CREATE TABLE tbl_resumen_diario (dia TEXT PRIMARY KEY, n_ciclos INTEGER, "
              "fantasma_max REAL, fantasma_media REAL, nivel_max TEXT, breaches INTEGER, "
              "alertas INTEGER, senal_dominante TEXT, creada_at TEXT)")
    etl.asegurar(c)
    c.execute("INSERT INTO tbl_resumen_diario (dia, n_ciclos, fantasma_max, fantasma_media, "
              "breaches, alertas, senal_dominante) VALUES ('2026-12-01', 10, 9.0, 5.0, 0, 2, 'neutral')")
    t = 1797811200.0   # 2026-12-21 00:00 UTC
    for i, (sig, acumulado) in enumerate([("neutral", 1000), ("alert", 1001), ("neutral", 1002)]):
        c.execute("INSERT INTO TBL_CICLOS (timestamp, fantasma, geo_signal, muro_breach, "
                  "alerts_dispatched) VALUES (?, ?, ?, 0, ?)", (t + i * 600, 5.0 + i, sig, acumulado))
    filas = c.execute("SELECT dia, n_ciclos, alertas, senal_dominante, fuente FROM v_out_resumen_dia "
                      "ORDER BY dia").fetchall()
    assert filas == [("2026-12-01", 10, 2, "neutral", "tbl_resumen_diario"),
                     ("2026-12-21", 3, 1, "neutral", "TBL_CICLOS")]


def test_cimatica_del_ciclo_es_la_general(c):
    from sentinel_omega.core.firmas import cimatica
    cimatica.asegurar_tabla(c) if hasattr(cimatica, "asegurar_tabla") else None
    cols = [r[1] for r in c.execute("PRAGMA table_info(tbl_cimatica_patrones)")]
    if not cols:
        pytest.skip("sin tbl_cimatica_patrones en el esquema base")
    base = {"clave": "k", "frecuencia": 1, "primera_vez": "x", "telemetria_json": "{}"}
    def ins(pid, ambito, ultima):
        vals = dict(base, patron_id=pid, ambito=ambito, ultima_vez=ultima, clave=f"k{pid}")
        vals = {k: v for k, v in vals.items() if k in cols}
        if "clave_h" in cols:
            vals["clave_h"] = f"h{pid}"
        c.execute(f"INSERT INTO tbl_cimatica_patrones ({', '.join(vals)}) VALUES "
                  f"({', '.join('?' for _ in vals)})", tuple(vals.values()))
    ins(1, "general", "2026-12-22 10:00:00")
    ins(2, "nodo", "2026-12-22 10:00:00")      # mismo segundo: no debe ganar
    ins(3, "nodo", "2026-12-22 11:00:00")      # más reciente pero de nodo
    assert c.execute("SELECT patron_id FROM v_out_cimatica_ciclo").fetchone() == (1,)


def test_el_mantenimiento_asegura_la_vista_del_resumen(tmp_path):
    from sentinel_omega.infrastructure.pipeline.mantenimiento import barrido_diario
    from sentinel_omega.infrastructure.database.schema import init_database
    ruta = str(tmp_path / "m.db")
    init_database(ruta).close()
    barrido_diario(ruta)
    conn = sqlite3.connect(ruta)
    assert conn.execute("SELECT 1 FROM sqlite_master WHERE name='v_out_resumen_dia'").fetchone()
