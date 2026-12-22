#!/usr/bin/env python3
"""Backfill de `fact_iers_lod_diario` desde el histórico del IERS.

Contexto: hasta el 2026-09-21 `tbl_astronomia_cinematica.lod_ms` tenía 0.0 en
todas sus filas (cero sintético). Desde el 2026-12-22 la astronomía está
normalizada: el LOD es UNA medición por día del IERS y vive en su propia tabla
(`fact_iers_lod_diario`, fecha → lod_ms); la vista
`view_astronomia_cinematica` lo une a cada hora por su fecha. Antes se copiaba
24 veces por día en la tabla horaria.

El LOD (exceso de duración del día sobre 86400 s) NO es derivable: se toma de
finals2000A.all (1973→hoy; las líneas de predicción traen LOD vacío y se
saltan). Un día sin medición no tiene fila: la vista lo deja NULL, nunca cero.
Un día ya guardado no se reescribe.

Uso:
    python scripts/db_backfill_lod.py --dry-run
    python scripts/db_backfill_lod.py [--db RUTA]
"""
import argparse
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

DB = Path(__file__).resolve().parents[1] / "sentinel_omega" / "data" / "SENTINEL_OMEGA_PRO.db"


def lod_por_dia(df) -> dict:
    return {
        d.strftime("%Y-%m-%d"): float(v)
        for d, v in zip(df["date"], df["lod_ms"])
        if v is not None and v == v            # descarta NaN
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--db", default=str(DB))
    args = ap.parse_args(argv)

    from sentinel_omega.infrastructure.api.geophysical import fetch_lod_series
    from sentinel_omega.infrastructure.database import astronomia

    df = fetch_lod_series(days=40000, historico=True)
    if df is None or not len(df):
        print("IERS no devolvió datos — abortado (no se inventa nada)", file=sys.stderr)
        return 1
    por_dia = lod_por_dia(df)
    print(f"IERS: {len(df):,} días  ({df['date'].min()} … {df['date'].max()})")
    print(f"días con LOD medido: {len(por_dia):,}")

    con = sqlite3.connect(args.db, timeout=60)
    con.execute("PRAGMA busy_timeout=60000")
    try:
        if args.dry_run:
            ya = set()
            if con.execute("SELECT 1 FROM sqlite_master WHERE name=?",
                           (astronomia.LOD,)).fetchone():
                ya = {r[0] for r in con.execute(f"SELECT fecha FROM {astronomia.LOD}")}
            nuevos = [d for d in por_dia if d not in ya]
            print(f"días ya guardados: {len(ya):,}  nuevos: {len(nuevos):,}")
            print("\n--dry-run: no se escribió nada")
            return 0
        astronomia.asegurar(con)
        n = astronomia.guardar_lod(con, por_dia)
        con.commit()
        total, mn, mx = con.execute(
            f"SELECT COUNT(*), ROUND(MIN(lod_ms),3), ROUND(MAX(lod_ms),3) "
            f"FROM {astronomia.LOD}").fetchone()
        sin = con.execute(
            f"SELECT COUNT(*) FROM {astronomia.VISTA} WHERE lod_ms IS NULL").fetchone()[0]
    finally:
        con.close()
    print(f"\ndías nuevos escritos: {n:,}   total en {astronomia.LOD}: {total:,}")
    print(f"rango lod_ms: {mn} … {mx} ms   horas de la vista sin LOD (NULL): {sin:,}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
