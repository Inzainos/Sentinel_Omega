"""Bandas por lugar: entrenar, guardar, leer. Base temporal; nunca la real."""
import datetime as dt
import sqlite3

import numpy as np
import pytest

from sentinel_omega.core import memoria_aprendida as ma
from sentinel_omega.core.firmas import bandas_lugar_memoria as m


def _base(eventos):
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE tbl_historico_sismico_raw (timestamp_blk TEXT, id_nodo INT, sismo_max_mag REAL)")
    c.executemany("INSERT INTO tbl_historico_sismico_raw VALUES (?,?,?)", eventos)
    return c


def test_la_energia_solo_ve_el_pasado():
    s = m.Sismicidad(_base([("2020-01-01 00:00", 5, 5.0), ("2020-01-10 00:00", 5, 8.0)]))
    k = {n: i for i, n in enumerate(m.RASGOS_ENERGIA)}
    r = s.rasgos(5, m._seg(dt.datetime(2020, 1, 10)))      # a la hora del M8: no se cuenta
    assert r[k["ener_30d"]] == pytest.approx(1.5 * 5 + 4.8, abs=1e-6)
    assert r[k["cuenta_30d"]] == pytest.approx(np.log(2))
    assert r[k["ener_7d"]] == 0 and r[k["dias_desde_ultimo"]] == pytest.approx(np.log1p(9))
    assert np.isnan(s.rasgos(99, 0.0)).all()               # nodo sin historia: sin dato, no cero


def test_la_calma_no_tiene_sismo_ni_comparte_ventana(monkeypatch):
    ev = [((dt.datetime(2000, 1, 1) + dt.timedelta(days=40 * i)).strftime(m._F), 1, 5.0) for i in range(60)]
    c = _base(ev)
    monkeypatch.setattr(m, "lectura", lambda *a: np.zeros(2))
    s = m.Sismicidad(c)
    t, u, *_ = m.armar_pares(c, s)
    assert len(t) > 40
    for a, b in zip(t, u):
        assert abs(a - b) >= m.SEPARACION_H * 3600
        assert not s.hay(1, b, b + m.HORIZONTE_CALMA_H * 3600)


def _pares(senal, n=3000, semilla=0):
    r = np.random.default_rng(semilla)
    t = np.sort(r.uniform(m._seg(dt.datetime(2000, 1, 1)), m._seg(dt.datetime(2015, 12, 1)), n))
    A, B = r.normal(size=(n, 3)), r.normal(size=(n, 3))
    A[:, 0] += senal
    return t, t + 20 * 86400.0, r.integers(1, 4, n), A, B


BOT = {"beta1": np.array([0, 1, 2])}


def test_habla_con_senal_y_calla_sin_ella():
    con = m.entrenar_pares(_pares(1.5), BOT, 3)[2]["beta1"]
    sin = m.entrenar_pares(_pares(0.0), BOT, 3)[2]["beta1"]
    assert con["habla"] == 1 and con["acierto"] > 0.75
    assert sin["habla"] == 0 and 0.44 < sin["acierto"] < 0.56
    assert con["aviso_vispera"] > 2 * con["aviso_calma"]


def test_cada_anio_se_examina_con_bandas_anteriores(monkeypatch):
    """Nada cuya fecha tardía caiga a menos de 14 días del año pudo aprenderse."""
    visto, real = [], m.BandasLugar
    p = _pares(1.0, 600)

    class Espia(real):
        def aprender(self, nodo, a, b):
            visto.append(float(a[1])); super().aprender(nodo, a, b)

        def votos(self, nodo, a, b):
            i = int(np.where(p[3][:, 1] == a[1])[0][0])
            anio = dt.datetime.fromtimestamp(p[0][i], dt.timezone.utc).year
            lim = m._seg(dt.datetime(anio, 1, 1)) - 14 * 86400
            for x in visto:
                j = fechas[x]
                assert j < lim
            return super().votos(nodo, a, b)
    fechas = {float(a[1]): u for a, u in zip(p[3], p[1])}
    monkeypatch.setattr(m, "BandasLugar", Espia)
    m.entrenar_pares(p, BOT, 3)
    assert len(visto) == 600


def _guardada(monkeypatch, senal=1.5):
    ks = ["a", "b", "c"]
    c = _base([])
    b, d, e = m.entrenar_pares(_pares(senal), BOT, 3)
    m.guardar(c, ks, b, d, BOT, e)
    monkeypatch.setattr(m, "claves", lambda: ks)
    return c, b, d, e


def test_lo_guardado_vota_igual_que_lo_entrenado(monkeypatch):
    c, b, d, e = _guardada(monkeypatch)
    _, b2, voces = m.cargar(c)
    i, voz, um = voces["beta1"]
    x = np.array([1.0, 0.2, np.nan])
    for nodo in (1, 2, 3):
        v, v2 = b.votos(nodo, x)[0], b2.votos(nodo, x)[0]
        assert np.allclose(v, v2, equal_nan=True)
        assert np.nan_to_num(v2)[i] @ voz == pytest.approx(d["beta1"].puntaje(v))
    assert um == e["beta1"]["umbral"]


def test_la_lectura_avisa_donde_toca_una_vez_por_hora(monkeypatch):
    c, *_ = _guardada(monkeypatch)
    llamadas = []

    def lee(conn, sis, cuando, nodo):
        llamadas.append(nodo)
        return np.array([4.0 if nodo == 2 else -2.0, 0.0, 0.0])
    monkeypatch.setattr(m, "lectura", lee)
    ahora = dt.datetime(2016, 1, 1, 5, 40)
    uno = m.leer_ahora(c, ahora)
    assert [a["id_nodo"] for a in uno] == [2]
    assert m.leer_ahora(c, ahora) == uno and len(llamadas) == 3
    assert c.execute("SELECT COUNT(*), SUM(avisa) FROM tbl_bandas_lugar_lectura").fetchone() == (3, 1)


def test_quien_no_supera_el_azar_no_habla_en_vivo(monkeypatch):
    c, *_ = _guardada(monkeypatch, senal=0.0)
    assert m.cargar(c) is None and m.leer_ahora(c) == []
    assert m.cargar(_base([])) is None


def test_el_rebuild_las_vacia_pero_conserva_las_lecturas(monkeypatch):
    c, *_ = _guardada(monkeypatch)
    c.execute("INSERT INTO tbl_bandas_lugar_lectura VALUES ('2016-01-01 05:00','beta1',1,1,0,1)")
    c.commit()
    assert {t for t in m.TABLAS_APRENDIDAS} <= set(ma.restos(c))
    ma.vaciar(c)
    assert not ma.restos(c)
    assert c.execute("SELECT COUNT(*) FROM tbl_bandas_lugar_lectura").fetchone()[0] == 1


def test_el_rebuild_entrena_las_bandas():
    import pathlib
    s = (pathlib.Path(__file__).resolve().parents[2] / "deploy/rebuild_completo.py").read_text()
    assert s.index('lambda: entrenar(') < s.index(', bandas_por_lugar)') < s.index(", disciplina_y_barrido)")


def test_el_ciclo_en_vivo_lleva_la_lectura_al_padre(monkeypatch):
    from types import SimpleNamespace
    from sentinel_omega import launcher
    aviso = [{"bot": "beta1", "id_nodo": 2, "puntaje": 1.0, "umbral": 0.5}]
    monkeypatch.setattr(m, "leer_ahora", lambda conn: aviso)
    geo = SimpleNamespace(metadata={})
    assert launcher._leer_bandas_lugar(None, geo) == aviso and geo.metadata["bandas_lugar"] == aviso
