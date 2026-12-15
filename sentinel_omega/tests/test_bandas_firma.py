"""Bandas por firma y por dominio (diseño del Capitán, 2026-12-14)."""
import numpy as np
import pytest

from sentinel_omega.core.firmas import bandas as B
from sentinel_omega.core.firmas.signature_engine import FEATURE_KEYS, _vector

I = {k: i for i, k in enumerate(FEATURE_KEYS)}


def test_escala_log_por_rasgo_y_negativo_imposible_es_nan():
    v = _vector({"xray_max": 1e-7, "sismo_count_win": -1.0, "kp_mean": 3.0})
    t = B.transformar(v)
    assert t[I["xray_max"]] == pytest.approx(-7.0)
    assert np.isnan(t[I["sismo_count_win"]])          # no se inventa
    assert t[I["kp_mean"]] == 3.0                      # lineal intacto


def test_welford_de_la_firma():
    b = B.banda_nueva(B.transformar(_vector({"kp_mean": 1.0})))
    for x in (2.0, 3.0):
        b = B.actualizar_banda(b, B.transformar(_vector({"kp_mean": x})))
    n, m, m2 = b["kp_mean"]
    assert (n, m, m2) == (3.0, 2.0, 2.0)


def test_banda_encoge_del_dominio_a_la_propia():
    s2 = np.array([4.0])
    # vista una vez: la banda es la del dominio
    assert B.anchos(np.array([1.0]), np.array([0.0]), s2)[0] == pytest.approx(2.0)
    # muchas recurrencias casi idénticas: la banda se estrecha a la propia
    n = 1000.0
    b = B.anchos(np.array([n]), np.array([0.01 * (n - 1)]), s2)[0]
    assert b < 0.2


def _firma(vals, n=1.0, m2=0.0):
    d = len(FEATURE_KEYS)
    M = np.full((1, d), np.nan); N = np.zeros((1, d)); M2 = np.zeros((1, d))
    for k, x in vals.items():
        M[0, I[k]] = x; N[0, I[k]] = n; M2[0, I[k]] = m2
    return M, N, M2


def test_quorum_no_todos_tienen_que_concordar():
    ks = ["kp_mean", "kp_max", "viento_avg", "bz_mean", "lod"]
    M, N, M2 = _firma({k: 0.0 for k in ks})
    s2 = np.full(len(FEATURE_KEYS), 1.0)               # dominio σ = 1
    ev = {k: 0.5 for k in ks}; ev["lod"] = 10.0         # 4 dentro (|0.5|≤2), 1 fuera
    vt = B.transformar(_vector(ev))
    assert B.similitudes_bandas(vt, M, N, M2, s2)[0] == pytest.approx(0.8)
    # con menos de 4 rasgos comparables no se reconoce
    vt3 = B.transformar(_vector({k: 0.0 for k in ks[:3]}))
    assert B.similitudes_bandas(vt3, M, N, M2, s2)[0] == 0.0


def test_sol_quieto_es_el_mismo_patron_en_bandas():
    """1e-7 vs 2e-7 de rayos X: la penalización relativa los separaba; en log10
    con la variación natural del dominio caen dentro de la banda."""
    ks = ["xray_mean", "xray_max", "kp_mean", "viento_avg"]
    base = {"xray_mean": 1e-7, "xray_max": 1e-7, "kp_mean": 2.0, "viento_avg": 400.0}
    t0 = B.transformar(_vector(base))
    M, N, M2 = _firma({k: t0[I[k]] for k in ks})
    s2 = np.full(len(FEATURE_KEYS), np.nan)
    s2[I["xray_mean"]] = s2[I["xray_max"]] = 0.5 ** 2   # σ_dom ~ media década
    s2[I["kp_mean"]] = 1.0; s2[I["viento_avg"]] = 80.0 ** 2
    ev = dict(base, xray_mean=2e-7, xray_max=2e-7)
    assert B.similitudes_bandas(B.transformar(_vector(ev)), M, N, M2, s2)[0] == 1.0
    # una llamarada X (1e-4) sí sale de la banda en esos dos rasgos
    evx = dict(base, xray_mean=1e-5, xray_max=1e-4)
    assert B.similitudes_bandas(B.transformar(_vector(evx)), M, N, M2, s2)[0] == pytest.approx(0.5)


