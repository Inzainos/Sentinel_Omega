"""Reentrenar la cimática no puede contar dos veces la misma historia.

Medido el 2026-12-15 (A5 tras A2): «0 patrones nuevos, 338.000 incrementos».
"""
import sqlite3

import pytest

from sentinel_omega.core.firmas import biblioteca_cimatica, cimatica
from sentinel_omega.core.firmas import signature_engine as SE

EVENTOS = [("2010-01-01 00:00", 14, 5.2), ("2010-02-01 00:00", 14, 5.2),
           ("2010-03-01 00:00", 20, 6.0)]


@pytest.fixture
def ruta(tmp_path, monkeypatch):
    r = str(tmp_path / "c.db")
    c = sqlite3.connect(r)
    c.execute("CREATE TABLE tbl_historico_sismico_raw (timestamp_blk, id_nodo, sismo_count, sismo_max_mag)")
    c.executemany("INSERT INTO tbl_historico_sismico_raw VALUES (?,?,1,?)", EVENTOS)
    c.commit()
    c.close()
    monkeypatch.setattr(SE, "extraer_features_ventana",
                        lambda conn, ts, nodo: {"kp_max": 30.0 if nodo == 14 else 300.0})
    monkeypatch.setattr(biblioteca_cimatica, "construir_biblioteca", lambda conn: {})
    return r


def _frec(ruta):
    with sqlite3.connect(ruta) as c:
        return {(a, n, k): (f, e) for a, n, k, f, e in c.execute(
            "SELECT ambito, id_nodo, clave, frecuencia, frec_entrenada FROM tbl_cimatica_patrones")}


def test_entrenar_dos_veces_da_lo_mismo_que_una(ruta):
    cimatica.entrenar_cimatica(ruta)
    una = _frec(ruta)
    assert una[("nodo", 14, "kp_max:6")] == (2, 2)
    cimatica.entrenar_cimatica(ruta)
    assert _frec(ruta) == una


def test_lo_vivo_se_conserva(ruta):
    cimatica.entrenar_cimatica(ruta)
    with sqlite3.connect(ruta) as c:
        for _ in range(5):
            cimatica.registrar_snapshot(c, {"kp_max": 30.0}, id_nodo=14, silencioso=True)
        cimatica.registrar_snapshot(c, {"kp_max": 3.0}, id_nodo=14, silencioso=True)
    cimatica.entrenar_cimatica(ruta)
    f = _frec(ruta)
    assert f[("nodo", 14, "kp_max:6")] == (7, 2)
    assert f[("nodo", 14, "kp_max:2")][0] == 1          # solo vivo: intacto


def test_una_corrida_cortada_no_deja_residuo(ruta, monkeypatch):
    real, n = SE.extraer_features_ventana, []

    def corta(conn, ts, nodo):
        n.append(ts)
        if len(n) == 3:
            conn.commit()                  # lo ya sumado quedó en disco
            raise KeyboardInterrupt
        return real(conn, ts, nodo)
    monkeypatch.setattr(SE, "extraer_features_ventana", corta)
    with pytest.raises(KeyboardInterrupt):
        cimatica.entrenar_cimatica(ruta)
    assert _frec(ruta)[("nodo", 14, "kp_max:6")] == (2, 2)
    monkeypatch.setattr(SE, "extraer_features_ventana", real)
    cimatica.entrenar_cimatica(ruta)
    assert _frec(ruta)[("nodo", 14, "kp_max:6")] == (2, 2)


def test_patron_que_ya_no_sale_se_retira_salvo_que_se_viera_en_vivo(ruta, monkeypatch):
    cimatica.entrenar_cimatica(ruta)
    with sqlite3.connect(ruta) as c:
        cimatica.registrar_snapshot(c, {"kp_max": 300.0}, id_nodo=20, silencioso=True)
    monkeypatch.setattr(SE, "extraer_features_ventana", lambda *a: {"kp_max": 3.0})
    cimatica.entrenar_cimatica(ruta)
    f = _frec(ruta)
    assert ("nodo", 14, "kp_max:6") not in f
    assert f[("nodo", 20, "kp_max:10")] == (1, 0)


def test_tabla_vieja_sin_la_columna_se_migra_sin_tocar_frecuencias(ruta):
    with sqlite3.connect(ruta) as c:
        cimatica._ensure_tabla(c)
        c.execute("INSERT INTO tbl_cimatica_patrones (clave, clave_h, ambito, frecuencia) "
                  "VALUES ('x:1', ?, 'general', 9)", (cimatica.clave_hash("x:1"),))
    cimatica.entrenar_cimatica(ruta)
    assert _frec(ruta)[("general", None, "x:1")] == (9, None)
