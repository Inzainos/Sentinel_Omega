"""Qué es la memoria APRENDIDA, cómo se vacía y cómo se exige vacía.

Regla del Capitán (2026-12-15): un entrenamiento completo borra los pesos y los
patrones que encontraron los modelos. Caso medido: A2 y A5 (2026-12-14/15)
entraron por `launcher --entrenar`, que no vaciaba nada. Los pesos siguieron
sumando (padre 216,128 -> 450,081 aciertos), 14,504 de los 21,511 patrones
consistentes eran de la corrida anterior y el Juez juntó cinco corridas.

Nunca se vacía: el backcast crudo ni las predicciones en vivo del Juez. Éstas
son fase 'viva' y también las apartadas como 'pre_*'. Por eso el Juez se borra
por lista de fases DE ENTRENAMIENTO y no por `fase != 'viva'`, que se llevaba
6,352 predicciones reales.
"""
import functools
import logging
import sqlite3
from typing import Dict

logger = logging.getLogger(__name__)

FASES_DE_ENTRENAMIENTO = ("reconocimiento", "backtest", "trasfondo", "observacion")
_DONDE_JUEZ = "WHERE fase IN ({})".format(
    ", ".join(f"'{f}'" for f in FASES_DE_ENTRENAMIENTO))

# (tabla, condición). Todo esto lo vuelve a formar el rebuild.
MEMORIA = (
    ("TBL_FIRMAS", ""),
    ("tbl_firma_eventos", ""),
    ("tbl_firmas_menores", ""),
    ("tbl_firma_racha_viva", ""),        # apunta a firma_id que ya no existen
    ("tbl_bandas_dominio", ""),
    ("tbl_umbral_quorum", ""),
    ("TBL_PESOS_BOTS", ""),
    ("TBL_JUEZ_AUDITORIA", _DONDE_JUEZ),
    ("tbl_correlaciones_padre", ""),
    ("tbl_correlaciones_omega", ""),
    ("tbl_orden_precursores", ""),
    ("tbl_orden_veredictos", ""),
    ("tbl_secuencia_nodos", ""),
    ("tbl_secuencia_veredictos", ""),
    ("tbl_patrones_correlacion", ""),
    ("tbl_cimatica_patrones", ""),
    ("tbl_sesgo_aprendizaje", ""),
    ("tbl_factores_lag", ""),
    ("tbl_lag_anticipacion", ""),
    ("calc_lag_sondeo", ""),           # sondeos del lag (2026-12-22)
    ("calc_lag_corrida", ""),
    # Bandas por lugar. `tbl_bandas_lugar_lectura` NO va: son lecturas en vivo.
    ("tbl_bandas_lugar", ""),
    ("tbl_bandas_lugar_dominio", ""),
    ("tbl_bandas_lugar_voz", ""),
    ("tbl_bandas_lugar_examen", ""),
)


class MemoriaNoVacia(RuntimeError):
    """Se pidió un entrenamiento completo encima de memoria anterior."""


def _existe(conn: sqlite3.Connection, tabla: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name = ?",
        (tabla,)).fetchone() is not None


def restos(conn: sqlite3.Connection) -> Dict[str, int]:
    """Filas de memoria aprendida que quedan, por tabla. Vacío = limpia."""
    quedan = {}
    for tabla, donde in MEMORIA:
        if _existe(conn, tabla):
            n = conn.execute(f"SELECT COUNT(*) FROM {tabla} {donde}").fetchone()[0]
            if n:
                quedan[tabla] = n
    return quedan


def vaciar(conn: sqlite3.Connection) -> Dict[str, object]:
    """Vacía la memoria aprendida en UNA transacción y comprueba que quedó en cero.

    «n/a» es solo tabla inexistente. Cualquier otro fallo (base ocupada, disco)
    revierte todo y sube: antes se anotaba «n/a» y se entrenaba encima.
    """
    borradas: Dict[str, object] = {}
    conn.commit()
    try:
        conn.execute("BEGIN IMMEDIATE")
        for tabla, donde in MEMORIA:
            borradas[tabla] = (
                conn.execute(f"DELETE FROM {tabla} {donde}").rowcount
                if _existe(conn, tabla) else "n/a")
        quedan = restos(conn)
        if quedan:
            raise MemoriaNoVacia(f"el borrado dejó filas: {quedan}")
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    logger.info("Memoria aprendida vaciada: %s", borradas)
    return borradas


def exige_memoria_vacia(f):
    """Decora `f(db_path, ...)`: no entrena encima de memoria anterior.

    Va POR FUERA de `marca_de_entrenamiento`: negarse no debe dejar la marca de
    «entrenamiento incompleto» sobre una memoria que está sana.
    `continuar=True` es la única forma de saltarlo, y queda en el log.
    """
    @functools.wraps(f)
    def envuelta(db_path, *args, continuar: bool = False, **kwargs):
        conn = sqlite3.connect(str(db_path), timeout=60)
        try:
            quedan = restos(conn)
        finally:
            conn.close()
        if quedan and not continuar:
            raise MemoriaNoVacia(
                "un entrenamiento completo parte de cero y hay memoria anterior: "
                f"{quedan}. Usa deploy/rebuild_completo.py (respalda, vacía y entrena).")
        if quedan:
            logger.warning("Se entrena ENCIMA de memoria anterior: %s", quedan)
        return f(db_path, *args, **kwargs)
    return envuelta
