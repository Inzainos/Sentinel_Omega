"""Corte diario de Schumann normalizado (3NF), 2026-12-22.

Una tabla de hechos por API, hijas para archivo y cuarentena, intentos
aparte, constantes del método en una dimensión y lo derivado en la vista.
La vista conserva la forma de la tabla vieja para sus lectores.
"""
import sqlite3
import time
from unittest.mock import patch

import pytest

from sentinel_omega.core import schumann_vivo as sv
from sentinel_omega.infrastructure.database import dimensiones
from sentinel_omega.infrastructure.database import schumann_diario as sd

SHA = "a" * 64


def _vieja(c):
    """Las clases de fila que tiene la tabla vieja de producción."""
    c.execute(
        "CREATE TABLE tbl_schumann_diario (fecha TEXT PRIMARY KEY, actividad REAL, "
        "fuente TEXT, tomado_en TEXT, actividad_raw REAL, frecuencia_hz REAL, "
        "calidad TEXT, confianza REAL, sesgo_aplicado REAL, escala TEXT, "
        "fuente_timestamp TEXT, atraso_segundos REAL, cuarentena_motivo TEXT, "
        "cuarentena_en TEXT, archivo_url TEXT, archivo_sha256 TEXT, evidencia_sha256 TEXT)")
    filas = [
        # corte de Tomsk ANTES de registrar el método (NULL honestos)
        ("2026-10-26", 2.68, "tomsk_wpc_corte_diario", "2026-10-26 09:42:09",
         None, None, None, None, None, "wpc_tomsk_pct", None, None, None, None, None, None, None),
        # corte de Tomsk con método registrado
        ("2026-11-20", 1.80, "tomsk_wpc_corte_diario", "2026-11-20 00:01:00",
         None, None, "live", 100.0, 0.0, "wpc_tomsk_pct", None, None, None, None, None, None, None),
        # archivo de Tomsk con procedencia
        ("2026-10-28", 2.08, "archive", "2026-12-02 12:00:00", 2.08, None,
         "archive_image_wpc", None, None, "wpc_tomsk_pct", "2026-10-28T00:00:15Z",
         3067377.75, None, None, "https://x/y.png", SHA, SHA),
        # ResonanceOne con el 7.83 nominal y cuarentena
        ("2025-11-08", 3.01, "resonanceone_backup", "2026-11-07 01:03:27", 43.0, 7.83,
         "backup", 45.0, 0.07, "wpc_estimado_factor_0_07_no_calibrado", None, None,
         "fecha_2025_escrita_con_fuente_viva_2026", "2026-12-02T00:00:00Z", None, None, None),
        ("2026-11-13", 2.17, "resonanceone_live", "2026-11-13 00:03:47", 31.0, 7.83,
         "good", 90.0, 0.07, None, None, None, None, None, None, None, None),
        # intentos sin dato
        ("2026-11-08", None, "tomsk_fallido", "2026-11-08 00:01:00",
         None, None, None, None, None, None, None, None, None, None, None, None, None),
        ("2026-11-02", None, "sin_dato_historico", "2026-11-02 00:00:00",
         None, None, None, None, None, None, None, None, None, None, None, None, None),
    ]
    c.executemany(f"INSERT INTO tbl_schumann_diario VALUES ({','.join('?' * 17)})", filas)


def test_migra_cada_fila_a_su_tabla_una_sola_vez():
    c = sqlite3.connect(":memory:")
    _vieja(c)
    n = sd.asegurar(c)
    assert n[sd.TOMSK] == 3 and n[sd.R1] == 2 and n[sd.INTENTOS] == 2
    assert n[sd.TOMSK_ARCHIVO] == 1 and n[sd.R1_CUARENTENA] == 1
    assert n["frecuencia_nominal_no_copiada"] == 2
    assert "sin_clasificar" not in n
    assert sd.asegurar(c) == {}                       # no recopia
    assert c.execute("SELECT COUNT(*) FROM tbl_schumann_diario").fetchone()[0] == 7


def test_la_vista_conserva_la_forma_vieja_sin_rellenar():
    c = sqlite3.connect(":memory:")
    _vieja(c)
    sd.asegurar(c)
    v = {r[0]: r for r in c.execute(
        "SELECT fecha, actividad, fuente, calidad, confianza, sesgo_aplicado, "
        "escala, frecuencia_hz, cuarentena_motivo, archivo_url, atraso_segundos "
        f"FROM {sd.VISTA}")}
    assert len(v) == 7
    # antes de registrar el método: NULL, no 'live/100/0'
    assert v["2026-10-26"][3:6] == (None, None, None)
    assert v["2026-11-20"][3:7] == ("live", 100.0, 0.0, "wpc_tomsk_pct")
    # archivo: procedencia de la hija y atraso CALCULADO de tomado_en
    assert v["2026-10-28"][2] == "archive" and v["2026-10-28"][9] == "https://x/y.png"
    assert v["2026-10-28"][10] == pytest.approx(3067185.0, abs=1.0)
    # ResonanceOne: escala por medición; sin escala y sesgo 0.07 = calibración vieja
    assert v["2026-11-13"][6] == "wpc_estimado_factor_0_07_no_calibrado"
    assert v["2025-11-08"][8] == "fecha_2025_escrita_con_fuente_viva_2026"
    # el 7.83 nominal no se copia
    assert all(f[7] is None for f in v.values())
    # el intento aparece como día sin dato, con su etiqueta de siempre
    assert v["2026-11-08"][1:3] == (None, "tomsk_fallido")


