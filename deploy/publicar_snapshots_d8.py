#!/usr/bin/env python3
"""Publicador de snapshots del espacio D8 (Sentinel Omega).

Lee 14 endpoints GET de la API viva (127.0.0.1:8787) y escribe un JSON
por snapshot en ``estado/snapshots/`` con el envoltorio del SPEC D8 §3
(``snapshot_ts``, ``snapshot_iso``, ``fuente``, ``publicador``,
``payload`` = la respuesta de la API tal cual, sin modificar).

Reglas (SPEC §3 + §5, diseño §4.1, auditoría H21):
- 1 intento por endpoint, timeout 30 s, sin retry.
- Publicación atómica: ``*.json.tmp`` + ``os.replace``.
- Si un endpoint falla, su snapshot NO se toca (queda el anterior, su
  edad crece) y el fallo va al log + a ``manifiesto.json``.
- ``manifiesto.json`` se escribe al final de la corrida.
- Orden: ``overview.json`` primero, ``manifiesto.json`` al final.
- Combined opción (a) (decisión del Vigía ~00:59, H21): tras leer
  ``/api/delta`` se recomputa ``combined`` desde ``latest_psique``
  (FGI, VIX, spread) con la fórmula del VIVO verificada en
  ``delta/agent.py`` (``_market_fear_score``; F-DELTA-4: FGI>80 → +0.4,
  NO +0.3 del clon — trampa H07/C-M25). El resultado va como campo
  hermano ``combined_recomputado`` del snapshot ``delta.json``; el
  payload de la API NO se modifica.
- ``bots.json`` NO se publica si ``/api/bots`` trae ``voto=false`` o
  ``merito_error`` no nulo (nunca un mérito leído de una API con
  voto=false): el snapshot anterior queda y el fallo va al manifiesto.

Uso:
    python3 deploy/publicar_snapshots_d8.py [--api-base URL] [--salida DIR]
    [--timeout SEG]

Solo stdlib. No toca la DB viva (solo HTTP GET a la API).
"""

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# Configuración
# ---------------------------------------------------------------------------

API_BASE_DEF = "http://127.0.0.1:8787"
SALIDA_DEF = "/home/deamon/Sentinel_Omega/estado/snapshots"
TIMEOUT_DEF = 30

PUBLICADOR = "publicar_snapshots_d8.py"

# (nombre de snapshot, ruta de endpoint). Orden: overview primero.
ENDPOINTS = [
    ("overview", "/api/overview"),
    ("muro", "/api/muro"),
    ("precursores", "/api/precursores"),
    ("detecciones", "/api/detecciones"),
    ("ciclos", "/api/ciclos"),
    ("aciertos", "/api/aciertos"),
    ("cimatica_ahora", "/api/cimatica/ahora"),
    ("clima_espacial", "/api/clima_espacial"),
    ("schumann_vivo", "/api/schumann_vivo"),
    ("nodos", "/api/nodos"),
    ("sismos", "/api/sismos"),
    ("delta", "/api/delta"),
    ("consenso", "/api/consenso"),
    ("bots", "/api/bots"),
]

# Test fijado de la opción (a) (V-D1 §4, verificado en vivo):
# FGI 11 / VIX 28.29 / spread 0.693 -> 0.400.
TEST_FIJADO = "FGI 11 / VIX 28.29 / spread 0.693 -> 0.400"

FORMULA_COMBINED = (
    "combined = fear_score; FGI<20 -> +0.4, FGI>80 -> +0.4, "
    "VIX>35 -> +0.4, VIX<12 -> +0.2, spread<0 -> +0.2; min(1.0, suma)"
)

PROCEDENCIA_COMBINED = (
    "recomputado por el publicador, opción (a), fórmula verificada en "
    "delta/agent.py (_market_fear_score, vivo; FGI>80 -> +0.4, F-DELTA-4)"
)


# ---------------------------------------------------------------------------
# Combined (opción a) — fórmula del VIVO
# ---------------------------------------------------------------------------

def calcular_combined(fgi, vix, spread):
    """Recomputa ``combined`` desde FGI, VIX y spread.

    Fórmula del vivo (``delta/agent.py``, ``_market_fear_score``):
    FGI<20 -> +0.4; FGI>80 -> +0.4 (F-DELTA-4, el clon dice +0.3);
    VIX>35 -> +0.4; VIX<12 -> +0.2; spread<0 -> +0.2; min(1.0, suma).
    Un valor None no suma ni se descarta (como en el vivo).

    Devuelve (valor, componentes) con los 4 términos del diseño §3
    Bloque A: fgi_menor_20, fgi_mayor_80, vix, spread.
    """
    comp = {"fgi_menor_20": 0.0, "fgi_mayor_80": 0.0, "vix": 0.0, "spread": 0.0}
    if fgi is not None:
        if fgi < 20:
            comp["fgi_menor_20"] = 0.4
        elif fgi > 80:
            comp["fgi_mayor_80"] = 0.4
    if vix is not None:
        if vix > 35:
            comp["vix"] = 0.4
        elif vix < 12:
            comp["vix"] = 0.2
    if spread is not None and spread < 0:
        comp["spread"] = 0.2
    valor = min(1.0, sum(comp.values()))
    return valor, comp


