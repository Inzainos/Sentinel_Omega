"""Aislamiento de la suite respecto del estado VIVO del sistema.

Por qué existe este archivo (2026-10-07)
----------------------------------------
Al persistir la marca del digesto para que `TG_DIGEST_MINUTES` dejara de ser un
mando muerto, apareció el efecto secundario: **la suite escribía la marca de
producción**. Medido --- se movió `sentinel_omega/data/estado_digesto.json` a un
lado, se corrió `pytest sentinel_omega/tests/ -q` y el archivo reapareció con
el sello de la hora de la corrida.

No se mandó ningún mensaje real: algún test deja `send_alert_gated` sustituido
pero construye el vigilante con `dry_run=False`, así que `_send` devolvía True
sin tocar la red. El daño no era el envío, era el ESTADO: una corrida de tests
podía dejar al operador **una hora sin reporte horario**, y el arreglo de un
mando muerto se habría convertido en un silencio nuevo --- la peor forma de
fallar de este sistema, porque no se ve.

El guardarraíl de `dry_run` que lleva `_digest_state_path` no basta, y no puede
bastar: un test tiene derecho a usar `dry_run=False` con el transporte
sustituido. Quien tiene que aislarse es el instrumento, no el sistema medido.
La alternativa --- que el código de producción mire `PYTEST_CURRENT_TEST` ---
se descartó: el código no debe cambiar de comportamiento según quién lo corre.
"""
from __future__ import annotations

import os
import sqlite3

import tempfile
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

import pytest

# La base viva, SOLO LECTURA para toda la suite (2026-12-15). `test_pipeline`
# simula las fuentes pero no la escritura: cada corrida dejaba en producción un
# VIX de 18.0 y un miedo de 50 marcados como medidos, encima del dato real de
# esa hora (8 horas afectadas). Se corta en `connect`, que es por donde pasan
# todos, y no prueba por prueba: la siguiente que se olvide también queda fuera.
_DATOS_VIVOS = (Path(__file__).resolve().parents[1] / "data").resolve()
_conectar_real = sqlite3.connect


def _conectar_sin_tocar_produccion(database, *args, **kwargs):
    texto = os.fspath(database) if not isinstance(database, bytes) else database.decode()
    es_uri = texto.startswith("file:")
    ruta = unquote(urlsplit(texto).path) if es_uri else texto
    if ruta and ruta != ":memory:":
        real = Path(ruta).resolve()
        if real.parent == _DATOS_VIVOS and not (es_uri and "mode=ro" in texto):
            kwargs["uri"] = True
            database = f"file:{quote(str(real))}?mode=ro"
    return _conectar_real(database, *args, **kwargs)


sqlite3.connect = _conectar_sin_tocar_produccion

# Al IMPORTAR, no en un fixture: `alert_queue` fija su ruta al cargarse. Su
# default es la cola viva, así que sin esto un test con `dry_run=False` le
# llegaría al teléfono del Capitán (2026-12-15).
os.environ["ALERT_QUEUE_PATH"] = tempfile.mkdtemp(prefix="cola_suite_")


@pytest.fixture(autouse=True, scope="session")
def _estado_vivo_fuera_de_la_suite(tmp_path_factory):
    """Apunta el estado de cadencia del digesto a un directorio temporal.

    Es `autouse` y de sesión a propósito: un test nuevo no debería tener que
    acordarse de esto para no silenciar las alertas del operador.
    """
    directorio = tmp_path_factory.mktemp("estado_vivo")
    previo = os.environ.get("TG_DIGEST_STATE")
    os.environ["TG_DIGEST_STATE"] = str(directorio / "estado_digesto.json")
    # Lo mismo para el modo tormenta (2026-10-12): `_tormenta_activa` lee la
    # DB que `SENTINEL_DB` apunte. Sin esto, una corrida de la suite DURANTE
    # una tormenta real bajaría la cadencia de los tests a 15 min y
    # `test_un_proceso_nuevo_NO_repite_el_digesto_dentro_de_la_ventana`
    # fallaría por el estado del mundo, no por el código. Un path que no
    # existe => sin dato => sin modo tormenta (regla 7): la suite mide la
    # cadencia de calma salvo que el test la inyecte a propósito.
    previo_db = os.environ.get("SENTINEL_DB")
    os.environ["SENTINEL_DB"] = str(directorio / "no_existe.db")
    # La tarjeta-imagen y el enfriamiento de los avisos (2026-12-15): la suite
    # dejaba PNG «sin lectura» en `estado/tarjetas-digesto/` de producción.
    previos = {k: os.environ.get(k) for k in (
        "SENTINEL_TARJETA_DIR", "TG_IMMEDIATE_STATE", "TG_TARJETA_HORARIA")}
    os.environ["SENTINEL_TARJETA_DIR"] = str(directorio / "tarjetas")
    os.environ.pop("TG_TARJETA_HORARIA", None)
    # Rayos GOES GLM (2026-12-14): el runner baja un archivo de NOAA por
    # satélite en cada ciclo. Un test de runner no debe salir a la red (medido:
    # 242 s en test_runner_risk_with_empty_data). Los tests de GLM prueban el
    # módulo directamente, sin el runner.
    previo_glm = os.environ.get("SENTINEL_GLM_ENABLED")
    os.environ["SENTINEL_GLM_ENABLED"] = "0"
    try:
        yield
    finally:
        for k, v in previos.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        if previo_glm is None:
            os.environ.pop("SENTINEL_GLM_ENABLED", None)
        else:
            os.environ["SENTINEL_GLM_ENABLED"] = previo_glm
        if previo is None:
            os.environ.pop("TG_DIGEST_STATE", None)
        else:
            os.environ["TG_DIGEST_STATE"] = previo
        if previo_db is None:
            os.environ.pop("SENTINEL_DB", None)
        else:
            os.environ["SENTINEL_DB"] = previo_db


# ─── Guarda: la suite NO escribe en los modelos de producción (2026-12-14) ──
#
# El 2026-12-14 un destino fijado al importar en `train_onnx_from_db` hizo que
# los tests que redirigen `MODELS_DIR` escribieran en `models/` real: pisaron
# alfa1_spaceweather_rf.onnx y models_meta.json y dejaron 4 archivos en
# `_archive/` (restaurados byte a byte desde la copia de esa mañana). Esta
# guarda fotografía el árbol de modelos al empezar la sesión y, al terminar,
# falla con el nombre de cada archivo creado, borrado o cambiado.
def _foto_modelos(raiz):
    import hashlib
    foto = {}
    if not raiz.is_dir():
        return foto
    for p in sorted(raiz.rglob("*")):
        if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".py":
            foto[str(p.relative_to(raiz))] = hashlib.md5(p.read_bytes()).hexdigest()
    return foto


@pytest.fixture(autouse=True, scope="session")
def _modelos_de_produccion_intactos():
    from pathlib import Path
    raiz = Path(__file__).resolve().parent.parent / "models"
    antes = _foto_modelos(raiz)
    yield
    despues = _foto_modelos(raiz)
    cambios = sorted(
        [f"creado {k}" for k in despues.keys() - antes.keys()]
        + [f"borrado {k}" for k in antes.keys() - despues.keys()]
        + [f"cambiado {k}" for k in antes.keys() & despues.keys()
           if antes[k] != despues[k]])
    assert not cambios, ("la suite escribió en los modelos de producción: "
                         + "; ".join(cambios))
