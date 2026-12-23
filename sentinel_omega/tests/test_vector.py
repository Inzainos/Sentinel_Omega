"""Vector ONNX de delta (H10/C-G4 + H20/C-M13) — tests del paquete motor+ONNX
y del paquete H20.

La dimensión era 16 (motor+ONNX: 4 `btc_*` × 3 (12) + `vix` × 2 +
`trends_mean` × 2) y pasa a 18 (H20: + `delta_cross_coupling` × 2, el cruce
geo↔financiero que ya computa). La cobertura se midió POR BOT (revisión
§4): 135/135 firmas de delta llevan `vix`, 30/135 llevan `trends_mean` —
el error del 2026-09-27 fue medir delta+alfa2+padre juntas.

El test discriminador es `test_vector_lleva_vix_y_trends`: el vector viejo
no llevaba ni `vix` ni `trends_mean`, así que FALLA con el código original.
El discriminador H20 es `test_vector_lleva_cross`: el vector de 16 no
llevaba `delta_cross_coupling`, así que FALLA con el código original.
"""

import numpy as np

from sentinel_omega.core.features_onnx import (
    BOT_DIMS,
    FEATURE_ORDER,
    vector_para,
)

RASGOS_COMPLETOS = {
    "btc_volatilidad": 0.11,
    "btc_vol_max": 0.22,
    "btc_ret_win": 0.33,
    "btc_vol_72h": 0.44,
    "vix": 14.87,
    "trends_mean": 55.5,
    "delta_cross_coupling": 0.42,
}

VECTOR_COMPLETO = np.array(
    [0.11, 0.22, 0.33, 0.44,
     0.11, 0.22, 0.33, 0.44,
     0.11, 0.22, 0.33, 0.44,
     14.87, 14.87, 55.5, 55.5, 0.42, 0.42],
    dtype=np.float32,
)


def test_dimension_es_18():
    assert BOT_DIMS["delta"] == 18
    assert len(FEATURE_ORDER["delta"]) == 18


def test_vector_lleva_vix_y_trends():
    """Discriminador H10: el vector viejo repetía solo los 4 `btc_*`."""
    orden = FEATURE_ORDER["delta"]
    assert orden.count("vix") == 2, orden
    assert orden.count("trends_mean") == 2, orden
    for clave in ("btc_volatilidad", "btc_vol_max", "btc_ret_win", "btc_vol_72h"):
        assert orden.count(clave) == 3, (clave, orden.count(clave))


def test_vector_lleva_cross():
    """Discriminador H20 (C-M13): el vector de 16 no llevaba el cruce."""
    orden = FEATURE_ORDER["delta"]
    assert orden.count("delta_cross_coupling") == 2, orden
    assert orden[-2:] == ["delta_cross_coupling", "delta_cross_coupling"], orden


def test_vector_para_coloca_cada_rasgo():
    vec = vector_para("delta", RASGOS_COMPLETOS)
    assert vec.shape == (18,)
    assert np.allclose(vec, VECTOR_COMPLETO), vec


def test_vector_para_ausente_es_cero():
    """Un rasgo ausente es 0.0 («no lo sé») en las dos posiciones, igual en
    entrenamiento y en vivo: 105/135 firmas no llevan `trends_mean`.
    (Comparación con tolerancia: el vector es float32 y 14.87 no es exacto
    en binario.)"""
    vec = vector_para("delta", {k: v for k, v in RASGOS_COMPLETOS.items()
                                if k != "trends_mean"})
    assert vec[14] == 0.0 and vec[15] == 0.0
    assert abs(vec[12] - 14.87) < 1e-4 and abs(vec[13] - 14.87) < 1e-4
    vec_sin_vix = vector_para("delta", {k: v for k, v in RASGOS_COMPLETOS.items()
                                        if k != "vix"})
    assert vec_sin_vix[12] == 0.0 and vec_sin_vix[13] == 0.0
    vec_sin_cross = vector_para("delta", {k: v for k, v in RASGOS_COMPLETOS.items()
                                          if k != "delta_cross_coupling"})
    assert vec_sin_cross[16] == 0.0 and vec_sin_cross[17] == 0.0


def test_vector_para_no_finito_es_cero():
    vec = vector_para("delta", dict(RASGOS_COMPLETOS, vix=float("nan"),
                                    trends_mean=float("inf")))
    assert vec[12] == 0.0 and vec[13] == 0.0
    assert vec[14] == 0.0 and vec[15] == 0.0
    assert vec[16] == 0.42 and vec[17] == 0.42
    assert np.all(np.isfinite(vec))
