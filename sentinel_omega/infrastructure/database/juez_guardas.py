"""La fase viva del Juez, protegida en la base (decisión del Capitán, 2026-12-22).

La vara de asertividad (`viva_real`) solo lee `fase='viva'`, y hasta hoy lo
«append-only» lo cumplía únicamente el código. Dos triggers lo vuelven regla de
la base:

- `trg_juez_viva_no_se_borra`: ninguna fila viva se borra. Los borrados
  legítimos (rebuild, entrenamiento en paralelo, backtest) filtran por fases de
  entrenamiento y no los tocan.
- `trg_juez_viva_no_se_resuelve_dos_veces`: una fila viva ya resuelta no
  cambia su `resultado`, `verdad` ni `severidad`.

Los tres UPDATE legítimos siguen permitidos:
- el Juez resuelve una fila PENDIENTE una sola vez;
- el ciclo suma `$.ciclos` en `detalles_json`;
- `topologia_cascada.marcar_auditoria_pre_fix` pasa la fase viva a `pre_*`.
"""
from __future__ import annotations

import sqlite3

TRIGGERS = {
    "trg_juez_viva_no_se_borra": """
CREATE TRIGGER IF NOT EXISTS trg_juez_viva_no_se_borra
BEFORE DELETE ON TBL_JUEZ_AUDITORIA
WHEN OLD.fase = 'viva'
BEGIN
    SELECT RAISE(ABORT, 'TBL_JUEZ_AUDITORIA: la fase viva es append-only, no se borra');
END""",
    "trg_juez_viva_no_se_resuelve_dos_veces": """
CREATE TRIGGER IF NOT EXISTS trg_juez_viva_no_se_resuelve_dos_veces
BEFORE UPDATE OF resultado, verdad, severidad ON TBL_JUEZ_AUDITORIA
WHEN OLD.fase = 'viva' AND OLD.resultado IS NOT 'PENDIENTE'
 AND (NEW.resultado IS NOT OLD.resultado OR NEW.verdad IS NOT OLD.verdad
      OR NEW.severidad IS NOT OLD.severidad)
BEGIN
    SELECT RAISE(ABORT, 'TBL_JUEZ_AUDITORIA: una fila viva resuelta no se vuelve a resolver');
END""",
}


def asegurar(conn: sqlite3.Connection) -> int:
    """Crea los triggers si la tabla del Juez existe. Devuelve cuántos hay.
    No hace commit."""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                        "AND name='TBL_JUEZ_AUDITORIA'").fetchone():
        return 0
    for ddl in TRIGGERS.values():
        conn.execute(ddl)
    return len(TRIGGERS)
