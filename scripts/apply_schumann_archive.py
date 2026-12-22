#!/usr/bin/env python3
"""Aplica un archivo Schumann previamente validado, sin pisar mediciones.

Dry-run por defecto. Reutiliza `dry_run_importer.inspeccionar`, exige una sola
fecha y solo actualiza un hueco `sin_dato_historico`/`tomsk_fallido`.
"""
from __future__ import annotations

import argparse
import json
import math
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from dry_run_importer import inspeccionar  # noqa: E402

from sentinel_omega.core.schumann_vivo import (  # noqa: E402
    asegurar_diario, normalizar_fuente_timestamp,
)
from sentinel_omega.infrastructure.database import schumann_diario as sd  # noqa: E402

DB_DEFAULT = (
    Path(__file__).resolve().parents[1]
    / "sentinel_omega" / "data" / "SENTINEL_OMEGA_PRO.db"
)
GAPS = {"sin_dato_historico", "tomsk_fallido"}
ESCALAS = {"wpc_tomsk_pct", "resonanceone_index"}


class ImportacionRechazada(ValueError):
    pass


def _validar(registro: dict, fecha: str | None) -> None:
    if not isinstance(registro, dict):
        raise ImportacionRechazada("se requiere un único registro objeto")
    if fecha is not None and registro.get("fecha") != fecha:
        raise ImportacionRechazada("el registro no coincide con la fecha exacta solicitada")
    if registro.get("fuente") != "archive":
        raise ImportacionRechazada("fuente debe ser archive")
    if registro.get("escala") not in ESCALAS:
        raise ImportacionRechazada("escala no admitida")
    if registro.get("frecuencia_hz") is not None:
        raise ImportacionRechazada("frecuencia_hz debe permanecer NULL")
    actividad = registro.get("actividad")
    if isinstance(actividad, bool):
        raise ImportacionRechazada("actividad debe ser numérica")
    try:
        actividad = float(actividad)
    except (TypeError, ValueError) as exc:
        raise ImportacionRechazada("actividad debe ser numérica") from exc
    if not math.isfinite(actividad) or actividad < 0:
        raise ImportacionRechazada("actividad debe ser finita y no negativa")
    for campo in ("archivo_sha256", "evidencia_sha256"):
        valor = str(registro.get(campo, "")).lower()
        if len(valor) != 64 or any(c not in "0123456789abcdef" for c in valor):
            raise ImportacionRechazada(f"{campo} inválido")
        registro[campo] = valor
    if not str(registro.get("archivo_url", "")).startswith(("https://", "http://")):
        raise ImportacionRechazada("archivo_url debe ser HTTP(S)")
    normalizar_fuente_timestamp(registro.get("fuente_timestamp"))


def _estado_dia(conn: sqlite3.Connection, fecha: str):
    """(actividad, fuente, cuarentena_motivo) del día en la vista normalizada;
    en una base sin migrar (dry-run de solo lectura), de la tabla vieja."""
    tablas = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type IN ('table','view')")}
    origen = sd.VISTA if sd.VISTA in tablas else (
        "tbl_schumann_diario" if "tbl_schumann_diario" in tablas else None)
    if origen is None:
        return None
    cols = {r[1] for r in conn.execute(f"PRAGMA table_info({origen})")}
    cuar = "cuarentena_motivo" if "cuarentena_motivo" in cols else "NULL"
    return conn.execute(
        f"SELECT actividad, fuente, {cuar} FROM {origen} WHERE fecha=?", (fecha,)
    ).fetchone()


