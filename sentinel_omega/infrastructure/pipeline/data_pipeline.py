"""
Data Pipeline — fetches from real APIs and formats for agent ingest().
Single pipeline: all 6 agents are part of one system.

Agent data mapping:
  - Alfa-1: NOAA OMNI (Bz, solar wind) — 30yr
  - Alfa-2: ESA Sentinel-2 satellite — 14yr
  - Beta-1: Kp, seismic, Schumann, LOD, lunar — 30yr
  - Beta-2: Atmospheric chemistry (pressure, SO2, air quality) — 14yr
  - Delta: Financial cross-correlation (Fear & Greed, VIX, BTC dominance) — 10yr

LOCF Protocol:
  When an API call fails, the pipeline uses Last Observation Carried Forward
  from the previous successful fetch. Never generates synthetic data.
"""

import logging
import math
import time
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from sentinel_omega.infrastructure.api.noaa import (
    fetch_goes_xray,
    fetch_solar_wind,
    fetch_mag_field,
    fetch_electron_flux,
    fetch_proton_flux,
)
from sentinel_omega.infrastructure.api.gfz_kp import fetch_kp_history
from sentinel_omega.infrastructure.api.google_trends import fetch_solar_storm_trends
from sentinel_omega.infrastructure.api.nasa_neo import fetch_neo_hazard_summary
from sentinel_omega.infrastructure.api.usgs import fetch_earthquakes
from sentinel_omega.infrastructure.api.schumann import fetch_schumann_resonance  # noqa: F401 — retirado del ciclo (corte diario 2026-10-26); queda para tools/backs
from sentinel_omega.infrastructure.api.geophysical import (
    fetch_lod_series,
    compute_lunar_phase_series,
)
from sentinel_omega.infrastructure.api.esa_frp import (
    contar_anomalias_termicas,  # noqa: F401  (API pública; el ciclo usa medir_frp)
    medir_frp,
)
from sentinel_omega.infrastructure.api.esa_sentinel import (
    search_sentinel2,
    search_sentinel1_sar,
    compute_temporal_coverage,
    get_seismic_zone_bboxes,
)
from sentinel_omega.infrastructure.api.openweathermap import (
    fetch_monitoring_network,
    fetch_air_quality,
    fetch_reference_baseline,
    scan_global_nodes,
    compute_pressure_gradient,
    MONITORING_STATIONS,
    _get_api_key,
)
from sentinel_omega.infrastructure.api.crypto import (
    fetch_coingecko_dominance,
    fetch_binance_klines,
    fetch_fear_greed_index,
    fetch_coingecko_market_chart,
)
from sentinel_omega.infrastructure.api.bolsa import (
    fetch_yahoo_quote,
    fetch_vix,
    fetch_sector_etfs,
    fetch_yield_spread,
)
from sentinel_omega.infrastructure.api._redact import sin_credenciales

logger = logging.getLogger(__name__)


def _finito_o_none(x: Any) -> Optional[float]:
    """float finito o None: NaN/+-inf nunca entran al result ni al LOCF (T-2)."""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _round_finito(x: Any, ndigits: int) -> Optional[float]:
    """round(x) si x es finito, None si es NaN/+-inf/ausente (T-2)."""
    v = _finito_o_none(x)
    return round(v, ndigits) if v is not None else None


def depth_km_o_null(depth: Any) -> Optional[float]:
    """Profundidad real en km, o None si falta. Nunca inventa 0."""
    try:
        if pd.isna(depth):
            return None
    except (TypeError, ValueError):
        return None
    return float(depth)


def profundidad_del_sismo_mayor(eq_df: Optional[pd.DataFrame]) -> Optional[float]:
    """Profundidad del sismo de mayor magnitud.

    No es la más somera ni un máximo de profundidad aparte. Si ESE sismo
    no trae profundidad, devuelve None.
    """
    if eq_df is None or "magnitude" not in getattr(eq_df, "columns", []):
        return None
    if "depth_km" not in eq_df.columns or len(eq_df) == 0:
        return None
    mags = pd.to_numeric(eq_df["magnitude"], errors="coerce").to_numpy(dtype=float)
    if mags.size == 0 or not np.isfinite(mags).any():
        return None
    i = int(np.nanargmax(mags))
    return depth_km_o_null(eq_df["depth_km"].iloc[i])


# Ítem 22 (2026-11-12): beta1 vota con GFZ a 3 h. La serie que se entrega
# es de 64 muestras = 8 días: la FFT de beta1 toma las últimas 56 (7 días,
# FFT_WINDOW_H, ítem 18) y quedan 8 bloques de holgura ante huecos del fetch.
KP_SERIES_MUESTRAS = 64