@pytest.fixture
def limpio(monkeypatch):
    """Dominio/umbrales vacíos y sin pesos de discriminación; se restaura."""
    from sentinel_omega.core.firmas import signature_engine as se
    monkeypatch.setattr(se, "_PESOS_DISCRIMINACION", None)
    B.reiniciar_dominios()
    yield
    B.reiniciar_dominios()
    monkeypatch.setattr(B, "_CARGADO", False)


def test_sin_dominio_no_hay_banda():
    """Sin dominio medido una varianza propia de 1-2 g.l. no hace banda."""
    s2 = np.array([np.nan, np.nan])
    b = B.anchos(np.array([2.0, 50.0]), np.array([0.5, 10.0]), s2)
    assert np.isnan(b).all()


def test_quorum_de_emparejamiento_sale_del_binomial_de_z():
    assert B.P_DENTRO == pytest.approx(0.9545, abs=1e-4)
    assert B.quorum_minimo(4) == 0.75
    assert B.quorum_minimo(5) == 0.8
    assert B.quorum_minimo(10) == 0.8
    # nunca exige todos con d ≥ 2: «no todos tienen que concordar»
    assert all(B.quorum_minimo(d) < 1.0 for d in range(2, 60))


def test_dominio_es_varianza_dentro_de_firma_no_total(limpio, tmp_path):
    """Dos patrones lejanos y apretados: el dominio mide su anchura (σ≈0,1),
    no la distancia entre ellos (σ total ≈ 50)."""
    import sqlite3
    rng = np.random.default_rng(7)
    for centro in (0.0, 100.0):
        banda = None
        for _ in range(25):
            vt = B.transformar(_vector({"kp_mean": centro + rng.normal(0, 0.1)}))
            banda = B.actualizar_banda(banda, vt, "beta1")
    d = B.dominio("beta1")
    assert d.gl[I["kp_mean"]] == 48.0                     # 2 × (25 − 1)
    s = float(np.sqrt(d.sigma2()[I["kp_mean"]]))
    assert 0.07 < s < 0.14
    c = sqlite3.connect(tmp_path / "d.db")
    B.guardar_dominios(c)
    B.reiniciar_dominios()
    assert np.isnan(B.dominio("beta1").sigma2()[I["kp_mean"]])
    assert B.cargar_dominios(c) == 1
    assert float(np.sqrt(B.dominio("beta1").sigma2()[I["kp_mean"]])) == pytest.approx(s)


def test_dominio_exige_grados_de_libertad(limpio):
    banda = None
    for x in range(B.MIN_GL_DOMINIO):                     # MIN_GL − 1 g.l.
        banda = B.actualizar_banda(banda, B.transformar(_vector({"kp_mean": float(x)})), "alfa1")
    assert np.isnan(B.dominio("alfa1").sigma2()[I["kp_mean"]])
    B.actualizar_banda(banda, B.transformar(_vector({"kp_mean": 3.0})), "alfa1")
    assert np.isfinite(B.dominio("alfa1").sigma2()[I["kp_mean"]])


# ─── Integración con el motor (BANDAS_ACTIVAS) ──────────────────────────────

KS = ["kp_mean", "kp_max", "viento_avg", "bz_mean", "schumann_mean"]
BASE = {"kp_mean": 3.0, "kp_max": 5.0, "viento_avg": 450.0, "bz_mean": -4.0,
        "schumann_mean": 7.8}


def _ruido(rng, escala=0.01):
    return {k: v * (1.0 + rng.normal(0, escala)) for k, v in BASE.items()}


