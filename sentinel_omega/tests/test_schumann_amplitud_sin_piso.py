"""La amplitud de Schumann conserva la actividad real (2026-12-22).

`fetchers.py` convertía la actividad de Tomsk con `max(0.05, act/100)` en sus
cuatro rutas (corte diario, WPC, LOCF de la base y serie diaria). El piso de
0.05 venía de la escala fabricada (que llegaba a >30 %); la actividad real va
de ~1.7 a ~8 %, así que `act/100` casi siempre queda por debajo de 0.05 y el
piso la aplana. Medido en producción el 2026-12-22: en la ventana viva de 14
días los 14 valores salían en 0.05 exacto, la serie era constante, Pearson daba
NaN y el cruce registraba «sin pares válidos para {'schumann_amplitude'}» en
cada ciclo desde, al menos, el 2026-12-11 (982 + 1,150 + 84 veces en los logs).
El acoplamiento Schumann→mercado no se calculaba.
"""
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from sentinel_omega.core.delta_enriched import fetchers
from sentinel_omega.core.delta_enriched.cross import compute_cross

FETCHERS = Path(fetchers.__file__)

# Actividad real de Tomsk (view_schumann_diario, producción), 2026-12-10..23;
# el 2026-12-13 fue un intento fallido (sin medición).
DICIEMBRE = [2.56, 2.65, 1.90, None, 4.95, 4.98, 1.76, 1.69, 1.96, 2.10, 2.07,
             1.90, 2.21, 2.18]


def _fijar_hoy(monkeypatch, dia):
    class _Fecha(datetime):
        @classmethod
        def now(cls, tz=None):
            return dia
    monkeypatch.setattr(fetchers, "datetime", _Fecha)


def _db_diciembre(tmp_path):
    from sentinel_omega.infrastructure.database import schumann_diario as sd
    db = tmp_path / "sch.db"
    con = sqlite3.connect(str(db))
    sd.asegurar(con)
    base = datetime(2026, 12, 10, tzinfo=timezone.utc)
    for i, act in enumerate(DICIEMBRE):
        fecha = (base + timedelta(days=i)).strftime("%Y-%m-%d")
        if act is None:
            sd.registrar_intento(con, fecha, "tomsk_fallido")
        else:
            sd.guardar_tomsk(con, fecha, "corte_diario", act)
    con.commit()
    con.close()
    return db


def _serie_diciembre(tmp_path, monkeypatch):
    _fijar_hoy(monkeypatch, datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc))
    return fetchers._schumann_from_diario(14, db_path=_db_diciembre(tmp_path))


def test_la_amplitud_conserva_la_actividad_real(tmp_path, monkeypatch):
    s = _serie_diciembre(tmp_path, monkeypatch)
    reales = [a for a in DICIEMBRE if a is not None]
    assert len(s.dates) == len(reales)
    assert np.allclose(s.amplitude, np.array(reales) / 100.0)
    assert len(set(np.round(s.amplitude, 6))) > 1, "la serie volvió a quedar constante"


def test_el_cruce_schumann_mercado_se_calcula_con_la_ventana_real(tmp_path, monkeypatch):
    s = _serie_diciembre(tmp_path, monkeypatch)
    n = len(s.amplitude)
    # Mercado que se mueve con la actividad (y algo de ruido determinista): el
    # cruce debe dar un número, no NaN, con la ventana viva de 14 días.
    ruido = np.sin(np.arange(n))
    vix = 15 + 100 * s.amplitude + ruido
    datos = SimpleNamespace(
        window_days=14,
        prices=SimpleNamespace(closes={"^VIX": vix}),
        space_weather=None,
        schumann=s,
        trends=None,
    )
    res = compute_cross(datos, window_days=14)
    assert np.isfinite(res.schumann_coupling)
    assert "schumann" not in res.missing_components


def test_ninguna_ruta_aplana_con_el_piso_viejo():
    """Las cuatro rutas (corte diario, WPC, LOCF y diario) usan una sola
    conversión; ninguna conserva el `max(0.05, …)`."""
    src = FETCHERS.read_text(encoding="utf-8")
    assert "max(0.05" not in src
    assert fetchers._amplitud_de_actividad(2.18) == pytest.approx(0.0218)
    assert np.isnan(fetchers._amplitud_de_actividad(None))
