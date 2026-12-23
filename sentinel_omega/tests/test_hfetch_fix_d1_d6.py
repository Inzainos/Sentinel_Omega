"""H-FETCH — fix D1–D6 + tests + documentación (paquete 2026-12-10).

GO del Capitán 2026-12-10 ~14:30 CST (TABLERO :36833, dos fuentes):
construir el fix D1–D6 + tests + documentación (build ~2 h). Cadena:
Programación → Vigía → Datos → Auditor → Capitán. Construir NO es
desplegar: el despliegue requiere GO explícito aparte.

Diseño: `~/workspace/sentinel-omega/hfetch-paquete/DISENO_FIX_D1_D6_2026-12-09.md`
(136 l. / md5 `c16dfaca…`). Mecanismo de la firma fixture NO identificado
(H1/H2/H3 descartadas por evidencia viva; cadena cerrada por el Auditor,
`fef1d032…`); los D1–D6 son defaults benignos confirmados PRESENTES en el
código vivo y se corrigen por sí mismos.

Las pruebas se anclan a funciones y columnas (regla 12), no a literales
del código fuente — salvo las dos aserciones de esquema D6, que prueban
el DDL mismo (la trampa ES el texto del DDL). Cada test D1–D6 falla sin
el fix y pasa con el fix (verificado con `git stash` por defecto, ver
el reporte del paquete).

Corrección de implementación al diseño (D5): el diseño literal
(`score = ... if parts else None`) rompería `score >= 0.6` cuando parts
está vacío pero completeness > 0 (spread >= 0 y vol < 5, sin vix/fgi).
El 0.0 numérico se conserva SOLO para derivar régimen/confianza; el
composite que se PERSISTE es NULL. Ver
`test_d5_partes_vacias_con_completitud_no_crash_y_devuelve_null`.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from datetime import datetime, timezone

import pytest

from sentinel_omega.core.delta_enriched.historico import (
    _composite_from_row,
    backfill,
)
from sentinel_omega.infrastructure.pipeline import backcast as bc
from sentinel_omega.infrastructure.pipeline.data_pipeline import GeodynamicPipeline


# ─── Fixture compartida (mismo patrón que test_fixes_f_delta.py) ───────────

DDL_PSIQUE = (
    "CREATE TABLE tbl_psique_financiera ("
    " timestamp_blk TEXT PRIMARY KEY,"
    " btc_precio_usd REAL,"
    " volatilidad_24h REAL)"
)

DDL_PSIQUE_LEGACY = (
    # Esquema VIVO (8 columnas): base de backcast.py + PSIQUE_EXTRA_COLS
    # de historico.py (vix, fear_greed, yield_spread, btc_dominance,
    # fetch_flags, añadidas por ensure_schema con ALTER TABLE ADD COLUMN).
    # El fixture de 3 columnas que había aquí es el hueco que dejó pasar
    # D-FIX-AUD-1 (GRAVE, 2026-12-11): la migración recreaba la tabla con
    # 3 columnas y el test pasaba porque no modelaba la tabla viva.
    "CREATE TABLE tbl_psique_financiera ("
    " timestamp_blk TEXT PRIMARY KEY,"
    " btc_precio_usd REAL,"
    " volatilidad_24h REAL DEFAULT 0.0,"
    " vix REAL,"
    " fear_greed REAL,"
    " yield_spread REAL,"
    " btc_dominance REAL,"
    " fetch_flags TEXT)"
)

DDL_DELTA_CROSS = (
    "CREATE TABLE tbl_delta_cross ("
    " timestamp_blk TEXT PRIMARY KEY,"
    " cross_coupling REAL, geomagnetic_coupling REAL, schumann_coupling REAL,"
    " sentiment_coupling REAL, composite_score REAL, regime_label TEXT,"
    " confidence REAL, data_completeness REAL, geo_kp_max_3d REAL,"
    " geo_storm_active INTEGER, geo_schumann_deviation REAL)"
)


def _resultado_delta(**cambios):
    """Un resultado de ciclo con todo medido; `cambios` lo recorta."""
    base = {
        "sources_ok": ["fgi", "vix", "yield_spread", "btc_dominance"],
        "fetch_failures": [],
        "fear_greed": 20.0,
        "vix": 18.5,
        "yield_spread": 0.96,
        "btc_dominance": 0.60,
        "btc_precio_usd": 99000.0,
        "btc_vol_24h": 3.03,
        "delta_data_completeness": 0.8,
        "cross_coupling": 0.10,
        "geo_coupling": 0.05,
        "schumann_coupling": 0.02,
        "delta_composite_score": 0.5,
        "delta_regime_label": "EQUILIBRIUM",
        "delta_confidence": 0.6,
        "geo_kp_max_3d": 4.0,
        "geo_storm_active": 0,
        "geo_schumann_deviation": None,
    }
    base.update(cambios)
    return base


@pytest.fixture
def db_falsa(tmp_path, monkeypatch):
    """DB temporal en un árbol falso: `_persist_delta` deriva la ruta de
    `__file__` (parents[2]/data/SENTINEL_OMEGA_PRO.db), así que se le da
    un `__file__` falso apuntando al tmp. La DB real no se toca."""
    import sentinel_omega.infrastructure.pipeline.data_pipeline as dp

    raiz = tmp_path / "sentinel_omega"
    (raiz / "infrastructure" / "pipeline").mkdir(parents=True)
    (raiz / "data").mkdir(parents=True)
    falso_py = raiz / "infrastructure" / "pipeline" / "data_pipeline.py"
    falso_py.write_text("# falso para el test\n")
    db = raiz / "data" / "SENTINEL_OMEGA_PRO.db"
    db.write_bytes(b"")  # tiene que existir o _persist_delta retorna antes
    conn = sqlite3.connect(str(db))
    conn.execute(DDL_PSIQUE)
    conn.execute(DDL_DELTA_CROSS)
    conn.commit()
    conn.close()
    monkeypatch.setattr(dp, "__file__", str(falso_py))
    return str(db)


def _cross(db_falsa):
    conn = sqlite3.connect(db_falsa)
    fila = conn.execute(
        "SELECT composite_score, regime_label, confidence, data_completeness"
        " FROM tbl_delta_cross"
    ).fetchone()
    conn.close()
    return fila


# ─── D1: delta_confidence ausente → NULL (no 0.0) ──────────────────────────

def test_d1_confidence_ausente_es_null_no_cero(db_falsa, caplog):
    """Sin el fix: confidence 0.0. Con el fix: NULL + warning."""
    with caplog.at_level(logging.WARNING):
        GeodynamicPipeline()._persist_delta(
            _resultado_delta(delta_confidence=None)
        )
    fila = _cross(db_falsa)
    assert fila is not None
    assert fila[1] == "EQUILIBRIUM"
    assert fila[2] is None  # confidence IS NULL
    assert fila[0] == 0.5  # composite intacto
    assert "delta_confidence ausente (NULL)" in caplog.text


def test_d1_guarda_min_none_safe_no_truena(db_falsa):
    """completeness < 0.5 + EQUILIBRIUM + conf None: el `min(conf, 0.2)`
    viejo tronaría con TypeError si conf fuera None sin guarda. Con el
    fix: régimen INCOMPLETE y confidence NULL, sin excepción."""
    GeodynamicPipeline()._persist_delta(
        _resultado_delta(delta_confidence=None, delta_data_completeness=0.4)
    )
    fila = _cross(db_falsa)
    assert fila is not None
    assert fila[1] == "INCOMPLETE"
    assert fila[2] is None
    assert fila[3] == pytest.approx(0.4)


def test_d1_confidence_cero_medido_sigue_siendocero(db_falsa):
    """El filo: un 0.0 MEDIDO no es ausencia. delta_confidence 0.0 se
    escribe 0.0, no NULL (valor_medido, no `or`)."""
    GeodynamicPipeline()._persist_delta(
        _resultado_delta(delta_confidence=0.0)
    )
    fila = _cross(db_falsa)
    assert fila is not None
    assert fila[2] == 0.0


# ─── D2: delta_composite_score ausente → NULL (no 0.0) ─────────────────────

def test_d2_composite_ausente_es_null_no_cero(db_falsa, caplog):
    """Sin el fix: composite_score 0.0 (parece "correlación cero medida").
    Con el fix: NULL + warning."""
    with caplog.at_level(logging.WARNING):
        GeodynamicPipeline()._persist_delta(
            _resultado_delta(delta_composite_score=None)
        )
    fila = _cross(db_falsa)
    assert fila is not None
    assert fila[0] is None  # composite_score IS NULL
    assert fila[2] == 0.6  # confidence intacta
    assert "delta_composite_score ausente (NULL)" in caplog.text


# ─── D3: completeness 0.0 = 0/4 medidas; no-finito loguea ───────────────────

def test_d3_cero_de_cuatro_fuentes_es_cero_y_se_salta_la_fila(db_falsa):
    """delta_data_completeness None + 0/4 fuentes OK → completeness 0.0 y
    la fila se salta por la guarda de fila basura (no INSERT)."""
    res = _resultado_delta(
        sources_ok=[],
        fetch_failures=["fgi", "vix", "yield_spread", "btc_dominance"],
        fear_greed=None, vix=None, yield_spread=None, btc_dominance=None,
        btc_precio_usd=None, btc_vol_24h=None,
        delta_data_completeness=None,
        cross_coupling=None, geo_coupling=None, schumann_coupling=None,
    )
    GeodynamicPipeline()._persist_delta(res)
    conn = sqlite3.connect(db_falsa)
    assert conn.execute("SELECT COUNT(*) FROM tbl_delta_cross").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM tbl_psique_financiera").fetchone()[0] == 0
    conn.close()


def test_d3_dos_de_cuatro_fuentes_es_medio(db_falsa):
    """2/4 fuentes OK → completeness 0.5 (ratio medido, no default)."""
    GeodynamicPipeline()._persist_delta(
        _resultado_delta(
            sources_ok=["fgi", "vix"],
            fetch_failures=["yield_spread", "btc_dominance"],
            delta_data_completeness=None,
        )
    )
    fila = _cross(db_falsa)
    assert fila is not None
    assert fila[3] == pytest.approx(0.5)


def test_d3_no_finito_cae_a_cero_con_warning(db_falsa, caplog):
    """Un completeness no finito cae a 0.0 CON warning (antes caía en
    silencio). Sin el fix este test falla: no hay warning que capturar."""
    with caplog.at_level(logging.WARNING):
        GeodynamicPipeline()._persist_delta(
            _resultado_delta(delta_data_completeness=float("inf"))
        )
    assert "delta_data_completeness no finito" in caplog.text
    conn = sqlite3.connect(db_falsa)
    assert conn.execute("SELECT COUNT(*) FROM tbl_delta_cross").fetchone()[0] == 0
    conn.close()


# ─── D4: el log muestra el valor crudo (None se ve como None) ───────────────

def test_d4_log_muestra_none_no_cero(monkeypatch, caplog):
    """El pipeline enriquecido con completeness None y sin cross llega al
    `else` del aviso "omitting coupling keys": el log debe decir
    completeness=None, no completeness=0.00. Sin el fix dice 0.00."""
    import pandas as pd
    from types import SimpleNamespace

    import sentinel_omega.infrastructure.pipeline.data_pipeline as dp

    monkeypatch.setattr(dp, "fetch_fear_greed_index", lambda: {"value": 25.0})
    monkeypatch.setattr(dp, "fetch_coingecko_dominance", lambda: None)
    monkeypatch.setattr(dp, "fetch_binance_klines", lambda *a, **k: None)
    monkeypatch.setattr(dp, "fetch_vix", lambda: None)
    monkeypatch.setattr(dp, "fetch_yahoo_quote", lambda *a, **k: None)
    monkeypatch.setattr(dp, "fetch_tasas_yahoo", lambda: None)
    monkeypatch.setattr(dp, "fetch_sector_etfs", lambda *a, **k: {})
    fake_enriched = SimpleNamespace(
        data_completeness=None, composite_score=None, regime_label=None,
        narrative=None, confidence=None, cross=None, geophysical=None,
    )
    monkeypatch.setattr(
        "sentinel_omega.core.delta_enriched.fetchers.fetch_all",
        lambda *a, **k: SimpleNamespace(),
    )
    monkeypatch.setattr(
        "sentinel_omega.core.delta_enriched.composite.run_composite",
        lambda *a, **k: fake_enriched,
    )
    pipe = GeodynamicPipeline()
    monkeypatch.setattr(pipe, "_persist_delta", lambda r: None)
    with caplog.at_level(logging.WARNING):
        pipe.fetch_delta_data()
    assert "completeness=None" in caplog.text
    assert "completeness=0.00" not in caplog.text


# ─── D5: backfill sin componentes → composite NULL ──────────────────────────

def test_d5_sin_componentes_es_null():
    """Todo None: sin el fix score 0.0; con el fix NULL. Régimen NO_DATA
    y confianza 0.0 no cambian."""
    score, regime, conf, complete = _composite_from_row(None, None, None, None)
    assert score is None
    assert regime == "NO_DATA"
    assert conf == 0.0
    assert complete == 0.0


def test_d5_partes_vacias_con_completitud_no_crash_y_devuelve_null():
    """El caso que el diseño literal rompería: spread >= 0 y vol < 5, sin
    vix/fgi → parts [] pero completeness 0.5. Sin la corrección de
    implementación, `score >= 0.6` con score None truena (TypeError).
    Con el fix: score NULL, régimen EQUILIBRIUM, confianza como antes
    (0.2 + 0.2*2 + 0.4*0.0 = 0.6)."""
    score, regime, conf, complete = _composite_from_row(None, None, 0.5, 3.0)
    assert score is None
    assert regime == "EQUILIBRIUM"
    assert conf == pytest.approx(0.6)
    assert complete == pytest.approx(0.5)


def test_d5_con_componentes_no_cambia():
    """Con componentes el comportamiento no cambia (guardia de regresión)."""
    score, regime, conf, complete = _composite_from_row(40.0, 10.0, -0.5, 6.0)
    assert score == pytest.approx(1.0)
    assert regime == "STRESS"
    assert conf == pytest.approx(0.85)
    assert complete == pytest.approx(1.0)


def test_d5_backfill_escribe_null_en_historico(tmp_path, monkeypatch):
    """Backfill de punta a punta (regla 0): una fila psique sin
    componentes → composite_score IS NULL en tbl_delta_cross_historico.
    Sin el fix, 0.0."""
    import sentinel_omega.core.delta_enriched.historico as hist

    monkeypatch.setattr(hist, "fetch_fgi_history", lambda: ({}, None))
    monkeypatch.setattr(hist, "fetch_yahoo_history", lambda *a, **k: ({}, None))
    monkeypatch.setattr(hist, "fetch_t10y2y_fred", lambda: ({}, None))
    db = str(tmp_path / "backfill.db")
    conn = sqlite3.connect(db)
    conn.execute(DDL_PSIQUE)
    conn.execute(
        "INSERT INTO tbl_psique_financiera"
        " (timestamp_blk, btc_precio_usd, volatilidad_24h)"
        " VALUES ('2026-01-01 00:00', 99000.0, 3.0)"
    )
    conn.commit()
    conn.close()
    stats = backfill(db)
    assert stats["historico_written"] == 1
    conn = sqlite3.connect(db)
    fila = conn.execute(
        "SELECT composite_score, regime_label, confidence, data_completeness"
        " FROM tbl_delta_cross_historico"
    ).fetchone()
    assert fila[0] is None  # composite_score IS NULL
    assert fila[1] == "INCOMPLETE"
    assert fila[2] == pytest.approx(0.1)
    assert fila[3] == pytest.approx(0.25)
    assert conn.execute(
        "SELECT COUNT(*) FROM tbl_delta_cross_historico"
        " WHERE composite_score > 0"
    ).fetchone()[0] == 0  # el lector :296 no cambia con NULL
    conn.close()


# ─── D6: backcast BTC sin volatilidad → NULL; migración quita el DEFAULT ───

def test_d6_bloque_anual_escribe_null_sin_volatilidad(tmp_path):
    """ejecutar_bloque_anual sobre una DB con el DDL VIEJO (DEFAULT 0.0,
    como la DB viva hoy): las filas BTC del bloque anual llevan
    volatilidad_24h NULL, no 0.0. Sin el fix, 0.0 fabricado."""
    import pandas as pd

    db = str(tmp_path / "backcast.db")
    conn = sqlite3.connect(db)
    bc._init_backcast_tables(conn)
    # Simular la DB viva: la tabla psique con el DEFAULT viejo.
    conn.execute("DROP TABLE tbl_psique_financiera")
    conn.execute(DDL_PSIQUE_LEGACY)
    conn.commit()
    df_btc = pd.DataFrame({
        "fecha": pd.to_datetime(["2014-01-01", "2014-01-02"]),
        "precio": [100.0, 110.0],
    })
    vacio = pd.DataFrame()
    bc.ejecutar_bloque_anual(conn, 2014, vacio, vacio, vacio, df_btc)
    conn.commit()
    # Normalizado (2026-12-22): el precio de CoinGecko va a su tabla y la
    # vista lo da con la volatilidad NULL (CoinGecko no la trae).
    filas = conn.execute(
        "SELECT timestamp_blk, btc_precio_usd, volatilidad_24h"
        " FROM view_psique_financiera ORDER BY timestamp_blk"
    ).fetchall()
    assert len(filas) == 2
    assert filas[0][1] == pytest.approx(100.0)
    assert filas[0][2] is None  # volatilidad_24h IS NULL
    assert filas[1][2] is None
    conn.close()


def test_d6_migracion_quita_default_preserva_datos_y_es_idempotente(tmp_path):
    """El bundle de migración (misma reconstrucción en 12 pasos) sobre
    una DB con el esquema VIVO de 8 columnas (base + PSIQUE_EXTRA_COLS,
    construida como la viva: CREATE base + ALTER TABLE ADD COLUMN ×5):
    quita el DEFAULT, preserva TODAS las columnas y TODOS los datos tal
    cual (incluido un 0.0 ya fabricado — no reescribe historia), es
    idempotente, y un INSERT posterior que omita la columna da NULL.

    Con el artefacto anterior (recreaba la tabla con 3 columnas) este
    test FALLA: vix/fear_greed/yield_spread/btc_dominance/fetch_flags y
    sus datos desaparecen (D-FIX-AUD-1, GRAVE, 2026-12-11)."""
    db = str(tmp_path / "migracion.db")
    conn = sqlite3.connect(db)
    # Construida como la DB viva: base de backcast.py + columnas extra
    # que ensure_schema (historico.py) añade con ALTER TABLE ADD COLUMN.
    conn.execute(
        "CREATE TABLE tbl_psique_financiera ("
        " timestamp_blk TEXT PRIMARY KEY,"
        " btc_precio_usd REAL,"
        " volatilidad_24h REAL DEFAULT 0.0)"
    )
    for col, tipo in [
        ("vix", "REAL"),
        ("fear_greed", "REAL"),
        ("yield_spread", "REAL"),
        ("btc_dominance", "REAL"),
        ("fetch_flags", "TEXT"),
    ]:
        conn.execute(
            f"ALTER TABLE tbl_psique_financiera ADD COLUMN {col} {tipo}"
        )
    conn.execute(
        "INSERT INTO tbl_psique_financiera VALUES"
        # 0.0 fabricado + datos medidos en las 5 columnas extra: se preserva todo
        " ('2026-01-01 00:00', 99000.0, 0.0, 19.3, 13.0, 1.032, 0.5877, '11111'),"
        # valor real: se preserva
        " ('2026-01-02 00:00', 99500.0, 3.5, 21.49, 10.0, 0.988, 0.5852, '11111'),"
        # NULL en todo lo no medido: se preserva
        " ('2026-01-03 00:00', 100000.0, NULL, NULL, NULL, NULL, NULL, NULL)"
    )
    conn.commit()
    assert bc.migrar_psique_sin_default_volatilidad(conn) is True
    info = conn.execute("PRAGMA table_info(tbl_psique_financiera)").fetchall()
    cols = {r[1]: r[4] for r in info}
    assert [r[1] for r in info] == [
        "timestamp_blk",
        "btc_precio_usd",
        "volatilidad_24h",
        "vix",
        "fear_greed",
        "yield_spread",
        "btc_dominance",
        "fetch_flags",
    ]
    assert cols["volatilidad_24h"] is None
    filas = conn.execute(
        "SELECT * FROM tbl_psique_financiera ORDER BY timestamp_blk"
    ).fetchall()
    assert filas == [
        ("2026-01-01 00:00", 99000.0, 0.0, 19.3, 13.0, 1.032, 0.5877, "11111"),
        ("2026-01-02 00:00", 99500.0, 3.5, 21.49, 10.0, 0.988, 0.5852, "11111"),
        ("2026-01-03 00:00", 100000.0, None, None, None, None, None, None),
    ]
    # Idempotente: segunda corrida no hace nada.
    assert bc.migrar_psique_sin_default_volatilidad(conn) is False
    # Y un INSERT que omita la columna ya no fabrica 0.0.
    conn.execute(
        "INSERT INTO tbl_psique_financiera (timestamp_blk, btc_precio_usd)"
        " VALUES ('2026-01-04 00:00', 101000.0)"
    )
    assert conn.execute(
        "SELECT volatilidad_24h FROM tbl_psique_financiera"
        " WHERE timestamp_blk = '2026-01-04 00:00'"
    ).fetchone()[0] is None
    conn.close()


def test_d6_ddl_nuevo_sin_default(tmp_path):
    """El DDL nuevo ya no trae la trampa: una DB creada desde cero con
    BACKCAST_SCHEMA y otra con init_database (DDL central parcheado en
    carga) nacen con volatilidad_24h SIN DEFAULT. Anclado a la columna
    (PRAGMA table_info → dflt_value), no al texto del DDL (regla 12)."""
    db1 = str(tmp_path / "nuevo_backcast.db")
    conn = sqlite3.connect(db1)
    bc._init_backcast_tables(conn)
    cols = {
        r[1]: r[4]
        for r in conn.execute("PRAGMA table_info(tbl_psique_financiera)").fetchall()
    }
    assert cols["volatilidad_24h"] is None
    conn.close()

    from sentinel_omega.infrastructure.database.schema import init_database

    db2 = str(tmp_path / "nuevo_central.db")
    conn2 = init_database(db2)
    cols2 = {
        r[1]: r[4]
        for r in conn2.execute("PRAGMA table_info(tbl_psique_financiera)").fetchall()
    }
    assert cols2["volatilidad_24h"] is None
    conn2.close()


# ─── LOCF: el replay devuelve lo medido íntegro, no inventa nada ───────────

def test_locf_replay_devuelve_lo_medido_sin_persistir(monkeypatch):
    """Guardia (el fix no toca LOCF, pero el D1–D4 vive al lado): con las
    4 fuentes fallidas, fetch_delta_data devuelve el resultado medido
    sembrado en el caché (BTC incluido, congelado — eso es LOCF
    correcto) y NO llama a _persist_delta (el replay no escribe filas)."""
    import pandas as pd

    import sentinel_omega.infrastructure.pipeline.data_pipeline as dp

    monkeypatch.setattr(dp, "fetch_fear_greed_index", lambda: None)
    monkeypatch.setattr(dp, "fetch_coingecko_dominance", lambda: None)
    monkeypatch.setattr(dp, "fetch_binance_klines", lambda *a, **k: None)
    monkeypatch.setattr(dp, "fetch_vix", lambda: None)
    monkeypatch.setattr(dp, "fetch_yahoo_quote", lambda *a, **k: None)
    monkeypatch.setattr(dp, "fetch_tasas_yahoo", lambda: None)
    monkeypatch.setattr(dp, "fetch_sector_etfs", lambda *a, **k: {})
    pipe = GeodynamicPipeline()
    sembrado = _resultado_delta()
    pipe._locf_set("delta", dict(sembrado))
    llamadas = []
    monkeypatch.setattr(pipe, "_persist_delta", lambda r: llamadas.append(dict(r)))
    result = pipe.fetch_delta_data()
    assert result["btc_precio_usd"] == 99000.0
    assert result["fear_greed"] == 20.0
    assert result["vix"] == 18.5
    assert result["yield_spread"] == 0.96
    assert result["btc_dominance"] == 0.60
    assert result["delta_composite_score"] == 0.5
    assert result["sources_ok"] == ["fgi", "vix", "yield_spread", "btc_dominance"]
    assert llamadas == []  # el replay no persiste
