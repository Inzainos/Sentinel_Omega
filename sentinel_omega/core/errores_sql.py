"""Distinguir «esa tabla todavía no existe» de «la base falló».

`sqlite3.OperationalError` cubre las dos cosas: un esquema anterior (benigno:
el rasgo no se añade, el peso vale el de siempre) y una base bloqueada o un
disco con error. Atraparlas juntas convertía un fallo real en un valor normal:
pesos en 1.0 para todos, firmas sin rasgos, o el aprendizaje diario empezando
desde el principio de la historia, sin una línea en el log (2026-12-15).
"""

import sqlite3

_ESQUEMA_AUSENTE = ("no such table", "no such column")


def falta_esquema(exc: BaseException) -> bool:
    """True solo si el error dice que la tabla o la columna no existe."""
    if not isinstance(exc, sqlite3.OperationalError):
        return False
    texto = str(exc).lower()
    return any(m in texto for m in _ESQUEMA_AUSENTE)
