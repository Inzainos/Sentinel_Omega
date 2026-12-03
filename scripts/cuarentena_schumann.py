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
    diario_cols = _columnas(conn, "tbl_schumann_diario")
    filtro_eventos = (
        "AND cuarentena_motivo IS NULL"
        if "cuarentena_motivo" in eventos_cols else ""
    )
    filtro_diario = (
        "AND cuarentena_motivo IS NULL"
        if "cuarentena_motivo" in diario_cols else ""
    )
    return {
        "eventos": conn.execute(
            "SELECT COUNT(*) FROM tbl_eventos_schumann "
            f"WHERE n_lecturas=0 {filtro_eventos}"
        ).fetchone()[0],
        "diario": conn.execute(
            "SELECT COUNT(*) FROM tbl_schumann_diario "
            "WHERE fecha='2025-11-08' AND fuente LIKE 'resonanceone%' "
            f"AND tomado_en >= '2026-11-07' {filtro_diario}"
        ).fetchone()[0],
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
        cur = conn.execute(
            "UPDATE tbl_schumann_diario "
            "SET cuarentena_motivo=?, cuarentena_en=? "
            "WHERE fecha='2025-11-08' AND fuente LIKE 'resonanceone%' "
            "AND tomado_en >= '2026-11-07' AND cuarentena_motivo IS NULL",
            (MOTIVO_DIARIO, instante),
        )
        salida["diario_actualizado"] = cur.rowcount

        # Las filas ResonanceOne antiguas conservan el valor calculado con
        # 0.07. No se reetiquetan como índice crudo ni como WPC medido.
        cur = conn.execute(
            "UPDATE tbl_schumann_diario "
            "SET escala='wpc_estimado_factor_0_07_no_calibrado' "
            "WHERE fuente LIKE 'resonanceone%' AND sesgo_aplicado=0.07 "
            "AND escala IS NULL"
        )
        salida["escalas_legacy_actualizadas"] += cur.rowcount
        cur = conn.execute(
            "UPDATE tbl_schumann_diario SET escala='wpc_tomsk_pct' "
            "WHERE fuente='tomsk_wpc_corte_diario' AND escala IS NULL"
        )
        salida["escalas_legacy_actualizadas"] += cur.rowcount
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
