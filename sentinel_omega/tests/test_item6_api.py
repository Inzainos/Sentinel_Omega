"""§7 ítem 6 API — C-M7, C-M16, C-B14, C-B15, C-B6, C-B7, C-B8.

Patrón: test_fase2_api_cierre_d8.py (DB scratch + SENTINEL_DB + reload del
módulo api, restauración al final). Las funciones del juez (cargar_pesos,
pesos_por_merito) se sustituyen por fakes: lo que se prueba aquí es el
ENDPOINT (mapeo de campos, conexión compartida, bandera de degradado),
no el cálculo del juez (que ya tiene sus propios tests: test_disciplina,
test_episodios). Cada test falla con el código orig por la razón correcta
(campo ausente / dos conexiones distintas / sin bandera / conexión propia)
y pasa con el parche.
"""
import os
import sqlite3
from pathlib import Path

import pytest

# --- fakes del juez (valores medidos en vivo 2026-11-26, /api/bots) -------
_PESOS_FALSOS = {
    "alfa1": 1.3552,
    "delta": 1.0172,
    "_meritos_aplicados": 8,
    "_competencias_aplicadas": 8,
}

# merito_relativo ya devuelve estos 5 campos por episodio (pesos.py:169-275);
# el endpoint los tiraba en el mapeo (C-M7). Los valores son de ejemplo
# coherentes con el vivo (alfa1: 12 episodios, coste 12.0 vs mudo 18.0).
_MERITO_FALSO = {
    "alfa1": {
        "peso": 1.3552, "ahorro": 0.3552, "detectados": 29, "eventos": 34,
        "falsos_positivos": 318,
        "coste": 12.0, "coste_mudo": 18.0, "episodios": 12,
        "episodios_falsa_alarma": 2, "eventos_perdidos": 1,
    },
    "delta": {
        "peso": 1.0172, "ahorro": 0.0172, "detectados": 20, "eventos": 34,
        "falsos_positivos": 169,
        "coste": 45.0, "coste_mudo": 46.0, "episodios": 12,
        "episodios_falsa_alarma": 5, "eventos_perdidos": 3,
    },
}


@pytest.fixture(scope="module")
def api_mod(tmp_path_factory):
    """Importa api con SENTINEL_DB apuntando a una DB scratch mínima."""
    db_path = tmp_path_factory.mktemp("item6") / "api_item6.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        "CREATE TABLE TBL_PESOS_BOTS"
        " (bot_name TEXT, peso REAL, aciertos INTEGER, fallos INTEGER,"
        "  updated_at REAL)"
    )
    conn.execute(
        "INSERT INTO TBL_PESOS_BOTS VALUES ('alfa1', 1.3552, 100, 10,"
        " 1700000000.0)"
    )
    conn.execute(
        "INSERT INTO TBL_PESOS_BOTS VALUES ('delta', 1.0172, 90, 20,"
        " 1700000000.0)"
    )
    from sentinel_omega.infrastructure.database import por_modelo as _pm
    _pm.asegurar(conn)   # vistas por modelo (2026-12-22)
    conn.commit()
    conn.close()
    previo_db = os.environ.get("SENTINEL_DB")
    os.environ["SENTINEL_DB"] = str(db_path)
    import importlib
    import sentinel_omega.infrastructure.dashboard.api as api
    importlib.reload(api)
    yield api, db_path
    # Restaurar el valor anterior, no borrarlo: otros tests ya tienen su DB
    # sandbox asignada y borrarla los devolvería a producción.
    if previo_db is None:
        os.environ.pop("SENTINEL_DB", None)
    else:
        os.environ["SENTINEL_DB"] = previo_db
    importlib.reload(api)


def _fake_cargar_pesos(conn, por_merito=True, minimo_ventanas=50):
    return dict(_PESOS_FALSOS)


def _fake_pesos_por_merito(conn):
    return {k: dict(v) for k, v in _MERITO_FALSO.items()}


def _instalar_fakes(monkeypatch):
    """Sustituye las dos funciones del juez (importadas dentro de bots())."""
    import sentinel_omega.core.juez.pesos as pesos_mod
    monkeypatch.setattr(pesos_mod, "cargar_pesos", _fake_cargar_pesos)
    monkeypatch.setattr(pesos_mod, "pesos_por_merito", _fake_pesos_por_merito)


def _item_alfa1(respuesta):
    # La lista de bots sale bajo la clave "items" (snapshot de TBL_PESOS_BOTS).
    items = [b for b in respuesta["items"] if b.get("bot_name") == "alfa1"]
    assert len(items) == 1, f"se esperaba 1 item alfa1, hay {len(items)}"
    return items[0]


# ── C-M7: los campos por episodio salen del endpoint ──────────────────────


class TestCM7:
    def test_expone_campos_por_episodio(self, api_mod, monkeypatch):
        api, _ = api_mod
        _instalar_fakes(monkeypatch)
        item = _item_alfa1(api.bots())
        assert item["merito_coste"] == 12.0
        assert item["merito_coste_mudo"] == 18.0
        assert item["merito_episodios"] == 12
        assert item["merito_episodios_falsa_alarma"] == 2
        assert item["merito_eventos_perdidos"] == 1

    def test_campos_existentes_sin_cambio(self, api_mod, monkeypatch):
        # Aditivo: lo que el tablero ya dibuja sigue igual (C-M7, regla).
        api, _ = api_mod
        _instalar_fakes(monkeypatch)
        item = _item_alfa1(api.bots())
        assert item["merito"] == 1.3552
        assert item["merito_ahorro"] == 0.3552
        assert item["merito_detectados"] == 29
        assert item["merito_eventos"] == 34
        assert item["merito_falsos_positivos"] == 318