@pytest.fixture
def memoria_con_bandas(tmp_path, monkeypatch, limpio):
    from sentinel_omega.core.firmas.signature_engine import FirmaMemoria
    from sentinel_omega.infrastructure.database.schema import init_database
    monkeypatch.setattr(B, "BANDAS_ACTIVAS", True)
    conn = init_database(str(tmp_path / "b.db"))
    B.reiniciar_dominios()                    # como el preentrenamiento
    yield conn, FirmaMemoria(conn)
    conn.close()


def _ts(i, dias=15):
    """Avistamientos en episodios independientes (≥ 336 h entre sí)."""
    from datetime import datetime, timedelta
    return (datetime(2000, 1, 1) + timedelta(days=dias * i)).strftime("%Y-%m-%d %H:%M")


def _entrenar_patron(mem, n=40):
    rng = np.random.default_rng(3)
    fid = None
    for i in range(n):
        fid, _, _ = mem.registrar("beta1", "SISMO_M6", 45, _ruido(rng), f"e{i}", _ts(i))
    return fid


def test_arranque_relativo_y_banda_aprendida(memoria_con_bandas):
    conn, mem = memoria_con_bandas
    fid = _entrenar_patron(mem)
    n_firmas, rec, bj = conn.execute(
        "SELECT COUNT(*), MAX(recurrencia), MAX(bandas_json) FROM TBL_FIRMAS").fetchone()
    assert n_firmas == 1 and rec == 40           # el arranque relativo las juntó
    banda = B.banda_desde_json(bj)
    assert banda["kp_mean"][0] == 40.0           # Welford con todas
    assert B.dominio("beta1").gl[I["kp_mean"]] == 39.0


def test_quorum_reconoce_con_un_rasgo_fuera(memoria_con_bandas):
    """Un rasgo disparado ×100 y los otros cuatro dentro: la similitud relativa
    da 0,80 < 0,85 (firma nueva); el quórum 4/5 = 0,80 alcanza el binomial de
    Z para d=5 y lo reconoce como el mismo patrón."""
    from sentinel_omega.core.firmas.signature_engine import similitud
    conn, mem = memoria_con_bandas
    fid = _entrenar_patron(mem)
    raro = dict(BASE, viento_avg=45000.0)
    assert similitud(raro, BASE) < 0.85
    fid2, _, nueva = mem.registrar("beta1", "SISMO_M6", 45, raro, "x", _ts(50))
    assert (fid2, nueva) == (fid, False)
    # y dos rasgos fuera (3/5 = 0,6) ya no es el mismo patrón
    raro2 = dict(raro, kp_mean=300.0)
    _, _, nueva2 = mem.registrar("beta1", "SISMO_M6", 45, raro2, "y", _ts(51))
    assert nueva2 is True


def test_bandera_apagada_es_el_motor_de_siempre(tmp_path, monkeypatch, limpio):
    from sentinel_omega.core.firmas.signature_engine import FirmaMemoria
    from sentinel_omega.infrastructure.database.schema import init_database
    monkeypatch.setattr(B, "BANDAS_ACTIVAS", False)
    conn = init_database(str(tmp_path / "c.db"))
    mem = FirmaMemoria(conn)
    fid = _entrenar_patron(mem)
    _, _, nueva = mem.registrar("beta1", "SISMO_M6", 45, dict(BASE, viento_avg=45000.0),
                                "x", _ts(50))
    assert nueva is True
    cols = {r[1] for r in conn.execute("PRAGMA table_info(TBL_FIRMAS)")}
    assert "bandas_json" not in cols             # ni siquiera migra
    conn.close()


def test_aviso_en_vivo_usa_la_banda(memoria_con_bandas):
    conn, mem = memoria_con_bandas
    _entrenar_patron(mem)                        # recurrencia 40 → consolidada
    raro = dict(BASE, viento_avg=45000.0)
    m = mem.match_estado_actual(raro, bot="beta1")
    assert len(m) == 1 and m[0]["similitud"] == pytest.approx(0.8)
    assert mem.match_estado_actual(dict(raro, kp_mean=300.0), bot="beta1") == []


