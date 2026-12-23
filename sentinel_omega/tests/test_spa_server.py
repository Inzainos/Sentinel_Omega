"""spa_server.py: Decisión 10 (loopback) y reenvío de /api/ (2026-12-22)."""
import http.server
import importlib.util
import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

RUTA = Path(__file__).resolve().parents[1] / "infrastructure" / "dashboard" / "web" / "spa_server.py"


def _modulo():
    spec = importlib.util.spec_from_file_location("spa_server_prueba", RUTA)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class _ApiFalsa(http.server.BaseHTTPRequestHandler):
    def _json(self, codigo, obj):
        cuerpo = json.dumps(obj).encode()
        self.send_response(codigo)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)

    def do_GET(self):
        if self.path.startswith("/api/roto"):
            return self._json(500, {"error": "roto"})
        self._json(200, {"ruta": self.path, "metodo": "GET"})

    def do_POST(self):
        cuerpo = self.rfile.read(int(self.headers["Content-Length"]))
        self._json(200, {"ruta": self.path, "metodo": "POST", "recibido": json.loads(cuerpo)})

    def log_message(self, *a):
        pass


def _arrancar(servidor):
    threading.Thread(target=servidor.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{servidor.server_address[1]}"


@pytest.fixture
def spa(tmp_path):
    m = _modulo()
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>SPA</html>")
    (dist / "assets" / "app.js").write_text("console.log(1)")
    (tmp_path / "secreto.txt").write_text("no")
    m.DIST = str(dist)
    api = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _ApiFalsa)
    m.SPAHandler.api = _arrancar(api)
    srv = m.crear_servidor("127.0.0.1", 0)
    base = _arrancar(srv)
    yield m, base
    srv.shutdown(); api.shutdown()


def _get(url):
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            return r.status, r.headers.get("Content-Type"), r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("Content-Type"), e.read()


def test_decision_10_solo_loopback():
    m = _modulo()
    assert m.HOST == "127.0.0.1"
    assert m.API.startswith("http://127.0.0.1:")
    assert '"0.0.0.0"' not in RUTA.read_text()


def test_api_se_reenvia_y_ya_no_devuelve_el_index(spa):
    _, base = spa
    codigo, tipo, cuerpo = _get(base + "/api/bots?limit=3")
    assert codigo == 200 and tipo.startswith("application/json")
    assert json.loads(cuerpo) == {"ruta": "/api/bots?limit=3", "metodo": "GET"}


def test_post_lleva_su_cuerpo(spa):
    _, base = spa
    pedido = urllib.request.Request(base + "/api/preguntar", data=json.dumps({"q": "hola"}).encode(),
                                    method="POST", headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(pedido, timeout=10) as r:
        assert json.loads(r.read())["recibido"] == {"q": "hola"}


def test_el_error_del_api_pasa_tal_cual(spa):
    _, base = spa
    codigo, _, cuerpo = _get(base + "/api/roto")
    assert codigo == 500 and json.loads(cuerpo) == {"error": "roto"}


def test_sin_api_es_502_y_no_html(spa):
    m, base = spa
    import socket
    libre = socket.socket(); libre.bind(("127.0.0.1", 0)); puerto = libre.getsockname()[1]
    libre.close()                                      # puerto cerrado: rechaza al instante
    m.SPAHandler.api = f"http://127.0.0.1:{puerto}"
    m.CONEXION_TIMEOUT_S = 0.5
    codigo, tipo, cuerpo = _get(base + "/api/health")
    assert codigo == 502 and tipo.startswith("application/json")
    assert b"<html" not in cuerpo


def test_estaticos_y_traversal_como_antes(spa):
    _, base = spa
    assert _get(base + "/assets/app.js")[2] == b"console.log(1)"
    assert _get(base + "/una/ruta/de/la/spa")[2] == b"<html>SPA</html>"
    assert _get(base + "/../secreto.txt")[2] == b"<html>SPA</html>"
    assert _get(base + "/%2e%2e/secreto.txt")[2] == b"<html>SPA</html>"


def test_post_fuera_de_api_y_cuerpo_enorme(spa):
    m, base = spa
    pedido = urllib.request.Request(base + "/index.html", data=b"{}", method="POST")
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(pedido, timeout=10)
    assert e.value.code == 405
    # Se declara un cuerpo enorme sin mandarlo: se rechaza antes de leerlo.
    import http.client
    from urllib.parse import urlsplit
    c = http.client.HTTPConnection(urlsplit(base).hostname, urlsplit(base).port, timeout=10)
    c.putrequest("POST", "/api/preguntar")
    c.putheader("Content-Length", str(m.MAX_CUERPO + 1))
    c.endheaders()
    assert c.getresponse().status == 413
