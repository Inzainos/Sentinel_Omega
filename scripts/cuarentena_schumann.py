#!/usr/bin/env python3
"""Marca datos Schumann inválidos sin borrar ni reescribir sus mediciones.

Por defecto es dry-run y abre SQLite en modo lectura. ``--apply`` migra el
esquema forward-only y marca, en una transacción:

* eventos sin ninguna lectura real en sus 24 h previas (``n_lecturas=0``);
* la fila diaria 2025-11-08 escrita el 2026-11-07 con una fuente viva;
* las escalas legacy, para distinguir WPC real del factor 0.07 no calibrado.

Uso:
  .venv/bin/python scripts/cuarentena_schumann.py --dry-run
  .venv/bin/python scripts/cuarentena_schumann.py --apply --db /ruta/copia.db
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from sentinel_omega.core.schumann_vivo import asegurar_diario, asegurar_eventos
from sentinel_omega.infrastructure.database import schumann_diario as sd

DB_DEFAULT = (
    Path(__file__).resolve().parents[1]
    / "sentinel_omega" / "data" / "SENTINEL_OMEGA_PRO.db"
)
MOTIVO_EVENTOS = "sin_lecturas_reales_en_24h"
MOTIVO_DIARIO = "fecha_2025_escrita_con_fuente_viva_2026"


def _columnas(conn: sqlite3.Connection, tabla: str) -> set[str]:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({tabla})")}


def _candidatos(conn: sqlite3.Connection) -> dict[str, int]:
    eventos_cols = _columnas(conn, "tbl_eventos_schumann")
    filtro_eventos = (
        "AND cuarentena_motivo IS NULL"
        if "cuarentena_motivo" in eventos_cols else ""
    )
    # Desde 2026-12-22 el diario está normalizado: la fila de ResonanceOne
    # vive en su tabla y la cuarentena es una anotación aparte. Sin migrar
    # (dry-run sobre una base vieja) se cuenta en la tabla vieja.
    if _columnas(conn, sd.R1):
        diario = conn.execute(
            f"SELECT COUNT(*) FROM {sd.R1} r WHERE r.fecha='2025-11-08' "
            "AND r.tomado_en >= '2026-11-07' AND NOT EXISTS (SELECT 1 FROM "
            f"{sd.R1_CUARENTENA} c WHERE c.id_resonanceone = r.id)"
        ).fetchone()[0]
    else:
        diario_cols = _columnas(conn, "tbl_schumann_diario")
        filtro_diario = (
            "AND cuarentena_motivo IS NULL"
            if "cuarentena_motivo" in diario_cols else ""
        )
        diario = conn.execute(
            "SELECT COUNT(*) FROM tbl_schumann_diario "
            "WHERE fecha='2025-11-08' AND fuente LIKE 'resonanceone%' "
            f"AND tomado_en >= '2026-11-07' {filtro_diario}"
        ).fetchone()[0]
    return {
        "eventos": conn.execute(
            "SELECT COUNT(*) FROM tbl_eventos_schumann "
            f"WHERE n_lecturas=0 {filtro_eventos}"
        ).fetchone()[0],
        "diario": diario,
    }


def cuarentenar(
    conn: sqlite3.Connection,
    *,
    aplicar: bool = False,
    ahora: datetime | None = None,
) -> dict[str, int | bool]:
    candidatos = _candidatos(conn)
    salida: dict[str, int | bool] = {
        "dry_run": not aplicar,
        "eventos_candidatos": candidatos["eventos"],
        "diario_candidatos": candidatos["diario"],
        "eventos_actualizados": 0,
        "diario_actualizado": 0,
        "escalas_legacy_actualizadas": 0,
        "eliminaciones": 0,
    }
    if not aplicar:
        return salida

    instante = (ahora or datetime.now(timezone.utc)).isoformat().replace(
        "+00:00", "Z"
    )
    asegurar_diario(conn)
    asegurar_eventos(conn)
    conn.execute("BEGIN IMMEDIATE")
    try:
        cur = conn.execute(
            "UPDATE tbl_eventos_schumann "
            "SET cuarentena_motivo=?, cuarentena_en=? "
            "WHERE n_lecturas=0 AND cuarentena_motivo IS NULL",
            (MOTIVO_EVENTOS, instante),
        )
        salida["eventos_actualizados"] = cur.rowcount
        # La cuarentena es una anotación de la medición de ResonanceOne
        # (tabla hija); la medición no se toca.
        salida["diario_actualizado"] = conn.execute(
            f"INSERT OR IGNORE INTO {sd.R1_CUARENTENA} (id_resonanceone, motivo, en) "
            f"SELECT id, ?, ? FROM {sd.R1} WHERE fecha='2025-11-08' "
            "AND tomado_en >= '2026-11-07'",
            (MOTIVO_DIARIO, instante),
        ).rowcount
        # Las escalas ya no se etiquetan aquí: Tomsk la toma de
        # `dim_fuentes_api` y la de ResonanceOne la fija la migración (sesgo
        # 0.07 = calibración vieja). Se conserva la clave del informe.
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return salida


def main() -> int:
    parser = argparse.ArgumentParser()
    grupo = parser.add_mutually_exclusive_group()
    grupo.add_argument("--dry-run", action="store_true", default=True)
    grupo.add_argument("--apply", action="store_true")
    parser.add_argument("--db", type=Path, default=DB_DEFAULT)
    args = parser.parse_args()

    if args.apply:
        conn = sqlite3.connect(args.db, timeout=30)
    else:
        conn = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    try:
        salida = cuarentenar(
            conn,
            aplicar=args.apply,
        )
        print(json.dumps(salida, ensure_ascii=False, indent=2))
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
