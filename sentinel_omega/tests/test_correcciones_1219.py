"""Correcciones del 2026-12-19/20 que llegaron sin prueba (revisadas el 2026-12-22).

- El 2026-12-18 un fetch colgado bloqueó el ciclo y la guarda de 420 s lo
  reinició 93 veces: cada etapa corre ahora con timeout propio (`_etapa`).
- NOAA a veces manda el documento JSON con datos de más detrás.
- El token de Telegram aparecía en el journal dentro de URLs de excepciones.
"""
import logging
import threading
import time

import pytest
import requests

from sentinel_omega.infrastructure.api.noaa import _json_tolerante
from sentinel_omega.infrastructure.pipeline.layer_runners import _etapa


def _resp(cuerpo: bytes) -> requests.models.Response:
    r = requests.models.Response()
    r._content = cuerpo
    r.encoding = "utf-8"
    return r


def test_json_con_datos_de_mas_usa_el_primer_documento():
    assert _json_tolerante(_resp(b'[{"kp":3}][{"kp":9}]'), "t") == [{"kp": 3}]
    assert _json_tolerante(_resp(b'[{"kp":3}]'), "t") == [{"kp": 3}]


def test_json_basura_sube_al_fail_soft_del_llamador():
    with pytest.raises(ValueError):
        _json_tolerante(_resp(b"<html>caido</html>"), "t")


def test_etapa_colgada_devuelve_el_default_sin_bloquear():
    liberar = threading.Event()
    tiempos = {}
    t0 = time.monotonic()
    out = _etapa("lenta", lambda: liberar.wait(30) or "tarde", 0.3, {"vacio": 1}, tiempos)
    assert out == {"vacio": 1}
    assert time.monotonic() - t0 < 5
    assert tiempos["lenta"] is None          # None = se cortó, no «tardó 0»
    liberar.set()


def test_etapa_que_revienta_devuelve_el_default_y_mide():
    tiempos = {}
    assert _etapa("rota", lambda: 1 / 0, 5, [], tiempos) == []
    assert isinstance(tiempos["rota"], float)
    assert _etapa("bien", lambda: 7, 5, None, tiempos) == 7


def test_el_registro_no_deja_pasar_el_token_de_telegram():
    from sentinel_omega.launcher import _FiltroRedaccion
    token = "1234567890:" + "A" * 35
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    reg = logging.LogRecord("x", logging.ERROR, __file__, 1,
                            "fallo %s", (ConnectionError(url),), None)
    assert _FiltroRedaccion().filter(reg)
    assert token not in reg.getMessage()
    reg2 = logging.LogRecord("x", logging.ERROR, __file__, 1, f"fallo {url}", None, None)
    _FiltroRedaccion().filter(reg2)
    assert token not in reg2.getMessage()
