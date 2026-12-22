"""La base queda como la publica USGS hoy, sobre el esquema VERDADERO.

Las tablas de juguete dejaron pasar SQL inválido (2026-12-16): una consulta con
`FROM tabla AND ...` y otra a una columna inexistente. Aquí todo corre contra
las tablas que crea el propio proyecto.
"""
import json
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from sentinel_omega.core import sismicidad
from sentinel_omega.infrastructure.database.repository import SentinelRepository
from sentinel_omega.infrastructure.database.schema import init_database
from sentinel_omega.infrastructure.pipeline import backcast, usgs_catalogo
from sentinel_omega.infrastructure.pipeline.mantenimiento import (
    promover_eventos_vivos,
)

AHORA = datetime.now(timezone.utc).replace(microsecond=0)
SQL = Path(backcast.__file__).with_name("schema_topologia_cascada.sql")


def _txt(horas):
    return (AHORA - timedelta(hours=horas)).strftime("%Y-%m-%d %H:%M:%S.%f")


def _rasgo(uid, horas, mag, lat=10.0, lon=20.0, tipo="earthquake", prof=12.0):
    ms = int((AHORA - timedelta(hours=horas)).timestamp() * 1000)
    return {"id": uid, "geometry": {"coordinates": [lon, lat, prof]},
            "properties": {"mag": mag, "time": ms, "type": tipo,
                           "magType": "mww", "place": "prueba", "sig": 5,
                           "status": "reviewed", "tsunami": 0}}


def _pedir(rasgos, conteo=None):
    def pedir(metodo, params):
        if metodo == "count":
            return 200, str(len(rasgos) if conteo is None else conteo)
        return 200, json.dumps({"features": rasgos})
    return pedir


@pytest.fixture
def base(tmp_path):
    ruta = str(tmp_path / "real.db")
    init_database(ruta).close()
    c = sqlite3.connect(ruta)
    c.executescript(SQL.read_text(encoding="utf-8"))
    existe = c.execute("SELECT 1 FROM sqlite_master WHERE "
                       "name='mat_sismicidad_hora_nodo'").fetchone()
    if not existe:
        c.execute("CREATE TABLE mat_sismicidad_hora_nodo (timestamp_blk TEXT, "
                  "id_nodo INTEGER, sismo_count INTEGER, sismo_max_mag REAL, "
                  "PRIMARY KEY(timestamp_blk, id_nodo))")
    usgs_catalogo.asegurar_columnas(c)
    sismicidad.asegurar_columnas(c)
    c.commit()
    c.close()
    return ruta


def _vivo(ruta, uid, horas, mag, lat=10.0, lon=20.0):
    r = SentinelRepository(ruta)
    n = r.bulk_insert_sismos([{
        "event_id": uid, "timestamp": (AHORA - timedelta(hours=horas)).timestamp(),
        "lat": lat, "lon": lon, "magnitude": mag}])
    r._commit()
    return n


def _fuente(ruta, uid, col="duplicado_de"):
    with sqlite3.connect(ruta) as c:
        f = c.execute(f"SELECT {col} FROM tbl_eventos_sismicos_fuente "
                      "WHERE usgs_id=?", (uid,)).fetchone()
    return f[0] if f else "AUSENTE"


def _juez(ruta, uid, col="duplicado_de"):
    with sqlite3.connect(ruta) as c:
        return c.execute(f"SELECT {col} FROM TBL_HISTORICO_SISMICO "
                         "WHERE event_id=?", (uid,)).fetchone()[0]


def test_corrige_magnitud_sustituye_preliminar_y_retira_fantasma(base):
    _vivo(base, "us1", 100, 4.4)
    _vivo(base, "aka9", 200, 5.0)
    _vivo(base, "us7", 300, 7.0, lat=-40)
    promover_eventos_vivos(base)
    s = usgs_catalogo.reconciliar_catalogo(base, pedir=_pedir([
        _rasgo("us1", 100, 4.8), _rasgo("us2", 200, 5.1, lat=10.1),
        _rasgo("us3", 50, 3.0)]), ahora=AHORA)
    assert _fuente(base, "us1", "mag") == _juez(base, "us1", "magnitude") == 4.8
    assert _fuente(base, "us1", "event_type") == "earthquake"
    assert _fuente(base, "aka9") == _juez(base, "aka9") == "us2"
    assert _fuente(base, "us7") == _juez(base, "us7") == "RETIRADO_USGS"
    assert (s["insertados"], s["marcados"], s["retirados"]) == (2, 1, 1)
    with sqlite3.connect(base) as c:
        g, ch = c.execute("SELECT SUM(sismo_count), SUM(chicos_count) "
                          "FROM mat_sismicidad_hora_nodo").fetchone()
        leer = ("SELECT timestamp_blk, id_nodo, sismo_count, chicos_count, "
                "sismo_max_mag FROM mat_sismicidad_hora_nodo "
                "WHERE sismo_count + chicos_count > 0 ORDER BY 1, 2")
        antes = c.execute(leer).fetchall()
        sismicidad.reconstruir_todo(c)
        assert c.execute(leer).fetchall() == antes
    assert (g, ch) == (2, 1)
    # la promoción de después no resucita ni pisa nada
    r = promover_eventos_vivos(base)
    assert (r["eventos_nuevos"], r["actualizados"]) == (0, 0)
    assert _fuente(base, "us1", "mag") == 4.8
    assert _fuente(base, "us7") == "RETIRADO_USGS"


