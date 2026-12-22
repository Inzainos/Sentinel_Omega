"""La pestaña Principal de la SPA dibuja el muro desde `/api/muro` (2026-12-22).

Desde `218c065` (2026-11-12) Principal le pasaba a `MuroChart` las filas de
`/api/ciclos`, que traen `muro_walls_active` pero NO el objeto `walls` que la
gráfica lee (`d.walls["Geofísico"]`). Mientras la SPA no llegaba al API la
lista venía vacía y el defecto no se veía; con el reenvío de `/api` del
2026-12-22 los datos llegaron y la pestaña entera tronaba con
«Cannot read properties of undefined (reading 'Geofísico')» (Chromium
headless sobre el `dist/` de producción y sobre uno recompilado).

La fuente correcta es `/api/muro` (`TBL_MURO_EVENTOS`): una fila por ciclo con
`wall_geofisico`, `wall_atmosferico`, `wall_oceanico`, `wall_solar`,
`walls_active` y `total_walls`. La conversión vive en `lib/muro.ts`, una
función pura que esta prueba transpila con el `esbuild` de la propia SPA (el
mismo que usa vite) y ejecuta con Node. El Node de Debian viene compilado sin
el soporte de TypeScript nativo, así que no se depende de él. Requiere el
`node_modules` de la SPA (`npm ci --legacy-peer-deps`), que ya hace falta
para compilarla."""
import json
import re
import shutil
import subprocess
from pathlib import Path

WEB = Path(__file__).resolve().parents[1] / "infrastructure" / "dashboard" / "web" / "src"
ESBUILD = WEB.parent / "node_modules" / ".bin" / "esbuild"
MURO_TS = WEB / "lib" / "muro.ts"
PRINCIPAL = WEB / "components" / "tabs" / "PrincipalTab.tsx"

# Dos filas con la forma real de /api/muro (copiadas de producción el 2026-12-22).
FILAS = [
    {"id": 33960, "timestamp": 1797977534.3888843, "cycle_id": 33933, "walls_active": 1,
     "total_walls": 4, "correlation_score": 0.15, "muro_breach": 0, "risk_label": "BAJO",
     "wall_geofisico": 0, "wall_atmosferico": 1, "wall_oceanico": 0, "wall_solar": 0,
     "wall_financiero": 0, "created_at": "2026-12-22 22:12:14", "active_types": ["BLUE_JET"]},
    {"id": 33959, "timestamp": 1797977227.4210207, "cycle_id": 33932, "walls_active": 3,
     "total_walls": 4, "correlation_score": 0.6, "muro_breach": 1, "risk_label": "ALTO",
     "wall_geofisico": 1, "wall_atmosferico": 1, "wall_oceanico": 0, "wall_solar": 1,
     "wall_financiero": 0, "created_at": "2026-12-22 22:07:07", "active_types": []},
]


def _correr_muro(filas):
    node = shutil.which("node")
    assert node, "la prueba necesita Node"
    assert MURO_TS.exists(), f"falta {MURO_TS}"
    assert ESBUILD.exists(), f"falta {ESBUILD}: corre `npm ci --legacy-peer-deps` en la SPA"
    js = subprocess.run([str(ESBUILD), str(MURO_TS), "--format=esm", "--log-level=error"],
                        capture_output=True, text=True, timeout=60)
    assert js.returncode == 0, js.stderr
    script = (
        js.stdout
        + f"\nconst filas = {json.dumps(filas)};\n"
        + "console.log(JSON.stringify({ puntos: muroDesdeApi(filas), paredes: MURO_PAREDES.map(p => p[0]) }));\n"
    )
    r = subprocess.run([node, "--input-type=module", "-e", script],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_cada_punto_trae_walls_con_las_cuatro_paredes_del_muro():
    out = _correr_muro(FILAS)
    assert out["paredes"] == ["Geofísico", "Atmosférico", "Oceánico", "Solar / Geomag."]
    p0, p1 = out["puntos"]
    assert p0["walls"] == {"Geofísico": 0, "Atmosférico": 1, "Oceánico": 0, "Solar / Geomag.": 0}
    assert p1["walls"] == {"Geofísico": 1, "Atmosférico": 1, "Oceánico": 0, "Solar / Geomag.": 1}


def test_el_total_es_el_conteo_del_muro_y_el_tiempo_va_en_milisegundos():
    p0, p1 = _correr_muro(FILAS)["puntos"]
    assert p0["total"] == 1 and p1["total"] == 3
    assert p0["timestamp"] == FILAS[0]["timestamp"] * 1000
    # Antes del 2026-11-12 el frente financiero contaba: walls_active incluye
    # una pared que la gráfica ya no dibuja. El total es el del muro, no la
    # suma de las cuatro barras.
    viejo = dict(FILAS[0], wall_financiero=1, walls_active=2, total_walls=5)
    (pv,) = _correr_muro([viejo])["puntos"]
    assert sum(pv["walls"].values()) == 1 and pv["total"] == 2


def test_una_pared_sin_dato_no_se_inventa():
    """Faltante = sin valor, nunca un 0 fabricado aquí (regla 7)."""
    fila = dict(FILAS[0])
    del fila["wall_oceanico"]
    fila["wall_solar"] = None
    (p,) = _correr_muro([fila])["puntos"]
    assert "Oceánico" not in p["walls"] and "Solar / Geomag." not in p["walls"]
    assert p["walls"]["Atmosférico"] == 1


def test_principal_no_alimenta_el_muro_con_los_ciclos():
    src = PRINCIPAL.read_text(encoding="utf-8")
    bloque = re.search(r"<MuroChart(.*?)/>", src, re.S)
    assert bloque, "Principal ya no dibuja MuroChart"
    assert "cyc.data" not in bloque.group(1), "el muro vuelve a leer /api/ciclos, que no trae walls"
    assert "api.muro(" in src and "muroDesdeApi(" in src
