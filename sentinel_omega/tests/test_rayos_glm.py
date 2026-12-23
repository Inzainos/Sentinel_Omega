"""Rayos GOES GLM: agregación, persistencia y calibración (2026-12-14).

Datos sintéticos de test (regla 2 no aplica a bases de test).
"""
import sqlite3
from datetime import datetime, timezone

import numpy as np

from sentinel_omega.infrastructure.api import goes_glm
from sentinel_omega.infrastructure.pipeline import rayos_glm


def test_inicio_archivo_desde_nombre():
    k = "OR_GLM-L2-LCFA_G19_s20263481400200_e20263481400400_c20263481400413.nc"
    assert goes_glm.inicio_archivo(k) == datetime(2026, 12, 14, 14, 0, 20, tzinfo=timezone.utc)


def test_visibles_dependen_del_satelite():
    este = set(goes_glm.nodos_visibles(-75.2))
    oeste = set(goes_glm.nodos_visibles(-137.0))
    assert 0 in este          # Tlaxcala, visible desde GOES-Este
    assert este != oeste and 20 < len(este) < 126


def test_agrega_al_nodo_mas_cercano_y_cero_es_medicion():
    visibles = goes_glm.nodos_visibles(-75.2)
    fl = {"lat": np.array([19.3, 19.4, np.nan]), "lon": np.array([-98.2, -98.3, 0.0]),
          "energia": np.array([1e-13, 3e-13, 1e-13])}
    agg = goes_glm.agregar_por_nodo(fl, visibles)
    # mismo criterio que el resto del sistema (haversine, geometria_uvg)
    from sentinel_omega.core.shared.geometria_uvg import nodo_mas_cercano
    esperado = {}
    for la, lo in ((19.3, -98.2), (19.4, -98.3)):
        k = nodo_mas_cercano(la, lo)["id"]
        esperado[k] = esperado.get(k, 0) + 1
    for k, n in esperado.items():
        assert agg[k]["n_flashes"] == n
    assert sum(d["n_flashes"] for d in agg.values()) == 2   # el NaN no cuenta
    otro = next(v for v in visibles if v not in esperado)
    assert agg[otro]["n_flashes"] == 0 and agg[otro]["energia_max"] is None


def _res(archivo, ts, por_nodo, sat="G19"):
    return {"satelite": sat, "archivo": archivo, "ts_inicio": ts,
            "n_flashes": sum(d["n_flashes"] for d in por_nodo.values()), "por_nodo": por_nodo}


def test_persistir_no_cuenta_dos_veces_y_acumula_hora():
    c = sqlite3.connect(":memory:")
    a = _res("f1.nc", "2026-12-14 14:00:00", {0: {"n_flashes": 10, "energia_max": 1e-13, "energia_sum": 5e-13}})
    b = _res("f2.nc", "2026-12-14 14:05:00", {0: {"n_flashes": 30, "energia_max": 4e-13, "energia_sum": 9e-13}})
    assert rayos_glm.persistir(c, [a]) == 1
    assert rayos_glm.persistir(c, [a, b]) == 1          # f1 ya estaba
    fila = c.execute("SELECT n_archivos, n_flashes, energia_max FROM tbl_rayos_glm_hora").fetchone()
    assert fila == (2, 40, 4e-13)
    d = rayos_glm.densidad_reciente(c, ahora=datetime(2026, 12, 14, 14, 30, tzinfo=timezone.utc))
    assert d[0]["densidad"] == 40 / (2 * 20.0)


def test_dos_satelites_no_se_suman():
    c = sqlite3.connect(":memory:")
    rayos_glm.persistir(c, [
        _res("e.nc", "2026-12-14 14:00:00", {0: {"n_flashes": 10, "energia_max": None, "energia_sum": 0.0}}, "G19"),
        _res("o.nc", "2026-12-14 14:00:00", {0: {"n_flashes": 8, "energia_max": None, "energia_sum": 0.0}}, "G18"),
    ])
    d = rayos_glm.densidad_reciente(c, ahora=datetime(2026, 12, 14, 14, 30, tzinfo=timezone.utc))
    assert d[0]["densidad"] == 10 / 20.0


def test_sin_historia_suficiente_no_hay_umbral():
    c = sqlite3.connect(":memory:")
    u = rayos_glm.umbrales(c, usar_cache=False)
    assert u["calibrado"] is False and "faltan datos" in u["motivo"]


def test_umbral_p99_con_historia(monkeypatch):
    monkeypatch.setattr(rayos_glm, "MIN_HORAS_NODO", 100)
    monkeypatch.setattr(rayos_glm, "MIN_DIAS", 2)
    c = sqlite3.connect(":memory:")
    rayos_glm.asegurar_tablas(c)
    filas = []
    for dia in (1, 2):
        for nodo in range(100):
            n = 200 if nodo == 99 else nodo % 5   # una hora-nodo extrema por día
            filas.append((f"2026-12-0{dia} 10:00", "G19", nodo, 4, n, 1e-13 * (nodo + 1), 0.0))
    c.executemany("INSERT INTO tbl_rayos_glm_hora VALUES (?,?,?,?,?,?,?)", filas)
    u = rayos_glm.umbrales(c, usar_cache=False)
    assert u["calibrado"] is True
    assert u["umbral_densidad"] == 200 / (4 * 20.0)
    assert 0 < u["umbral_energia"] <= 1.01e-11


def test_runner_respeta_el_interruptor(monkeypatch):
    from sentinel_omega.infrastructure.pipeline.layer_runners import GeodynamicLayerRunner

    llamado = []
    monkeypatch.setattr(goes_glm, "fetch_glm", lambda *a, **k: llamado.append(1) or [])
    monkeypatch.setenv("SENTINEL_GLM_ENABLED", "0")
    assert GeodynamicLayerRunner(enable_satellite=False)._rayos_glm() is None
    assert llamado == []
