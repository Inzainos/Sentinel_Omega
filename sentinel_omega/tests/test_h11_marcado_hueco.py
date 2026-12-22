"""H11 — marcado del hueco psique (2026-12-09, paquete 4).

El extractor pone `psique_dias_ventana` (días distintos con filas psique en
la ventana de 336 h); el driver de entrenamiento marca (log + contador en
`stats`) las ventanas de Delta descartadas por hueco en Fase 1 y Fase 1b, y
marca las evaluaciones de Fase 2 que corren sobre el hueco (sin cambiar la
disciplina).

Las pruebas se anclan al comportamiento (valores medidos), no a literales
del código (regla 12). Los datos son sintéticos de prueba, no ingesta
(regla 2 no aplica a bases de test).
"""

from sentinel_omega.infrastructure.database import finanzas
import sqlite3
from datetime import datetime, timedelta

import pytest

from sentinel_omega.infrastructure.database.schema import init_database
from sentinel_omega.core.firmas.signature_engine import (
    extraer_features_ventana,
)
from sentinel_omega.infrastructure.pipeline.entrenamiento import (
    UMBRAL_DIAS_PSIQUE_H11,
    _es_ventana_hueco_psique,
    backtest_disciplinario,
    entrenar_reconocimiento,
    entrenar_reconocimiento_no_sismico,
)

# Rasgos psique de Delta (los 5 que el extractor lee de la tabla).
RASGOS_PSIQUE_DELTA = [
    "btc_volatilidad",
    "btc_vol_max",
    "btc_ret_win",
    "btc_vol_72h",
    "vix",
]

DDL_PSIQUE_EXTRA = ("vix REAL", "fear_greed REAL")


@pytest.fixture
def db(tmp_path):
    path = str(tmp_path / "test_h11.db")
    conn = init_database(path)
    # init_database crea tbl_psique_financiera con solo 3 columnas
    # (timestamp_blk, btc_precio_usd, volatilidad_24h); el extractor lee
    # además vix. Se añaden las que faltan, como hace la migración viva.
    for col in DDL_PSIQUE_EXTRA:
        try:
            conn.execute(
                f"ALTER TABLE tbl_psique_financiera ADD COLUMN {col}"
            )
        except sqlite3.OperationalError:
            pass  # ya existe
    conn.commit()
    yield conn, path
    conn.close()


def _seed_clima(conn, ts_evento, horas=336):
    """336 h de clima espacial antes del evento (como _seed_backcast)."""
    for h in range(horas):
        ts = ts_evento - timedelta(hours=horas - h)
        blk = ts.strftime("%Y-%m-%d %H:%M")
        conn.execute(
            "INSERT OR IGNORE INTO fact_clima_legado "
            "(timestamp_blk, bz_promedio, bz_min, bz_derivada, "
            " viento_solar_avg, viento_solar_max, kp_max, kp_promedio, "
            " proton_flux_10mev) VALUES (?,?,?,?,?,?,?,?,?)",
            (blk, -3.0, -11.0, 0.4, 430.0, 600.0, 5.5, 3.0, 12.0),
        )


def _seed_sismo(conn, ts_evento, mag=6.4, nodo=45):
    blk = ts_evento.strftime("%Y-%m-%d %H:%M")
    conn.execute(
        "INSERT OR IGNORE INTO mat_sismicidad_hora_nodo "
        "(timestamp_blk, id_nodo, sismo_count, chicos_count, sismo_max_mag) "
        "VALUES (?, ?, 1, 0, ?)",
        (blk, nodo, mag),
    )


def _seed_psique(conn, ts_evento, dias, por_dia=1, hora=None):
    """`dias` días distintos con filas psique dentro de la ventana.

    Con por_dia=1 son filas diarias a la hora del evento (época 2014–2025:
    la fila del día 14 cae justo en el inicio de la ventana, inclusivo);
    con por_dia=8 y hora=0 son 8 filas horarias de un solo día (borde del
    14 nov 2026).
    """
    if hora is None:
        hora = ts_evento.hour
    for d in range(dias):
        dia = (ts_evento - timedelta(days=d + 1)).replace(
            hour=hora, minute=0, second=0, microsecond=0
        )
        for k in range(por_dia):
            ts = dia + timedelta(hours=3 * k)
            if ts >= ts_evento:
                continue
            # Formato vivo: con segundos. Sin segundos, la comparación de
            # texto contra datetime(...,'-336 hours') excluye la fila justo
            # en el inicio de la ventana ('12:00' < '12:00:00').
            blk = ts.strftime("%Y-%m-%d %H:%M:%S")
            # Psique normalizada (2026-12-22): cada valor a la tabla de su
            # API; la firma lee view_psique_financiera con la misma forma.
            finanzas.guardar_vivo(
                conn, blk, btc_precio_usd=60000.0 + d,
                volatilidad_24h=5.0 + d * 0.1, vix=18.0, fear_greed=25.0)


def _seed_evento(conn, ts_evento, con_psique):
    _seed_clima(conn, ts_evento)
    _seed_sismo(conn, ts_evento)
    if con_psique:
        _seed_psique(conn, ts_evento, dias=14)
    conn.commit()


# ── Extractor: la métrica de cobertura ───────────────────────────────────


