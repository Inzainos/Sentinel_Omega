#!/usr/bin/env python3
"""Servidor SPA para el dashboard de Sentinel Omega (puerto 5173)."""
import http.server
import os
import urllib.parse

DIST = "/home/deamon/Sentinel_Omega/sentinel_omega/infrastructure/dashboard/web/dist"
PORT = 5173


def _ruta_dentro_de(base, ruta):
    """True si la ruta resuelta queda dentro de base (anti-traversal, E-G2).

    realpath resuelve .., enlaces simbólicos y // antes de comparar, así
    que ni /../.. ni un enlace dentro de dist/ que apunte fuera escapan.
    """
    base_real = os.path.realpath(base)
    ruta_real = os.path.realpath(ruta)
    return ruta_real == base_real or ruta_real.startswith(base_real + os.sep)


class SPAHandler(http.server.SimpleHTTPRequestHandler):
    def translate_path(self, path):
        parsed = urllib.parse.urlparse(path)
        clean = parsed.path.lstrip("/")
        full = os.path.join(DIST, clean)
        if not _ruta_dentro_de(DIST, full):
            return os.path.join(DIST, "index.html")
        if os.path.isfile(full):
            return full
        return os.path.join(DIST, "index.html")

    def end_headers(self):
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()

if __name__ == "__main__":
    server = http.server.HTTPServer(("0.0.0.0", PORT), SPAHandler)
    print(f"SPA on :{PORT}", flush=True)
    server.serve_forever()
