"""El reporte dice Muro de los 4 (D11 retiró el financiero, 2026-11-12).

El generador debe renderizar el conteo correcto en el TEXTO que produce:
intro, semáforo, detalle por pared y tabla resumen; la sección de detalle
ya no lista la pared FINANCIERO/SOCIAL retirada. Las aserciones son sobre
la salida de generar(), no sobre el fuente.
"""

import importlib.util
import time
from pathlib import Path

from sentinel_omega.infrastructure.database.schema import get_connection

ROOT = Path(__file__).resolve().parents[2]


def _load_generar():
    spec = importlib.util.spec_from_file_location(
        "generar_reporte", ROOT / "deploy" / "generar_reporte.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _db_con_ciclo(tmp_path):
    db = str(tmp_path / "test.db")
    conn = get_connection(db)
    ahora = time.time()
    # Ciclo reciente (último ciclo + filas 7d para la tabla resumen).
    for ts in (ahora, ahora - 3600):
        conn.execute(
            "INSERT INTO TBL_CICLOS (timestamp, geo_signal, geo_confidence, "
            "fantasma, nivel_riesgo, precursors_count, precursor_types, "
            "muro_walls_active, muro_breach) "
            "VALUES (?, 'normal', 0.9, 18.0, 'LOW', 0, '', 2, 0)",
            (ts,),
        )
    # La sección de detalle necesita que exista TBL_MURO_EVENTOS (la tabla
    # real exige timestamp REAL y walls_active NOT NULL; total_walls
    # DEFAULT 5 es un default de esquema rancio, fuera de este fix).
    conn.execute(
        "CREATE TABLE IF NOT EXISTS TBL_MURO_EVENTOS (timestamp REAL, "
        "walls_active INTEGER, wall_geofisico INTEGER, "
        "wall_atmosferico INTEGER, wall_oceanico INTEGER, "
        "wall_solar INTEGER, wall_financiero INTEGER)"
    )
    conn.execute(
        "INSERT INTO TBL_MURO_EVENTOS (timestamp, walls_active, "
        "wall_geofisico, wall_atmosferico, wall_oceanico, wall_solar, "
        "wall_financiero) VALUES (?, 1, 1, 0, 0, 0, 0)",
        (ahora,),
    )
    # La sección Molchan (frase del umbral) solo renderiza si
    # evaluar_veredictos recibe al menos una fila: un veredicto viva.
    conn.execute(
        "INSERT INTO TBL_JUEZ_AUDITORIA (timestamp, bot_name, prediccion, "
        "verdad, resultado, fase) VALUES (?, 'padre', 'WATCH', "
        "'sin eventos', 'ACIERTO', 'viva')",
        (ahora,),
    )
    conn.commit()
    conn.close()
    return db


def test_reporte_dice_muro_de_los_cuatro(tmp_path):
    db = _db_con_ciclo(tmp_path)
    out = str(tmp_path / "REPORTE.md")
    gr = _load_generar()
    gr.generar(db, out)
    text = Path(out).read_text()

    assert "Muro de los 4" in text
    assert "Muro de los 5" not in text
    assert "cuatro frentes" in text
    assert "cinco frentes" not in text
    assert "(tierra, atmósfera, océano, sol)" in text
    assert "sol, mercados" not in text
    assert "Muro ≥3/4" in text
    assert "Muro ≥3/5" not in text
    assert "muro 0/4" in text
    assert "muro 0/5" not in text
    assert "sigue en ≥3 de 4" in text
    assert "sigue en ≥3 de 5" not in text
    assert "/4 activos" in text
    assert "/5 activos" not in text
    # La pared retirada ya no se lista en el detalle por pared.
    assert "FINANCIERO/SOCIAL" not in text
