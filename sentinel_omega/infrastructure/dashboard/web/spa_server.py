#!/usr/bin/env python3
"""Servidor SPA para el dashboard de Sentinel Omega (puerto 5173).

Decisión 10 (bitácora 2026-09-26, commit 2a35bc5): los puertos del tablero
escuchan SOLO en loopback. El único expuesto es el Dash (8128, con login).

Reenvío de `/api/` (2026-12-22): la SPA compilada pide `/api/...` relativo
(`VITE_API_BASE` vacío) y este servidor solo servía estáticos, así que cada
petición recibía el `index.html` (200, text/html) y la SPA no mostraba ningún
dato. Ahora `/api/*` se reenvía al API (127.0.0.1:8787). No abre ningún puerto
ni cambia lo expuesto: los dos lados siguen en loopback (Decisión 10 intacta).
"""
import http.server
import os
import socket
import urllib.error
import urllib.parse
import urllib.request

DIST = "/home/deamon/Sentinel_Omega/sentinel_omega/infrastructure/dashboard/web/dist"
PORT = 5173
HOST = "127.0.0.1"                       # Decisión 10: solo loopback
API = "http://127.0.0.1:8787"            # destino FIJO del reenvío
API_TIMEOUT_S = 90                       # lectura: hay endpoints lentos
CONEXION_TIMEOUT_S = 3                   # conectar: en WSL un puerto local cerrado
                                         # no se rechaza, se cuelga (medido 2026-12-22)
MAX_CUERPO = 1 << 20                     # 1 MiB por POST (la SPA manda JSON chico)


def _ruta_dentro_de(base, ruta):
    """True si la ruta resuelta queda dentro de base (anti-traversal, E-G2).

    realpath resuelve .., enlaces simbólicos y // antes de comparar, así
    que ni /../.. ni un enlace dentro de dist/ que apunte fuera escapan.
    """
    base_real = os.path.realpath(base)
    ruta_real = os.path.realpath(ruta)
    return ruta_real == base_real or ruta_real.startswith(base_real + os.sep)


def _es_api(path):
    return urllib.parse.urlparse(path).path.startswith("/api/")


class SPAHandler(http.server.SimpleHTTPRequestHandler):
    api = API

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

    # ── Reenvío de /api/ al API local ────────────────────────────────────
    def _reenviar(self, metodo):
        cuerpo = None
        if metodo == "POST":
            try:
                largo = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                largo = -1
            if largo < 0 or largo > MAX_CUERPO:
                self._responder(413, b'{"error": "cuerpo demasiado grande"}')
                return
            cuerpo = self.rfile.read(largo) if largo else b""
        # Sin API: 502 rápido, no 90 s colgado por cada petición de la SPA.
        dest = urllib.parse.urlsplit(self.api)
        try:
            socket.create_connection((dest.hostname, dest.port), timeout=CONEXION_TIMEOUT_S).close()
        except OSError as e:
            self.log_error("API no disponible: %s", type(e).__name__)
            self._responder(502, b'{"error": "API no disponible"}')
            return
        # Solo ruta y consulta: el destino es siempre el API fijo.
        destino = self.api + self.path
        pedido = urllib.request.Request(destino, data=cuerpo, method=metodo)
        if cuerpo is not None:
            pedido.add_header("Content-Type",
                              self.headers.get("Content-Type", "application/json"))
        try:
            with urllib.request.urlopen(pedido, timeout=API_TIMEOUT_S) as r:
                self._responder(r.status, r.read(),
                                r.headers.get("Content-Type", "application/json"))
        except urllib.error.HTTPError as e:      # el API respondió con error: se pasa tal cual
            self._responder(e.code, e.read(),
                            e.headers.get("Content-Type", "application/json"))
        except (urllib.error.URLError, OSError, TimeoutError) as e:
            # Sin API no hay dato: 502 explícito, nunca el index.html.
            self.log_error("API no disponible: %s", type(e).__name__)
            self._responder(502, b'{"error": "API no disponible"}')

    def _responder(self, codigo, cuerpo, tipo="application/json"):
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)

    def do_GET(self):
        if _es_api(self.path):
            return self._reenviar("GET")
        return super().do_GET()

    def do_HEAD(self):
        if _es_api(self.path):
            return self._responder(405, b"")
        return super().do_HEAD()

    def do_POST(self):
        if _es_api(self.path):
            return self._reenviar("POST")
        self._responder(405, b'{"error": "solo /api/ acepta POST"}')


def crear_servidor(host=HOST, puerto=PORT):
    return http.server.ThreadingHTTPServer((host, puerto), SPAHandler)


if __name__ == "__main__":
    server = crear_servidor()
    print(f"SPA on {HOST}:{PORT} · /api → {API}", flush=True)
    server.serve_forever()