def test_segunda_vez_no_cambia_nada_y_reaparecido_se_desmarca(base):
    _vivo(base, "us7", 300, 5.0)
    promover_eventos_vivos(base)
    usgs_catalogo.reconciliar_catalogo(
        base, pedir=_pedir([_rasgo("us1", 100, 4.8)]), ahora=AHORA)
    assert _fuente(base, "us7") == "RETIRADO_USGS"
    vuelve = _pedir([_rasgo("us1", 100, 4.8), _rasgo("us7", 300, 5.0)])
    usgs_catalogo.reconciliar_catalogo(base, pedir=vuelve, ahora=AHORA)
    assert _fuente(base, "us7") is None and _juez(base, "us7") is None
    s = usgs_catalogo.reconciliar_catalogo(base, pedir=vuelve, ahora=AHORA)
    assert not any(v for k, v in s.items() if k != "publicados")


def test_recien_llegado_y_ssn_sin_pareja_no_se_retiran(base):
    _vivo(base, "us8", 5, 4.9)
    _vivo(base, "ssnmx:1", 400, 4.6, lat=17, lon=-100)
    _vivo(base, "ssnmx:2", 500, 4.7, lat=17, lon=-100)
    promover_eventos_vivos(base)
    usgs_catalogo.reconciliar_catalogo(base, pedir=_pedir([
        _rasgo("us5", 500, 4.5, lat=17.5, lon=-100.3)]), ahora=AHORA)
    assert _fuente(base, "us8") is None
    assert _fuente(base, "ssnmx:1") is None
    assert _fuente(base, "ssnmx:2") == "us5"


@pytest.mark.parametrize("pedir", [
    _pedir([_rasgo("us1", 100, 4.8)], conteo=50),
    _pedir([]), lambda m, p: (429, "")])
def test_si_la_bajada_no_cuadra_no_cambia_nada(base, pedir):
    _vivo(base, "us7", 300, 5.0)
    promover_eventos_vivos(base)
    with pytest.raises(RuntimeError):
        usgs_catalogo.reconciliar_catalogo(base, pedir=pedir, ahora=AHORA)
    assert _fuente(base, "us7") is None
    assert _fuente(base, "us1") == "AUSENTE"


def test_la_tabla_viva_toma_la_revision_y_el_mismo_lote_no_cuenta(base):
    assert _vivo(base, "us1", 100, 4.4) == 1
    assert _vivo(base, "us1", 100, 4.4) == 0
    assert _vivo(base, "us1", 100, 4.8) == 1
    assert _juez(base, "us1", "magnitude") == 4.8


def test_los_lectores_corren_con_el_esquema_verdadero_y_no_ven_retirados(base):
    from sentinel_omega.core.firmas.cimatica_espectral import audit_tono_eventos
    from sentinel_omega.core.firmas.signature_engine import _sismos_de_ventana
    from sentinel_omega.core.juez.castigo_azar import rondas_vivas
    from sentinel_omega.infrastructure.messaging import alert_enrichment, mensajes
    from sentinel_omega.infrastructure.pipeline import red_uvg
    _vivo(base, "us7", 40, 7.0)
    _vivo(base, "us1", 30, 5.0)
    promover_eventos_vivos(base)
    usgs_catalogo.reconciliar_catalogo(
        base, pedir=_pedir([_rasgo("us1", 30, 5.0)]), ahora=AHORA)
    c = sqlite3.connect(base)
    c.row_factory = sqlite3.Row
    try:
        assert list(red_uvg._eventos(c)[2]) == [5.0]
        assert alert_enrichment.epicentro_reciente(c)["mag"] == 5.0
        # en producción la agrega otra migración del Juez
        if "en_vivo" not in {r[1] for r in c.execute(
                "PRAGMA table_info(TBL_JUEZ_AUDITORIA)")}:
            c.execute("ALTER TABLE TBL_JUEZ_AUDITORIA ADD COLUMN en_vivo INTEGER")
        rondas_vivas(c)
        audit_tono_eventos(c, time.time() - 30 * 86400)
        # `created_at` es el momento de llegada: ambos acaban de entrar
        llegados = mensajes.sismos_llegados(c, 0, time.time() + 60, 4.5)
        # Por id y magnitud, no por subcadena: el 2026-12-22 el epoch de
        # `ts` (1797837257.0) contenía «7.0» y el test caía sin motivo.
        filas = [dict(x) for x in llegados]
        assert {f["id"] for f in filas} == {"us1"}
        assert all(f["mag"] != 7.0 for f in filas)
        nodo = c.execute("SELECT id_nodo FROM tbl_eventos_sismicos_fuente "
                         "WHERE usgs_id='us1'").fetchone()[0]
        v = _sismos_de_ventana(c, AHORA.strftime("%Y-%m-%d %H:%M"), nodo)
        assert v["sismo_eq_win"] == 1
    finally:
        c.close()
    r = SentinelRepository(base)
    assert r.count_sismos(min_magnitude=4.5) == 1
    assert [s["event_id"] for s in r.get_sismos(min_magnitude=4.5)] == ["us1"]
