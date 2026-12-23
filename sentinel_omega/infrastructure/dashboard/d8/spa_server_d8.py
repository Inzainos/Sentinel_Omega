#!/usr/bin/env python3
"""Servidor estático del espacio D8 (Sentinel Omega).

Mismo patrón que ``sentinel_omega/infrastructure/dashboard/web/spa_server.py``
(F1-1): stdlib ``http.server``, sirve el espacio ``d8/`` + los snapshots
``estado/snapshots/`` en el mismo origen, SPA fallback a ``index.html``,
``Cache-Control: no-cache``.

Bind 127.0.0.1:8179 (NO 0.0.0.0). Sin autenticación: solo localhost.
Sin código de base de datos: solo sirve archivos.
"""

import http.server
import os
import socketserver
from urllib.parse import unquote, urlparse

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# d8/ está en <repo>/sentinel_omega/infrastructure/dashboard/d8/
RAIZ = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.dirname(BASE_DIR))))
SNAPSHOTS_DIR = os.path.join(RAIZ, "estado", "snapshots")

PUERTO = 8179
HOST = "127.0.0.1"


def _ruta_dentro_de(base, ruta):
    """True si la ruta resuelta queda dentro de base (anti-traversal, E-G2).

    realpath resuelve .., enlaces simbólicos y // antes de comparar, así
    que ni /../.. ni un enlace dentro de base que apunte fuera escapan.
    """
    base_real = os.path.realpath(base)
    ruta_real = os.path.realpath(ruta)
    return ruta_real == base_real or ruta_real.startswith(base_real + os.sep)


class ManejadorD8(http.server.SimpleHTTPRequestHandler):
    """Sirve d8/ como raíz; /snapshots/* sale de estado/snapshots/."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=BASE_DIR, **kwargs)

    def translate_path(self, path):
        # /snapshots/<archivo> -> estado/snapshots/<archivo>
        if path == "/snapshots" or path.startswith("/snapshots/"):
            resto = path[len("/snapshots"):].lstrip("/")
            full = os.path.join(SNAPSHOTS_DIR, resto)
            if not _ruta_dentro_de(SNAPSHOTS_DIR, full):
                # Fuera de snapshots/: 404 (el archivo no existe).
                return os.path.join(SNAPSHOTS_DIR, "__sin_acceso__")
            return full
        # /auditoria_delta.json y el resto salen de d8/
        return super().translate_path(path)

    def do_GET(self):
        # SPA fallback: si la ruta no es un archivo real dentro de d8/
        # (ni /snapshots/), sirve index.html (la navegación es por
        # ?vista=, así que la ruta es casi siempre "/").
        ruta = unquote(urlparse(self.path).path)
        if not (ruta == "/snapshots" or ruta.startswith("/snapshots/")):
            fisico = self.translate_path(ruta)
            if not os.path.isfile(fisico):
                self.path = "/index.html"
        super().do_GET()

    def end_headers(self):
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def log_message(self, fmt, *args):  # noqa: A003 - firma de stdlib
        # Log mínimo a stderr (una línea por petición).
        super().log_message(fmt, *args)


def main():
    os.makedirs(SNAPSHOTS_DIR, exist_ok=True)
    with socketserver.TCPServer((HOST, PUERTO), ManejadorD8) as httpd:
        print(f"Espacio D8 en http://{HOST}:{PUERTO}/ "
              f"(d8/ + estado/snapshots/)", flush=True)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("Espacio D8 parado.", flush=True)


if __name__ == "__main__":
    main()
