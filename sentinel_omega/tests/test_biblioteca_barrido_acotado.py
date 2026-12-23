"""El barrido de la biblioteca cimática no carga la tabla entera (2026-12-17).

En producción, `fetchall()` de 379.951 filas más un dict por fila subían
663 MB y tardaban 8,7 s en cada ciclo, en una máquina de 7 GB. La selección
acotada tiene que devolver EXACTAMENTE lo mismo que el sort estable de antes,
empates incluidos: (similitud, n_eventos) descendente y, en empate, la fila
que salió primero.
"""
import random
import sqlite3

from sentinel_omega.core.firmas import biblioteca_cimatica as bc
from sentinel_omega.infrastructure.pipeline.entrenamiento import es_prioridad

CLASES = ["SISMO_M4", "SISMO_M5", "SISMO_M6", "SISMO_M7", "SISMO_M3_obs", "SISMO_M4_obs"]


def _referencia(filas, clave):
    """La versión de antes: lista completa + sort estable."""
    a = set(clave.split("|"))
    todos = []
    for k, clase, n, upd in filas:
        if k == clave:
            sim = 1.0
        else:
            b = set(k.split("|"))
            inter = len(a & b)
            if not inter:
                continue
            sim = round(inter / max(1, len(a | b)), 4)
        todos.append({"source": "tbl_cimatica_biblioteca", "clave": k,
                      "event_class": clase, "n_eventos": n,
                      "similarity": sim, "updated_at": upd})
    todos.sort(key=lambda x: (x["similarity"], x["n_eventos"]), reverse=True)
    prio = [e for e in todos if es_prioridad(e["event_class"])][:20]
    chico = [e for e in todos if not es_prioridad(e["event_class"])][:1]
    return prio + chico


def _biblioteca(filas):
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE tbl_cimatica_biblioteca (id INTEGER PRIMARY KEY, "
                 "clave_figura TEXT, event_class TEXT, n_eventos INTEGER, "
                 "figura_json TEXT, factores_json TEXT, updated_at TEXT)")
    conn.executemany("INSERT INTO tbl_cimatica_biblioteca (clave_figura, event_class, "
                     "n_eventos, updated_at) VALUES (?,?,?,?)", filas)
    return conn


def test_mismo_resultado_que_el_sort_completo_con_empates():
    rnd = random.Random(7)
    # Pocas claves distintas y n_eventos chicos: muchísimos empates exactos.
    def clave():
        return "|".join(f"k{i}:{rnd.randint(0, 2)}" for i in range(6))
    filas = [(clave(), rnd.choice(CLASES), rnd.randint(0, 3), f"2026-12-{i % 28 + 1:02d}")
             for i in range(3000)]
    conn = _biblioteca(filas)
    for _ in range(15):
        q = rnd.choice(filas)[0] if rnd.random() < 0.5 else clave()
        bc._CONSULTA_CACHE.clear()
        assert bc._scan_biblioteca(conn, q) == _referencia(filas, q)


def test_no_carga_la_tabla_entera():
    """Lee fila por fila: un cursor sin fetchall."""
    class Cursor:
        def __init__(self, filas):
            self.filas = filas

        def __iter__(self):
            return iter(self.filas)

        def fetchall(self):
            raise AssertionError("fetchall() de toda la biblioteca")

    filas = [("a:1|b:2", "SISMO_M6", 1, "x"), ("a:1|b:3", "SISMO_M3_obs", 1, "y")]
    real = _biblioteca(filas)

    class Conn:
        def execute(self, sql, *args):
            if "COUNT(*)" in sql:
                return real.execute(sql, *args)
            return Cursor(list(real.execute(sql, *args)))

    bc._CONSULTA_CACHE.clear()
    res = bc._scan_biblioteca(Conn(), "a:1|b:2")
    assert [r["event_class"] for r in res] == ["SISMO_M6", "SISMO_M3_obs"]
