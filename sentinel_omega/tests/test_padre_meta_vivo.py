"""Meta-modelo del Padre en sombra, EN VIVO (2026-12-14): entrada, carga y registro.

El contrato que se fija: la entrada en vivo usa el MISMO orden de columnas que
el entrenamiento (`orden_meta()`), un hijo callado o sin modelo entra como
ausente (0, 0, 0) --- nunca con un valor inventado ---, un modelo con otra
dimensión de entrada no se usa, y la opinión llega a la fila del Juez del Padre.
El Padre es el Meta-Core (doc. «8 pasos», paso 8): vota con el peso que se
ganó en vivo (1 − 1/G); con peso 0 no toca el consenso, y un veto no se pisa.
"""
import numpy as np
import pytest

from sentinel_omega.core import sombra
from sentinel_omega.core.shared.agent_base import ConsensusResult, SignalType
from sentinel_omega.infrastructure.pipeline.juez_cycle_register import (
    register_cycle_predictions,
)
from sentinel_omega.models import train_padre_meta as pm


@pytest.fixture(autouse=True)
def _sin_cache():
    sombra._SESIONES.pop(sombra.META_BOT, None)
    sombra._CACHE_PESO.pop("padre", None)
    yield
    sombra._SESIONES.pop(sombra.META_BOT, None)
    sombra._CACHE_PESO.pop("padre", None)


CRUDAS = {"alfa1": (0.61, 1.4), "beta1": (0.72, 1.9), "loki": (0.33, 1.1),
          "omega": (0.5, 1.0)}


def _crudas(monkeypatch):
    llamados = []

    def falso(bot, rasgos):
        llamados.append(bot)
        return CRUDAS.get(bot)
    monkeypatch.setattr(sombra, "salida_cruda_sombra", falso)
    return llamados


def test_entrada_en_el_orden_del_entrenamiento_y_callado_es_ausente(monkeypatch):
    llamados = _crudas(monkeypatch)
    vec, presentes = sombra.entrada_padre_meta({"x": 1.0}, callados={"omega"})
    cols = pm.orden_meta()
    assert vec.shape == (len(cols),) and vec.dtype == np.float32
    v = dict(zip(cols, vec.tolist()))
    assert v["alfa1_conf"] == pytest.approx(0.61) and v["alfa1_sig"] == pytest.approx(1.4)
    assert v["beta1_presente"] == 1.0 and v["loki_presente"] == 1.0
    # beta2/delta sin modelo y omega callado por la guarda: (0, 0, 0)
    for b in ("beta2", "delta", "omega"):
        assert (v[f"{b}_conf"], v[f"{b}_sig"], v[f"{b}_presente"]) == (0.0, 0.0, 0.0)
    assert presentes == ["alfa1", "beta1", "loki"]
    assert "omega" not in llamados          # al callado ni se le pregunta


def test_sin_ningun_hijo_el_padre_meta_no_opina(monkeypatch):
    monkeypatch.setattr(sombra, "salida_cruda_sombra", lambda b, r: None)
    monkeypatch.setattr(sombra, "inferencia_padre_meta", lambda: object())
    assert sombra.senal_padre_meta({"x": 1.0}) is None


def _exportar_meta(destino, d, seed=0):
    from skl2onnx import convert_sklearn
    from skl2onnx.common.data_types import FloatTensorType
    from sklearn.ensemble import RandomForestRegressor
    from sklearn.multioutput import MultiOutputRegressor

    rng = np.random.default_rng(seed)
    X = rng.normal(size=(200, d)).astype(np.float32)
    alarma = X[:, 4] > 0                      # beta1_sig decide
    y = np.column_stack([np.where(alarma, 0.85, 0.3), np.where(alarma, 2.0, 1.0)])
    m = MultiOutputRegressor(RandomForestRegressor(n_estimators=10, random_state=0))
    m.fit(X, y)
    onx = convert_sklearn(m, initial_types=[("input", FloatTensorType([None, d]))],
                          target_opset=13)
    destino.mkdir(parents=True, exist_ok=True)
    (destino / pm.ARCHIVO).write_bytes(onx.SerializeToString())


