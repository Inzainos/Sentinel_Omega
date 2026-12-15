"""Quita índices duplicados: los que son prefijo exacto de otro índice de la misma tabla.

No borra datos. Cada índice se quita solo si, en ESA base, otro índice completo
(no parcial) empieza por las mismas columnas; si no, se deja y se avisa.
Uso: python deploy/quitar_indices_duplicados.py RUTA_DB [--aplicar]
"""
from __future__ import annotations

import logging
import sqlite3
import sys

logger = logging.getLogger("indices_duplicados")

CANDIDATOS = ("idx_cimatica_clave", "idx_cimatica_bib_clave", "idx_juez_ts", "idx_juez_bot")


def _columnas(conn, indice):
    """(columna, desc, collation) de cada columna de la clave, en orden."""
    return [(f[2], f[3], f[4]) for f in conn.execute(f'PRAGMA index_xinfo("{indice}")') if f[5]]


def cubierto_por(conn, indice):
    """Nombre del índice que hace redundante a `indice`, o None."""
    fila = conn.execute("SELECT tbl_name FROM sqlite_master WHERE type='index' AND name=?",
                        (indice,)).fetchone()
    if fila is None:
        return None
    lista = {f[1]: f for f in conn.execute(f'PRAGMA index_list("{fila[0]}")')}
    if lista[indice][2] or lista[indice][4]:  # único o parcial: tiene función propia
        return None
    propias = _columnas(conn, indice)
    for nombre, f in lista.items():
        if nombre == indice or f[4] or nombre in CANDIDATOS:
            continue
        if _columnas(conn, nombre)[:len(propias)] == propias:
            return nombre
    return None


def quitar(conn, aplicar=False):
    """Devuelve {indice: el que lo cubre}. Con `aplicar`, además los borra."""
    cubiertos = {}
    for indice in CANDIDATOS:
        otro = cubierto_por(conn, indice)
        if otro is None:
            logger.info("%s: no existe o nadie lo cubre; no se toca", indice)
            continue
        cubiertos[indice] = otro
        logger.info("%s: cubierto por %s%s", indice, otro, " -> DROP" if aplicar else "")
    if aplicar and cubiertos:
        with conn:
            for indice in cubiertos:
                conn.execute(f'DROP INDEX "{indice}"')
    return cubiertos


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    db = sqlite3.connect(f"file:{sys.argv[1]}?mode=rw", uri=True, timeout=120)
    quitar(db, aplicar="--aplicar" in sys.argv[2:])
    db.close()
