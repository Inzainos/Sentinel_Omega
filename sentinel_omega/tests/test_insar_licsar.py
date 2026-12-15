"""A3 — deformación InSAR (COMET-LiCSAR): lectura por rango, LOS, NULLs y cadencia.

Sin red: el lector HTTP se sustituye por uno que sirve bytes de GeoTIFF
escritos aquí. Lo que se fija es el contrato, no los números de un volcán.
"""
import io
import math
import sqlite3
import urllib.error

import numpy as np
import pytest
from PIL import Image
from PIL.TiffImagePlugin import ImageFileDirectory_v2

from sentinel_omega.infrastructure.pipeline import insar_licsar as L

LAT0, LON0, PASO = 41.5, 13.5, 0.001          # esquina NO y tamaño de píxel (°)
ALTO, ANCHO = 700, 700
VOLCAN = (LAT0 - 350 * PASO, LON0 + 350 * PASO)  # centro del ráster


def _geotiff(arr: np.ndarray, modo: str, compresion=None) -> bytes:
    ifd = ImageFileDirectory_v2()
    ifd[33922] = (0.0, 0.0, 0.0, LON0, LAT0, 0.0)
    ifd.tagtype[33922] = 12
    ifd[33550] = (PASO, PASO, 0.0)
    ifd.tagtype[33550] = 12
    buf = io.BytesIO()
    kw = {"tiffinfo": ifd}
    if compresion:
        kw["compression"] = compresion
    Image.fromarray(arr.astype(np.float32 if modo == "F" else np.uint8), mode=modo).save(
        buf, format="TIFF", **kw)
    return buf.getvalue()


def _campana(mm_centro: float) -> np.ndarray:
    """Fase desenvuelta de un levantamiento gaussiano (σ 3 km) sobre fondo 0.5 rad."""
    yy, xx = np.indices((ALTO, ANCHO))
    d = np.hypot((yy - 350) * PASO * 111, (xx - 350) * PASO * 111 * math.cos(math.radians(VOLCAN[0])))
    fase = -mm_centro * 4 * math.pi / L.LAMBDA_MM * np.exp(-(d ** 2) / (2.0 * 9.0))
    return fase + 0.5


class _Servidor:
    def __init__(self, archivos):
        self.archivos = archivos
        self.pedidos = []

    def __call__(self, url, rango=None):
        self.pedidos.append((url, rango))
        for clave, datos in self.archivos.items():
            if url.endswith(clave):
                if isinstance(datos, Exception):
                    raise datos
                return datos if rango is None else datos[rango[0]:rango[1] + 1]
        raise urllib.error.HTTPError(url, 404, "no", {}, None)


def test_la_ventana_por_rango_es_identica_a_leer_el_archivo_entero():
    arr = np.random.default_rng(0).normal(size=(ALTO, ANCHO)).astype(np.float32)
    datos = _geotiff(arr, "F")
    srv = _Servidor({"x.tif": datos})
    w, fila, col, sc = L.ventana_tif("x.tif", *VOLCAN, 5, srv)
    full = np.array(Image.open(io.BytesIO(datos)), dtype=np.float64)
    r0 = int(round(350 - fila)); c0 = int(round(350 - col))
    assert np.array_equal(w, full[r0:r0 + w.shape[0], c0:c0 + w.shape[1]])
    # y no se bajó el archivo entero
    assert all(r is not None for _, r in srv.pedidos)
    assert sum(r[1] - r[0] + 1 for _, r in srv.pedidos) < len(datos)


def test_comprimido_se_lee_completo_y_da_lo_mismo():
    arr = np.random.default_rng(1).integers(0, 255, size=(ALTO, ANCHO))
    w_rango = L.ventana_tif("c.tif", *VOLCAN, 26, _Servidor({"c.tif": _geotiff(arr, "L")}))
    w_comp = L.ventana_tif("c.tif", *VOLCAN, 26,
                           _Servidor({"c.tif": _geotiff(arr, "L", "tiff_deflate")}))
    assert np.array_equal(w_rango[0], w_comp[0])


def test_los_recupera_el_levantamiento_y_su_signo():
    coh = np.full((ALTO, ANCHO), 1.0)
    los, nc, nr, motivo = L.los_en_cumbre(_campana(100.0), coh, 350, 350, (PASO, PASO), VOLCAN[0])
    assert motivo is None and nc >= L.MIN_PIX_CENTRO and nr >= L.MIN_PIX_REF
    # mediana del disco de 2 km de una campana de 100 mm, σ 3 km: d mediana √2 km
    assert los == pytest.approx(100 * math.exp(-2 / 18), abs=3)


