"""La SPA muestra la vara canónica (2026-12-22, decisión del Capitán).

Hasta ese día sus cuatro pestañas (Principal, Padre+Juez, Síntesis, Loki)
dibujaban `asertividad_viva_individual/_global` de `/api/bots`: aciertos /
(aciertos+fallos) de los CONTADORES de TBL_PESOS_BOTS, sin falsas alarmas.
Medido con los veredictos vivos reales: global 99.8 % contra 66.6 % de la vara;
Delta 99.8 % contra 21.6 %."""
import importlib
import os
import sqlite3
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parents[1] / "infrastructure" / "dashboard" / "web" / "src"


@pytest.fixture(scope="module")
def api(tmp_path_factory):
    ruta = tmp_path_factory.mktemp("spa") / "spa.db"
    c = sqlite3.connect(ruta)
    c.execute("CREATE TABLE TBL_PESOS_BOTS (bot_name TEXT, peso REAL, aciertos INTEGER, "
              "fallos INTEGER, updated_at REAL)")
    c.executemany("INSERT INTO TBL_PESOS_BOTS VALUES (?, 1.0, 999, 1, 0)", [("delta",), ("padre",)])
    c.execute("CREATE TABLE TBL_JUEZ_AUDITORIA (id INTEGER PRIMARY KEY, timestamp REAL, "
              "bot_name TEXT, prediccion TEXT, verdad TEXT, resultado TEXT, fase TEXT, "
              "en_vivo INTEGER, ventana_h INTEGER)")
    c.execute("CREATE VIEW viva_real AS SELECT * FROM TBL_JUEZ_AUDITORIA WHERE fase = 'viva'")
    filas = ([("delta", "sin eventos", "FALSO_POSITIVO")] * 3 + [("delta", "M6", "ACIERTO")]
             + [("padre", "sin eventos", "ACIERTO")] * 3 + [("padre", "M6", "FALLO")])
    c.executemany("INSERT INTO TBL_JUEZ_AUDITORIA (timestamp, bot_name, verdad, resultado, fase, "
                  "en_vivo, ventana_h) VALUES (1, ?, ?, ?, 'viva', 1, 72)", filas)
    from sentinel_omega.infrastructure import etl
    from sentinel_omega.infrastructure.database import por_modelo
    por_modelo.asegurar(c)
    etl.asegurar(c)
    c.commit()
    c.close()
    previo = os.environ.get("SENTINEL_DB")
    os.environ["SENTINEL_DB"] = str(ruta)
    import sentinel_omega.infrastructure.dashboard.api as mod
    importlib.reload(mod)
    yield mod, ruta
    if previo is None:
        os.environ.pop("SENTINEL_DB", None)
    else:
        os.environ["SENTINEL_DB"] = previo
    importlib.reload(mod)


def test_api_bots_trae_la_vara_por_bot_y_global(api):
    mod, ruta = api
    from sentinel_omega.core.precursor.baseline import vara_viva
    r = mod.bots()
    c = sqlite3.connect(ruta)
    items = {i["bot_name"]: i for i in r["items"]}
    for bot in ("delta", "padre"):
        v = vara_viva(c, bot)
        assert items[bot]["vara_asertividad"] == pytest.approx(v.asertividad)
        assert items[bot]["vara_asertividad_muda"] == pytest.approx(v.asertividad_muda)
        assert items[bot]["vara_ventanas"] == v.ventanas
        assert items[bot]["vara_ganancia"] == v.ganancia
    assert items["delta"]["vara_asertividad"] == pytest.approx(0.25)     # no 0.999
    g = vara_viva(c)
    assert r["vara_asertividad_global"] == pytest.approx(g.asertividad)
    assert r["vara_asertividad_muda_global"] == pytest.approx(g.asertividad_muda)
    assert r["vara_ventanas_global"] == g.ventanas == 8


def test_la_spa_ya_no_lee_el_marcador_como_asertividad():
    fuente = "\n".join(p.read_text(encoding="utf-8") for p in WEB.rglob("*.tsx"))
    assert "asertividad_viva_individual" not in fuente
    assert "asertividad_viva_global" not in fuente
    for campo in ("vara_asertividad", "vara_asertividad_muda", "vara_ganancia",
                  "vara_asertividad_global"):
        assert campo in fuente, campo
