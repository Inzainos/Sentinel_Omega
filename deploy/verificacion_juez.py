"""
Pasada agendada del Juez — cada 4 horas (rutinas_locales.sh, timer cada 15 min).

Confronta las predicciones vivas expiradas contra el catálogo USGS real
(verdad por fila: ventana de 72 h + nodos de la propia predicción) e
imprime el resumen real vs predicción.

2026-09-30: se llama cada 2 h (rutinas locales) pero SIN forzar —
el ritmo de 4 h lo decide verificar_juez solo (RITMO_HORAS en
pipeline/verificacion.py). Antes pasaba forzar=True y la verificación
corría cada 2 h, pisando el ritmo documentado.
"""

import logging
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

DB = str(RAIZ / "sentinel_omega" / "data" / "SENTINEL_OMEGA_PRO.db")


def main() -> None:
    from sentinel_omega.infrastructure.database.schema import conexion_de_lote
    from sentinel_omega.infrastructure.pipeline.verificacion import (
        verificar_juez,
    )
    # F1-2 P2 (2026-11-25): conexion de lote (busy_timeout 120 s + WAL +
    # synchronous=NORMAL) en vez de sqlite3.connect pelado (timeout 5 s,
    # sin PRAGMA). La verificacion es el otro escritor del lock de las 00:26.
    conn = conexion_de_lote(DB)
    resultado = verificar_juez(conn)
    if resultado.get("saltada"):
        print(f"Verificación pospuesta: {resultado.get('motivo', 'ritmo')}")
        return
    print(
        f"Juez verificó — resueltas: {resultado['resueltas']} "
        f"{resultado['conteo']} | acumulado viva: {resultado['viva']}"
    )


if __name__ == "__main__":
    main()