def test_validaciones_de_escritura():
    c = sqlite3.connect(":memory:")
    sd.asegurar(c)
    with pytest.raises(ValueError):
        sd.guardar_tomsk(c, "2026-12-01", "corte_diario", None)
    with pytest.raises(ValueError):
        sd.guardar_tomsk(c, "2026-12-01", "live", 2.0)
    with pytest.raises(ValueError):          # procedencia sin via archivo
        sd.guardar_tomsk(c, "2026-12-01", "corte_diario", 2.0,
                         archivo={"archivo_url": "u", "archivo_sha256": SHA,
                                  "evidencia_sha256": SHA})
    with pytest.raises(ValueError):          # ResonanceOne sin escala
        sd.guardar_resonanceone(c, "2026-12-01", "live", 2.0, "")
    with pytest.raises(ValueError):
        sd.registrar_intento(c, "2026-12-01", "otro")
    assert sd.guardar_tomsk(c, "2026-12-01", "corte_diario", 2.0) is not None
    assert sd.guardar_tomsk(c, "2026-12-01", "corte_diario", 9.0) is None   # no reescribe


def test_tomsk_y_resonanceone_caben_el_mismo_dia():
    c = sqlite3.connect(":memory:")
    sd.asegurar(c)
    sd.guardar_tomsk(c, "2026-12-01", "corte_diario", 2.0)
    sd.guardar_resonanceone(c, "2026-12-01", "live", 40.0, "resonanceone_index")
    f = sd.dia(c, "2026-12-01")
    assert (f["actividad"], f["fuente"]) == (2.0, "tomsk_wpc_corte_diario")
    assert (f["actividad_tomsk"], f["actividad_resonanceone"]) == (2.0, 40.0)


def test_dimension_de_fuentes_sembrada():
    c = sqlite3.connect(":memory:")
    sd.asegurar(c)
    claves = {r[0] for r in c.execute(f"SELECT clave FROM {dimensiones.DIM_FUENTES}")}
    assert {"tomsk_wpc", "resonanceone"} <= claves
    assert dimensiones.id_fuente(c, "tomsk_wpc") > 0


@patch("sentinel_omega.infrastructure.api.schumann.fetch_schumann_resonance")
def test_el_corte_escribe_cada_cosa_en_su_tabla(mock_tomsk):
    t0 = 1_797_000_000   # 2026-12-11: después de que el método se registra
    hoy = time.strftime("%Y-%m-%d", time.gmtime(t0))
    # Tomsk falla y el respaldo también → intento, NO fila de medición
    c = sqlite3.connect(":memory:")
    sv.asegurar_tabla(c)
    sv.asegurar_diario(c)
    mock_tomsk.return_value = None
    with patch("sentinel_omega.infrastructure.api.schumann_fallback."
               "fetch_schumann_fallback", return_value=None):
        sv.corte_diario(c, ahora=t0)
    assert c.execute(f"SELECT COUNT(*) FROM {sd.TOMSK}").fetchone()[0] == 0
    assert c.execute(f"SELECT COUNT(*) FROM {sd.R1}").fetchone()[0] == 0
    assert c.execute(f"SELECT fecha, resultado FROM {sd.INTENTOS}").fetchall() == [
        (hoy, "tomsk_fallido")]
    # Respaldo de ResonanceOne → su tabla, sin frecuencia
    c = sqlite3.connect(":memory:")
    sv.asegurar_tabla(c)
    sv.asegurar_diario(c)
    meta = {"schumann_index_raw": 43.0, "calidad": "backup", "confidence_score": 45,
            "calibration_factor": None, "escala": "resonanceone_index"}
    with patch("sentinel_omega.infrastructure.api.schumann_fallback."
               "fetch_schumann_fallback", return_value=(7.83, 43.0, "resonanceone_backup", meta)):
        sv.corte_diario(c, ahora=t0)
    assert c.execute(f"SELECT via, actividad, escala FROM {sd.R1}").fetchall() == [
        ("backup", 43.0, "resonanceone_index")]
    assert sd.dia(c, hoy)["frecuencia_hz"] is None
    assert c.execute(f"SELECT COUNT(*) FROM {sd.TOMSK}").fetchone()[0] == 0
    # Tomsk responde → su tabla, sin constantes repetidas. Con 7 días previos
    # de Tomsk (sin ellos el corte salta directo al respaldo).
    c = sqlite3.connect(":memory:")
    sv.asegurar_tabla(c)
    sv.asegurar_diario(c)
    for i in range(1, 8):
        sd.guardar_tomsk(c, time.strftime("%Y-%m-%d", time.gmtime(t0 - i * 86400)),
                         "corte_diario", 2.0)
    mock_tomsk.return_value = (None, 2.5)
    with patch("sentinel_omega.infrastructure.api.schumann_fallback."
               "fetch_schumann_fallback", side_effect=AssertionError("sin red")):
        sv.corte_diario(c, ahora=t0)
    assert c.execute(f"SELECT via, actividad FROM {sd.TOMSK} WHERE fecha = ?",
                     (hoy,)).fetchall() == [("corte_diario", 2.5)]
    f = sd.dia(c, hoy)
    assert (f["calidad"], f["confianza"], f["sesgo_aplicado"], f["escala"]) == (
        "live", 100.0, 0.0, "wpc_tomsk_pct")
