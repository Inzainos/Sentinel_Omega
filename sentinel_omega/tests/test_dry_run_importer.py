"""Contrato del importador histórico Schumann: evidencia local, nunca red ni BD."""

from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

MODULE_PATH = Path(__file__).resolve().parents[2] / "scripts" / "dry_run_importer.py"
SPEC = importlib.util.spec_from_file_location("dry_run_importer", MODULE_PATH)
assert SPEC is not None and SPEC.loader is not None
importer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(importer)

URL = "https://schumannresonance.today/archive/2026-10-28"
TIMESTAMP = "2026-10-29T01:00:00+01:00"


def _archivo_json(tmp_path: Path, contenido) -> tuple[Path, str]:
    path = tmp_path / "schumann.json"
    payload = json.dumps(contenido).encode("utf-8")
    path.write_bytes(payload)
    return path, hashlib.sha256(payload).hexdigest()


def _argumentos(path: Path, digest: str, fecha: str | None = None) -> list[str]:
    args = [
        "--archivo", str(path),
        "--sha256", digest,
        "--url", URL,
        "--fuente-timestamp", TIMESTAMP,
    ]
    if fecha is not None:
        args.extend(["--fecha", fecha])
    return args


def test_dry_run_json_conserva_evidencia_y_escala(tmp_path, capsys):
    path, digest = _archivo_json(tmp_path, {
        "fecha": "2026-10-28",
        "actividad": 2.68,
        "actividad_raw": 2.68,
        "escala": "wpc_tomsk_pct",
        "calidad": "archive",
    })

    assert importer.main(_argumentos(path, digest)) == 0
    salida = json.loads(capsys.readouterr().out)
    assert salida["dry_run"] is True
    assert salida["escrituras_bd"] == 0
    assert salida["fuente"] == "archive"
    assert salida["archivo_sha256"] == digest
    assert salida["archivo_url"] == URL
    assert salida["fuente_timestamp"] == "2026-10-29T00:00:00Z"
    registro = salida["registros"][0]
    assert registro["actividad"] == 2.68
    assert registro["escala"] == "wpc_tomsk_pct"
    assert registro["frecuencia_hz"] is None
    assert registro["fuente"] == "archive"
    assert registro["archivo_url"] == URL


def test_csv_filtra_solo_la_fecha_pedida_y_no_convierte_escalas(tmp_path, capsys):
    path = tmp_path / "schumann.csv"
    payload = (
        "fecha,actividad,escala\n"
        "2026-10-27,2.1,wpc_tomsk_pct\n"
        "2026-10-28,39,resonanceone_index\n"
    ).encode("utf-8")
    path.write_bytes(payload)
    digest = hashlib.sha256(payload).hexdigest()

    assert importer.main(_argumentos(path, digest, "2026-10-28")) == 0
    salida = json.loads(capsys.readouterr().out)
    assert salida["total_registros"] == 1
    assert salida["registros"][0]["actividad"] == 39.0
    assert salida["registros"][0]["escala"] == "resonanceone_index"
    assert salida["registros"][0]["actividad_raw"] is None


def test_hash_incorrecto_aborta_sin_salida_json(tmp_path, capsys):
    path, _ = _archivo_json(tmp_path, {
        "fecha": "2026-10-28", "actividad": 2.68, "escala": "wpc_tomsk_pct"
    })
    with pytest.raises(SystemExit) as error:
        importer.main(_argumentos(path, "0" * 64))
    assert error.value.code == 2
    capturado = capsys.readouterr()
    assert capturado.out == ""
    assert "SHA-256 no coincide" in capturado.err


def test_dato_faltante_no_se_convierte_en_cero(tmp_path):
    path, digest = _archivo_json(tmp_path, {
        "fecha": "2026-10-28", "actividad": None, "escala": "wpc_tomsk_pct"
    })
    with pytest.raises(importer.ArchivoInvalido, match="actividad"):
        importer.inspeccionar(path, digest, URL, TIMESTAMP)


def test_no_se_descarta_frecuencia_ni_otro_campo_en_silencio(tmp_path):
    path, digest = _archivo_json(tmp_path, {
        "fecha": "2026-10-28",
        "actividad": 2.68,
        "escala": "wpc_tomsk_pct",
        "frecuencia_hz": 7.83,
    })
    with pytest.raises(importer.ArchivoInvalido, match="frecuencia_hz"):
        importer.inspeccionar(path, digest, URL, TIMESTAMP)


def test_evidencia_sha256_queda_separada_del_hash_del_archivo(tmp_path):
    fila = {
        "fecha": "2026-10-28", "actividad": 2.08,
        "escala": "wpc_tomsk_pct", "evidencia_sha256": "ab" * 32,
    }
    path, digest = _archivo_json(tmp_path, fila)
    salida = importer.inspeccionar(path, digest, URL, TIMESTAMP)
    registro = salida["registros"][0]
    assert registro["archivo_sha256"] == digest
    assert registro["evidencia_sha256"] == "ab" * 32
    assert salida["evidencia_sha256"] == "ab" * 32


def test_evidencia_sha256_invalida_aborta(tmp_path):
    fila = {
        "fecha": "2026-10-28", "actividad": 2.08,
        "escala": "wpc_tomsk_pct", "evidencia_sha256": "no-es-hash",
    }
    path, digest = _archivo_json(tmp_path, fila)
    with pytest.raises(importer.ArchivoInvalido, match="evidencia_sha256"):
        importer.inspeccionar(path, digest, URL, TIMESTAMP)


def test_fecha_duplicada_aborta_en_lugar_de_sobrescribir(tmp_path):
    fila = {"fecha": "2026-10-28", "actividad": 2.68, "escala": "wpc_tomsk_pct"}
    path, digest = _archivo_json(tmp_path, [fila, fila])
    with pytest.raises(importer.ArchivoInvalido, match="duplicadas"):
        importer.inspeccionar(path, digest, URL, TIMESTAMP)


@pytest.mark.parametrize(
    ("payload", "mensaje"),
    [
        (
            b"fecha,actividad,actividad,escala\n2026-10-28,2.68,2.68,wpc_tomsk_pct\n",
            "encabezados duplicados",
        ),
        (
            b"fecha,actividad,escala\n2026-10-28,2.68,wpc_tomsk_pct,sin_nombre\n",
            "valores sin encabezado",
        ),
    ],
)
def test_csv_no_descarta_columnas_en_silencio(tmp_path, payload, mensaje):
    path = tmp_path / "schumann.csv"
    path.write_bytes(payload)
    digest = hashlib.sha256(payload).hexdigest()
    with pytest.raises(importer.ArchivoInvalido, match=mensaje):
        importer.inspeccionar(path, digest, URL, TIMESTAMP)


@pytest.mark.parametrize(
    ("url", "timestamp", "mensaje"),
    [
        ("file:///tmp/schumann.json", TIMESTAMP, "HTTP"),
        (URL, "2026-10-29T00:00:00", "zona horaria"),
    ],
)
def test_procedencia_invalida_aborta(tmp_path, url, timestamp, mensaje):
    path, digest = _archivo_json(tmp_path, {
        "fecha": "2026-10-28", "actividad": 2.68, "escala": "wpc_tomsk_pct"
    })
    with pytest.raises(importer.ArchivoInvalido, match=mensaje):
        importer.inspeccionar(path, digest, url, timestamp)