def test_sin_coherencia_es_null_con_motivo_no_un_numero():
    coh = np.full((ALTO, ANCHO), 1.0)
    yy, xx = np.indices(coh.shape)
    coh[np.hypot(yy - 350, xx - 350) < 40] = 0.1          # la cumbre decorrelada
    los, nc, nr, motivo = L.los_en_cumbre(_campana(100.0), coh, 350, 350, (PASO, PASO), VOLCAN[0])
    assert los is None and nc == 0 and "coherencia" in motivo


def test_la_cadena_anual_es_disjunta_y_solo_de_un_anio():
    pares = ["20240101_20240107",           # 6 días: atmósfera, fuera
             "20240611_20250606", "20240623_20250618",   # traslapan: queda el más reciente
             "20230617_20240611", "20230101_20230201",
             "20220601_20230610"]
    cad = L.cadena_anual(pares)
    assert cad == ["20240623_20250618", "20230617_20240611", "20220601_20230610"]
    for nuevo, viejo in zip(cad, cad[1:]):
        assert viejo.split("_")[1] <= nuevo.split("_")[0]


def _base():
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE tbl_eventos_volcanicos_fuente (evento_id INTEGER, volcan TEXT, "
              "fecha TEXT, lat REAL, lon REAL, id_nodo INTEGER)")
    c.executemany("INSERT INTO tbl_eventos_volcanicos_fuente VALUES (?,?,?,?,?,?)", [
        (1, "Prueba", "2025-09-01", VOLCAN[0], VOLCAN[1], 7),
        (2, "Viejo", "2001-01-01", 10.0, 10.0, 3)])       # antes de Sentinel-1: fuera
    return c


def _frames_csv():
    import shapely.wkb
    from shapely.geometry import box
    poli = box(LON0, LAT0 - ALTO * PASO, LON0 + ANCHO * PASO, LAT0)
    return ("the_geom,frame,files,download,direction\n"
            f"{shapely.wkb.dumps(poli, hex=True)},124D_00001_000000,1,x,Descending\n").encode()


def _servidor_completo(coh_valor=255):
    par = "20240611_20250606"
    base = f"/124/124D_00001_000000/interferograms/{par}/{par}"
    return _Servidor({
        "frames/frames.csv": _frames_csv(),
        "/124/124D_00001_000000/interferograms/": (
            f'<a href="{par}/">x</a><a href="20250601_20250607/">y</a>').encode(),
        base + ".geo.unw.tif": _geotiff(_campana(100.0), "F"),
        base + ".geo.cc.tif": _geotiff(np.full((ALTO, ANCHO), coh_valor), "L", "tiff_deflate"),
    })


def test_corrida_mide_el_volcan_de_la_era_sentinel_y_respeta_la_cadencia():
    c = _base()
    r = L.actualizar_insar(c, lector=_servidor_completo())
    assert r["medidos"] == 1 and r["volcanes"] == 1
    fila = c.execute("SELECT volcan, id_nodo, par, dias, los_mm, motivo, fuente "
                     "FROM tbl_deformacion_insar").fetchone()
    assert fila[:4] == ("Prueba", 7, "20240611_20250606", 360)
    assert fila[4] == pytest.approx(100 * math.exp(-2 / 18), abs=3) and fila[5] is None and "LiCSAR" in fila[6]
    assert L.actualizar_insar(c, lector=_servidor_completo())["omitido"] == "cadencia"
    # forzada: el par ya está, no se duplica
    L.actualizar_insar(c, lector=_servidor_completo(), forzar=True)
    assert c.execute("SELECT COUNT(*) FROM tbl_deformacion_insar").fetchone()[0] == 1


def test_par_sin_coherencia_queda_null_y_fallo_de_red_no_escribe():
    c = _base()
    L.actualizar_insar(c, lector=_servidor_completo(coh_valor=10))
    assert c.execute("SELECT los_mm IS NULL, motivo FROM tbl_deformacion_insar").fetchone()[0] == 1
    c2 = _base()
    srv = _servidor_completo()
    par = "20240611_20250606"
    clave = next(k for k in srv.archivos if k.endswith(f"/{par}/{par}.geo.unw.tif"))
    srv.archivos[clave] = urllib.error.URLError("caída")
    r = L.actualizar_insar(c2, lector=srv)
    assert r["errores_red"] == 1
    assert c2.execute("SELECT COUNT(*) FROM tbl_deformacion_insar").fetchone()[0] == 0


