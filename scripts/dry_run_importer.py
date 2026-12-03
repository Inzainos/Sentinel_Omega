#!/usr/bin/env python3
"""Valida y muestra un archivo histórico de actividad Schumann, sin escribir en BD.

Este importador es SIEMPRE dry-run. Lee exclusivamente un archivo local: la URL se
conserva como procedencia y nunca se descarga. Así, una fecha pasada no puede
terminar alimentándose con el valor actual de Tomsk o ResonanceOne.

Contrato de entrada (JSON o CSV), una fila por fecha:
  fecha          YYYY-MM-DD, obligatorio.
  actividad      Número finito >= 0, obligatorio; nunca se inventa ni se recalibra.
  escala         Escala/unidad original, obligatoria (por ejemplo ``wpc_tomsk_pct``
                 o ``resonanceone_index``). Se conserva literalmente para no mezclar
                 ResonanceOne con WPC.
  actividad_raw  Número finito >= 0, opcional; si falta queda NULL.
  calidad        Texto opcional; si falta queda NULL.
  confianza      Número finito, opcional; si falta queda NULL. No se fuerza a 0-100.
  evidencia_sha256  SHA-256 de la evidencia original (p. ej. espectrograma),
                    separado del hash del JSON/CSV de importación.

JSON admite una fila, una lista de filas o ``{"registros": [...]}``. CSV usa esos
mismos nombres de columna. Cualquier columna desconocida se rechaza para evitar
descartes silenciosos. Este importador no acepta frecuencia: aquí se recupera
ACTIVIDAD, no se fabrica ni se reintroduce una frecuencia nominal.

Uso:
  python scripts/dry_run_importer.py \
    --archivo /ruta/schumann_2026-10-28.json \
    --sha256 SHA256_DEL_ARCHIVO \
    --url https://schumannresonance.today/archive/2026-10-28 \
    --fuente-timestamp 2026-10-28T23:59:59Z \
    --fecha 2026-10-28

La salida stdout es JSON auditable con hash real, URL, timestamp UTC, escala y
``fuente='archive'``. No existe opción para persistir: no abre ninguna BD.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import hmac
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

FUENTE = "archive"
CAMPOS_OBLIGATORIOS = ("fecha", "actividad", "escala")
CAMPOS_PERMITIDOS = frozenset(
    {"fecha", "actividad", "escala", "actividad_raw", "calidad", "confianza",
     "evidencia_sha256"}
)


class ArchivoInvalido(ValueError):
    """El archivo o su procedencia no cumplen el contrato de importación."""


def _sha256_archivo(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as archivo:
        for bloque in iter(lambda: archivo.read(1024 * 1024), b""):
            digest.update(bloque)
    return digest.hexdigest()


def _validar_hash(esperado: str) -> str:
    normalizado = esperado.strip().lower()
    if len(normalizado) != 64 or any(c not in "0123456789abcdef" for c in normalizado):
        raise ArchivoInvalido("--sha256 debe contener exactamente 64 caracteres hexadecimales")
    return normalizado


def _validar_url(url: str) -> str:
    partes = urlsplit(url)
    if partes.scheme not in {"http", "https"} or not partes.netloc:
        raise ArchivoInvalido("--url debe ser una URL HTTP(S) absoluta")
    if partes.username is not None or partes.password is not None:
        raise ArchivoInvalido("--url no debe contener credenciales")
    return url


def _timestamp_utc(valor: str) -> str:
    try:
        fecha_hora = datetime.fromisoformat(valor.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ArchivoInvalido("--fuente-timestamp debe usar ISO 8601") from exc
    if fecha_hora.tzinfo is None or fecha_hora.utcoffset() is None:
        raise ArchivoInvalido("--fuente-timestamp debe incluir zona horaria")
    return fecha_hora.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _fecha_iso(valor: Any, numero: int) -> str:
    if not isinstance(valor, str):
        raise ArchivoInvalido(f"registro {numero}: fecha debe ser texto YYYY-MM-DD")
    try:
        return datetime.strptime(valor, "%Y-%m-%d").date().isoformat()
    except ValueError as exc:
        raise ArchivoInvalido(f"registro {numero}: fecha inválida {valor!r}") from exc


def _numero(valor: Any, campo: str, numero: int, *, no_negativo: bool) -> float:
    if isinstance(valor, bool) or valor is None:
        raise ArchivoInvalido(f"registro {numero}: {campo} debe ser numérico, no booleano ni NULL")
    try:
        resultado = float(valor)
    except (TypeError, ValueError) as exc:
        raise ArchivoInvalido(f"registro {numero}: {campo} debe ser numérico") from exc
    if not math.isfinite(resultado):
        raise ArchivoInvalido(f"registro {numero}: {campo} debe ser finito")
    if no_negativo and resultado < 0:
        raise ArchivoInvalido(f"registro {numero}: {campo} no puede ser negativo")
    return resultado


def _opcional(row: dict[str, Any], campo: str) -> Any:
    valor = row.get(campo)
    return None if valor == "" else valor


def _normalizar(row: Any, numero: int) -> dict[str, Any]:
    if not isinstance(row, dict):
        raise ArchivoInvalido(f"registro {numero}: debe ser un objeto/fila")
    desconocidos = sorted(set(row) - CAMPOS_PERMITIDOS)
    if desconocidos:
        raise ArchivoInvalido(
            f"registro {numero}: campos no soportados: {', '.join(desconocidos)}"
        )
    faltantes = [campo for campo in CAMPOS_OBLIGATORIOS if _opcional(row, campo) is None]
    if faltantes:
        raise ArchivoInvalido(
            f"registro {numero}: faltan campos obligatorios: {', '.join(faltantes)}"
        )

    escala = row["escala"]
    if not isinstance(escala, str) or not escala.strip():
        raise ArchivoInvalido(f"registro {numero}: escala debe ser texto no vacío")
    calidad = _opcional(row, "calidad")
    if calidad is not None and not isinstance(calidad, str):
        raise ArchivoInvalido(f"registro {numero}: calidad debe ser texto o NULL")
    raw = _opcional(row, "actividad_raw")
    confianza = _opcional(row, "confianza")
    evidencia = _opcional(row, "evidencia_sha256")
    if evidencia is not None:
        try:
            evidencia = _validar_hash(str(evidencia))
        except ArchivoInvalido as exc:
            raise ArchivoInvalido(
                f"registro {numero}: evidencia_sha256 debe tener 64 caracteres hex"
            ) from exc

    return {
        "fecha": _fecha_iso(row["fecha"], numero),
        "actividad": _numero(row["actividad"], "actividad", numero, no_negativo=True),
        "actividad_raw": (
            None
            if raw is None
            else _numero(raw, "actividad_raw", numero, no_negativo=True)
        ),
        "frecuencia_hz": None,
        "escala": escala,
        "calidad": calidad,
        "evidencia_sha256": evidencia,
        "confianza": (
            None
            if confianza is None
            else _numero(confianza, "confianza", numero, no_negativo=False)
        ),
    }


def _leer_filas(path: Path) -> list[Any]:
    try:
        if path.suffix.lower() == ".csv":
            with path.open("r", encoding="utf-8-sig", newline="") as archivo:
                lector = csv.DictReader(archivo)
                if lector.fieldnames is None:
                    raise ArchivoInvalido("el CSV no tiene encabezado")
                if len(lector.fieldnames) != len(set(lector.fieldnames)):
                    raise ArchivoInvalido("el CSV tiene encabezados duplicados")
                filas = list(lector)
                if any(None in fila for fila in filas):
                    raise ArchivoInvalido("el CSV tiene valores sin encabezado")
                return filas

        with path.open("r", encoding="utf-8-sig") as archivo:
            contenido = json.load(archivo)
    except (OSError, UnicodeError, csv.Error, json.JSONDecodeError) as exc:
        raise ArchivoInvalido(f"no se pudo leer {path}: {exc}") from exc

    if isinstance(contenido, dict) and set(contenido) == {"registros"}:
        contenido = contenido["registros"]
    if isinstance(contenido, dict):
        return [contenido]
    if isinstance(contenido, list):
        return contenido
    raise ArchivoInvalido("el JSON debe ser una fila, una lista o {'registros': [...]}")


def inspeccionar(
    archivo: str | Path,
    sha256: str,
    url: str,
    fuente_timestamp: str,
    fecha: str | None = None,
) -> dict[str, Any]:
    """Valida archivo y procedencia; devuelve el lote normalizado sin persistirlo."""
    path = Path(archivo).expanduser()
    if not path.is_file():
        raise ArchivoInvalido(f"el archivo no existe o no es regular: {path}")

    hash_esperado = _validar_hash(sha256)
    url_validada = _validar_url(url)
    timestamp = _timestamp_utc(fuente_timestamp)
    fecha_filtro = _fecha_iso(fecha, 0) if fecha is not None else None

    try:
        hash_real = _sha256_archivo(path)
        filas = _leer_filas(path)
    except OSError as exc:
        raise ArchivoInvalido(f"no se pudo acceder a {path}: {exc}") from exc
    if not hmac.compare_digest(hash_real, hash_esperado):
        raise ArchivoInvalido(
            f"SHA-256 no coincide: esperado={hash_esperado}, real={hash_real}"
        )
    if not filas:
        raise ArchivoInvalido("el archivo no contiene registros")

    registros = [_normalizar(fila, numero) for numero, fila in enumerate(filas, start=1)]
    if fecha_filtro is not None:
        registros = [registro for registro in registros if registro["fecha"] == fecha_filtro]
        if not registros:
            raise ArchivoInvalido(f"el archivo no contiene la fecha solicitada {fecha_filtro}")

    fechas = [registro["fecha"] for registro in registros]
    if len(fechas) != len(set(fechas)):
        raise ArchivoInvalido("hay fechas duplicadas; no se permite sobrescritura silenciosa")

    for registro in registros:
        registro.update(
            {
                "fuente": FUENTE,
                "fuente_timestamp": timestamp,
                "archivo_url": url_validada,
                "archivo_sha256": hash_real,
            }
        )

    return {
        "dry_run": True,
        "escrituras_bd": 0,
        "fuente": FUENTE,
        "archivo": str(path.resolve()),
        "archivo_sha256": hash_real,
        "archivo_url": url_validada,
        "evidencia_sha256": (
            registros[0]["evidencia_sha256"] if len(registros) == 1 else None
        ),
        "fuente_timestamp": timestamp,
        "total_registros": len(registros),
        "registros": registros,
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Inspecciona actividad Schumann histórica; siempre dry-run, sin red ni BD."
    )
    parser.add_argument("--archivo", required=True, help="Archivo local JSON o CSV")
    parser.add_argument("--sha256", required=True, help="SHA-256 esperado del archivo completo")
    parser.add_argument("--url", required=True, help="URL pública de procedencia; no se descarga")
    parser.add_argument(
        "--fuente-timestamp",
        required=True,
        help="Timestamp ISO 8601 con zona horaria asociado a la fuente",
    )
    parser.add_argument("--fecha", help="Selecciona una fecha YYYY-MM-DD del archivo")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        resultado = inspeccionar(
            archivo=args.archivo,
            sha256=args.sha256,
            url=args.url,
            fuente_timestamp=args.fuente_timestamp,
            fecha=args.fecha,
        )
    except ArchivoInvalido as exc:
        parser.exit(2, f"error: {exc}\n")
    print(json.dumps(resultado, ensure_ascii=False, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
