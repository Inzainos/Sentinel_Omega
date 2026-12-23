"""Focos térmicos FIRMS en cumbres volcánicas. Sin red: lector falso."""
import io
import sqlite3
import urllib.error
import zipfile
from datetime import date, timedelta

import pandas as pd
import pytest

from sentinel_omega.infrastructure.api._redact import sin_credenciales
from sentinel_omega.infrastructure.pipeline import firms_volcanes as F

CLAVE = "0123456789abcdef0123456789abcdef"
CAB = "latitude,longitude,brightness,scan,track,acq_date,acq_time,satellite,instrument,confidence,version,bright_t31,frp,daynight,type\n"


def _foco(lat, lon, dia, frp=10.0, dn="N"):
    return f"{lat},{lon},330,1,1,{dia},0100,Terra,MODIS,80,6.1,290,{frp},{dn},0\n"


def _base(volcanes=(("Etna", 37.75, 14.99), ("Tofua", -19.75, -179.99)), eventos=()):
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE tbl_eventos_volcanicos_fuente (evento_id TEXT, volcan TEXT, "
              "fecha TEXT, lat REAL, lon REAL)")
    for v, la, lo in volcanes:
        c.execute("INSERT INTO tbl_eventos_volcanicos_fuente VALUES (?,?,?,?,?)",
                  (v, v, "1999-01-01", la, lo))
    for v, f in eventos:
        c.execute("INSERT INTO tbl_eventos_volcanicos_fuente VALUES (?,?,?,?,?)",
                  (v + f, v, f, 0.0, 0.0))
    return c


def _zip(**csvs):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n, t in csvs.items():
            z.writestr(f"modis/2001/{n}.csv", CAB + t)
    return b.getvalue()


class Servidor:
    """Publica SP hasta 2002-01-10 y NRT del 2002-01-11 en adelante."""

    def __init__(self, focos="", falla=()):
        self.focos, self.falla, self.urls = focos, falla, []

    def __call__(self, url, destino=None):
        self.urls.append(url)
        for trozo, error in self.falla:
            if trozo in url:
                raise error
        if "/zips/" in url:
            return _zip(Italy=_foco(37.76, 14.99, "2001-07-01") + _foco(45, 9, "2001-07-01"))
        if "data_availability" in url:
            return (b"data_id,min_date,max_date\nMODIS_NRT,2002-01-11,2002-01-20\n"
                    b"MODIS_SP,2000-11-01,2002-01-10\n")
        return (CAB + _foco(45, 9, "2002-01-01") + self.focos).encode()


def test_radio_en_cumbre_y_antimeridiano():
    c = _base()
    df = pd.read_csv(io.StringIO(CAB + _foco(37.79, 14.99, "2001-07-01")   # 4,4 km
                                 + _foco(37.80, 14.99, "2001-07-01")       # 5,6 km
                                 + _foco(-19.75, 179.99, "2001-07-01")))   # 2,1 km cruzando ±180
    r = F.focos_en_cumbres(df, F.volcanes(c))
    assert sorted(zip(r.volcan, r.latitude)) == [("Etna", 37.79), ("Tofua", -19.75)]


def test_historia_carga_una_vez_y_no_cuenta_doble_por_pais():
    c = _base()
    foco = _foco(37.76, 14.99, "2001-07-01", frp=50.0)
    volc = F.volcanes(c)
    F.migrar(c)
    r = F.cargar_anio(c, 2001, volc, lambda u, d: _zip(Italy=foco, Malta=foco))
    assert r["focos_volcan"] == 1
    srv = Servidor()
    s = F.actualizar_firms(c, srv, hoy=date(2002, 1, 2), clave="", historia=True)
    assert s["anios"] == 0 and srv.urls == []             # 2001 ya consta
    assert s["omitido_api"] == "sin FIRMS_MAP_KEY"
    assert c.execute("SELECT volcan,fecha,n_focos,n_noche,frp_max FROM tbl_firms_volcan_dia"
                     ).fetchall() == [("Etna", "2001-07-01", 1, 1, 50.0)]


def test_diario_pide_solo_lo_que_falta_y_nunca_hoy():
    c = _base()
    srv = Servidor(_foco(37.75, 14.99, "2002-01-07"))
    s = F.actualizar_firms(c, srv, hoy=date(2002, 1, 14), clave=CLAVE, pausa_s=0)
    pedidos = [u.split(CLAVE + "/")[1] for u in srv.urls if "/area/" in u]
    assert pedidos == ["MODIS_SP/world/5/2002-01-01", "MODIS_SP/world/5/2002-01-06",
                       "MODIS_NRT/world/3/2002-01-11"]
    assert s["bloques"] == 3 and s["errores"] == 0
    # El foco del día 7 solo entra por el bloque que cubre el 7.
    assert c.execute("SELECT fecha,fuente,n_focos FROM tbl_firms_volcan_dia").fetchall() == [
        ("2002-01-07", "MODIS_SP", 1)]
    srv.urls.clear()
    F.actualizar_firms(c, srv, hoy=date(2002, 1, 15), clave=CLAVE, pausa_s=0)
    assert [u for u in srv.urls if "/area/" in u] == [
        f"{F.RAIZ}/api/area/csv/{CLAVE}/MODIS_NRT/world/1/2002-01-14"]


@pytest.mark.parametrize("respuesta", [b"Invalid MAP_KEY.", CAB.encode()])
def test_respuesta_de_error_o_vacia_no_consta_como_cero_focos(respuesta):
    c = _base()
    srv = Servidor()
    s = F.actualizar_firms(
        c, lambda u, d=None: respuesta if "/area/" in u else srv(u, d),
        hoy=date(2002, 1, 3), clave=CLAVE, pausa_s=0)
    assert s["bloques"] == 0 and s["errores"] == 1
    assert c.execute("SELECT COUNT(*) FROM tbl_firms_log").fetchone() == (0,)


