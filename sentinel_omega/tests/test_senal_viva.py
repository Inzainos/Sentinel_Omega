"""Los tres frenos del aviso individual (45 envíos en 3 días, 2 exigibles)."""
import json

import pytest

from sentinel_omega.infrastructure.messaging import senal_viva as sv

M = {"id_nodo": 41, "event_class": "SISMO_M6", "ventana_tipica_h": 100.0, "lag_especifico": True,
     "similitud": .91, "recurrencia": 30, "nodo_nombre": "Centroamérica", "nodo_lat": 13.0, "nodo_lon": -88.0}
T = 1_797_000_000.0


def _enviar(salidas, ok=True):
    return lambda t: (salidas.append(t), ok)[1]


@pytest.mark.parametrize("clase", ["SISMO_M2_obs", "SISMO_M3_obs", "SISMO_M4", "SISMO_M5_low", "SISMO_M5", None])
def test_clase_chica_no_llega_al_telefono(tmp_path, clase):
    s = []
    assert sv.avisar({**M, "event_class": clase}, tmp_path, T, _enviar(s)) and not s


@pytest.mark.parametrize("cambio", [{"lag_especifico": False}, {"lag_especifico": None}, {"ventana_tipica_h": None}])
def test_patron_que_no_anticipa_no_avisa(tmp_path, cambio):
    s = []
    assert sv.avisar({**M, **cambio}, tmp_path, T, _enviar(s)) and not s


def test_una_vez_por_ventana_y_vuelve_al_vencer(tmp_path):
    s = []
    assert sv.avisar(M, tmp_path, T, _enviar(s)) is None
    for i in range(1, 20):                       # el caso de Chile Central: un ciclo cada 5 min
        assert sv.avisar(M, tmp_path, T + 300 * i, _enviar(s))
    assert sv.avisar({**M, "id_nodo": 27}, tmp_path, T, _enviar(s)) is None   # otro lugar sí avisa
    assert len(s) == 2 and "Centroamérica" in s[0] and "SISMO_M6" in s[0]
    assert sv.avisar(M, tmp_path, T + 101 * 3600, _enviar(s)) is None


def test_envio_fallido_se_reintenta(tmp_path):
    s = []
    assert sv.avisar(M, tmp_path, T, _enviar(s, ok=False))
    assert sv.avisar(M, tmp_path, T + 300, _enviar(s)) is None and len(s) == 2


def test_estado_roto_calla_en_vez_de_repetir(tmp_path):
    (tmp_path / sv.ESTADO).write_text("{roto")
    s = []
    with pytest.raises(json.JSONDecodeError):
        sv.avisar(M, tmp_path, T, _enviar(s))
    assert not s


def test_el_launcher_usa_los_frenos():
    import inspect
    from sentinel_omega import launcher
    f = inspect.getsource(launcher._auditar_ciclo)
    assert "senal_viva import avisar" in f and "send_alert(_html)" not in f