def test_meta_real_carga_y_opina_por_su_entrada(tmp_path, monkeypatch):
    _exportar_meta(tmp_path, len(pm.orden_meta()))
    monkeypatch.setattr(sombra, "SOMBRA_DIR", tmp_path)
    _crudas(monkeypatch)
    alto = dict(CRUDAS, beta1=(0.9, 3.0))
    bajo = dict(CRUDAS, beta1=(0.2, -3.0))
    monkeypatch.setattr(sombra, "salida_cruda_sombra", lambda b, r: alto.get(b))
    op_alta = sombra.senal_padre_meta({"x": 1.0})
    monkeypatch.setattr(sombra, "salida_cruda_sombra", lambda b, r: bajo.get(b))
    op_baja = sombra.senal_padre_meta({"x": 1.0})
    assert op_alta["sombra_senal"] == "WATCH"
    assert op_baja["sombra_senal"] == "NEUTRAL"
    assert op_alta["sombra_hijos"] == ["alfa1", "beta1", "omega", "loki"]
    assert op_alta["sombra_peso"] == 0.0     # sin base no hay voto ganado
    # lo que le dijo cada hijo queda guardado para repasar sus errores
    assert op_alta["sombra_entrada"]["beta1"] == [0.9, 3.0]
    assert set(op_alta["sombra_entrada"]) == set(op_alta["sombra_hijos"])


def test_meta_con_otra_dimension_no_se_usa(tmp_path, monkeypatch):
    _exportar_meta(tmp_path, len(pm.orden_meta()) - 3)
    monkeypatch.setattr(sombra, "SOMBRA_DIR", tmp_path)
    assert sombra.inferencia_padre_meta() is None


def test_sin_archivo_no_hay_meta(tmp_path, monkeypatch):
    monkeypatch.setattr(sombra, "SOMBRA_DIR", tmp_path)
    assert sombra.inferencia_padre_meta() is None


class _JuezFalso:
    def __init__(self):
        self.filas = []

    def registrar_prediccion(self, bot_name, prediccion, confianza,
                             ventana_h=72, detalles=None, fase=None, **kw):
        self.filas.append((bot_name, prediccion, confianza, detalles or {}))


def _consenso():
    return ConsensusResult(consensus_reached=False, final_signal=SignalType.NEUTRAL,
                           confidence=0.31, agent_signals=[])


def test_layer_runner_anota_sin_tocar_el_consenso(monkeypatch):
    from sentinel_omega.infrastructure.pipeline import layer_runners as lr

    vistos = {}

    def falso(rasgos, callados=(), conn=None):
        vistos["callados"] = set(callados)
        return {"sombra_senal": "WATCH", "sombra_conf": 0.8, "sombra_peso": 0.0,
                "sombra_hijos": ["beta1"]}
    monkeypatch.setattr(sombra, "senal_padre_meta", falso)

    class _R:
        _sombra_rasgos = {"x": 1.0}
        _sombra_callados = {"beta2"}

        def _get_repo(self):
            raise RuntimeError("sin base")
    r = _R()
    c = _consenso()
    lr.GeodynamicLayerRunner._sombra_padre(r, c)
    assert c.final_signal == SignalType.NEUTRAL and c.confidence == 0.31
    assert c.metadata["sombra_padre"]["sombra_senal"] == "WATCH"
    assert vistos["callados"] == {"beta2"}
    assert r._sombra_rasgos is None          # no se reusa en el ciclo siguiente


