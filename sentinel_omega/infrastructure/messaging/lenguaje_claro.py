"""Lenguaje claro: lo que el Capitán lee en el teléfono (2026-12-15).

Los nombres internos (`SISMO_M3_obs`, `neutral`, `MODERATE`, `beta2`) viven en
la base y en los contratos; aquí se traducen UNA sola vez para la mini app, las
alertas y los reportes. Regla: lo que no se reconoce se enseña tal cual, nunca
se inventa una traducción; lo que no se midió devuelve ``None``.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

#: Rangos de magnitud de `entrenamiento._event_class`. El segundo valor dice si
#: el sistema se exige atraparlo (piso M5.5) o solo lo observa.
_SISMOS: Dict[str, tuple] = {
    "SISMO_M7": ("sismo M7 o mayor", True),
    "SISMO_M6": ("sismo M6.0–6.9", True),
    "SISMO_M5": ("sismo M5.5–5.9", True),
    "SISMO_M5_low": ("sismo M5.0–5.4", False),
    "SISMO_M4": ("sismo M4.5–4.9", False),
    "SISMO_M4_obs": ("sismo M4.0–4.4", False),
    "SISMO_M3_obs": ("sismo M3.0–3.9", False),
    "SISMO_M2_obs": ("sismo M2.0–2.9", False),
}
_OTROS: Dict[str, str] = {
    "ERUPCION_VEI5": "erupción muy grande (VEI 5 o más)",
    "ERUPCION_VEI4": "erupción grande (VEI 4)",
    "ERUPCION_VEI3": "erupción moderada (VEI 3)",
    "TORMENTA_Kp9": "tormenta solar extrema (Kp 9)",
    "TORMENTA_Kp7": "tormenta solar fuerte (Kp 7–8)",
    "TORMENTA_Kp6": "tormenta solar moderada (Kp 6)",
}

#: Color del sistema (`core.precursor.semaforo`). Amarillo exige un muro.
COLOR_TXT: Dict[str, str] = {
    "VERDE": "En calma",
    "AZUL": "Seguimiento",
    "AMARILLO": "Vigilar",
    "NARANJA": "Aviso",
    "ROJO": "Crítico",
}

#: Banda del ÍNDICE solo (clima espacial). No es el estado del sistema.
NIVEL_TXT: Dict[str, str] = {
    "LOW": "bajo",
    "MODERATE": "medio",
    "HIGH": "alto",
    "CRITICAL": "muy alto",
}

#: Muros: columna de TBL_MURO_EVENTOS → (nombre, qué vigila).
MUROS: Dict[str, tuple] = {
    "wall_geofisico": ("Tierra", "sismos en enjambre y gas volcánico"),
    "wall_atmosferico": ("Atmósfera", "niebla anómala y rayos intensos"),
    "wall_oceanico": ("Océano", "sismos M7 con riesgo de tsunami y huracanes"),
    "wall_solar": ("Sol", "tormentas y perturbación geomagnética"),
}
PRECURSOR_TXT: Dict[str, str] = {
    "SEISMIC_CLUSTER": "enjambre sísmico",
    "VOLCANICO": "gas volcánico",
    "NIEBLA_TULE": "niebla anómala",
    "BLUE_JET": "rayos muy densos",
    "SPRITE_ROJO": "rayos muy energéticos",
    "TSUNAMI": "sismo M7 o mayor poco profundo",
    "HURACAN": "huracán cercano",
    "TORMENTA_SOLAR": "tormenta solar",
    "PERTURBACION_GEOMAGNETICA": "perturbación geomagnética",
    "SCHUMANN": "resonancia Schumann anómala",
    "SILENT_TRIGGER": "calma geomagnética sostenida",
    "GRB": "estallido de rayos gamma",
    "FANTASMA": "índice alto",
    "CORRELACION_FINANCIERA": "tensión en los mercados",
}

_SENAL_TXT: Dict[str, str] = {
    "neutral": "Calma",
    "calma": "Calma",
    "watch": "Atento",
    "alert": "Alerta",
    "alerta": "Alerta",
    "critical": "Crítico",
}

#: Qué mira cada bot, en orden de lectura (el Padre decide, va primero).
BOTS: Dict[str, Dict[str, str]] = {
    "padre": {"nombre": "Padre", "mira": "decide con lo que dicen los demás"},
    "alfa1": {"nombre": "Alfa-1", "mira": "viento solar"},
    "alfa2": {"nombre": "Alfa-2", "mira": "calor visto por satélite"},
    "beta1": {"nombre": "Beta-1", "mira": "resonancia Schumann"},
    "beta2": {"nombre": "Beta-2", "mira": "atmósfera"},
    "delta": {"nombre": "Delta", "mira": "mercados financieros"},
    "omega": {"nombre": "Omega", "mira": "clima espacial completo"},
    "loki": {"nombre": "Loki", "mira": "rotación del Sol y tormentas"},
}


def precursor_txt(tipo: Any) -> Optional[str]:
    return PRECURSOR_TXT.get(str(tipo), str(tipo)) if tipo else None


def evento_txt(clase: Any) -> Optional[str]:
    """`SISMO_M5_low` → «sismo M5.0–5.4». Desconocido → tal cual."""
    if clase is None or clase == "":
        return None
    c = str(clase)
    if c in _SISMOS:
        return _SISMOS[c][0]
    return _OTROS.get(c, c)


def evento_exigible(clase: Any) -> Optional[bool]:
    """¿Está sobre el piso de predicción (M5.5)? ``None`` si no es sismo."""
    fila = _SISMOS.get(str(clase))
    return fila[1] if fila else None


def nivel_txt(nivel: Any) -> Optional[str]:
    if not nivel:
        return None
    return NIVEL_TXT.get(str(nivel).upper(), str(nivel))


def senal_txt(senal: Any) -> Optional[str]:
    if not senal:
        return None
    return _SENAL_TXT.get(str(senal).lower(), str(senal))


def clase_goes(flujo_wm2: Any) -> Optional[str]:
    """Clase de rayos X completa (A–X con decimal). 9.8e-7 W/m² → «B9.8».

    `goes_clase` del snapshot solo conoce C/M/X: un Sol tranquilo (A o B) salía
    como «—», idéntico a no haber medido.
    """
    try:
        f = float(flujo_wm2)
    except (TypeError, ValueError):
        return None
    if not 0.0 < f < float("inf"):
        return None
    letras = "ABCMX"
    i = next((k for k in (4, 3, 2, 1) if f >= 10.0 ** (k - 8)), 0)
    mantisa = round(f / 10.0 ** (i - 8), 1)
    if mantisa >= 10.0 and i < 4:      # 9.99e-7 se lee «C1.0», no «B10.0»
        i, mantisa = i + 1, 1.0
    return f"{letras[i]}{mantisa:.1f}"


def resumen_ahora(snap: Dict[str, Any]) -> list:
    """Frases cortas de «qué está pasando», a partir del snapshot.

    Solo enuncia lo que el snapshot trae; una pieza ausente se omite o se dice
    ausente, nunca se completa.
    """
    frases = []
    sem = snap.get("semaforo") or {}
    f, muros, sim = sem.get("fantasma"), sem.get("muros"), sem.get("similitud")
    if sem.get("color") is None:
        frases.append("Sin lectura de muros ni de índice en el último ciclo.")
    else:
        partes = ["muros sin lectura" if muros is None else
                  f"{muros} de {sem['total_muros']} muros activos"]
        if f is not None:
            banda = nivel_txt((snap.get("ciclo") or {}).get("nivel_riesgo"))
            partes.append(f"índice {banda or 'en'} ({float(f):.1f})")
        if sim is not None:
            partes.append(f"parecido máximo de {float(sim) * 100:.0f} %")
        frases.append(", ".join(partes).capitalize() + ".")
        if sem["color"] == "AZUL" and not muros:
            frases.append("Pasa a «Vigilar» cuando se active al menos un muro.")
    padre = next((b for b in snap.get("bots") or []
                  if b.get("bot") == "padre"), None)
    if padre and padre.get("senal_txt"):
        conf = padre.get("confianza")
        frases.append(
            f"El Padre dice «{padre['senal_txt']}»"
            + (f" con {float(conf) * 100:.0f} % de confianza."
               if conf is not None else ", sin confianza medida."))
    senales = snap.get("senales")
    if senales:
        zonas = len({s.get("id_nodo") for s in senales})
        fuertes = sum(1 for s in senales if s.get("exigible"))
        frases.append(
            ("1 zona se parece" if zonas == 1 else f"{zonas} zonas se parecen")
            + " a lo que hubo antes de otros eventos; "
            + (f"{fuertes} de las {len(senales)} señales apuntan a M5.5 o más."
               if fuertes else "ninguna señal apunta a un sismo de M5.5 o más."))
    elif senales is not None:
        frases.append("Ninguna zona se parece ahora a lo que hubo antes de "
                      "otros eventos.")
    return frases
