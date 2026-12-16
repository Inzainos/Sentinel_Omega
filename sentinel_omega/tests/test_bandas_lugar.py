import numpy as np
import pytest

from sentinel_omega.core.firmas.bandas_lugar import CALMA, VISPERA, BandasLugar, Disciplina


def _entrena(n=400, d=3, corr=2.0, semilla=0):
    """Rasgo 0 sube en víspera, pero cada lugar vive en su propio nivel."""
    r = np.random.default_rng(semilla)
    b = BandasLugar(d, [1, 2])
    for i in range(n):
        nodo = 1 + i % 2
        nivel = 100.0 * nodo
        a, c = nivel + r.normal(size=d), nivel + r.normal(size=d)
        a[0] += corr
        b.aprender(nodo, a, c)
    return b, r


def test_media_y_varianza_son_las_de_la_muestra():
    r = np.random.default_rng(3)
    x, y = r.normal(size=(50, 2)), r.normal(size=(50, 2))
    b = BandasLugar(2, [7])
    for a, c in zip(x, y):
        b.aprender(7, a, c)
    for lado, m in ((VISPERA, x), (CALMA, y)):
        assert np.allclose(b.media[lado, 0], m.mean(0))
        assert np.allclose(b.m2[lado, 0], ((m - m.mean(0)) ** 2).sum(0))
        assert np.allclose(b.gm2[lado], b.m2[lado, 0])


def test_cada_lugar_usa_su_propia_banda():
    b, _ = _entrena()
    for nodo in (1, 2):
        alto, bajo = b.votos(nodo, np.full(3, 100.0 * nodo + 2), np.full(3, 100.0 * nodo))
        assert alto[0] > 1 and bajo[0] < -1


def test_el_rasgo_sin_lectura_no_vota_ni_se_aprende():
    b, _ = _entrena()
    antes = b.n.copy()
    b.aprender(1, np.array([np.nan, 100.0, 100.0]), np.full(3, 100.0))
    assert (b.n - antes)[:, 0, 0].tolist() == [0, 0]
    assert np.isnan(b.votos(1, np.array([np.nan, 100.0, 100.0]))[0][0])


def test_sin_datos_suficientes_no_hay_banda():
    b = BandasLugar(1, [1])
    b.aprender(1, np.array([1.0]), np.array([0.0]))
    assert np.isnan(b.votos(1, np.array([1.0]))[0][0])


def test_el_castigo_calla_al_rasgo_que_se_equivoca():
    d = Disciplina(2, 0.05, False)
    for _ in range(200):
        d.corregir(np.array([1.0, -1.0]), np.array([0.0, 0.0]))   # el 2.º empuja al error
    assert d.voz[0] > 0.5 and d.voz[1] == 0.0
    d.cerrar()
    assert d.puntaje(np.array([1.0, -1.0])) > 0


def test_seleccion_deja_fuera_al_rasgo_del_azar():
    r, d = np.random.default_rng(1), Disciplina(2, 0.0, True)
    for _ in range(3000):
        d.corregir(np.array([r.normal() + 1.0, r.normal()]), r.normal(size=2))
    assert d.exigibles().tolist() == [True, False]


def test_se_examina_antes_de_aprender():
    d = Disciplina(1, 10.0, False)
    assert d.corregir(np.array([-1.0]), np.array([0.0])) == 0.0


def test_peso_en_el_azar_es_uno():
    d = Disciplina(1, 0.0, False)
    for s in (1.0, -1.0) * 50:
        d.corregir(np.array([s]), np.array([0.0]))
    assert d.peso()["peso"] == pytest.approx(1.0)


def test_rasgo_planetario_comparte_centro_y_el_local_no():
    r, b = np.random.default_rng(5), BandasLugar(2, range(20))
    for i in range(2000):
        n = i % 20
        x = np.array([r.normal(), 50.0 * n + r.normal()])
        b.aprender(n, x, x)
    dom = b.gm2[CALMA] / b.gl[CALMA]
    k = b._jalon(CALMA, dom)
    assert k[0] > 50 and k[1] < 0.1


def test_el_examen_usa_la_voz_cerrada_no_la_que_se_corrige():
    d = Disciplina(2, 1.0, False)
    par = np.array([1.0, -1.1]), np.zeros(2)
    assert [d.corregir(*par) for _ in range(5)] == [0.0] * 5     # mismo enjambre
    d.cerrar()
    assert d.corregir(*par) == 1.0


def test_con_seleccion_el_rasgo_que_no_supera_el_azar_se_calla():
    d, r = Disciplina(2, 0.0, True), np.random.default_rng(0)
    for _ in range(400):      # el 1.º acierta siempre; el 2.º, la mitad
        d.corregir(np.array([1.0, r.choice([-1.0, 1.0])]), np.zeros(2))
    assert not d.firme.any()                       # antes de cerrar nadie ganó voz
    d.cerrar()
    assert d.firme[0] > 0 and d.firme[1] == 0
