"""El coste del mérito es por EPISODIO, no por ventana (opción B, 2026-11-26).

Origen: el fix 2026-09-25 ("la unidad es el EPISODIO, no el ciclo") solo
llegó al freno de evidencia y a la precisión. El coste seguía por ventana:
cada ciclo con FP sumaba 1 y cada ciclo con fallo sumaba 10, así que una
alarma sostenida de 12 días costaba 169 y un evento 24. Medido 2026-11-26
(Datos, ANALISIS_DATOS_DELTA_MERITO_2026-11-26.md §3, fase viva 579
ventanas): las «169 falsas alarmas» de Delta eran 5 episodios (1 con
evento) y su mérito 0.5324 era un artefacto de conteo.

Estos tests reproducen la tabla de Datos con fixtures sintéticas (cada
evento y cada alarma en su propio día, así cada uno es un episodio
distinto) y fijan el caso núcleo: una alarma sostenida cuesta 1 episodio,
no 1 por ciclo.
"""
import sqlite3

import pytest

from sentinel_omega.core.juez.pesos import merito_relativo
from sentinel_omega.core.precursor.baseline import coste_por_episodio

CALMA = "sin eventos en ventana de 72h (global)"
EVENTO = "M5.2 a 130 km"

_DIA = 86400.0


@pytest.fixture
def conn():
    c = sqlite3.connect(":memory:")
    c.execute(
        "CREATE TABLE TBL_JUEZ_AUDITORIA (timestamp REAL, bot_name TEXT, "
        "verdad TEXT, resultado TEXT, fase TEXT)"
    )
    return c


def _poblar_episodios(conn, bot, detectados=0, perdidos=0, falsas=0, calma_ok=0):
    """Un bot con `detectados` eventos distintos cazados, `perdidos` eventos
    distintos fallados y `falsas` episodios de falsa alarma, cada uno en su
    propio día (así cada evento y cada alarma son episodios distintos)."""
    crudas = (
        [(EVENTO, "ACIERTO")] * detectados
        + [(EVENTO, "FALLO")] * perdidos
        + [(CALMA, "FALSO_POSITIVO")] * falsas
        + [(CALMA, "ACIERTO")] * calma_ok
    )
    filas = [
        ((i + 1) * _DIA, bot, verdad, resultado, "viva")
        for i, (verdad, resultado) in enumerate(crudas)
    ]
    conn.executemany("INSERT INTO TBL_JUEZ_AUDITORIA VALUES (?,?,?,?,?)", filas)
    conn.commit()


def test_delta_por_episodio_da_10172(conn):
    # La tabla de Datos §3, fila Delta: 6 episodios de alarma (1 con
    # evento), 29 eventos distintos (1 detectado). Coste 5 + 280 = 285,
    # mudo 290, ahorro +0.0172, peso 1.0172. Por ventana era 0.5324.
    _poblar_episodios(conn, "delta", detectados=1, perdidos=28, falsas=5,
                      calma_ok=50)
    m = merito_relativo(conn, "delta")
    assert m is not None
    assert m["episodios"] == 6
    assert m["episodios_con_evento"] == 1
    assert m["eventos_distintos"] == 29
    assert m["episodios_falsa_alarma"] == 5
    assert m["eventos_perdidos"] == 28
    assert m["coste"] == 285
    assert m["coste_mudo"] == 290
    assert m["ahorro"] == pytest.approx(0.0172, abs=1e-4)
    assert m["peso"] == pytest.approx(1.0172, abs=1e-4)


def test_alfa1_por_episodio_da_13552(conn):
    # La tabla de Datos §3, fila alfa1: 29 episodios de alarma (12 con
    # evento), 29 eventos distintos (12 detectados). Coste 17 + 170 = 187,
    # mudo 290, ahorro +0.3552, peso 1.3552 — el mejor detector, primero.
    _poblar_episodios(conn, "alfa1", detectados=12, perdidos=17, falsas=17,
                      calma_ok=50)
    m = merito_relativo(conn, "alfa1")
    assert m is not None
    assert m["episodios"] == 29
    assert m["episodios_con_evento"] == 12
    assert m["episodios_falsa_alarma"] == 17
    assert m["eventos_perdidos"] == 17
    assert m["coste"] == 187
    assert m["coste_mudo"] == 290
    assert m["ahorro"] == pytest.approx(0.3552, abs=1e-4)
    assert m["peso"] == pytest.approx(1.3552, abs=1e-4)


