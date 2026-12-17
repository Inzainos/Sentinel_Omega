#!/usr/bin/env python3
"""Migra las tablas cimáticas al índice por `clave_h` (2026-12-17).

La clave de cada patrón mide ~911 caracteres y los índices únicos la copiaban
entera: 1.8 GB (patrones) + 1.0 GB (biblioteca) medidos. Este script:

1. exige que Sentinel esté detenido (no se reconstruye una tabla con otro escritor);
2. migra tbl_cimatica_patrones (reconstrucción) y tbl_cimatica_biblioteca
   (columna + índice), cada una en su transacción, con conteo verificado;
3. comprueba que cada fila tiene su clave_h correcta y que la búsqueda usa el índice;
4. con --vacuum, compacta la base para devolver el espacio al disco.

El respaldo verificado se hace ANTES, aparte. Idempotente: una base ya migrada
no se toca.

Uso: python deploy/migrar_cimatica_clave_h.py [--db RUTA] [--vacuum]
"""
import argparse
import logging
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

from sentinel_omega.core.firmas import biblioteca_cimatica, cimatica  # noqa: E402
from sentinel_omega.infrastructure.database.schema import ESPERA_CANDADO_S  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("migrar_clave_h")
DB = RAIZ / "sentinel_omega" / "data" / "SENTINEL_OMEGA_PRO.db"


def sentinel_activo() -> bool:
    r = subprocess.run(["systemctl", "--user", "is-active", "sentinel-omega.service"],
                       capture_output=True, text=True)
    return r.stdout.strip() == "active"


def verificar(conn: sqlite3.Connection) -> None:
    conn.create_function("clave_hash", 1, cimatica.clave_hash, deterministic=True)
    for tabla, col in (("tbl_cimatica_patrones", "clave"),
                       ("tbl_cimatica_biblioteca", "clave_figura")):
        malas = conn.execute(
            f"SELECT COUNT(*) FROM {tabla} WHERE {col} IS NOT NULL "
            f"AND (clave_h IS NULL OR clave_h <> clave_hash({col}))").fetchone()[0]
        if malas:
            raise RuntimeError(f"{tabla}: {malas} filas con clave_h mal")
        log.info("%s: clave_h correcta en todas las filas", tabla)
    plan = " ".join(r[3] for r in conn.execute(
        "EXPLAIN QUERY PLAN SELECT patron_id FROM tbl_cimatica_patrones "
        "WHERE clave_h = 1 AND ambito = 'nodo' AND id_nodo IS 3 AND clave = 'x'"))
    if "idx_cimatica_clave_h" not in plan:
        raise RuntimeError(f"la búsqueda no usa el índice: {plan}")
    log.info("búsqueda de patrones: %s", plan)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(DB))
    ap.add_argument("--vacuum", action="store_true")
    a = ap.parse_args()
    if Path(a.db).resolve() == DB.resolve() and sentinel_activo():
        log.error("sentinel-omega.service está activo: detenerlo antes de migrar")
        return 2
    conn = sqlite3.connect(a.db, timeout=ESPERA_CANDADO_S, isolation_level=None)
    t = time.time()
    n_p = cimatica.migrar_clave_h(conn)
    log.info("patrones: %d filas migradas (%.0f s)", n_p, time.time() - t)
    t = time.time()
    n_b = biblioteca_cimatica.migrar_clave_h(conn)
    log.info("biblioteca: %d filas migradas (%.0f s)", n_b, time.time() - t)
    verificar(conn)
    conn.execute("ANALYZE tbl_cimatica_patrones")
    conn.execute("ANALYZE tbl_cimatica_biblioteca")
    if a.vacuum:
        t = time.time()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        conn.execute("VACUUM")
        log.info("VACUUM listo (%.0f s)", time.time() - t)
    r = conn.execute("PRAGMA quick_check").fetchone()[0]
    log.info("quick_check: %s", r)
    conn.close()
    return 0 if r == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
