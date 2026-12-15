"""Solo se quita un índice si otro completo empieza por sus mismas columnas."""
import sqlite3

from deploy.quitar_indices_duplicados import quitar


def _base(*extra):
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE j(ts, bot, r)")
    c.execute("CREATE INDEX idx_juez_ts ON j(ts)")
    for sql in extra:
        c.execute(sql)
    return c


def _hay(c):
    return c.execute("SELECT COUNT(*) FROM sqlite_master WHERE name='idx_juez_ts'").fetchone()[0]


def test_quita_el_prefijo():
    c = _base("CREATE INDEX otro ON j(ts, bot)")
    assert quitar(c, aplicar=True) == {"idx_juez_ts": "otro"} and _hay(c) == 0


def test_sin_aplicar_no_borra():
    c = _base("CREATE INDEX otro ON j(ts, bot)")
    assert quitar(c) and _hay(c) == 1


def test_no_quita_si_nadie_lo_cubre():
    for sql in ("CREATE INDEX otro ON j(bot, ts)",
                "CREATE INDEX otro ON j(ts, bot) WHERE r=1",
                "CREATE INDEX otro ON j(ts DESC, bot)"):
        c = _base(sql)
        assert quitar(c, aplicar=True) == {} and _hay(c) == 1, sql
