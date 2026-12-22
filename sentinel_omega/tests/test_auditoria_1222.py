"""Defectos de dato hallados en la auditoría del 2026-12-22.

- alfa2: una zona SIN pasadas se guardaba con coverage_score 0,3 y revisita 0
  («revisita perfecta» fabricada): 1,035 filas de nodo044.
- La luna se extendía una vez al día y el vector vivo la leía con hasta 24 h
  de atraso.
"""
import sqlite3
from datetime import datetime

import pytest

from sentinel_omega.core.alfa2_zonas import agregado_global, asegurar_tabla, guardar_cobertura


def test_sin_pasadas_la_cobertura_y_la_revisita_van_null():
    from sentinel_omega.launcher import _cobertura_medida
    assert _cobertura_medida(0, 0, 0, 0.0) == (None, None)
    score, rev = _cobertura_medida(8, 5, 10, 1.0)
    assert 0.0 < score <= 1.0 and rev == 1.0


def _cov(pasadas, revisita=1.0):
    return {"total_passes": pasadas, "s2_count": pasadas, "s1_count": 0,
            "s2_cloud_covers": [5.0] * pasadas, "mean_revisit_days": revisita}


def test_el_agregado_no_promedia_zonas_sin_pasadas(tmp_path):
    from sentinel_omega.infrastructure.api.esa_sentinel import zonas_de_la_malla
    c = sqlite3.connect(tmp_path / "z.db")
    asegurar_tabla(c)
    z = list(zonas_de_la_malla())
    guardar_cobertura(c, z[0], _cov(8))
    solo_medida = agregado_global(c)["satellite_coverage_score"]
    guardar_cobertura(c, z[1], _cov(0, revisita=0.0))
    g = agregado_global(c)
    assert g["zonas"] == 2
    assert g["satellite_coverage_score"] == solo_medida


def test_solo_zonas_sin_pasadas_dan_puntaje_none(tmp_path):
    from sentinel_omega.infrastructure.api.esa_sentinel import zonas_de_la_malla
    c = sqlite3.connect(tmp_path / "z.db")
    asegurar_tabla(c)
    guardar_cobertura(c, list(zonas_de_la_malla())[0], _cov(0, revisita=0.0))
    assert agregado_global(c)["satellite_coverage_score"] is None


def test_la_luna_se_extiende_cada_hora_sin_red(tmp_path, monkeypatch):
    import sentinel_omega.launcher as L
    ruta = tmp_path / "a.db"
    c = sqlite3.connect(ruta)
    c.execute("CREATE TABLE tbl_astronomia_cinematica (timestamp_blk TEXT PRIMARY KEY, "
              "lod_ms REAL, fase_lunar_pct REAL, distancia_lunar_km REAL, es_sicigia INTEGER)")
    c.execute("INSERT INTO tbl_astronomia_cinematica VALUES ('2026-12-21 06:00', 1.0, 0.5, 384000, 0)")
    c.commit()
    monkeypatch.setenv("SENTINEL_DB", str(ruta))
    monkeypatch.setitem(L._LUNA_HORA, "ultima", None)
    ahora = datetime(2026, 12, 22, 6, 30)
    L._extender_luna_por_hora(ahora=ahora)
    filas = c.execute("SELECT max(timestamp_blk), count(*), "
                      "sum(fase_lunar_pct IS NULL), sum(lod_ms IS NOT NULL) "
                      "FROM tbl_astronomia_cinematica").fetchone()
    assert filas == ("2026-12-22 06:00", 25, 0, 1)   # luna calculada; LOD solo el medido
    c.execute("DELETE FROM tbl_astronomia_cinematica WHERE timestamp_blk > '2026-12-21 06:00'")
    c.commit()
    L._extender_luna_por_hora(ahora=ahora)            # misma hora: no repite
    assert c.execute("SELECT count(*) FROM tbl_astronomia_cinematica").fetchone()[0] == 1


# ── La vara viva es una sola y nunca va sola (auditoría 2026-12-22) ─────────

def _juez(filas):
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE TBL_JUEZ_AUDITORIA (bot_name TEXT, verdad TEXT, resultado TEXT, "
              "fase TEXT, en_vivo INTEGER)")
    c.execute("CREATE VIEW viva_real AS SELECT * FROM TBL_JUEZ_AUDITORIA WHERE fase='viva'")
    c.executemany("INSERT INTO TBL_JUEZ_AUDITORIA VALUES (?,?,?,?,?)", filas)
    return c


def test_la_vara_viva_excluye_lo_que_no_es_vivo_y_filtra_por_bot():
    from sentinel_omega.core.precursor.baseline import vara_viva
    c = _juez([
        ("padre", "M5.6 nodo 3", "ACIERTO", "viva", 1),
        ("padre", "sin eventos", "FALSO_POSITIVO", "viva", 1),
        ("padre", "sin eventos", "ACIERTO", "viva", None),     # NULL cuenta como vivo
        ("padre", "M6.0 nodo 4", "FALLO", "viva", 0),           # duplicado retirado
        ("padre", "M6.0 nodo 4", "ACIERTO", "reconocimiento", 1),
        ("alfa1", "sin eventos", "ACIERTO", "viva", 1),
        ("padre", "", "PENDIENTE", "viva", 1),
    ])
    todos = vara_viva(c)
    assert todos.ventanas == 4
    padre = vara_viva(c, "padre")
    assert padre.ventanas == 3 and padre.con_evento == 1
    assert padre.ganancia is not None and padre.asertividad_muda is not None


def test_los_reportes_usan_la_vara_comun_con_ganancia():
    from pathlib import Path
    ej = Path("deploy/reporte_ejecutivo.py").read_text()
    rs = Path("sentinel_omega/infrastructure/pipeline/reporte_sentinel.py").read_text()
    assert "vara_viva" in ej and "vara_viva" in rs
    # Una «meta» de asertividad la cumple un bot que nunca alarma.
    assert "≥70%" not in ej and "Meta interna" not in ej
    assert "Muro de los 5" not in ej
    # reporte_sentinel ya no es el segundo escritor de tbl_salud_sistema.
    assert "INSERT INTO tbl_salud_sistema" not in rs


def test_el_dash_lee_solo_la_fase_viva():
    from pathlib import Path
    app = Path("sentinel_omega/infrastructure/dashboard/dash/app.py").read_text()
    for nombre in ("def layout_asertividad", "def layout_retro"):
        cuerpo = app[app.index(nombre):app.index(nombre) + 1500]
        assert "fase='viva'" in cuerpo and "COALESCE(en_vivo,1)=1" in cuerpo, nombre
