"""Marca de «entrenamiento sin terminar», junto a la base que se entrena.

Caso medido (2026-12-14 23:06): Windows Update reinició el equipo con la Fase 1
al 99 %. Al arrancar, la unidad `enabled` levantó el launcher, que ciclaba y
despachaba por Telegram con `TBL_FIRMAS` a medias (sin Fase 1b, Fase 2, lags ni
discriminación: `exigible` NULL cuenta como exigible) durante dos horas.

La marca se escribe al EMPEZAR `entrenar()` y solo se borra si la corrida llega
al final. Un corte de luz, un SIGKILL o una excepción la dejan puesta, que es
justo lo que se quiere saber. Mientras exista, el ciclo vivo, la disciplina y el
barrido se niegan a correr (`launcher.run`, salida `SALIDA_MEMORIA_INCOMPLETA`).

Se quita sola al completar un entrenamiento nuevo. Si en vez de reentrenar se
restaura `TBL_FIRMAS` de un respaldo, se borra el archivo a mano.
"""
import functools
import json
import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

NOMBRE = "entrenamiento_incompleto.json"
# EX_TEMPFAIL. La unidad lleva RestartPreventExitStatus=75: queda `failed` y
# visible en vez de reintentar cada 10 s.
SALIDA_MEMORIA_INCOMPLETA = 75


def ruta_marca(db_path) -> Path:
    return Path(db_path).resolve().parent / NOMBRE


def entrenamiento_incompleto(db_path) -> Optional[dict]:
    """Datos de la marca, o None si no hay. Ilegible = incompleto igual."""
    ruta = ruta_marca(db_path)
    if not ruta.exists():
        return None
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
        if not isinstance(datos, dict):
            raise ValueError("no es un objeto")
    except (OSError, ValueError) as e:
        datos = {"ilegible": str(e)}
    datos["ruta"] = str(ruta)
    return datos


def marca_de_entrenamiento(f):
    """Decora `f(db_path, ...)`: marca al empezar, borra solo si termina."""
    @functools.wraps(f)
    def envuelta(db_path, *args, **kwargs):
        ruta = ruta_marca(db_path)
        tmp = ruta.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"inicio": datetime.now().astimezone().isoformat(),
                       "pid": os.getpid(), "db": str(db_path)}, fh)
            fh.flush()
            os.fsync(fh.fileno())      # tiene que sobrevivir a un corte de luz
        os.replace(tmp, ruta)
        resultado = f(db_path, *args, **kwargs)
        ruta.unlink(missing_ok=True)
        logger.info("Entrenamiento completo: marca retirada (%s)", ruta.name)
        return resultado
    return envuelta
