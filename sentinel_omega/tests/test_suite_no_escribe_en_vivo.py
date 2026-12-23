"""La suite nunca escribe en la base de producción (2026-12-15)."""
import sqlite3
from pathlib import Path

import pytest

VIVA = Path(__file__).resolve().parents[1] / "data" / "SENTINEL_OMEGA_PRO.db"


@pytest.mark.parametrize("ruta", [str(VIVA), VIVA, f"file:{VIVA}?mode=rw",
                                  str(VIVA.parent / ".." / "data" / VIVA.name)])
def test_la_base_viva_es_de_solo_lectura(ruta):
    if not VIVA.exists():
        pytest.skip("sin base viva en esta máquina")
    conn = sqlite3.connect(ruta, uri=str(ruta).startswith("file:"))
    try:
        assert conn.execute("PRAGMA query_only").fetchone() is not None
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            conn.execute("CREATE TABLE prueba_no_debe_existir(x)")
    finally:
        conn.close()


def test_las_bases_temporales_siguen_siendo_escribibles(tmp_path):
    conn = sqlite3.connect(str(tmp_path / "t.db"))
    conn.execute("CREATE TABLE t(x)")
    conn.close()
