#!/usr/bin/env python3
"""Backfill de `calc_luna_hora`: fase lunar, sicigia y distancia lunar por hora.

Contexto: hasta el 2026-09-20 `tbl_astronomia_cinematica` era un esqueleto de
fechas que sembraba el backcast (las columnas lunares, 100 % vacías). Desde el
2026-12-22 la astronomía está normalizada: la Luna es un CÁLCULO (PyEphem, un
hecho astronómico, no una estimación) y vive en `calc_luna_hora`; el LOD, que
es medición del IERS, va aparte (`scripts/db_backfill_lod.py`). El backcast ya
no siembra filas vacías.

Este script calcula la Luna para las horas del clima espacial
(`view_clima_espacial`) que todavía no la tienen — el mismo universo de horas
que antes sembraba el backcast — con `astronomia_extension.calcular_lunares`,
la misma función que extiende la tabla en vivo. No reescribe horas ya
calculadas.

Escala: `fase_lunar_pct` es phase_fraction 0-1 (0=nueva, 0.5=llena), la misma
del dato vivo en TBL_PRECURSORES_COSMICOS.fase_lunar.

Uso:
    python scripts/db_backfill_astronomia.py --dry-run   # muestra sin escribir
    python scripts/db_backfill_astronomia.py [--db RUTA]
"""
import argparse
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

DB = Path(__file__).resolve().parents[1] / "sentinel_omega" / "data" / "SENTINEL_OMEGA_PRO.db"


def horas_pendientes(con: sqlite3.Connection) -> list:
    from sentinel_omega.infrastructure.database import astronomia
    return [r[0] for r in con.execute(
        "SELECT c.timestamp_blk FROM view_clima_espacial c "
        f"WHERE NOT EXISTS (SELECT 1 FROM {astronomia.LUNA} l "
        "                   WHERE l.timestamp_blk = c.timestamp_blk) "
        "ORDER BY c.timestamp_blk")]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--db", default=str(DB))
    args = ap.parse_args(argv)

    try:
        import ephem  # noqa: F401
    except ImportError:
        print("ephem no está instalado: no se puede calcular sin inventar. Abortado.",
              file=sys.stderr)
        return 1

    from sentinel_omega.core.astronomia_extension import calcular_lunares
    from sentinel_omega.infrastructure.database import astronomia, clima_espacial

    con = sqlite3.connect(args.db, timeout=60)
    con.execute("PRAGMA busy_timeout=60000")
    try:
        if not args.dry_run:
            clima_espacial.asegurar(con)
            astronomia.asegurar(con)
            con.commit()
        faltan = (con.execute("SELECT 1 FROM sqlite_master WHERE name=?",
                              (astronomia.LUNA,)).fetchone() is None
                  or con.execute("SELECT 1 FROM sqlite_master WHERE name=?",
                                 ("view_clima_espacial",)).fetchone() is None)
        if faltan:
            print("faltan calc_luna_hora o view_clima_espacial (corre sin --dry-run "
                  "o un backcast primero)")
            return 0
        pendientes = horas_pendientes(con)
        print(f"horas del clima sin Luna: {len(pendientes):,}")
        if not pendientes:
            return 0
        lunares = calcular_lunares(pendientes)
        print(f"calculadas {len(lunares):,} horas")
        if lunares:
            m = lunares[len(lunares) // 2]
            print(f"  muestra: {m[3]} → fase={m[0]} sicigia={m[1]} dist={m[2]:,.0f} km")
            sic = sum(u[1] for u in lunares)
            print(f"  sicigias: {sic:,} ({sic / len(lunares) * 100:.1f}% — esperado ~13%)")
        if args.dry_run:
            print("\n--dry-run: no se escribió nada")
            return 0
        n = astronomia.guardar_luna(con, lunares)
        con.commit()
        total = con.execute(f"SELECT COUNT(*) FROM {astronomia.LUNA}").fetchone()[0]
    finally:
        con.close()
    print(f"\nescritas {n:,}. horas en {astronomia.LUNA}: {total:,}")
    print("lod_ms no se toca aquí (medición IERS: scripts/db_backfill_lod.py)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