def test_reconocimientos_contra_sin_bandas_es_lo_de_antes(monkeypatch):
    from sentinel_omega.core.firmas import signature_engine as se
    monkeypatch.setattr(B, "BANDAS_ACTIVAS", False)
    rng = np.random.default_rng(1)
    M = np.vstack([_vector(_ruido(rng, 0.3)) for _ in range(20)])
    v = _vector(BASE)
    u = np.full(20, 0.8)
    assert (se.reconocimientos_contra(v, M, u, ["beta1"] * 20, None)
            == (se.similitudes_contra(v, M) >= u)).all()


def test_dominio_recalculado_de_la_memoria_es_el_aprendido_en_linea(memoria_con_bandas):
    """Serie, paralelo, incremental y vivo usan la misma suma: recalcular el
    dominio desde `bandas_json` da exactamente lo acumulado en línea."""
    conn, mem = memoria_con_bandas
    rng = np.random.default_rng(11)
    for i in range(35):
        mem.registrar("beta1", "SISMO_M6", 45, _ruido(rng, 0.02), f"a{i}", _ts(i))
        mem.registrar("beta1", "SISMO_M5", 12, dict(_ruido(rng, 0.02), kp_mean=8.0),
                      f"b{i}", _ts(i))
    gl0 = B.dominio("beta1").gl.copy()
    m20 = B.dominio("beta1").m2.copy()
    assert gl0[I["kp_mean"]] == 68.0
    B.recalcular_dominios(conn)
    assert np.array_equal(B.dominio("beta1").gl, gl0)
    assert np.allclose(B.dominio("beta1").m2, m20, rtol=1e-9, atol=1e-12)


def test_el_mismo_episodio_no_estrecha_la_banda(limpio):
    """Pseudo-réplicas (mismo enjambre, ventanas solapadas) no aportan
    varianza: dentro de 336 h la banda no se mueve; fuera, sí."""
    b = B.banda_nueva(B.transformar(_vector({"kp_mean": 1.0})), "2020-01-01 00:00")
    b2 = B.actualizar_banda(b, B.transformar(_vector({"kp_mean": 1.0})), "padre", "2020-01-10 00:00")
    assert b2["kp_mean"] == [1.0, 1.0, 0.0]
    assert B.dominio("padre").gl[I["kp_mean"]] == 0.0
    b3 = B.actualizar_banda(b2, B.transformar(_vector({"kp_mean": 3.0})), "padre", "2020-01-15 00:00")
    assert b3["kp_mean"] == [2.0, 2.0, 2.0] and B.dominio("padre").gl[I["kp_mean"]] == 1.0


def test_una_firma_nunca_es_mas_ancha_que_su_dominio():
    s2 = np.array([1.0])
    # miles de miembros muy dispersos: sin tope la banda sería σ=10
    n = 5000.0
    assert B.anchos(np.array([n]), np.array([100.0 * (n - 1)]), s2)[0] == pytest.approx(1.0)


def test_quorum_suave_conserva_la_magnitud(monkeypatch):
    """Variante B: dentro/fuera pierde CUÁNTO se aleja; el suave no. Más lejos
    = menos similitud, aunque los dos queden dentro de la banda."""
    monkeypatch.setattr(B, "MODO_QUORUM", "suave")
    ks = ["kp_mean", "kp_max", "viento_avg", "bz_mean", "lod"]
    M, N, M2 = _firma({k: 0.0 for k in ks})
    s2 = np.full(len(FEATURE_KEYS), 1.0)
    cerca = B.similitudes_bandas(B.transformar(_vector({k: 0.2 for k in ks})), M, N, M2, s2)[0]
    lejos = B.similitudes_bandas(B.transformar(_vector({k: 1.5 for k in ks})), M, N, M2, s2)[0]
    assert cerca == pytest.approx(1 - 0.1 / 2) and lejos == pytest.approx(1 - 0.75 / 2)
    assert cerca > lejos >= B.minimo_emparejamiento(5) - 0.4
    # el mínimo del mismo patrón crece con d (menos varianza de la media)
    assert B.minimo_emparejamiento(4) < B.minimo_emparejamiento(48) < 1.0