def test_una_alarma_sostenida_cuesta_un_episodio(conn):
    # El caso núcleo del fix: 100 ciclos seguidos de falsa alarma (cada 5
    # min, una sola racha de ~8 h) son UN episodio, no 100. Por ventana el
    # coste sería 100 + 290 = 390; por episodio es 1 + 290 = 291.
    t0 = 40 * _DIA
    racha = [(t0 + i * 300.0, "sostenido", CALMA, "FALSO_POSITIVO", "viva")
             for i in range(100)]
    conn.executemany("INSERT INTO TBL_JUEZ_AUDITORIA VALUES (?,?,?,?,?)", racha)
    _poblar_episodios(conn, "sostenido", perdidos=29, calma_ok=50)
    m = merito_relativo(conn, "sostenido")
    assert m is not None
    assert m["falsos_positivos"] == 100      # descriptivo por ventana: intacto
    assert m["episodios_falsa_alarma"] == 1  # el coste, por episodio
    assert m["coste"] == 291
    assert m["coste_mudo"] == 290
    assert m["peso"] == pytest.approx(0.9966, abs=1e-4)


def test_por_episodio_igual_a_por_ventana_si_cada_fila_es_un_episodio(conn):
    # Invariante que sostiene test_pesos_merito.py: sus fixtures separan
    # cada fila un día, así que por episodio == por ventana en ellas y los
    # pesos que fijan no se mueven. El perfil «útil»: caza 5 de 10 con 2
    # falsas alarmas; coste 5*10 + 2 = 52, mudo 100, peso 1.48. Solo 10
    # eventos distintos: pasa `minimo_eventos=1` como en test_pesos_merito.py
    # (aquí se mide la aritmética, no el freno de evidencia).
    _poblar_episodios(conn, "util", detectados=5, perdidos=5, falsas=2,
                      calma_ok=83)
    m = merito_relativo(conn, "util", minimo_eventos=1)
    assert m["coste"] == 52
    assert m["coste_mudo"] == 100
    assert m["peso"] == pytest.approx(1.48)


def test_el_mudo_sigue_pesando_uno(conn):
    # Nunca alarma: 10 eventos distintos perdidos, 0 episodios de alarma.
    # Coste 100 = mudo 100; ni premio ni castigo. Solo 10 eventos: pasa
    # `minimo_eventos=1` (aquí se mide la aritmética, no el freno).
    _poblar_episodios(conn, "mudo", perdidos=10, calma_ok=90)
    m = merito_relativo(conn, "mudo", minimo_eventos=1)
    assert m["peso"] == pytest.approx(1.0)
    assert m["ahorro"] == pytest.approx(0.0)
    assert m["coste"] == 100 and m["coste_mudo"] == 100


def test_coste_por_episodio_directo():
    # La función sola: 3 FP seguidos (5 min) son 1 episodio; 1 evento
    # perdido es 1 fallo. Coste 1 + 10 = 11, mudo 10.
    filas = [(1000.0 + i * 300.0, CALMA, "FALSO_POSITIVO") for i in range(3)]
    filas += [(1000.0 + 86400.0, EVENTO, "FALLO")]
    ce = coste_por_episodio(filas)
    assert ce["episodios_alarma"] == 1
    assert ce["episodios_falsa_alarma"] == 1
    assert ce["eventos_distintos"] == 1
    assert ce["eventos_perdidos"] == 1
    assert ce["coste_sistema"] == 11
    assert ce["coste_mudo"] == 10
    assert coste_por_episodio([]) is None
