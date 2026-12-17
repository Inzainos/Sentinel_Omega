"""Toda conexión de escritura espera el candado como el resto del sistema.

2026-12-17: el reentrenamiento cimático abría la base con los 5 s por defecto
de sqlite3; el launcher volcó un WAL de 2,7 GB, tardó más y el reentrenamiento
murió con «database is locked» a los 4 minutos. Había cinco hermanos igual.
"""
import re
from pathlib import Path

import sentinel_omega

RAIZ = Path(sentinel_omega.__file__).parent
SIN_ESPERA = re.compile(r"\.connect\(\s*(?:str\(db_path\)|db_path)\s*\)")


def test_ninguna_conexion_a_la_base_usa_los_5_segundos_por_defecto():
    culpables = [f"{p.relative_to(RAIZ)}:{n}"
                 for d in ("core", "infrastructure", "models")
                 for p in (RAIZ / d).rglob("*.py")
                 for n, linea in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
                 if SIN_ESPERA.search(linea)]
    assert not culpables, f"sin timeout=ESPERA_CANDADO_S: {culpables}"
