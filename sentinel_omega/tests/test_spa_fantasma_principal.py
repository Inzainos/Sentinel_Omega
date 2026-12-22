"""Principal: el Fantasma con la hora real del ciclo y la escala del motor (2026-12-22).

Tres defectos de la pestaña Principal de la SPA y de las respuestas del tablero:

1. El eje del Fantasma era inventado: `timestamp: performance.now()/1000 - (40-i)*60`
   son segundos desde que cargó la página; la gráfica los lee como milisegundos de
   1970 y todas las etiquetas decían «17:59» (31-dic-1969 en hora de México). Las
   filas de /api/ciclos traen su `timestamp` real (epoch en segundos).
2. `Number(r.fantasma ?? 0)`: un ciclo sin Fantasma se pintaba como 0, calma
   (regla 7). Ahora se omite.
3. El texto de Principal y el FAQ del tablero (`ask_faq.py`, lo sirve /api/ask)
   explicaban la escala V32 (5/15/30); el motor clasifica con
   `risk_calculator.RISK_THRESHOLDS` (11.5/28.6/77.7) y la gráfica ya dibujaba esas
   rayas. El FAQ, además, hablaba del «Muro de los 5», de alertas desde M4.5 y de la
   asertividad de los contadores de TBL_PESOS_BOTS.
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

from sentinel_omega.core.precursor.risk_calculator import RISK_THRESHOLDS
from sentinel_omega.infrastructure.dashboard import ask_faq
from sentinel_omega.infrastructure.pipeline.entrenamiento import (
    MIN_MAGNITUD_ALERTA, MIN_MAGNITUD_OBSERVAR,
)

WEB = Path(__file__).resolve().parents[1] / "infrastructure" / "dashboard" / "web" / "src"
ESBUILD = WEB.parent / "node_modules" / ".bin" / "esbuild"
FANTASMA_TS = WEB / "lib" / "fantasma.ts"
PRINCIPAL = WEB / "components" / "tabs" / "PrincipalTab.tsx"

# Forma real de /api/ciclos: el API las da de la más nueva a la más vieja.
CICLOS = [
    {"id": 33933, "timestamp": 1797977534.3883476, "fantasma": 6.94, "nivel_riesgo": "LOW"},
    {"id": 33932, "timestamp": 1797977227.4210207, "fantasma": None, "nivel_riesgo": "LOW"},
    {"id": 33931, "timestamp": 1797976920.1, "fantasma": 12.5, "nivel_riesgo": "MODERATE"},
    {"id": 33930, "timestamp": 1797976613.0, "nivel_riesgo": "LOW"},
]

MOTOR = [RISK_THRESHOLDS[k] for k in ("MODERATE", "HIGH", "CRITICAL")]


def _fmt(v):
    return f"{v:g}"


def _correr(filas):
    node = shutil.which("node")
    assert node, "la prueba necesita Node"
    assert FANTASMA_TS.exists(), f"falta {FANTASMA_TS}"
    assert ESBUILD.exists(), f"falta {ESBUILD}: corre `npm ci --legacy-peer-deps` en la SPA"
    js = subprocess.run([str(ESBUILD), str(FANTASMA_TS), "--format=esm", "--log-level=error"],
                        capture_output=True, text=True, timeout=60)
    assert js.returncode == 0, js.stderr
    script = (js.stdout + f"\nconsole.log(JSON.stringify(fantasmaDesdeCiclos({json.dumps(filas)})));\n")
    r = subprocess.run([node, "--input-type=module", "-e", script],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_el_fantasma_usa_la_hora_real_del_ciclo_en_orden_cronologico():
    puntos = _correr(CICLOS)
    assert [p["timestamp"] for p in puntos] == [1797976920.1 * 1000, 1797977534.3883476 * 1000]
    assert [p["value"] for p in puntos] == [12.5, 6.94]


def test_un_ciclo_sin_fantasma_no_se_pinta_como_calma():
    puntos = _correr(CICLOS)
    assert len(puntos) == 2
    assert all(p["value"] != 0 for p in puntos)


def test_principal_no_inventa_el_tiempo_ni_el_cero():
    src = PRINCIPAL.read_text(encoding="utf-8")
    bloque = re.search(r"<FantasmaChart(.*?)/>", src, re.S)
    assert bloque, "Principal ya no dibuja FantasmaChart"
    assert "performance.now" not in bloque.group(1)
    assert "?? 0" not in bloque.group(1)
    assert "fantasmaDesdeCiclos(" in src


def test_principal_explica_la_escala_del_motor():
    src = PRINCIPAL.read_text(encoding="utf-8")
    for v in MOTOR:
        assert _fmt(v) in src, f"Principal no menciona el umbral {v} del motor"
    assert "5-15" not in src and "15-30" not in src


def _respuesta(*claves):
    for keys, texto in ask_faq.GLOSSARY:
        if set(claves) <= set(keys):
            return texto
    raise AssertionError(f"sin entrada para {claves}")


def test_el_faq_explica_la_escala_del_motor():
    for claves in (("fantasma",), ("nivel de riesgo",)):
        t = _respuesta(*claves)
        for v in MOTOR:
            assert _fmt(v) in t, f"{claves}: falta {v}"
        assert "5-15" not in t and "15-30" not in t and "<5" not in t


def test_el_faq_no_repite_datos_retirados():
    muro = _respuesta("muro")
    assert "5 Eventos" not in muro and "4 frentes" in muro.lower() and "3 o mas" in muro
    frentes = muro.split("senales:", 1)[1].split(".", 1)[0].lower()
    assert "financiero" not in frentes, "el financiero vuelve a la lista de frentes activos"
    assert "retiro" in muro
    sismo = _respuesta("sismo")
    assert f"magnitud {_fmt(MIN_MAGNITUD_OBSERVAR)}" in sismo
    assert f"desde M{_fmt(MIN_MAGNITUD_ALERTA)}" in sismo
    assert "3.3" not in sismo and "desde M4.5" not in sismo
    juez = _respuesta("juez")
    assert "TBL_PESOS_BOTS" not in juez
    assert "nunca alarma" in juez and "ganancia" in juez
