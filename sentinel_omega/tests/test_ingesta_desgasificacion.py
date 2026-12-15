"""Ingesta volcánica NASA reutilizable por el barrido (hallazgo 2026-12-14).

Datos sintéticos de test (regla 2 no aplica a bases de test).
"""
import sqlite3
from pathlib import Path

import pandas as pd

from sentinel_omega.infrastructure.pipeline import backcast

DDL_FUENTE = (Path(backcast.__file__).parent / "schema_topologia_cascada.sql").read_text()


def _conn(tmp_path, con_fuente=True):
    c = sqlite3.connect(tmp_path / "v.db")
    c.executescript("""
    CREATE TABLE tbl_desgasificacion_raw (timestamp_blk TEXT NOT NULL, id_nodo INTEGER NOT NULL,
      volcan TEXT NOT NULL DEFAULT '', tipo_erupcion TEXT DEFAULT '', vei REAL, so2_kt REAL DEFAULT NULL,
      PRIMARY KEY (timestamp_blk, id_nodo, volcan));
    CREATE TABLE tbl_desgasificacion_conflictos (timestamp_blk TEXT NOT NULL, id_nodo INTEGER NOT NULL,
      volcan TEXT NOT NULL, observaciones_json TEXT NOT NULL, motivo TEXT NOT NULL,
      creada_at TEXT DEFAULT (datetime('now')), PRIMARY KEY (timestamp_blk, id_nodo, volcan));""")
    if con_fuente:
        c.executescript(DDL_FUENTE)
    return c


def _df(filas):
    df = pd.DataFrame(filas, columns=["volcano", "lat", "lon", "fecha", "type", "vei", "so2_kt"])
    df["fecha"] = pd.to_datetime(df["fecha"])
    return df


CATALOGO = [
    ("Sheveluch", 56.65, 161.36, "2026-09-25", "exp", 3.0, 3.0),
    ("Kilauea", 19.42, -155.29, "2026-11-06", "eff", 1.0, 20.0),
    ("Kilauea", 19.42, -155.29, "2026-11-06", "eff", 1.0, 43.0),  # conflicto
]


def test_inserta_raw_fuente_y_conflicto(tmp_path):
    c = _conn(tmp_path)
    st = backcast.ingerir_desgasificacion(c, _df(CATALOGO))
    assert st["nuevas"] == 2 and st["conflictos"] == 1
    assert c.execute("SELECT COUNT(*) FROM tbl_desgasificacion_raw").fetchone()[0] == 2
    fuente = c.execute("SELECT evento_id, fecha FROM tbl_eventos_volcanicos_fuente ORDER BY 1").fetchall()
    assert fuente == [("Kilauea_2026-11-06", "2026-11-06"), ("Sheveluch_2026-09-25", "2026-09-25")]
    # la primera medición no se pisa
    assert c.execute("SELECT so2_kt FROM tbl_desgasificacion_raw WHERE volcan='Kilauea'").fetchone()[0] == 20.0


def test_idempotente(tmp_path):
    c = _conn(tmp_path)
    backcast.ingerir_desgasificacion(c, _df(CATALOGO))
    st = backcast.ingerir_desgasificacion(c, _df(CATALOGO))
    assert st["nuevas"] == 0
    assert c.execute("SELECT COUNT(*) FROM tbl_eventos_volcanicos_fuente").fetchone()[0] == 2


def test_catalogo_vacio_no_escribe(tmp_path):
    c = _conn(tmp_path)
    st = backcast.ingerir_desgasificacion(c, pd.DataFrame())
    assert st["nuevas"] == 0
    assert c.execute("SELECT COUNT(*) FROM tbl_desgasificacion_raw").fetchone()[0] == 0


def test_sin_tabla_fuente_escribe_raw(tmp_path):
    c = _conn(tmp_path, con_fuente=False)
    st = backcast.ingerir_desgasificacion(c, _df(CATALOGO[:1]))
    assert st["nuevas"] == 1