def test_la_fila_del_juez_del_padre_lleva_la_opinion_de_sombra():
    c = _consenso()
    c.metadata["sombra_padre"] = {"sombra_senal": "WATCH", "sombra_conf": 0.8,
                                  "sombra_peso": 0.0, "sombra_hijos": ["beta1"],
                                  "sombra_entrada": {"beta1": [0.9, 3.0]},
                                  "otra_cosa": 1}
    juez = _JuezFalso()
    register_cycle_predictions(juez, c)
    nombre, pred, conf, d = next(f for f in juez.filas if f[0] == "padre")
    assert (pred, conf) == ("neutral", 0.31)          # el voto no cambia
    assert d["sombra_senal"] == "WATCH" and d["sombra_hijos"] == ["beta1"]
    assert d["sombra_entrada"] == {"beta1": [0.9, 3.0]}
    assert "otra_cosa" not in d


def test_sin_opinion_la_fila_del_padre_no_inventa_sombra():
    juez = _JuezFalso()
    register_cycle_predictions(juez, _consenso())
    d = next(f for f in juez.filas if f[0] == "padre")[3]
    assert not any(k.startswith("sombra_") for k in d)


def _correr_sombra_padre(monkeypatch, opinion, consenso):
    from sentinel_omega.infrastructure.pipeline import layer_runners as lr
    monkeypatch.setattr(sombra, "senal_padre_meta",
                        lambda rasgos, callados=(), conn=None: dict(opinion))

    class _R:
        _sombra_rasgos = {"x": 1.0}
        _sombra_callados = set()

        def _get_repo(self):
            raise RuntimeError("sin base")
    lr.GeodynamicLayerRunner._sombra_padre(_R(), consenso)
    return consenso


OPINION_WATCH = {"sombra_senal": "WATCH", "sombra_conf": 0.8,
                 "sombra_hijos": ["beta1"]}


def test_con_voto_ganado_manda_el_meta_si_su_confianza_ponderada_es_mayor(monkeypatch):
    c = _correr_sombra_padre(monkeypatch, dict(OPINION_WATCH, sombra_peso=0.5),
                             _consenso())                    # 0.8 × 0.5 = 0.40 ≥ 0.31
    assert c.final_signal == SignalType.WATCH and c.confidence == pytest.approx(0.40)
    m = c.metadata["sombra_padre"]
    assert m["sombra_gano"] == "meta"
    assert (m["consenso_senal"], m["consenso_conf"]) == ("neutral", 0.31)


def test_con_voto_ganado_pero_menos_confianza_manda_el_consenso(monkeypatch):
    c = _correr_sombra_padre(monkeypatch, dict(OPINION_WATCH, sombra_peso=0.3),
                             _consenso())                    # 0.24 < 0.31
    assert c.final_signal == SignalType.NEUTRAL and c.confidence == 0.31
    assert c.metadata["sombra_padre"]["sombra_gano"] == "consenso"


def test_sin_voto_ganado_no_toca_el_consenso(monkeypatch):
    c = _correr_sombra_padre(monkeypatch, dict(OPINION_WATCH, sombra_peso=0.0),
                             _consenso())
    assert c.final_signal == SignalType.NEUTRAL and c.confidence == 0.31
    assert "sombra_gano" not in c.metadata["sombra_padre"]


def test_el_veto_del_padre_no_lo_pisa_el_meta(monkeypatch):
    con_veto = _consenso()
    con_veto.veto_active = True
    c = _correr_sombra_padre(monkeypatch, dict(OPINION_WATCH, sombra_peso=0.9),
                             con_veto)
    assert c.final_signal == SignalType.NEUTRAL and c.confidence == 0.31
    assert c.metadata["sombra_padre"]["sombra_gano"] == "veto"


def test_la_fila_del_juez_dice_quien_mando_y_que_decia_el_consenso(monkeypatch):
    c = _correr_sombra_padre(monkeypatch, dict(OPINION_WATCH, sombra_peso=0.5),
                             _consenso())
    juez = _JuezFalso()
    register_cycle_predictions(juez, c)
    _, pred, conf, d = next(f for f in juez.filas if f[0] == "padre")
    assert (pred, conf) == ("watch", pytest.approx(0.40))   # el Juez califica lo que se dijo
    assert d["sombra_gano"] == "meta" and d["consenso_senal"] == "neutral"