# ── C-M16: bandera de degradado (el 200 NO cambia) ───────────────────────


class TestCM16:
    def test_degradado_false_cuando_todo_sano(self, api_mod, monkeypatch):
        api, _ = api_mod
        _instalar_fakes(monkeypatch)
        r = api.bots()
        assert r["degradado"] is False
        assert r["voto"]["disponible"] is True
        assert r["merito_error"] is None

    def test_degradado_true_si_falla_el_voto_y_sigue_200(self, api_mod, monkeypatch):
        import sentinel_omega.core.juez.pesos as pesos_mod

        def _cargar_roto(conn, por_merito=True, minimo_ventanas=50):
            raise RuntimeError("DB rota simulada")

        monkeypatch.setattr(pesos_mod, "cargar_pesos", _cargar_roto)
        monkeypatch.setattr(pesos_mod, "pesos_por_merito", _fake_pesos_por_merito)
        api, _ = api_mod
        from fastapi.testclient import TestClient

        client = TestClient(api.app)
        resp = client.get("/api/bots")
        assert resp.status_code == 200  # el 200 NO cambia (C-M16)
        cuerpo = resp.json()
        assert cuerpo["degradado"] is True
        assert cuerpo["voto"]["disponible"] is False

    def test_degradado_true_si_falla_el_merito(self, api_mod, monkeypatch):
        import sentinel_omega.core.juez.pesos as pesos_mod

        def _merito_roto(conn):
            raise RuntimeError("DB rota simulada")

        monkeypatch.setattr(pesos_mod, "cargar_pesos", _fake_cargar_pesos)
        monkeypatch.setattr(pesos_mod, "pesos_por_merito", _merito_roto)
        api, _ = api_mod
        r = api.bots()
        assert r["degradado"] is True
        assert r["merito_error"] is not None
        assert "RuntimeError" in r["merito_error"]


# ── C-B15: voto y mérito comparten UNA conexión ───────────────────────────


class TestCB15:
    def test_voto_y_merito_comparten_conexion(self, api_mod, monkeypatch):
        import sentinel_omega.core.juez.pesos as pesos_mod

        conexiones = []

        def _cargar_registra(conn, por_merito=True, minimo_ventanas=50):
            conexiones.append(conn)
            return dict(_PESOS_FALSOS)

        def _merito_registra(conn):
            conexiones.append(conn)
            return {k: dict(v) for k, v in _MERITO_FALSO.items()}

        monkeypatch.setattr(pesos_mod, "cargar_pesos", _cargar_registra)
        monkeypatch.setattr(pesos_mod, "pesos_por_merito", _merito_registra)
        api, _ = api_mod
        api.bots()
        assert len(conexiones) == 2
        assert conexiones[0] is conexiones[1]


# ── C-B14: cimatica_ahora usa _repo._nueva_conexion() ─────────────────────
#
# OJO (lección de la primera versión de este test): envolver
# `_repo._nueva_conexion` NO distingue nada — `_table_exists`/`_rows`
# también la usan, así que el envoltorio se dispara igual con el código
# orig y el test pasaba en falso. Lo que distingue el fix es QUIÉN llama
# a `sqlite3.connect`: con orig, `cimatica_ahora` lo llama DIRECTO; con
# parche, solo lo llama `_nueva_conexion`. Se registra el llamador
# inmediato de cada `sqlite3.connect` y se afirma que `cimatica_ahora`
# no está entre ellos.


class TestCB14:
    def test_cimatica_ahora_no_abre_conexion_propia(self, api_mod, monkeypatch):
        import inspect
        import sqlite3

        api, _ = api_mod
        llamadores = []
        real_connect = sqlite3.connect

        def _fake_connect(*args, **kwargs):
            marco = inspect.currentframe().f_back
            llamadores.append(marco.f_code.co_name)
            return real_connect(*args, **kwargs)

        monkeypatch.setattr(sqlite3, "connect", _fake_connect)
        r = api.cimatica_ahora()
        assert r["present"] is True
        assert llamadores, "no se abrió ninguna conexión (el test no midió nada)"
        assert "cimatica_ahora" not in llamadores
        assert "_nueva_conexion" in llamadores


# ── C-B6 / C-B7 / C-B8: comentarios stale corregidos ──────────────────────


def _raiz() -> Path:
    return Path(__file__).resolve().parent.parent


class TestComentarios:
    def test_c_b6_cita_layer_runners_correcta(self):
        texto = (_raiz() / "layers" / "geodynamic" / "delta" / "agent.py").read_text()
        assert "layer_runners.py:303" not in texto
        assert "infrastructure/pipeline/layer_runners.py:664" in texto

    def test_c_b7_sin_hay_36(self):
        texto = (_raiz() / "infrastructure" / "dashboard" / "api.py").read_text()
        # La frase stale era "hay 36, asi que ..." (dos comentarios). La nota
        # histórica "(Antes: "hay 36" — cifra del 2026-09-25)" sí la menciona
        # a propósito, así que se afirma la frase, no la cifra sola.
        assert "hay 36, asi que" not in texto
        assert "585 (minimo por bot" in texto

    def test_c_b8_market_signal_deriva_del_composite(self):
        import inspect
        from sentinel_omega.infrastructure.pipeline.data_pipeline import (
            GeodynamicPipeline,
        )

        texto = inspect.getsource(GeodynamicPipeline.fetch_delta_data)
        assert "ALERT si combined>0.6" not in texto
        assert 'result.get("delta_composite_score")' in texto
        assert 'result["market_signal"]' in texto
