#!/usr/bin/env python3
"""Secuencia documental P-DOC-01 → H-CL-12, sin reemplazar trabajo nuevo.

Cada paso es anti-duplicado, atómico y deja manifiesto/respaldo externo. El CLI
es dry-run por defecto; `--apply` aplica en el repo indicado.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PDOC_PATCH = ROOT / "_trabajo" / "paquetes" / "P-DOC-01" / "PARCHE_P_DOC_01_CHANGELOG_2026-11-28.md"  # reubicado 2026-12-14
HCL12_DIR = ROOT / "_trabajo" / "paquetes" / "H-CL" / "12"  # reubicado 2026-12-14
ANCHOR_CHANGELOG = "## [Unreleased] - 2026-11-13"
ANCHOR_CLAUDE = "## Key formulas"
BACKUP_ROOT = Path("/home/deamon/backups/Sentinel_Omega/doc-sequence-2026-12")


class SecuenciaError(RuntimeError):
    pass


def conteo_lineas(texto: str) -> int:
    return len(texto.splitlines())


def md5_bytes(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


def md5_file(path: Path) -> str:
    return md5_bytes(path.read_bytes())


def seccion_pdoc01() -> str:
    texto = PDOC_PATCH.read_text(encoding="utf-8")
    inicio = texto.index("## [Unreleased] - 2026-11-28")
    fin = texto.index(ANCHOR_CHANGELOG, inicio)
    seccion = texto[inicio:fin]
    if "Auditoría total del pipeline" not in seccion:
        raise SecuenciaError("la sección P-DOC-01 no tiene su título esperado")
    return seccion


def _insert_text(actual: str, seccion: str, ancla: str, marcador: str) -> str:
    if marcador in actual:
        raise SecuenciaError(f"sección duplicada: {marcador}")
    if actual.count(ancla) != 1:
        raise SecuenciaError(f"ancla no única: {ancla}")
    if not seccion.endswith("\n"):
        raise SecuenciaError("la sección debe terminar con salto de línea")
    indice = actual.index(ancla)
    return actual[:indice] + seccion + actual[indice:]


def _atomic_write(path: Path, data: bytes) -> None:
    fd, temporal = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as archivo:
            archivo.write(data)
            archivo.flush()
            os.fsync(archivo.fileno())
        os.replace(temporal, path)
    finally:
        if os.path.exists(temporal):
            os.unlink(temporal)


def insertar_seccion(path: Path, seccion: str, ancla: str, marcador: str | None = None) -> dict:
    actual = path.read_text(encoding="utf-8")
    marcador = marcador or seccion.splitlines()[0]
    nuevo = _insert_text(actual, seccion, ancla, marcador)
    antes = md5_file(path)
    _atomic_write(path, nuevo.encode("utf-8"))
    return {
        "path": str(path),
        "before_md5": antes,
        "after_md5": md5_file(path),
        "before_lines": conteo_lineas(actual),
        "after_lines": conteo_lineas(nuevo),
        "added": conteo_lineas(nuevo) - conteo_lineas(actual),
    }


def _manifest(repo: Path, paso: str, resultados: list[dict], nuevos: list[Path]) -> Path:
    BACKUP_ROOT.mkdir(parents=True, exist_ok=True)
    manifest = BACKUP_ROOT / (
        f"{paso}-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}.json"
    )
    manifest.write_text(json.dumps({
        "repo": str(repo), "step": paso, "results": resultados,
        "new_files": [str(p) for p in nuevos],
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest


def _respaldo(path: Path, paso: str) -> Path:
    sello = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    destino = BACKUP_ROOT / f"{path.name}.{paso}.{sello}.bak"
    if destino.exists():
        raise SecuenciaError(f"respaldo ya existe: {destino}")
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_bytes(path.read_bytes())
    if md5_file(destino) != md5_file(path):
        raise SecuenciaError(f"respaldo no coincide: {destino}")
    return destino


def aplicar_pdoc01(repo: Path, changelog: Path) -> dict:
    repo = Path(repo)
    respaldo = _respaldo(changelog, "pdoc01")
    resultado = insertar_seccion(
        changelog, seccion_pdoc01(), ANCHOR_CHANGELOG,
        "Auditoría total del pipeline",
    )
    esperado = resultado["before_lines"] + conteo_lineas(seccion_pdoc01())
    if resultado["after_lines"] != esperado or resultado["added"] != conteo_lineas(seccion_pdoc01()):
        raise SecuenciaError("conteo posterior P-DOC-01 incorrecto")
    resultado["backup"] = str(respaldo)
    resultado["manifest"] = str(_manifest(repo, "pdoc01", [resultado], []))
    return resultado


def aplicar_hcl12(repo: Path, changelog: Path, claude: Path) -> dict:
    repo = Path(repo)
    respaldo_changelog = _respaldo(changelog, "hcl12")
    respaldo_claude = _respaldo(claude, "hcl12")
    resultados = [
        insertar_seccion(
            changelog,
            (HCL12_DIR / "h-cl-12-changelog-seccion.md").read_text(encoding="utf-8"),
            ANCHOR_CHANGELOG,
            "H06: saturación de las opciones A/B/C",
        ),
        insertar_seccion(
            claude,
            (HCL12_DIR / "h-cl-12-claude-seccion.md").read_text(encoding="utf-8"),
            ANCHOR_CLAUDE,
            "H06 — saturación de las opciones A/B/C",
        ),
    ]
    docs = repo / "docs"
    docs.mkdir(exist_ok=True)
    destino = docs / "ESTUDIO_SATURA_H06_2026-11-26.md"
    if destino.exists():
        raise SecuenciaError("el estudio H06 ya existe en docs/")
    origen = HCL12_DIR / "ESTUDIO_SATURA_H06_2026-11-26.md"
    destino.write_bytes(origen.read_bytes())
    if md5_file(destino) != md5_file(origen):
        raise SecuenciaError("el estudio copiado no coincide con el original")
    resultados[0]["backup"] = str(respaldo_changelog)
    resultados[1]["backup"] = str(respaldo_claude)
    resultado = {
        "changes": resultados,
        "estudio_md5": md5_file(destino),
    }
    resultado["manifest"] = str(_manifest(repo, "hcl12", resultados, [destino]))
    return resultado


def restaurar_archivos(archivos: list[tuple[Path, bytes]]) -> None:
    for path, contenido in archivos:
        _atomic_write(Path(path), contenido)


def restaurar_manifest(manifest_path: Path) -> None:
    data = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    for resultado in data["results"]:
        path = Path(resultado["path"])
        backup = Path(resultado["backup"])
        if not backup.exists():
            raise SecuenciaError(f"respaldo ausente: {backup}")
        _atomic_write(path, backup.read_bytes())
    for nombre in data["new_files"]:
        path = Path(nombre)
        if path.exists():
            path.unlink()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("step", choices=("pdoc01", "hcl12", "restore"))
    parser.add_argument("--repo", type=Path, default=ROOT)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--manifest", type=Path)
    args = parser.parse_args()
    if args.step == "restore":
        if not args.manifest:
            parser.error("restore requiere --manifest")
        restaurar_manifest(args.manifest)
        print(json.dumps({"restored": True, "manifest": str(args.manifest)}))
        return 0
    if not args.apply:
        parser.error("dry-run: revise la sección y vuelva con --apply")
    if args.step == "pdoc01":
        salida = aplicar_pdoc01(args.repo, args.repo / "CHANGELOG.md")
    else:
        salida = aplicar_hcl12(
            args.repo, args.repo / "CHANGELOG.md",
            args.repo / "sentinel_omega" / "CLAUDE.md",
        )
    print(json.dumps(salida, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