def aplicar_registro(
    conn: sqlite3.Connection,
    registro: dict,
    *,
    aplicar: bool = False,
    fecha: str | None = None,
    ahora: datetime | None = None,
) -> dict:
    _validar(registro, fecha)
    fecha_registro = registro["fecha"]
    existente = _estado_dia(conn, fecha_registro)
    if existente and existente[0] is not None:
        raise ImportacionRechazada("hay una medición existente; no se sobrescribe")
    if existente and existente[1] not in GAPS:
        raise ImportacionRechazada(f"la fila existente no es un hueco admitido: {existente[1]}")
    if existente and existente[2] is not None:
        raise ImportacionRechazada("la fila está cuarentenada y no se reabre por importación")
    salida = {
        "dry_run": not aplicar,
        "fecha": fecha_registro,
        "actividad": float(registro["actividad"]),
        "escala": registro["escala"],
        "estado_previo": None if not existente else existente[1],
        "escrituras_bd": 0,
    }
    if not aplicar:
        return salida

    asegurar_diario(conn)
    instante = ahora or datetime.now(timezone.utc)
    # El atraso ya no se guarda: la vista lo calcula de tomado_en.
    fuente_timestamp, _ = normalizar_fuente_timestamp(registro["fuente_timestamp"])
    anidada = conn.in_transaction
    if anidada:
        conn.execute("SAVEPOINT schumann_archive")
    else:
        conn.execute("BEGIN IMMEDIATE")
    try:
        actual = _estado_dia(conn, fecha_registro)
        if actual and actual[0] is not None:
            raise ImportacionRechazada("medición existente apareció durante la transacción")
        if actual and (actual[1] not in GAPS or actual[2] is not None):
            raise ImportacionRechazada("el estado del hueco cambió durante la transacción")
        # Normalizado (2026-12-22): el archivo es una medición de la API de
        # su escala, con su procedencia en la tabla hija. El hueco (intento
        # fallido) no se reescribe: queda en la bitácora de intentos y la
        # vista muestra la medición encima.
        procedencia = {
            "archivo_url": registro["archivo_url"],
            "archivo_sha256": registro["archivo_sha256"],
            "evidencia_sha256": registro["evidencia_sha256"],
        }
        if registro["escala"] == "wpc_tomsk_pct":
            nuevo = sd.guardar_tomsk(
                conn, fecha_registro, "archivo", float(registro["actividad"]),
                fuente_timestamp=fuente_timestamp,
                archivo={**procedencia, "actividad_raw": registro.get("actividad_raw"),
                         "calidad": registro.get("calidad"),
                         "confianza": registro.get("confianza")})
        else:
            nuevo = sd.guardar_resonanceone(
                conn, fecha_registro, "archivo", float(registro["actividad"]),
                registro["escala"], actividad_raw=registro.get("actividad_raw"),
                calidad=registro.get("calidad"), confianza=registro.get("confianza"),
                fuente_timestamp=fuente_timestamp, archivo=procedencia)
        if nuevo is None:
            raise ImportacionRechazada("la escritura condicionada no afectó exactamente una fila")
        conn.execute(
            f"UPDATE {sd.TOMSK if registro['escala'] == 'wpc_tomsk_pct' else sd.R1} "
            "SET tomado_en=? WHERE id=?",
            (instante.strftime("%Y-%m-%d %H:%M:%S"), nuevo))

        if anidada:
            conn.execute("RELEASE SAVEPOINT schumann_archive")
        else:
            conn.commit()
    except Exception:
        if anidada:
            conn.execute("ROLLBACK TO SAVEPOINT schumann_archive")
            conn.execute("RELEASE SAVEPOINT schumann_archive")
        else:
            conn.rollback()
        raise
    salida["escrituras_bd"] = 1
    return salida


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--archivo", required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--url", required=True)
    parser.add_argument("--fuente-timestamp", required=True)
    parser.add_argument("--fecha", required=True)
    parser.add_argument("--db", type=Path, default=DB_DEFAULT)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    lote = inspeccionar(
        args.archivo, args.sha256, args.url, args.fuente_timestamp, args.fecha,
    )
    if lote["total_registros"] != 1:
        raise ImportacionRechazada("la importación exige exactamente un registro")
    conn = (
        sqlite3.connect(args.db, timeout=30) if args.apply
        else sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    )
    try:
        salida = aplicar_registro(
            conn, lote["registros"][0], aplicar=args.apply, fecha=args.fecha,
        )
        salida["archivo_sha256"] = lote["archivo_sha256"]
        salida["evidencia_sha256"] = lote["evidencia_sha256"]
        print(json.dumps(salida, ensure_ascii=False, indent=2))
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
