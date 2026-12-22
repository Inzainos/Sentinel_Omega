"""Dimensiones compartidas del modelo normalizado (3NF).

Diseño documentado (Drive `docu/01_ARQUITECTURA_SISTEMA` v6.0 y
`SCHEMA_CEREBRO_OMEGA`): base relacional 3NF con dimensiones `dim_*`, una
tabla de hechos `fact_*` por fuente y los cálculos en vistas `view_*`.
Directriz del Capitán (2026-12-22): «toda la base de datos tuvo que estar
normalizada». Esta es la primera dimensión que se recupera.

`dim_fuentes_api` guarda lo que es de la FUENTE y no de cada medición:
nombre, endpoint, escala y unidad. Así la escala de Tomsk no se repite en
cada fila: está una vez aquí.
"""
from __future__ import annotations

import sqlite3

DIM_FUENTES = "dim_fuentes_api"

DDL_FUENTES = (
    f"CREATE TABLE IF NOT EXISTS {DIM_FUENTES} ("
    " id_fuente INTEGER PRIMARY KEY AUTOINCREMENT,"
    " clave TEXT NOT NULL UNIQUE,"
    " nombre TEXT NOT NULL,"
    " endpoint TEXT,"
    " escala TEXT NOT NULL,"
    " unidad TEXT,"
    " notas TEXT,"
    " creada_en TEXT DEFAULT (datetime('now')))"
)

# Solo fuentes que ya tienen tabla de hechos propia. Se agregan aquí al
# normalizar cada una (no se siembra lo que aún no existe).
FUENTES = (
    ("tomsk_wpc", "Tomsk — espectrograma Schumann (WPC)", "sosrff.tsu.ru",
     "wpc_tomsk_pct", "%",
     "Corte diario en vivo y archivo histórico. Mide ACTIVIDAD; la frecuencia "
     "se retiró el 2026-10-09."),
    ("resonanceone", "ResonanceOne — índice Schumann", None,
     "resonanceone_index", "índice",
     "Respaldo cuando Tomsk falla. Escala NO comparable con WPC; las filas "
     "viejas usan 'wpc_estimado_factor_0_07_no_calibrado' (columna escala de "
     "su tabla de hechos)."),
    ("google_trends", "Google Trends — atención a clima espacial", "trends.google.com",
     "trends_0_100_relativo", "0-100",
     "Relativo a la ventana pedida. Único que entra a trends_mean de Delta."),
    ("wikipedia_pageviews", "Wikipedia — vistas de artículos de clima espacial",
     "wikimedia.org", "vistas_crudas", "vistas/día",
     "Referencia; no comparable con Trends y no entra a ningún rasgo."),
    ("yahoo_btc_usd", "Yahoo Finance — BTC-USD", "query1.finance.yahoo.com",
     "usd", "USD", "Cierre diario (histórico) y precio del momento (vivo)."),
    ("coingecko_btc", "CoinGecko — precio BTC", "api.coingecko.com",
     "usd", "USD", "Solo en el backcast antiguo; sin filas vivas medidas."),
    ("yahoo_vix", "Yahoo Finance — ^VIX", "query1.finance.yahoo.com",
     "indice_vix", "puntos", "Cierre diario (histórico) y valor del momento (vivo)."),
    ("alternative_me_fgi", "alternative.me — Crypto Fear & Greed", "api.alternative.me",
     "indice_0_100", "0-100", None),
    ("coingecko_global", "CoinGecko — dominancia de mercado", "api.coingecko.com",
     "fraccion", "0-1", "La API da porcentaje; se guarda como fracción (/100)."),
    ("yahoo_tasas", "Yahoo Finance — ^TNX (10 años) y ^IRX (13 semanas)",
     "query1.finance.yahoo.com", "porcentaje_rendimiento", "%",
     "El diferencial 10A−3M se CALCULA en la vista; no se guarda."),
    ("fred_t10y2y", "FRED — T10Y2Y (10 años − 2 años)", "fred.stlouisfed.org",
     "porcentaje_puntos", "%",
     "Medida DISTINTA del 10A−3M de Yahoo: va en su tabla y su columna."),
    ("noaa_rtsw_mag", "NOAA SWPC — RTSW magnetómetro 1 min", "services.swpc.noaa.gov",
     "nT", "nT", "Bz GSM; por hora se guardan media, mínimo y máximo."),
    ("noaa_rtsw_viento", "NOAA SWPC — RTSW viento solar 1 min", "services.swpc.noaa.gov",
     "km_s", "km/s", "Velocidad (media, máx.) y densidad de protones (cm⁻³) por hora."),
    ("gfz_kp", "GFZ Potsdam — Kp 3 h", "kp.gfz-potsdam.de", "kp_0_9", "Kp",
     "Un valor por bloque de 3 h (decisión del 2026-11-12: GFZ para todo, sin split)."),
    ("goes_protones", "NOAA SWPC — GOES protones integrales ≥10 MeV",
     "services.swpc.noaa.gov", "pfu", "pfu", "Máximo por hora."),
    ("nasa_omni2", "NASA SPDF — OMNI2 horario", "spdf.gsfc.nasa.gov", "omni2_hora",
     None, "Histórico 1994→; backcast y reparación."),
    ("iers_lod", "IERS — EOP finals2000A, exceso de duración del día", "maia.usno.navy.mil",
     "ms", "ms", "Un valor medido por día; las filas de predicción se descartan."),
)


def asegurar_fuentes(conn: sqlite3.Connection) -> None:
    """Crea la dimensión y siembra las fuentes conocidas (idempotente: no
    reescribe una fuente que ya existe)."""
    conn.execute(DDL_FUENTES)
    conn.executemany(
        f"INSERT INTO {DIM_FUENTES} "
        "(clave, nombre, endpoint, escala, unidad, notas) VALUES (?,?,?,?,?,?) "
        "ON CONFLICT DO NOTHING",
        FUENTES)


def id_fuente(conn: sqlite3.Connection, clave: str) -> int:
    fila = conn.execute(
        f"SELECT id_fuente FROM {DIM_FUENTES} WHERE clave = ?", (clave,)).fetchone()
    if fila is None:
        raise KeyError(f"fuente no registrada en {DIM_FUENTES}: {clave}")
    return int(fila[0])
