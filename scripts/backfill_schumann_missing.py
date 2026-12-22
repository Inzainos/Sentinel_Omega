#!/usr/bin/env python3
"""
Backfill Schumann daily cut for missing days.

Acumula días faltantes en view_schumann_diario (actividad IS NULL o fuente='tomsk_fallido')
y los procesa cuando Tomsk vuelve a responder.

Uso:
  python scripts/backfill_schumann_missing.py --desde 2026-11-01 --hasta hoy

El script:
  1. Lee la lista de días faltantes.
  2. Guarda el acumulado en estado/missing_schumann_days.txt
  3. Con `--procesar`, solo intenta el corte de HOY. Nunca apunta el reloj a una
     fecha pasada: eso reetiquetaría la lectura viva como dato histórico.
  4. Los días anteriores permanecen pendientes hasta aportar un archivo real al
     importador dry-run; no se rellenan con ResonanceOne ni con el Tomsk actual.

Nota: el fetcher de Tomsk solo sirve imagen en vivo. Para recuperar histórico real
se requiere un archivo externo (p.ej. schumannresonance.today/archive). Este
script acumula los días y deja la cola lista para un backfill con fuente externa
cuando se integre.
"""

import argparse
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
import logging

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
log = logging.getLogger(__name__)

DB_PATH = Path(__file__).resolve().parents[1] / "sentinel_omega" / "data" / "SENTINEL_OMEGA_PRO.db"
ESTADO_DIR = Path(__file__).resolve().parents[1] / "estado"
MISSING_FILE = ESTADO_DIR / "missing_schumann_days.txt"

def get_missing_days(conn, start, end):
    cur = conn.execute(
        "SELECT fecha FROM view_schumann_diario WHERE fecha BETWEEN ? AND ? AND (actividad IS NULL OR fuente = 'tomsk_fallido') ORDER BY fecha",
        (start, end)
    )
    return [r[0] for r in cur.fetchall()]

def accumulate_missing(start, end):
    conn = sqlite3.connect(str(DB_PATH), timeout=30)
    missing = get_missing_days(conn, start, end)
    conn.close()

    ESTADO_DIR.mkdir(parents=True, exist_ok=True)
    with open(MISSING_FILE, "w") as f:
        for d in missing:
            f.write(d + "\n")
    log.info("Días faltantes acumulados: %d -> %s", len(missing), MISSING_FILE)
    if missing:
        log.info("Primeros: %s", missing[:5])
        log.info("Últimos: %s", missing[-5:])
    return missing

def try_backfill_one_day(day_str, ahora=None):
    """Solo procesa HOY: Tomsk/ResonanceOne no son fuentes históricas.

    La validación va antes de importar el fetcher o abrir la BD para que una
    fecha pasada no pueda terminar escribiendo la lectura viva como historia.
    """
    referencia = (
        datetime.now(timezone.utc) if ahora is None
        else datetime.fromtimestamp(ahora, timezone.utc)
    )
    fecha_viva = referencia.strftime("%Y-%m-%d")
    if day_str != fecha_viva:
        log.warning(
            "Backfill %s rechazado: la fuente viva solo puede escribir %s; "
            "use dry_run_importer.py con un archivo histórico verificable",
            day_str, fecha_viva,
        )
        return False

    from sentinel_omega.core.schumann_vivo import corte_diario
    conn = sqlite3.connect(str(DB_PATH), timeout=30)
    dt = datetime.strptime(day_str, "%Y-%m-%d").replace(
        tzinfo=timezone.utc, hour=12, minute=0, second=0,
    )
    try:
        res = corte_diario(conn, ahora=dt.timestamp())
        log.info("Corte actual %s -> %s", day_str, res.get("estado"))
        return res.get("estado") == "en_vivo"
    except Exception as e:
        log.warning("Corte actual %s falló: %s", day_str, e)
        return False
    finally:
        conn.close()

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--desde", required=True, help="YYYY-MM-DD")
    p.add_argument("--hasta", default=None, help="YYYY-MM-DD, por defecto hoy")
    p.add_argument("--procesar", action="store_true", help="Intenta procesar la cola acumulada")
    args = p.parse_args()

    start = args.desde
    end = args.hasta or datetime.now(timezone.utc).strftime("%Y-%m-%d")

    missing = accumulate_missing(start, end)

    if args.procesar:
        # Solo el corte de HOY puede usar la fuente viva. Las fechas pasadas
        # permanecen acumuladas para un archivo histórico verificable.
        hoy = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if hoy in missing:
            log.info("Procesando corte actual: %s", hoy)
            try_backfill_one_day(hoy)
        elif missing:
            log.warning(
                "Los %d pendientes son históricos: no se usa la lectura viva; "
                "aporte archivos a dry_run_importer.py", len(missing),
            )
        else:
            log.info("No hay días pendientes")

if __name__ == "__main__":
    main()