# ---------------------------------------------------------------------------
# Publicación
# ---------------------------------------------------------------------------

def _iso(ts):
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


def _escribir_atomico(ruta, contenido_bytes):
    """Escribe ``ruta`` atómicamente: tmp + fsync + os.replace."""
    tmp = ruta + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(contenido_bytes)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, ruta)


def _leer_endpoint(api_base, ruta, timeout):
    url = api_base.rstrip("/") + ruta
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        cuerpo = resp.read()
        return resp.status, json.loads(cuerpo.decode("utf-8"))


def publicar(api_base, salida, timeout):
    """Una corrida: publica los 14 snapshots + manifiesto. Devuelve
    (n_ok, n_error, manifiesto). Imprime 1 línea por snapshot + resumen.
    """
    os.makedirs(salida, exist_ok=True)
    t0 = time.time()
    corrida_ts = time.time()
    snapshots = {}
    errores = []

    for nombre, ruta in ENDPOINTS:
        try:
            http, payload = _leer_endpoint(api_base, ruta, timeout)
        except (urllib.error.URLError, urllib.error.HTTPError,
                TimeoutError, ConnectionError, OSError,
                json.JSONDecodeError, ValueError) as exc:
            # El snapshot anterior NO se toca; el fallo va al manifiesto.
            errores.append({"snapshot": nombre + ".json", "error": str(exc)})
            print(f"ERROR {nombre}.json: {exc} (snapshot anterior intacto)",
                  flush=True)
            continue

        # Gate de bots.json: nunca publicar un mérito con voto=false.
        if nombre == "bots":
            voto = payload.get("voto") if isinstance(payload, dict) else None
            disponible = voto.get("disponible") if isinstance(voto, dict) \
                else False
            merito_error = payload.get("merito_error") \
                if isinstance(payload, dict) else "payload no es dict"
            if not disponible or merito_error is not None:
                errores.append({
                    "snapshot": "bots.json",
                    "error": ("voto disponible=false o merito_error=%r; "
                              "no se publica el snapshot de mérito"
                              % (merito_error,)),
                })
                print("ERROR bots.json: voto disponible=%s merito_error=%r "
                      "(snapshot anterior intacto)"
                      % (disponible, merito_error), flush=True)
                continue

        ts = time.time()
        envoltorio = {
            "snapshot_ts": ts,
            "snapshot_iso": _iso(ts),
            "fuente": api_base.rstrip("/") + ruta,
            "publicador": PUBLICADOR,
            "payload": payload,
        }

        # Combined opción (a): campo hermano, el payload NO se modifica.
        if nombre == "delta" and isinstance(payload, dict):
            psique = payload.get("latest_psique")
            if isinstance(psique, dict):
                valor, comp = calcular_combined(
                    psique.get("fear_greed"),
                    psique.get("vix"),
                    psique.get("yield_spread"),
                )
                envoltorio["combined_recomputado"] = {
                    "valor": valor,
                    "componentes": comp,
                    "formula": FORMULA_COMBINED,
                    "procedencia": PROCEDENCIA_COMBINED,
                    "test_fijado": TEST_FIJADO,
                }
            else:
                errores.append({
                    "snapshot": "delta.json",
                    "error": ("latest_psique ausente o no es dict; "
                              "combined_recomputado no calculado"),
                })
                print("AVISO delta.json: latest_psique ausente; "
                      "combined_recomputado no calculado", flush=True)

        contenido = json.dumps(envoltorio, ensure_ascii=False,
                               separators=(",", ":")).encode("utf-8")
        _escribir_atomico(os.path.join(salida, nombre + ".json"), contenido)
        snapshots[nombre + ".json"] = {
            "ts": ts,
            "bytes": len(contenido),
            "http": http,
        }
        print(f"OK {nombre}.json: {len(contenido)} B (HTTP {http})",
              flush=True)

    duracion = time.time() - t0
    manifiesto = {
        "corrida_ts": corrida_ts,
        "corrida_iso": _iso(corrida_ts),
        "snapshots": snapshots,
        "errores": errores,
        "duracion_s": round(duracion, 3),
    }
    contenido_man = json.dumps(manifiesto, ensure_ascii=False,
                               separators=(",", ":")).encode("utf-8")
    _escribir_atomico(os.path.join(salida, "manifiesto.json"), contenido_man)
    print(f"RESUMEN: {len(snapshots)}/14 snapshots, "
          f"{len(errores)} errores, {duracion:.2f} s; "
          f"manifiesto.json {len(contenido_man)} B", flush=True)
    return len(snapshots), len(errores), manifiesto


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Publicador de snapshots del espacio D8 (Sentinel Omega)")
    ap.add_argument("--api-base", default=API_BASE_DEF,
                    help="base de la API (def: %(default)s)")
    ap.add_argument("--salida", default=SALIDA_DEF,
                    help="directorio de snapshots (def: %(default)s)")
    ap.add_argument("--timeout", type=float, default=TIMEOUT_DEF,
                    help="timeout por endpoint en s (def: %(default)s)")
    args = ap.parse_args(argv)

    n_ok, n_err, _man = publicar(args.api_base, args.salida, args.timeout)
    return 0 if n_err == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