class TestCoberturaPsique:

    def test_ventana_sana_tiene_14_dias_y_5_rasgos(self, db):
        conn, _ = db
        ts = datetime(2026, 6, 15, 12, 0)
        _seed_clima(conn, ts)
        _seed_psique(conn, ts, dias=14)
        conn.commit()
        f = extraer_features_ventana(conn, "2026-06-15 12:00", 45)
        assert f is not None
        assert f["psique_dias_ventana"] == 14
        for k in RASGOS_PSIQUE_DELTA:
            assert k in f, k
        assert not _es_ventana_hueco_psique(f)

    def test_ventana_hueco_tiene_0_dias_y_ningun_rasgo(self, db):
        conn, _ = db
        ts = datetime(2026, 6, 15, 12, 0)
        _seed_clima(conn, ts)
        conn.commit()
        f = extraer_features_ventana(conn, "2026-06-15 12:00", 45)
        assert f is not None
        assert f["psique_dias_ventana"] == 0
        for k in RASGOS_PSIQUE_DELTA:
            assert k not in f, k
        assert _es_ventana_hueco_psique(f)

    def test_borde_1_dia_tiene_rasgos_pero_sigue_siendo_hueco(self, db):
        # Lección de la calibración: 1 día horario ya da los 5 rasgos, así
        # que la presencia de rasgos NO discrimina el borde; la métrica es
        # días con datos.
        conn, _ = db
        ts = datetime(2026, 11, 14, 12, 0)
        _seed_clima(conn, ts)
        _seed_psique(conn, ts, dias=1, por_dia=8, hora=0)
        conn.commit()
        f = extraer_features_ventana(conn, "2026-11-14 12:00", 45)
        assert f is not None
        assert f["psique_dias_ventana"] == 1
        for k in RASGOS_PSIQUE_DELTA:
            assert k in f, k
        assert _es_ventana_hueco_psique(f)


class TestUmbral:

    def test_umbral_es_7_mitad_de_ventana(self):
        assert UMBRAL_DIAS_PSIQUE_H11 == 7

    def test_predicado(self):
        assert _es_ventana_hueco_psique({"psique_dias_ventana": 0})
        assert _es_ventana_hueco_psique({"psique_dias_ventana": 1})
        assert _es_ventana_hueco_psique({"psique_dias_ventana": 6})
        assert not _es_ventana_hueco_psique({"psique_dias_ventana": 7})
        assert not _es_ventana_hueco_psique({"psique_dias_ventana": 14})
        # Sin la clave (esquema viejo): ventana sana, nunca descarta.
        assert not _es_ventana_hueco_psique({})


# ── Driver: el marcado en Fase 1 / 1b / 2 ────────────────────────────────


class TestMarcadoEntrenamiento:

    def test_fase1_marca_los_3_descartes_del_hueco(self, db):
        conn, path = db
        base = datetime(2026, 6, 1, 12, 0)
        for ev in range(3):
            _seed_evento(conn, base + timedelta(days=30 * ev),
                         con_psique=False)
        stats = entrenar_reconocimiento(path, bots=["delta"])
        assert stats["eventos"] == 3
        assert stats["ventanas_hueco_psique"] == 3
        assert stats["firmas_nuevas"] == 0

    def test_fase1_no_marca_ventanas_sanas(self, db):
        conn, path = db
        base = datetime(2026, 6, 1, 12, 0)
        for ev in range(3):
            _seed_evento(conn, base + timedelta(days=30 * ev),
                         con_psique=True)
        stats = entrenar_reconocimiento(path, bots=["delta"])
        assert stats["eventos"] == 3
        assert stats["ventanas_hueco_psique"] == 0
        assert stats["firmas_nuevas"] >= 1

    def test_fase1b_marca_descartes_del_hueco(self, db):
        conn, path = db
        base = datetime(2026, 6, 15, 12, 0)
        for ev in range(2):
            ts = base + timedelta(days=30 * ev)
            _seed_clima(conn, ts)
            conn.execute(
                "INSERT OR IGNORE INTO tbl_eventos_no_sismicos "
                "(timestamp_blk, id_nodo, event_class, intensidad) "
                "VALUES (?, 45, 'ERUPCION_VEI4', 4.0)",
                (ts.strftime("%Y-%m-%d %H:%M"),),
            )
        conn.commit()
        stats = entrenar_reconocimiento_no_sismico(path, bots=["delta"])
        assert stats["eventos"] == 2
        assert stats["ventanas_hueco_psique"] == 2
        assert stats["firmas_nuevas"] == 0

    def test_fase2_marca_evaluaciones_sobre_hueco(self, db):
        # Entrena sano (Delta consolida), borra la psique (pérdida de datos
        # posterior, como el borrado de fixtures) y re-presenta: el
        # backtest corre sobre el hueco y lo marca sin cambiar la
        # disciplina.
        conn, path = db
        base = datetime(2026, 6, 1, 12, 0)
        for ev in range(6):
            _seed_evento(conn, base + timedelta(days=30 * ev),
                         con_psique=True)
        entrenar_reconocimiento(path)
        for _t in ("fact_fin_btc_vivo", "calc_fin_btc_volatilidad",
                   "fact_fin_vix_vivo", "fact_fin_fear_greed_vivo"):
            conn.execute(f"DELETE FROM {_t}")
        conn.commit()
        stats = backtest_disciplinario(path, bots=["delta"])
        assert stats["firmas_evaluadas"] > 0
        assert stats["ventanas_hueco_psique"] >= 1
