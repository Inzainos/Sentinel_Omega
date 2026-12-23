"""El Dash (8128) abre la base en solo lectura (2026-12-22).

Es la superficie más expuesta del tablero (escucha en 0.0.0.0, con login) y no
escribe nada: `get_conn` abría la base en lectura y escritura. Las consultas que
arman SQL con nombres validan contra listas blancas (`DATA_LAKE_TABLES`), pero
una conexión de solo lectura es la segunda barrera: si algún día una consulta
dejara pasar texto del navegador, la base no se podría modificar.

`app.py` importa Dash al cargar y el venv del repo no lo tiene; por eso la
prueba toma `get_conn` del código fuente y la ejecuta sobre una base temporal.
"""
import ast
import sqlite3
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1] / "infrastructure" / "dashboard" / "dash" / "app.py"


def _get_conn_con(db_path):
    arbol = ast.parse(APP.read_text(encoding="utf-8"))
    fn = next(n for n in arbol.body if isinstance(n, ast.FunctionDef) and n.name == "get_conn")
    espacio = {"sqlite3": sqlite3, "DB_PATH": Path(db_path)}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), str(APP), "exec"), espacio)
    return espacio["get_conn"]


def test_el_dash_lee_pero_no_puede_escribir(tmp_path):
    db = tmp_path / "prod.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE t (x INTEGER)")
    c.execute("INSERT INTO t VALUES (1)")
    c.commit()
    c.close()
    conn = _get_conn_con(db)()
    assert conn.execute("SELECT x FROM t").fetchone() == (1,)
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        conn.execute("INSERT INTO t VALUES (2)")
    conn.close()


def test_sin_base_no_la_crea(tmp_path):
    db = tmp_path / "no_existe.db"
    assert _get_conn_con(db)() is None
    assert not db.exists()
