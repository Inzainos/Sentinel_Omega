"""Regresión del WARNING del sesgo POST en el retrain 2026-12-07/08.

El log `estado/entrenamiento-2026-12-07.log` línea 576, 2026-12-08
03:10:21,582:

    Sesgo post-entrenamiento no disponible: unsupported operand type(s)
    for -: 'NoneType' and 'float'

Causa: en `entrenar` (entrenamiento.py, bloque POST) el bucle de
`mejora_causal` guardaba solo el lado PRE (`antes is not None`) y restaba
`d["causal"] - antes` sin guardar el lado POST. Los 5 bots sin muestra
insample/causal en el POST (alfa1, beta2, delta, alfa2, loki) reportan
causal=None; si su PRE era un float, `None - float` truena con TypeError,
el `except` del bloque traga la excepción, se loguea el WARNING y la
`mejora_causal` queda parcial (faltan el bot que tronó y todos los que
venían después en el orden del dict).

Fix: comparar solo bots con valores en AMBOS lados y registrar None
explícito para los que no tienen en alguno de los dos.

Este test reproduce la condición exacta del retrain con los valores
medidos en producción (TABLERO l.35328/35334): POST con floats para
beta1/omega/padre y None para los 5 bots sin muestra; PRE con floats
para los 8. La medición se sustituye (la función real ya está probada
en test_firmas.py); lo que se prueba es el bucle de `entrenar`, que es
donde estaba el bug.
"""

import logging

import pytest

from sentinel_omega.tests.test_firmas import _seed_backcast, db  # noqa: F401  (fixture)

# Valores medidos en el retrain 2026-12-07/08 (log línea 576 + TABLERO).
# POST: los 3 bots con datos; los 5 sin muestra insample/causal → None.
POST_POR_BOT = {
    "beta1": {"insample": 0.983, "causal": 0.983, "sesgo": 0.0},
    "omega": {"insample": 0.022, "causal": 0.02, "sesgo": 0.002},
    "padre": {"insample": 0.993, "causal": 0.98, "sesgo": 0.012},
    "alfa1": {"insample": None, "causal": None, "sesgo": None},
    "beta2": {"insample": None, "causal": None, "sesgo": None},
    "delta": {"insample": None, "causal": None, "sesgo": None},
    "alfa2": {"insample": None, "causal": None, "sesgo": None},
    "loki": {"insample": None, "causal": None, "sesgo": None},
}
# PRE: línea base con floats para los 8 (así existe la condición
# PRE-float + POST-None que tronaba el bucle).
PRE_POR_BOT = {
    "beta1": {"insample": 0.980, "causal": 0.980, "sesgo": 0.0},
    "omega": {"insample": 0.020, "causal": 0.020, "sesgo": 0.0},
    "padre": {"insample": 0.990, "causal": 0.990, "sesgo": 0.0},
    "alfa1": {"insample": 0.500, "causal": 0.500, "sesgo": 0.0},
    "beta2": {"insample": 0.400, "causal": 0.400, "sesgo": 0.0},
    "delta": {"insample": 0.300, "causal": 0.300, "sesgo": 0.0},
    "alfa2": {"insample": 0.200, "causal": 0.200, "sesgo": 0.0},
    "loki": {"insample": 0.100, "causal": 0.100, "sesgo": 0.0},
}


def _falso_sesgo(db_path, aplicar_castigo=True, **kwargs):
    # `entrenar` hace el import dentro de la función, así que el
    # monkeypatch sobre el módulo mantenimiento sí lo ve.
    por_bot = POST_POR_BOT if aplicar_castigo else PRE_POR_BOT
    return {"eventos": 6, "por_bot": por_bot}


class TestSesgoPostConVacios:

    def test_mejora_causal_completa_sin_warning(self, db, monkeypatch, caplog):
        conn, path = db
        from sentinel_omega.infrastructure.pipeline import mantenimiento as mt
        from sentinel_omega.infrastructure.pipeline.entrenamiento import entrenar

        _seed_backcast(conn, n_eventos=6)
        monkeypatch.setattr(mt, "evaluar_sesgo_aprendizaje", _falso_sesgo)

        with caplog.at_level(logging.WARNING):
            res = entrenar(path)

        # El WARNING del retrain ya no aparece.
        assert "Sesgo post-entrenamiento no disponible" not in caplog.text

        # El sesgo POST llega completo (los 8 bots).
        assert set(res["sesgo_post"]) == set(POST_POR_BOT)

        # La mejora cubre TODOS los bots del POST, no solo los que
        # llegaron antes del que tronaba.
        assert set(res["mejora_causal"]) == set(POST_POR_BOT)

        # Bots con valores en ambos lados: diferencia post - pre.
        assert res["mejora_causal"]["beta1"] == 0.003
        assert res["mejora_causal"]["omega"] == 0.0
        assert res["mejora_causal"]["padre"] == -0.01

        # Bots sin valor en alguno de los dos lados: None explícito,
        # no omisión y no crash.
        for bot in ("alfa1", "beta2", "delta", "alfa2", "loki"):
            assert res["mejora_causal"][bot] is None
