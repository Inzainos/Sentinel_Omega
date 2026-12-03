"""La secuencia P-DOC-01/H-CL-12 conserva el trabajo posterior al PASA."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "doc_sequence_2026_12", ROOT / "scripts" / "doc_sequence_2026_12.py"
)
secuencia = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(secuencia)


def test_pdoc01_es_insercion_no_reemplazo(tmp_path):
    destino = tmp_path / "CHANGELOG.md"
    destino.write_text(
        "# Changelog — Sentinel Omega\n\n"
        "## [Unreleased] - 2026-12-02 — Trabajo posterior\n\n"
        "contenido nuevo que debe conservarse\n\n"
        "## [Unreleased] - 2026-11-13 — Auditoría doc↔código\n\nhistoria\n",
        encoding="utf-8",
    )
    sec = secuencia.seccion_pdoc01()
    resultado = secuencia.insertar_seccion(
        destino, sec, "## [Unreleased] - 2026-11-13"
    )
    assert resultado["added"] == secuencia.conteo_lineas(sec)
    texto = destino.read_text(encoding="utf-8")
    assert "contenido nuevo que debe conservarse" in texto
    assert texto.count("## [Unreleased] - 2026-11-28 — Auditoría total del pipeline") == 1
    assert "contenido nuevo que debe conservarse" in texto.split(
        "Auditoría total del pipeline", 1
    )[0]


def test_secuencia_es_determinista_y_restaura(tmp_path):
    changelog = tmp_path / "CHANGELOG.md"
    claude = tmp_path / "CLAUDE.md"
    changelog.write_text(
        "# Changelog — Sentinel Omega\n\n"
        "## [Unreleased] - 2026-11-13 — Auditoría doc↔código\n\nhistoria\n",
        encoding="utf-8",
    )
    claude.write_text("# Sentinel Omega\n\n## Key formulas\n\n- dato\n", encoding="utf-8")
    antes = changelog.read_bytes(), claude.read_bytes()
    secuencia.aplicar_pdoc01(changelog.parent, changelog)
    secuencia.aplicar_hcl12(changelog.parent, changelog, claude)
    assert changelog.read_text(encoding="utf-8").count("H06: saturación") == 1
    assert claude.read_text(encoding="utf-8").count("H06 — saturación") == 1
    with pytest.raises(secuencia.SecuenciaError, match="duplicada"):
        secuencia.aplicar_pdoc01(changelog.parent, changelog)
    secuencia.restaurar_archivos([(changelog, antes[0]), (claude, antes[1])])
    assert changelog.read_bytes() == antes[0]
    assert claude.read_bytes() == antes[1]