def test_la_habilidad_no_mira_un_futuro_que_el_catalogo_no_tiene():
    c = _base()
    L.migrar(c)
    filas = []
    for i in range(12):                      # pares que terminan cada mes de 2024
        fin = f"2024-{i + 1:02d}-15"
        filas.append(("Prueba", fin, 10.0 * i))
    filas.append(("Prueba", "2025-08-01", 999.0))  # horizonte pasa del fin del catálogo
    for v, fin, los in filas:
        c.execute("INSERT INTO tbl_deformacion_insar (volcan, lat, lon, frame, par, fecha_ini, "
                  "fecha_fin, dias, los_mm, fuente, calculado_at) VALUES (?,0,0,'f',?,?,?,360,?,'t','t')",
                  (v, fin, "2023-01-01", fin, los))
    h = L.medir_habilidad_insar(c)
    assert h["n"] == 12                      # el de 2025-08-01 queda fuera: 2025-09-01 + no hay después


def test_sin_catalogo_volcanico_no_sale_a_la_red():
    srv = _Servidor({})
    assert L.actualizar_insar(sqlite3.connect(":memory:"), lector=srv)["omitido"] == \
        "sin catálogo volcánico"
    vacio = _base()
    vacio.execute("DELETE FROM tbl_eventos_volcanicos_fuente")
    assert L.actualizar_insar(vacio, lector=srv)["omitido"] == "sin volcanes objetivo"
    assert srv.pedidos == []


def test_fase_y_coherencia_desfasadas_un_pixel_se_alinean_por_el_volcan():
    """Mayon 134D (medido): unw 471×483 y cc 470×484. Se alinean por el píxel
    del volcán; la campana se mide igual que con rejillas idénticas."""
    unw = _campana(100.0)
    coh = np.full((ALTO, ANCHO), 1.0)
    coh[np.hypot(*(np.indices(coh.shape) - 350)) < 12] = 0.1   # cumbre sin coherencia
    # coherencia recortada: falta la primera fila y sobra una columna al final
    coh_desf = np.hstack([coh[1:, :], np.ones((ALTO - 1, 1))])
    u, c, f, k = L._alinear(unw, 350.0, 350.0, (PASO, PASO),
                            coh_desf, 349.0, 350.0, (PASO, PASO))
    assert u.shape == c.shape
    # El píxel devuelto sigue siendo el del volcán en LAS DOS rejillas (la campana
    # es simétrica: la mediana sola no delata un centro corrido un píxel).
    assert (f, k) == (349.0, 350.0)
    assert u[int(f), int(k)] == unw[350, 350]
    assert np.array_equal(c, coh[1:, :])
    los, nc, nr, _ = L.los_en_cumbre(u, c, f, k, (PASO, PASO), VOLCAN[0])
    ref = L.los_en_cumbre(unw, coh, 350, 350, (PASO, PASO), VOLCAN[0])
    assert (los, nc, nr) == ref[:3]


def test_paso_distinto_es_null_con_motivo():
    unw = _campana(100.0)
    r = L._alinear(unw, 350.0, 350.0, (PASO, PASO), unw, 350.0, 350.0, (2 * PASO, PASO))
    assert isinstance(r, str) and "paso distinto" in r


def test_par_no_publicado_pasa_al_siguiente_sin_escribir_ni_contar_como_caida():
    c = _base()
    srv = _servidor_completo()
    viejo = "20230601_20240605"
    srv.archivos["/124/124D_00001_000000/interferograms/"] = (
        '<a href="20240611_20250606/">x</a>'
        f'<a href="{viejo}/">y</a>').encode()
    nuevo_unw = next(k for k in srv.archivos if k.endswith("20240611_20250606.geo.unw.tif"))
    srv.archivos = {(k.replace("20240611_20250606", viejo) if "20240611_20250606" in k else k): v
                    for k, v in srv.archivos.items()}
    srv.archivos[nuevo_unw] = urllib.error.HTTPError("u", 403, "Forbidden", {}, None)
    srv.archivos = dict([(nuevo_unw, srv.archivos.pop(nuevo_unw))] + list(srv.archivos.items()))
    r = L.actualizar_insar(c, lector=srv)
    assert r["no_publicados"] == 1 and r["errores_red"] == 0 and r["medidos"] == 1
    assert [p for (p,) in c.execute("SELECT par FROM tbl_deformacion_insar")] == [viejo]


@pytest.mark.parametrize("donde", ["interferograms/", ".geo.unw.tif"])
def test_descarga_cortada_a_medias_es_error_de_red_no_tumba_la_corrida(donde):
    """IncompleteRead NO es OSError: el 2026-12-15 tumbó la corrida entera."""
    import http.client
    c, srv = _base(), _servidor_completo()

    def lector(url, rango=None):
        if url.endswith(donde):
            raise http.client.IncompleteRead(b"x")
        return srv(url, rango)
    r = L.actualizar_insar(c, lector=lector)
    assert r["errores_red"] == 1 and r["medidos"] == 0
    assert c.execute("SELECT COUNT(*) FROM tbl_deformacion_insar").fetchone() == (0,)