def test_caida_de_red_no_filtra_la_clave(caplog):
    c = _base()
    url = f"{F.RAIZ}/api/area/csv/{CLAVE}/MODIS_SP/world/5/2002-01-01"
    srv = Servidor(falla=[("/area/", urllib.error.URLError(f"fallo en {url}"))])
    s = F.actualizar_firms(c, srv, hoy=date(2002, 1, 3), clave=CLAVE, pausa_s=0)
    assert s["errores"] == 1 and "no cargado" in caplog.text
    assert CLAVE not in caplog.text
    assert CLAVE not in sin_credenciales(f"x/mapkey_status/?MAP_KEY={CLAVE}")


class ConCuota(Servidor):
    """Permite un bloque y luego contesta 400 por cuota `rechazos` veces."""

    def __init__(self, rechazos):
        super().__init__()
        self.rechazos, self.areas = rechazos, 0

    def __call__(self, url, destino=None):
        if "/area/" in url:
            self.areas += 1
            if 1 < self.areas <= 1 + self.rechazos:
                raise urllib.error.HTTPError(url, 400, "Bad Request", {}, io.BytesIO(
                    b"Exceeding allowed transaction limit."))
        return super().__call__(url, destino)


def test_cuota_agotada_corta_sin_contar_error_y_deja_pendiente():
    c, srv = _base(), ConCuota(99)
    s = F.actualizar_firms(c, srv, hoy=date(2002, 1, 14), clave=CLAVE, pausa_s=0)
    assert (s["bloques"], s["errores"], s["bloques_pendientes"]) == (1, 0, 2)
    assert s["cuota_agotada"] and srv.areas == 2          # no insiste


def test_cuota_agotada_con_espera_repite_el_bloque(monkeypatch):
    esperas = []
    monkeypatch.setattr(F.time, "sleep", esperas.append)
    c, srv = _base(), ConCuota(1)
    s = F.actualizar_firms(c, srv, hoy=date(2002, 1, 14), clave=CLAVE, pausa_s=0,
                           espera_cuota_s=610)
    assert (s["bloques"], s["errores"], s["bloques_pendientes"]) == (3, 0, 0)
    assert 610 in esperas


@pytest.mark.parametrize("donde,historia", [("/area/", False), ("data_availability", False),
                                            ("/zips/", True)])
def test_descarga_cortada_no_tumba_el_barrido(donde, historia):
    import http.client
    srv = Servidor(falla=[(donde, http.client.IncompleteRead(b"x"))])
    s = F.actualizar_firms(_base(), srv, hoy=date(2002, 1, 3), clave=CLAVE, pausa_s=0,
                           historia=historia)
    assert s["errores"] == 1


def test_sin_catalogo_no_hay_red():
    def nunca(*a):
        raise AssertionError("tocó la red")
    assert "omitido" in F.actualizar_firms(sqlite3.connect(":memory:"), nunca, clave=CLAVE)


def _serie(avisa, fuente="MODIS_SP", dura=60):
    """6 volcanes, 10 años, un inicio cada ~400 días. `avisa`: focos 20 días antes."""
    d0, ev, filas = date(2001, 1, 1), [], []
    for i in range(6):
        v = f"V{i}"
        for k in range(8):
            t = d0 + timedelta(days=200 + 37 * i + 403 * k)
            ev += [(v, (t + timedelta(days=j)).isoformat()) for j in range(dura)]
            # La erupción en sí siempre está caliente.
            filas += [(v, (t + timedelta(days=j)).isoformat()) for j in range(dura)]
            if avisa:
                filas += [(v, (t - timedelta(days=j)).isoformat()) for j in range(1, 45)]
    # Un volcán siempre caliente y sin inicios: sube el AUC global, no el de CUÁNDO.
    filas += [("Lava", (d0 + timedelta(days=j)).isoformat()) for j in range(3650)]
    c = _base([(f"V{i}", 0, 0) for i in range(6)] + [("Lava", 0, 0)], ev)
    F.migrar(c)
    c.executemany("INSERT INTO tbl_firms_volcan_dia VALUES (?,?,?,3,1,1,1,80,'x')",
                  [(v, f, fuente) for v, f in filas])
    c.execute("INSERT INTO tbl_firms_log VALUES (?,'2001-01-01','2010-12-31',9,9,7,'x')", (fuente,))
    return c


def test_habilidad_detecta_un_aviso_real():
    r = F.medir_habilidad_firms(_serie(True), permutaciones=200)
    assert r["n_pos"] > 30 and r["auc"] > 0.9 and r["p"] < 0.01


def test_el_calor_de_la_propia_erupcion_no_cuenta_como_aviso():
    """Sin aviso previo, la erupción caliente no puede dar habilidad."""
    r = F.medir_habilidad_firms(_serie(False), permutaciones=200)
    assert r["n_pos"] > 30 and r["auc"] <= 0.55 and r["p"] > 0.05


def test_ventana_sin_cargar_no_cuenta_como_calma():
    c = _serie(True)
    todo = F.medir_habilidad_firms(c, permutaciones=10)["n"]
    # Hueco EN MEDIO: solo quedan cargados el primer año y el último.
    c.execute("UPDATE tbl_firms_log SET hasta='2001-12-31'")
    c.execute("INSERT INTO tbl_firms_log VALUES "
              "('MODIS_SP','2010-01-01','2010-12-31',9,9,7,'x')")
    assert 0 < F.medir_habilidad_firms(c, permutaciones=10)["n"] < todo / 4