class GeodynamicPipeline:
    """Single pipeline for all 6 agents in the Sentinel Omega system.

    Implements LOCF (Last Observation Carried Forward):
    Each fetch method stores its last successful result. If the next API call
    fails, the cached result is returned instead of empty data. This ensures
    agents always have real data to work with, even during API outages.
    """

    def __init__(self):
        self._cache: Dict[str, Dict[str, Any]] = {}
        self._cache_ts: Dict[str, float] = {}

    _LOCF_STALE_S = 86_400  # warn when cache is older than 24 h

    def _locf_get(self, key: str) -> Dict[str, Any]:
        """Return last cached value for a given pipeline stage."""
        cached = self._cache.get(key)
        if cached:
            age_s = time.time() - self._cache_ts.get(key, 0)
            if age_s > self._LOCF_STALE_S:
                logger.warning(
                    f"LOCF stale for {key} (age={age_s / 3600:.1f}h — data older than 24h)"
                )
            else:
                logger.info(f"LOCF active for {key} (age={age_s:.0f}s)")
        else:
            logger.warning(f"LOCF miss for {key} — no prior data; returning empty dict")
        return cached or {}

    def _locf_set(self, key: str, data: Dict[str, Any]):
        """Store successful fetch result for LOCF fallback."""
        if data:
            self._cache[key] = data
            self._cache_ts[key] = time.time()

    def fetch_alfa1_data(self) -> Dict[str, Any]:
        """Build OMNI-like DataFrame for Alfa-1 from NOAA real-time data."""
        mag_df = fetch_mag_field()
        wind_df = fetch_solar_wind()

        if mag_df is None and wind_df is None:
            logger.warning("No NOAA data available for Alfa-1 — activating LOCF")
            return self._locf_get("alfa1")

        frames = []
        if mag_df is not None:
            mag_df = mag_df.set_index("time_tag")
            mag_df = mag_df[~mag_df.index.duplicated(keep="last")]
            frames.append(mag_df)
        if wind_df is not None:
            wind_df = wind_df.rename(columns={
                "proton_speed": "plasma_speed",
            }).set_index("time_tag")
            wind_df = wind_df[~wind_df.index.duplicated(keep="last")]
            frames.append(wind_df)

        if not frames:
            return self._locf_get("alfa1")

        omni_df = pd.concat(frames, axis=1)
        # ffill(limit=1): solo alinea minutos vecinos de mag y viento. Sin
        # límite, un minuto sin SOLAR1 activa heredaba el último valor real
        # (arrastre); los huecos reales quedan NaN y los consumidores usan
        # nanmean / filtran finitos.
        omni_df = omni_df.sort_index().ffill(limit=1).dropna(how="all")
        logger.info(f"Alfa-1 pipeline: {len(omni_df)} records, {list(omni_df.columns)}")
        result = {"omni_dataframe": omni_df.reset_index(names=["time_tag"])}
        # Flujo de protones >=10 MeV (mismo canal que el histórico
        # proton_flux_10mev). El launcher lo lee como `proton_flux` para
        # TBL_PRECURSORES_COSMICOS.protones, que estaba 100% en cero porque
        # nadie producía esta clave. Fail-soft: si no hay dato, no se inventa.
        prot_df = None
        try:
            prot_df = fetch_proton_flux()
            if prot_df is not None and len(prot_df):
                result["proton_flux"] = float(prot_df["flux"].iloc[-1])
                # El MÁXIMO de la ventana, aparte del último valor. El vector
                # de alfa1 tiene una posición `proton_max` y hasta hoy llegaba
                # siempre vacía: este flujo no viaja como columna del
                # `omni_dataframe`, así que `agregados_omni` no podía verlo y
                # ni el agente ni el ciclo producían el rasgo. Medido el
                # 2026-09-27: con `proton_max` ausente el modelo canónico de
                # alfa1 se abstenía (NO_SIGNAL 0,31).
                result["proton_flux_max"] = float(prot_df["flux"].max())
        except Exception as exc:  # noqa: BLE001 — no bloquea el ciclo
            logger.warning("Proton flux fetch failed (non-blocking): %s", exc)

        # Filas horarias para tbl_clima_espacial_raw (el runner las inserta).
        try:
            # Ítem 22 (2026-11-12, Elán: GFZ para entrenamiento, calibración
            # e inferencia, SIN SPLIT): las filas horarias también salen de
            # GFZ 3 h. Cada hora de un bloque repite el valor 3 h — la misma
            # codificación del backcast OMNI (la tabla es la fuente del Juez
            # y del entrenamiento; con NOAA 1 min las horas más viejas que
            # ~6 h salían con Kp NULL). Si GFZ aún no publicó el bloque en
            # curso, esas horas quedan en NULL y las repara el UPSERT del
            # ciclo siguiente, no un relleno.
            filas = self._filas_clima_horarias(
                result["omni_dataframe"], prot_df, fetch_kp_history()
            )
            if filas:
                result["clima_horas"] = filas
        except Exception as exc:  # noqa: BLE001
            logger.warning("Clima horario no disponible: %s", exc)
        self._locf_set("alfa1", result)
        return result

    @staticmethod
    def _filas_clima_horarias(omni_df, prot_df, kp_df):
        """Agrega la telemetría del ciclo a filas horarias para persistir.

        tbl_clima_espacial_raw solo la llenaban el backcast (one-time) y un
        gapfill manual: el ciclo vivo bajaba estos mismos datos de NOAA y los
        tiraba, así que la tabla llevaba parada desde 2026-09-11. Eso dejaba
        sin materia prima al entrenamiento y a delta_enriched.

        Cero sintético: cada columna sale de su fuente o queda None; no se
        rellena nada. Solo se emiten horas ya cerradas (la hora en curso está
        incompleta y se persistirá en el ciclo siguiente).
        """
        import pandas as _pd
        if omni_df is None or not len(omni_df):
            return []
        try:
            o = omni_df.copy()
            if "time_tag" not in o.columns:
                return []
            o["time_tag"] = _pd.to_datetime(o["time_tag"], errors="coerce", utc=True)
            o = o.dropna(subset=["time_tag"]).set_index("time_tag")

            agg = {}
            if "bz_gsm" in o.columns:
                agg["bz_promedio"] = ("bz_gsm", "mean")
                agg["bz_min"] = ("bz_gsm", "min")
                agg["bz_max"] = ("bz_gsm", "max")
            if "plasma_speed" in o.columns:
                agg["viento_solar_avg"] = ("plasma_speed", "mean")
                agg["viento_solar_max"] = ("plasma_speed", "max")
            # Densidad de protones: `fetch_solar_wind()` la baja y el rename de
            # arriba solo toca `proton_speed`, así que llega intacta hasta aquí.
            # Se persistía NUNCA --- no había columna --- y por eso el rasgo
            # vivía solo en el aire. Media por hora, igual que el backcast.
            if "proton_density" in o.columns:
                agg["densidad_protones"] = ("proton_density", "mean")
            if not agg:
                return []
            h = o.resample("1h").agg(**agg)

            def _merge(df, col, nombre, como):
                nonlocal h
                if df is None or not len(df) or col not in df.columns:
                    return
                d = df.copy()
                d["time_tag"] = _pd.to_datetime(d["time_tag"], errors="coerce", utc=True)
                d = d.dropna(subset=["time_tag"]).set_index("time_tag")
                h = h.join(d[[col]].resample("1h").agg(como).rename(columns={col: nombre}))

            _merge(kp_df, "kp_index", "kp_promedio", "mean")
            _merge(kp_df, "kp_index", "kp_max", "max")
            _merge(prot_df, "flux", "proton_flux_10mev", "max")

            # Ítem 22, corrección 2026-11-13 (hallado en verificación
            # post-despliegue, fila 05:00 UTC con Kp NULL): GFZ es 3 h, no
            # 1 min. El resample a 1 h solo pone valor en la hora del bloque
            # (03:00) y deja NULL las otras dos (04:00, 05:00). El bloque
            # cubre sus 3 horas, así que cada hora repite el valor del
            # bloque — la codificación del diseño. ffill(limit=2): como
            # mucho las 2 horas que siguen al bloque; si falta un bloque,
            # el hueco queda NULL (cero sintético), no se arrastra un valor
            # viejo. Solo Kp: Bz/viento/protones son 1 min reales por hora
            # y no se tocan.
            for _col in ("kp_promedio", "kp_max"):
                if _col in h.columns:
                    h[_col] = h[_col].ffill(limit=2)

            h = h.dropna(how="all")
            if "bz_promedio" in h.columns:
                h["bz_derivada"] = h["bz_promedio"].diff()

            # descartar la hora en curso (incompleta)
            ahora_h = _pd.Timestamp.now(tz="UTC").floor("1h")
            h = h[h.index < ahora_h]

            cols = ["bz_promedio", "bz_derivada", "bz_min", "bz_max",
                    "viento_solar_avg", "viento_solar_max", "kp_max",
                    "kp_promedio", "proton_flux_10mev", "densidad_protones"]
            filas = []
            for ts, row in h.iterrows():
                vals = [None if c not in h.columns or _pd.isna(row.get(c))
                        else float(row[c]) for c in cols]
                filas.append([ts.strftime("%Y-%m-%d %H:00")] + vals)
            return filas
        except Exception as exc:  # noqa: BLE001 — nunca bloquea el ciclo
            logger.warning("Agregado horario de clima falló: %s", exc)
            return []

    def fetch_beta1_data(self) -> Dict[str, Any]:
        """Fetch Kp series, seismic, Schumann, LOD, lunar for Beta-1."""
        result: Dict[str, Any] = {}

        # Ítem 22 (2026-11-12, Elán: GFZ para entrenamiento, calibración e
        # inferencia, SIN SPLIT): beta1 vota con GFZ 3 h, no con el entero
        # NOAA de 1 min (serie binaria 0/1, ventana FFT de 48 min en vez de
        # 144 h). `fetch_kp_history` devuelve ~722 bloques (90 d); se
        # recorta a los últimos KP_SERIES_MUESTRAS. Sin respaldo NOAA: si
        # GFZ falla, el LOCF repone la última ventana GFZ (código T2-3
        # abajo); una serie sin kp_series es "sin dato", no NOAA.
        kp_df = fetch_kp_history()
        if kp_df is not None and len(kp_df) > 0:
            result["kp_series"] = kp_df["kp_index"].values.astype(float)[-KP_SERIES_MUESTRAS:]

        eq_df = fetch_earthquakes(min_magnitude=2.5, days=30)
        if eq_df is not None and "magnitude" in eq_df.columns:
            result["seismic_magnitudes"] = eq_df["magnitude"].values.astype(float)
            # Profundidad del sismo de MAYOR magnitud. Sin dato: None (no 0, no 30).
            result["max_quake_depth_km"] = profundidad_del_sismo_mayor(eq_df)
            # No descartar el catálogo: el Juez lee TBL_HISTORICO_SISMICO y hay
            # que persistir estos sismos (el runner los inserta, INSERT OR IGNORE
            # dedup por event_id). Se exponen mapeados y filtrados. Cero
            # sintético: se omite toda fila sin event_id/time/lat/lon/magnitud.
            # Omitir filas cuyo type exista y no sea 'earthquake'.
            eventos = []
            if {"event_id", "time", "latitude", "longitude"}.issubset(eq_df.columns):
                for _, r in eq_df.iterrows():
                    eid, t = r.get("event_id"), r.get("time")
                    lat, lon, mag = r.get("latitude"), r.get("longitude"), r.get("magnitude")
                    if not eid or pd.isna(t) or pd.isna(lat) or pd.isna(lon) or pd.isna(mag):
                        continue
                    # Filtrar por type: solo 'earthquake' o NULL
                    ev_type = r.get("type")
                    if ev_type is not None and str(ev_type).strip() != "" and str(ev_type).lower() != "earthquake":
                        continue
                    depth = r.get("depth_km")
                    mag_type_val = r.get("mag_type")
                    eventos.append({
                        "event_id": str(eid),
                        "timestamp": float(pd.Timestamp(t).timestamp()),
                        "lat": float(lat),
                        "lon": float(lon),
                        "depth_km": depth_km_o_null(depth),
                        "magnitude": float(mag),
                        "region": str(r.get("place") or ""),
                        "source": "USGS",
                        "mag_type": (mag_type_val if mag_type_val is not None and str(mag_type_val).strip() != "" else None),
                    })
            if eventos:
                result["seismic_events"] = eventos
                # Conteo M4+ de las ULTIMAS 24 H para el detector de enjambre
                # (su umbral está definido por día, no por la ventana de 30 d).
                _corte = time.time() - 86_400
                result["m4_count_24h"] = sum(
                    1 for e in eventos
                    if e["magnitude"] >= 4.0 and e["timestamp"] >= _corte
                )

        # El pedido de arriba dice 30 días pero USGS corta en MAX_RESULTS (500)
        # por fecha: con réplicas cubre ~4 días, y el M7.4 de Attu se salió de
        # la lista y apagó el muro oceánico a los 4.5 días de los 7 de su
        # ventana (2026-12-04). Los grandes se piden aparte; `seismic_events`
        # no se toca (persistencia y rasgos de beta1 dependen de él).
        from sentinel_omega.core.precursor.scanner import TSUNAMI_VENTANA_DIAS
        grandes = fetch_earthquakes(min_magnitude=7.0, days=TSUNAMI_VENTANA_DIAS)
        if grandes is None:
            logger.warning("USGS M7+ de %d días no disponible: el muro oceánico "
                           "solo ve los últimos 500 sismos", TSUNAMI_VENTANA_DIAS)
        elif {"time", "magnitude", "depth_km"}.issubset(grandes.columns):
            result["sismos_grandes"] = [
                {"timestamp": float(pd.Timestamp(r["time"]).timestamp()),
                 "magnitude": float(r["magnitude"]),
                 "depth_km": depth_km_o_null(r["depth_km"])}
                for _, r in grandes.iterrows()
                if not pd.isna(r["time"]) and not pd.isna(r["magnitude"])
            ]

        # Schumann: CORTE DIARIO (2026-10-26). El espectrograma de Tomsk se
        # descarga UNA vez al día (el launcher hace el corte al empezar el
        # ciclo); aquí sólo se LEE el valor del día — sin red, sin las 288
        # descargas/día por un valor que Tomsk reescribe igual cada hora.
        # Medido antes del cambio: 212 fallos de fetch en un solo log.
        # Sin corte aún (Tomsk caído todo el día): rasgo sin dato este
        # ciclo — no se arrastra en silencio (regla 8).
        try:
            from sentinel_omega.infrastructure.database.ruta_db import (
                abrir_readonly,
            )
            _c_sd = abrir_readonly()
            if _c_sd is not None:
                try:
                    from sentinel_omega.core.schumann_vivo import actividad_del_dia
                    actividad_sd = actividad_del_dia(_c_sd)
                finally:
                    _c_sd.close()
            else:
                actividad_sd = None
            if actividad_sd is not None:
                result["schumann_frequency"] = None
                result["schumann_activity"] = float(actividad_sd)
            else:
                logger.warning(
                    "Schumann: sin corte diario disponible — rasgo sin "
                    "dato este ciclo"
                )
        except Exception as e:
            logger.warning(
                f"Schumann corte diario ilegible: {sin_credenciales(e)}"
            )

        lod_df = fetch_lod_series(days=90)
        if lod_df is not None and len(lod_df) > 0:
            result["lod_ms"] = lod_df["lod_ms"].values.astype(float)

        try:
            result["lunar_phase"] = compute_lunar_phase_series(days=30)
        except Exception as e:
            logger.warning(f"Lunar phase computation failed: {sin_credenciales(e)}")

        electron_df = fetch_electron_flux()
        if electron_df is not None and len(electron_df) > 0:
            result["electron_flux"] = float(electron_df["flux"].iloc[-1])

        # T-4 (2026-11-10): fail-soft doble (tambien en nasa_neo.py) —
        # un fallo NEO no aborta el ciclo beta1/alfa1 entero.
        try:
            neo = fetch_neo_hazard_summary()
        except Exception as e:
            logger.warning(f"NEO fetch failed (non-blocking): {sin_credenciales(e)}")
            neo = None
        if neo:
            result["neo_hazardous_count"] = neo["hazardous_count"]
            if neo.get("closest_hazardous_ld") is not None:
                result["neo_closest_ld"] = neo["closest_hazardous_ld"]

        # TEC retirado: sin sensor público ni calibración no se deriva un
        # índice ionosférico desde 70.0, Kp=2.0 o viento=350.0. GOES se lee
        # una sola vez en `fetch_space_weather_attention` para alfa2.

        if not result:
            logger.warning("No Kp/seismic data for Beta-1 — activating LOCF")
            return self._locf_get("beta1")
        # T2-3 (2026-11-10, P0-C / bitácora § J-2): fusión LOCF por clave.
        # Si el fetch de Kp falló pero los demás fetches van bien, `result`
        # llega aquí SIN `kp_series` y `_locf_set` lo sobrescribiría sin
        # kp. Antes de persistir, se repone la clave faltante desde el
        # LOCF (memoria o DB vía data_pipeline_locf_patch). Solo kp_series:
        # las demás claves ausentes siguen significando "sin dato este
        # ciclo" (regla 7/8) y NO se reponen. La guarda `is not None`
        # evita insertar `kp_series=None` cuando el LOCF tampoco la tiene
        # (un `setdefault(..., None)` dejaría la clave presente pero vacía).
        if "kp_series" not in result:
            _locf_beta1 = self._locf_get("beta1")
            _kp_locf = _locf_beta1.get("kp_series") if _locf_beta1 else None
            if _kp_locf is not None:
                result["kp_series"] = _kp_locf
                logger.info("Beta-1: kp_series repuesta desde LOCF (fetch Kp falló)")
        self._locf_set("beta1", result)
        return result

    def fetch_alfa2_data(
        self,
        zones: Optional[List[str]] = None,
        days: int = 30,
    ) -> Dict[str, Any]:
        """Fetch Sentinel-2 multispectral coverage for seismic zone monitoring."""
        all_zones = get_seismic_zone_bboxes()
        target_zones = zones or ["guerrero_gap", "oaxaca_costa", "chiapas"]

        zone_coverages = {}
        for zone in target_zones:
            bbox = all_zones.get(zone)
            if bbox is None:
                continue
            try:
                cov = compute_temporal_coverage(bbox, days=days)
                zone_coverages[zone] = cov
            except Exception as e:
                logger.warning(f"Satellite coverage failed for {zone}: {sin_credenciales(e)}")

        if not zone_coverages:
            logger.warning("No satellite coverage data for Alfa-2 — activating LOCF")
            return self._locf_get("alfa2")

        logger.info(f"Alfa-2 pipeline: {len(zone_coverages)} zones analyzed")
        # `thermal_anomaly_count` NO se pone a 0: estaba así desde siempre y
        # era el único valor que la columna llegó a tener en 2.817 filas. El
        # conteo real sale de un producto S3_SLSTR_L2FRP de la ESA
        # (`api/esa_frp.py`), que hay que descargar y leer; hasta que eso corra,
        # la clave se queda AUSENTE y quien la lea sabrá que no se midió.
        result: Dict[str, Any] = {"zone_coverages": zone_coverages}
        # `medir_frp` trae el conteo Y todas las variables por detección
        # (FRP MWIR/SWIR, incertidumbres, confianza, canal, 500 m). Las
        # detecciones las persiste el launcher en `tbl_frp_detecciones`.
        frp = medir_frp(target_zones, days=days)
        if frp is not None:
            result["thermal_anomaly_count"] = frp["conteo"]
            result["frp_detections"] = frp["detecciones"]
            # A-02 (bloque B): el agente leía `thermal_anomalies` por zona
            # en `zone_coverages` y la clave nunca venía: `compute_temporal_
            # coverage` no la produce y el conteo FRP vivía solo top-level
            # (`thermal_anomaly_count`), así que la rama térmica por
            # precedente nunca podía disparar. Cada detección trae su
            # `zona` (esa_frp.leer_detecciones); se cuentan por zona y se
            # ponen en el dict que ve el agente. Con FRP medido, las zonas
            # sin detecciones llevan 0 explícito (medido, no ausente); sin
            # FRP (frp is None) no se pone nada, como antes.
            por_zona: Dict[str, int] = {}
            for det in frp["detecciones"]:
                z = det.get("zona")
                if z is not None:
                    por_zona[z] = por_zona.get(z, 0) + 1
            for z in zone_coverages:
                zone_coverages[z]["thermal_anomalies"] = por_zona.get(z, 0)
        self._locf_set("alfa2", result)
        return result

    def fetch_beta2_data(self) -> Dict[str, Any]:
        """Fetch atmospheric chemistry data for Beta-2 (pressure, SO2, air quality)."""
        # T-1 parcial (2026-11-10): sin OPENWEATHERMAP_KEY no hay red OWM —
        # LOCF directo en vez de 5 fetches condenados a fallar. La clave NO
        # se pone aqui (D3, decision de Elan); el warning 1x lo pone el
        # agente del launcher en openweathermap._get_api_key.
        if not _get_api_key():
            logger.warning("Beta-2 sin OPENWEATHERMAP_KEY — LOCF (sin intentos OWM)")
            return self._locf_get("beta2")
        result: Dict[str, Any] = {}

        try:
            readings = fetch_monitoring_network(
                ["tlaxcala", "oaxaca", "guerrero", "colima"]
            )
            if readings:
                gradient = compute_pressure_gradient(readings)
                result["pressure_gradient"] = gradient
                # Campos tal cual (None = OWM no los trajo, regla 7/8) +
                # los nuevos que OWM ya entregaba y se tiraban (gust, rain,
                # presión a nivel de estación, dt del dato).
                result["atmospheric_readings"] = [
                    {
                        "station": r.station,
                        "lat": r.lat,
                        "lon": r.lon,
                        "pressure_hpa": r.pressure_hpa,
                        "temp_c": r.temp_c,
                        "humidity_pct": r.humidity_pct,
                        "visibility_m": r.visibility_m,
                        "wind_speed_ms": r.wind_speed_ms,
                        "wind_gust_ms": r.wind_gust_ms,
                        "rain_1h": r.rain_1h,
                        "snow_1h": r.snow_1h,
                        "grnd_level_hpa": r.grnd_level_hpa,
                        "weather_id": r.weather_id,
                        "data_ts": r.data_ts,
                    }
                    for r in readings
                ]
        except Exception as e:
            logger.warning(f"Atmospheric data fetch failed: {sin_credenciales(e)}")

        # Pronóstico 5d/3h (2026-10-19): anticipación atmosférica — misma
        # key OWM, endpoint nunca usado. Resumen por nodo primario con TTL
        # de 3 h dentro del módulo. Regla 9: aún SIN regla de alerta —
        # primero se acumula y se observa su distribución.
        try:
            from sentinel_omega.infrastructure.api.openweathermap import (
                fetch_forecast,
            )

            forecast = fetch_forecast(19.31, -98.24, station_name="tlaxcala")
            if forecast:
                result["forecast_owm"] = forecast
        except Exception as e:
            logger.warning(f"OWM forecast fetch failed: {sin_credenciales(e)}")

        try:
            tlaxcala = MONITORING_STATIONS["tlaxcala"]
            aq = fetch_air_quality(tlaxcala["lat"], tlaxcala["lon"])
            if aq:
                result["air_quality"] = aq
        except Exception as e:
            logger.warning(f"Air quality fetch failed: {sin_credenciales(e)}")

        try:
            baseline = fetch_reference_baseline()
            if baseline:
                result["degassing_baseline"] = baseline
        except Exception as e:
            logger.warning(f"Reference baseline fetch failed: {sin_credenciales(e)}")

        try:
            node_scan = scan_global_nodes()
            if node_scan:
                result["global_node_scan"] = node_scan
        except Exception as e:
            logger.warning(f"Global node scan failed: {sin_credenciales(e)}")

        if not result:
            logger.warning("No atmospheric data for Beta-2 — activating LOCF")
            return self._locf_get("beta2")
        self._locf_set("beta2", result)
        return result

    def fetch_delta_data(self) -> Dict[str, Any]:
        """
        Fetch financial + sentiment data for Delta.
        Crypto (Fear & Greed, BTC dominance), Bolsa (VIX, sectors, yield spread).

        Fix 2026-12-19 (orden del Capitán: fixear, no solo contener): las
        fuentes son independientes y antes corrían EN SERIE — ~15 llamadas
        HTTP de hasta 15 s cada una, BTCUSDT pedido 4 veces, y el
        enriquecido detrás. Con red degradada la suma pasaba el timeout de
        etapa (medido en vivo: 32.33 s y >45 s en ciclos consecutivos) y
        el 2026-12-18 colgó el ciclo entero 93 veces. Ahora corren en
        paralelo con el mismo timeout por fuente, BTCUSDT una sola vez, y
        la etapa tarda lo que la fuente más lenta, no la suma. Semántica
        intacta: mismas claves, failures/sources_ok, LOCF y persistencia.
        """
        from concurrent.futures import ThreadPoolExecutor

        def _enriquecido():
            from sentinel_omega.core.delta_enriched.fetchers import fetch_all
            from sentinel_omega.core.delta_enriched.composite import run_composite

            enriched_data = fetch_all(days=14)
            return enriched_data, run_composite(enriched_data, window_days=14)

        tareas = {
            "fgi": fetch_fear_greed_index,
            "dominance": fetch_coingecko_dominance,
            "klines_BTCUSDT": lambda: fetch_binance_klines("BTCUSDT", limit=30),
            "klines_ETHUSDT": lambda: fetch_binance_klines("ETHUSDT", limit=30),
            "klines_SOLUSDT": lambda: fetch_binance_klines("SOLUSDT", limit=30),
            "klines_BNBUSDT": lambda: fetch_binance_klines("BNBUSDT", limit=30),
            "klines_XRPUSDT": lambda: fetch_binance_klines("XRPUSDT", limit=30),
            "vix": fetch_vix,
            "btc_yahoo": lambda: fetch_yahoo_quote("BTC-USD", days=15),
            "spread": fetch_yield_spread,
            "sectores": lambda: fetch_sector_etfs(days=30),
            "enriquecido": _enriquecido,
        }
        datos: Dict[str, Any] = {}
        _t0 = time.monotonic()
        with ThreadPoolExecutor(max_workers=len(tareas),
                                thread_name_prefix="delta-fetch") as pool:
            futuros = {nombre: pool.submit(fn) for nombre, fn in tareas.items()}
            for nombre, futuro in futuros.items():
                try:
                    datos[nombre] = futuro.result()
                    logger.info("Delta fetch %s %.2fs", nombre,
                                time.monotonic() - _t0)
                except Exception as exc:
                    # Antes, una excepción en una fuente abortaba el resto
                    # del fetch en serie; ahora degrada solo esa fuente y
                    # queda registrada por nombre (nunca en silencio).
                    logger.warning("Delta fetch %s failed: %s", nombre,
                                   sin_credenciales(exc))
                    datos[nombre] = None

        result: Dict[str, Any] = {}
        failures = []
        sources_ok = []

        fg = datos["fgi"]
        if fg and fg.get("value") is not None:
            result["fear_greed"] = fg["value"]
            sources_ok.append("fgi")
        else:
            failures.append("fgi")

        dominance = datos["dominance"]
        if dominance and dominance.get("btc") is not None:
            result["btc_dominance"] = float(dominance.get("btc")) / 100.0
            sources_ok.append("btc_dominance")
        else:
            failures.append("btc_dominance")

        crypto_ratios: Dict[str, float] = {}
        btc_klines = datos["klines_BTCUSDT"]
        for symbol in ("ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT"):
            df = datos[f"klines_{symbol}"]
            if df is not None and btc_klines is not None:
                if "close" in df.columns and "close" in btc_klines.columns:
                    ratio = float(df["close"].iloc[-1]) / max(
                        float(btc_klines["close"].iloc[-1]), 1)
                    crypto_ratios[symbol.replace("USDT", "")] = ratio
        if crypto_ratios:
            result["crypto_ratios"] = crypto_ratios

        vix_df = datos["vix"]
        if vix_df is not None and "close" in vix_df.columns and len(vix_df):
            result["vix"] = float(vix_df["close"].iloc[-1])
            sources_ok.append("vix")
        else:
            failures.append("vix")

        # BTC volatility window (Yahoo, no key) — same units as Delta's
        # trained firma features, so live states can match trained memory.
        btc_df = datos["btc_yahoo"]
        if btc_df is not None and "close" in btc_df.columns and len(btc_df) >= 3:
            closes = btc_df["close"].dropna()
            vol = (closes.pct_change().abs() * 100).dropna()
            if len(vol) > 0 and float(closes.iloc[0]):
                result["btc_volatilidad"] = float(vol.mean())
                result["btc_vol_max"] = float(vol.max())
                result["btc_ret_win"] = float(
                    (closes.iloc[-1] - closes.iloc[0]) / closes.iloc[0] * 100
                )
                result["btc_vol_72h"] = float(vol.tail(3).mean())
                # F-DELTA-1 (2026-11-13): precio y volatilidad 24h para
                # tbl_psique_financiera. volatilidad_24h = |cambio % diario|
                # mas reciente — la MISMA definicion del backfill historico
                # (backcast.py:404: pct_change().abs() * 100). Sin esto,
                # _persist_delta no tendria con que llenar esas dos columnas.
                result["btc_precio_usd"] = float(closes.iloc[-1])
                result["btc_vol_24h"] = float(vol.iloc[-1])

        spread = datos["spread"]
        if spread is not None:
            result["yield_spread"] = spread
            sources_ok.append("yield_spread")
        else:
            failures.append("yield_spread")

        sector_dfs = datos["sectores"] or {}
        sector_caps: Dict[str, float] = {}
        for etf, df in sector_dfs.items():
            if "close" in df.columns and "volume" in df.columns:
                last_close = float(df["close"].iloc[-1])
                avg_vol = float(df["volume"].mean())
                sector_caps[etf] = last_close * avg_vol
        if sector_caps:
            result["sector_market_caps"] = sector_caps

        result["fetch_failures"] = failures
        result["sources_ok"] = sources_ok
        if not sources_ok:
            cached = self._locf_get("delta")
            if cached:
                return cached

        # Delta enriquecido: correlación cruzada geofísica ↔ financiera.
        # Usa delta_enriched (ex staging/snt_delta) para generar:
        #   - cross_coupling: qué tan acoplados están el clima espacial / Schumann
        #     con los movimientos financieros en esta ventana de 14 días.
        #   - geophysical_context: contexto Kp/Bz/Schumann para el reporte.
        # Fail-soft: si falla no bloquea el ciclo. Corre en paralelo con el
        # resto desde el fix 2026-12-19; aquí solo se consume el resultado.
        try:
            if datos["enriquecido"] is None:
                raise RuntimeError("enriquecido sin resultado (ver warning previo)")
            enriched_data, enriched = datos["enriquecido"]

            # T-2 (2026-11-10): round(nan) es nan — el origen del
            # "cross_coupling": NaN en tbl_locf_cache. Solo claves finitas.
            result["delta_data_completeness"] = _round_finito(enriched.data_completeness, 2)
            result["delta_composite_score"] = _round_finito(enriched.composite_score, 4)
            result["delta_regime_label"] = enriched.regime_label
            result["delta_narrative"] = enriched.narrative
            result["delta_confidence"] = _round_finito(enriched.confidence, 4)
            if enriched.data_completeness and enriched.data_completeness > 0 and enriched.cross:
                for _k, _v in (
                    ("cross_coupling", enriched.cross.composite_coupling),
                    ("geo_coupling", enriched.cross.geomagnetic_coupling),
                    ("schumann_coupling", enriched.cross.schumann_coupling),
                ):
                    _rv = _round_finito(_v, 4)
                    if _rv is not None:
                        result[_k] = _rv
            else:
                # D4 (H-FETCH, 2026-12-10): el log muestra el valor crudo;
                # con `float(... or 0.0)` un None se veía como 0.0 medido.
                logger.warning(
                    "Delta enriched completeness=%s — omitting coupling keys (no zero write)",
                    enriched.data_completeness,
                )

            if enriched.geophysical:
                geo = enriched.geophysical
                result["geo_kp_max_3d"] = geo.kp_max_3d
                result["geo_storm_active"] = int(geo.storm_active)
                # A DB LOCF series is old readings, not the current one: its last
                # value must not be stored as today's deviation.
                if getattr(enriched_data.schumann, "es_locf", False):
                    result["geo_schumann_deviation"] = None
                else:
                    result["geo_schumann_deviation"] = _finito_o_none(
                        geo.schumann_freq_deviation
                    )

            # H06 (3): persistir trends_stress y spy_close (mismos valores del ciclo).
            # trends_stress: el mismo numero que entro al composite (composite.py:458-459);
            # None si no hubo Trends. spy_close: ultimo cierre de SPY en data.prices;
            # None si SPY no vino en el ciclo. NULL en tabla = sin dato, nunca 0.0.
            result["trends_stress"] = _finito_o_none(getattr(enriched, "trends_stress", None))
            _spy_close = None
            _prices = getattr(enriched_data, "prices", None)
            if _prices is not None:
                _closes = getattr(_prices, "closes", None) or {}
                _spy_arr = _closes.get("SPY")
                if _spy_arr is not None and len(_spy_arr) > 0:
                    _spy_close = _finito_o_none(float(_spy_arr[-1]))
            result["spy_close"] = _spy_close

            logger.info(
                "Delta enriquecido: composite=%s, cross_coupling=%s, regime=%s, completeness=%s",
                result.get("delta_composite_score"),
                result.get("cross_coupling"),
                result.get("delta_regime_label"),
                result.get("delta_data_completeness"),
            )
        except Exception as exc:
            logger.warning(f"Delta enriched pipeline failed (non-blocking): {exc}")

        # Claves que consume el scanner (_scan_financial_correlation). El dato
        # ya existía con otro nombre: btc_ret_win es el cambio porcentual de
        # BTC en la ventana, idéntico a lo que el scanner llama btc_change_pct.
        # Sin esto, 2 de sus 4 señales nunca podían activarse y la 5ª muralla
        # (FINANCIERO) quedaba el doble de restrictiva de lo diseñado.
        if result.get("btc_ret_win") is not None:
            result["btc_change_pct"] = result["btc_ret_win"]
        # market_signal es una etiqueta de trazabilidad para el scanner, NO un
        # voto de DeltaAgent (cuyo techo es WATCH y nunca emite ALERT). El
        # scanner registra la etiqueta pero no la cuenta como señal independiente.
        _comb = result.get("delta_composite_score")
        if _comb is not None:
            result["market_signal"] = "alert" if float(_comb) > 0.6 else "neutral"

        logger.info(
            f"Delta pipeline: FGI={result.get('fear_greed', '?')}, "
            f"VIX={result.get('vix', '?')}, "
            f"{len(crypto_ratios)} crypto ratios, "
            f"{len(sector_caps)} sectors"
        )
        try:
            self._persist_delta(result)
        except Exception as exc:
            logger.warning("Delta persist failed (non-blocking): %s", exc)
        self._locf_set("delta", result)
        return result

    # Google Trends is rate-limited (HTTP 429): refresh it at most every 6 h.
    _TRENDS_TTL_S = 6 * 3600

    def _conexion_persist_delta(self, db, repo):
        """Conexión para _persist_delta (H-DBA1, opción A).

        En el ciclo, el pipeline tiene el repo enlazado (`_bind_locf`) y
        su conexión YA tiene el lock (la transacción diferida de Turno 2
        la abrió el primer write LOCF): usar esa misma conexión elimina
        el segundo escritor y con él la contención. Fuera del ciclo (o
        sin repo) se abre la conexión de lote como antes.
        Devuelve (conn, es_propia): es_propia False => no commitear ni
        cerrar aquí (el ciclo commitea al salir de defer_commit; fuera
        del bloque, repo._commit() hace el commit).
        La conexión del repo solo se usa si apunta al mismo archivo que
        `db` (PRAGMA database_list); si no, se cae a la de lote.
        """
        from pathlib import Path as _P

        from sentinel_omega.infrastructure.database.schema import conexion_de_lote

        if repo is not None:
            try:
                conn_repo = repo._conn
                fila = conn_repo.execute("PRAGMA database_list").fetchone()
                ruta_repo = fila[2] if fila is not None else ""
                if ruta_repo and _P(ruta_repo).resolve() == _P(db).resolve():
                    return conn_repo, False
                logger.warning(
                    "H-DBA1: el repo enlazado apunta a otra DB (%s); uso conexion_de_lote",
                    ruta_repo or "?",
                )
            except Exception as exc:
                logger.warning(
                    "H-DBA1: no se pudo usar la conexion del repo (%s); uso conexion_de_lote",
                    exc,
                )
        return conexion_de_lote(str(db)), True

    def _persist_delta(self, result: Dict[str, Any]) -> None:
        """Write measured Delta snapshot to tbl_delta_cross / psique. No invented numbers.

        2026-09-10: skip INSERT when data_completeness==0 or all couplings ~0
        (was poisoning hourly rows with EQUILIBRIUM / conf=0.15 junk).
        F-DELTA-1 (2026-11-13): the psique half of this docstring is now
        real — one INSERT OR REPLACE into tbl_psique_financiera per UTC
        hour-block (same ts as delta_cross), measured values only, NULL
        where the source failed this cycle. The psique write is independent
        of the delta_cross junk-skip below: raw measurements are history
        even when the couplings are junk.
        H-DBA1 (2026-11-13, opción A): _persist_delta escribe por la
        MISMA conexión del ciclo (la del repo enlazado por _bind_locf),
        no por una segunda conexión: dentro de defer_commit (Turno 2) la
        conexión del worker retiene el lock toda la transacción y una
        segunda conexión esperaba 120 s y fallaba siempre. Sin repo
        enlazado se abre conexion_de_lote como antes. En la ruta del
        ciclo NO se commitea ni se cierra aquí (commitea defer_commit al
        salir del bloque; fuera del bloque, repo._commit() hace el
        commit); ensure_schema/log_fetch se saltan en esa ruta porque
        commitean (executescript commitea implícito + commit explícito)
        y partirían la transacción a mitad de ciclo.
        """
        from datetime import datetime, timezone
        from pathlib import Path as _P
        import json
        # H-DBA1 2026-11-13 (opción A, reporte del DBA + revisión PASA de
        # la Vigía): el fix DBA A5 (conexion_de_lote, 120 s) NO podía
        # funcionar — el lock lo retiene la propia transacción diferida
        # del ciclo (Turno 2, launcher.py:620) y el intento cae a mitad,
        # así que el resto supera los 120 s (prueba por tiempo: fetch
        # 21:50:46 -> fallo 21:52:46 (+120 s exactos) -> "Ciclo persistido
        # OK" 21:52:47). La cura es no abrir una segunda conexión: escribir
        # por la del repo enlazado (ver _conexion_persist_delta). El
        # llamador ya es fail-soft (warning), así que un fallo futuro sigue
        # sin tumbar el ciclo; el C2 del DBA lo vigila. Verificación del
        # resultado en DB: DBA (tbl_delta_cross debe crecer cada hora).
        db = _P(__file__).resolve().parents[2] / "data" / "SENTINEL_OMEGA_PRO.db"
        if not db.exists():
            return
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:00:00")
        repo = getattr(self, "_repo", None)
        conn, _propia = self._conexion_persist_delta(db, repo)
        try:
            if _propia:
                from sentinel_omega.core.delta_enriched.historico import ensure_schema, log_fetch
                ensure_schema(conn)
                for src in result.get("sources_ok") or []:
                    log_fetch(conn, f"live/{src}", True, 1, "")
                for src in result.get("fetch_failures") or []:
                    log_fetch(conn, f"live/{src}", False, 0, "fetch returned no data")
            else:
                # Ruta del ciclo: ensure_schema y log_fetch hacen
                # conn.commit() (executescript commitea implícito + commit
                # explícito) y commitear aquí partiría la transacción
                # diferida a mitad de ciclo. El esquema ya existe
                # (init_database lo creó al abrir la conexión del repo);
                # se verifica sin escribir y el log de fetch se inserta
                # directo, sin commit — commitea defer_commit al salir.
                # (El SQL replica historico.log_fetch.)
                _tablas = {
                    r[0]
                    for r in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    )
                }
                for _t in ("tbl_psique_financiera", "tbl_delta_cross", "tbl_delta_fetch_log"):
                    if _t not in _tablas:
                        logger.warning(
                            "H-DBA1: esquema incompleto en la conexion del ciclo "
                            "(falta %s); no se persiste delta este ciclo",
                            _t,
                        )
                        return
                for src in result.get("sources_ok") or []:
                    conn.execute(
                        "INSERT INTO tbl_delta_fetch_log (source, ok, n_rows, error) VALUES (?,?,?,?)",
                        (f"live/{src}", 1, 1, None),
                    )
                for src in result.get("fetch_failures") or []:
                    conn.execute(
                        "INSERT INTO tbl_delta_fetch_log (source, ok, n_rows, error) VALUES (?,?,?,?)",
                        (f"live/{src}", 0, 0, "fetch returned no data"),
                    )

            # F-DELTA-1 (2026-11-13): persist the measured psique row.
            # Same UTC hour-block ts as tbl_delta_cross. Only measured
            # values; a failed source stays NULL (never 0, never LOCF —
            # the LOCF fallback returns before _persist_delta is called,
            # so this result is always this cycle's fresh fetch). No row
            # at all when nothing was measured this cycle. The write is
            # independent of the delta_cross junk-skip below and cannot
            # break it: its own try/except only logs and continues.
            # fetch_flags follows the backfill format (historico.py):
            # one boolean per source, True = measured this cycle.
            try:
                _flags = {
                    "btc": result.get("btc_precio_usd") is not None,
                    "btc_dominance": result.get("btc_dominance") is not None,
                    "fear_greed": result.get("fear_greed") is not None,
                    "vix": result.get("vix") is not None,
                    "yield_spread": result.get("yield_spread") is not None,
                }
                _psique_vals = (
                    _finito_o_none(result.get("btc_precio_usd")),
                    _finito_o_none(result.get("btc_vol_24h")),
                    _finito_o_none(result.get("vix")),
                    _finito_o_none(result.get("fear_greed")),
                    _finito_o_none(result.get("yield_spread")),
                    _finito_o_none(result.get("btc_dominance")),
                )
                if any(v is not None for v in _psique_vals):
                    conn.execute(
                        "INSERT OR REPLACE INTO tbl_psique_financiera "
                        "(timestamp_blk, btc_precio_usd, volatilidad_24h, vix, "
                        " fear_greed, yield_spread, btc_dominance, fetch_flags) "
                        "VALUES (?,?,?,?,?,?,?,?)",
                        (
                            ts,
                            _psique_vals[0],
                            _psique_vals[1],
                            _psique_vals[2],
                            _psique_vals[3],
                            _psique_vals[4],
                            _psique_vals[5],
                            json.dumps(_flags, sort_keys=True),
                        ),
                    )
            except Exception as exc:
                logger.warning("Psique persist failed (non-blocking): %s", exc)

            completeness = result.get("delta_data_completeness")
            if completeness is None:
                # D3 (H-FETCH, 2026-12-10): 0.0 = 0/4 fuentes medidas, un
                # valor medido (ratio de fuentes), no un default inventado.
                # Justificación por escrito (alcance del fix): cuando
                # `delta_data_completeness` es None se calcula como
                # `len(sources_ok or []) / 4.0`; 0 de 4 fuentes OK es 0.0,
                # la medida misma. El `or 0.0` era código muerto en ese
                # camino (`0.0 or 0.0` = 0.0) y se quita.
                completeness = len(result.get("sources_ok") or []) / 4.0
            try:
                completeness = float(completeness)
            except (TypeError, ValueError):
                completeness = 0.0
            if not math.isfinite(completeness):
                logger.warning(
                    "delta_data_completeness no finito (%s); cae a 0.0 ts=%s",
                    result.get("delta_data_completeness"), ts,
                )
                completeness = 0.0

            couplings = [
                result.get("cross_coupling"),
                result.get("geo_coupling"),
                result.get("schumann_coupling"),
            ]
            def _f(x):
                # T-2 (2026-11-10): float(nan) es nan y `abs(nan) < 1e-12`
                # es False — el NaN pasaba el filtro anti-basura.
                try:
                    _v = float(x)
                except (TypeError, ValueError):
                    return None
                return _v if math.isfinite(_v) else None
            coup_vals = [_f(c) for c in couplings]
            all_zeroish = all(v is None or abs(v) < 1e-12 for v in coup_vals)
            if completeness <= 0.0 or (all_zeroish and completeness < 0.5):
                logger.warning(
                    "Skip tbl_delta_cross INSERT junk row completeness=%.3f couplings=%s ts=%s",
                    completeness, coup_vals, ts,
                )
                # Commit diferido en la ruta del ciclo: repo._commit() es
                # no-op dentro de defer_commit (commitea al salir del
                # bloque) y commit real fuera de él (igual que save_locf).
                if _propia:
                    conn.commit()
                elif repo is not None:
                    repo._commit()
                return

            # D9 (H-FETCH, 2026-12-10): '' es el valor canónico de "sin
            # régimen" en esta cadena (DDL repository.py:809
            # `regime_label TEXT DEFAULT ''`, default :833, y el propio
            # repositorio hace `(regime_label or "")` en :867). Se
            # documenta, no se cambia.
            regime = result.get("delta_regime_label") or ""
            # D1 (H-FETCH, 2026-12-10): falta de dato = NULL (regla 7 del
            # repo). `delta_confidence` ausente ya no se escribe como 0.0.
            conf = _f(result.get("delta_confidence"))
            if conf is None:
                logger.warning(
                    "delta_confidence ausente (NULL) ts=%s", ts,
                )
            if completeness < 0.5 and regime == "EQUILIBRIUM":
                regime = "INCOMPLETE"
                if conf is not None:
                    conf = min(conf, 0.2)

            # D2 (H-FETCH, 2026-12-10): falta de dato = NULL (regla 7 del
            # repo). `delta_composite_score` ausente ya no se escribe como
            # 0.0 (que parecía "correlación cero medida").
            _composite = _f(result.get("delta_composite_score"))
            if _composite is None:
                logger.warning(
                    "delta_composite_score ausente (NULL) ts=%s", ts,
                )

            conn.execute(
                "INSERT OR REPLACE INTO tbl_delta_cross "
                "(timestamp_blk, cross_coupling, geomagnetic_coupling, schumann_coupling, "
                " sentiment_coupling, composite_score, regime_label, confidence, "
                " data_completeness, geo_kp_max_3d, geo_storm_active, geo_schumann_deviation) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    ts,
                    _f(result.get("cross_coupling")),
                    _f(result.get("geo_coupling")),
                    _f(result.get("schumann_coupling")),
                    None if result.get("fear_greed") is None else abs(float(result["fear_greed"]) - 50) / 50.0,
                    _composite,
                    regime,
                    conf,
                    completeness,
                    _f(result.get("geo_kp_max_3d")),
                    # D8 (H-FETCH, 2026-12-10): 0 = sin tormenta
                    # detectada/medida, convención de toda la cadena (DDL
                    # repository.py:813 `geo_storm_active INTEGER DEFAULT
                    # 0`, default del parámetro :837). Cambiar solo aquí
                    # a NULL sería inconsistente: cualquier INSERT por
                    # `repository.py` sin el parámetro seguiría dando 0.
                    # Se documenta, no se cambia.
                    int(result.get("geo_storm_active") or 0),
                    _f(result.get("geo_schumann_deviation")),
                ),
            )
            if _propia:
                conn.commit()
            elif repo is not None:
                repo._commit()
        finally:
            # La conexión del ciclo es del repo: no se cierra aquí (la
            # usa el resto del ciclo y la commitea defer_commit).
            if _propia:
                conn.close()

    def fetch_space_weather_attention(
        self, schumann_series: Optional[Any] = None
    ) -> Dict[str, Any]:
        """
        Data for space-weather attention (antes `fetch_jupiter_data` —
        renombrado H-JUPITER 2026-11-13: el bot Júpiter está retirado desde
        el 2026-10-18 y el nombre mentía): long-history Kp (GFZ) + GOES
        X-ray + Google Trends / Wikipedia.

        Kp/X-ray are fetched fresh each cycle; Trends/Wikipedia is cached
        for `_TRENDS_TTL_S` to avoid rate-limiting the live loop.
        `schumann_series` (a daily Series from repository.schumann_trend)
        is passed through when the caller has DB access; otherwise the
        attention fetch runs without it.
        """
        kp = fetch_kp_history(days=90)
        xray = fetch_goes_xray()

        trends = None
        trends_fuente = None
        cached = self._cache.get("space_weather_trends")
        age = time.time() - self._cache_ts.get("space_weather_trends", 0)
        if cached and age < self._TRENDS_TTL_S:
            trends = cached.get("trends_df")
            trends_fuente = cached.get("fuente")
            logger.info(
                f"Space-weather trends from cache (age={age / 3600:.1f}h)"
            )
        else:
            # P3 2026-11-13: Wikipedia es el PRIMARIO y pytrends el
            # fallback (orden invertido). pytrends lleva días con HTTP 400
            # (Google cambió el endpoint) y llamarlo primero pagaba una
            # llamada condenada en cada ciclo antes de caer al wiki. Ambos
            # tienen el MISMO contrato [date, solar_interest], pero escala
            # distinta (Trends 0-100, wiki pageviews crudos): la fuente se
            # marca en `trends_fuente` para que la columna no mezcle
            # significados en silencio. Ver api/atencion_wiki.py y
            # BITACORA_2026-10-19. `TrendReq` ya tiene timeout=15 y el
            # breaker manual de google_trends.py limita los reintentos.
            from sentinel_omega.infrastructure.api.atencion_wiki import (
                fetch_atencion_wiki,
            )

            trends = fetch_atencion_wiki()
            if trends is not None:
                trends_fuente = "wiki"
            else:
                trends = fetch_solar_storm_trends(timeframe="today 3-m")
                if trends is not None:
                    trends_fuente = "trends"
                    logger.info(
                        "Atención: Wikipedia sin dato — usando Google "
                        "Trends como fallback (escala 0-100, marcada en fuente)"
                    )
            if trends is not None:
                self._cache["space_weather_trends"] = {
                    "trends_df": trends,
                    "fuente": trends_fuente,
                }
                self._cache_ts["space_weather_trends"] = time.time()

        result = {
            "kp_df": kp,
            "xray_df": xray,
            "trends_df": trends,
            "trends_fuente": trends_fuente,
            "schumann_series": schumann_series,
        }
        n = sum(1 for v in (kp, xray, trends) if v is not None and len(v))
        logger.info(f"Space-weather attention: {n}/3 sources")
        return result
