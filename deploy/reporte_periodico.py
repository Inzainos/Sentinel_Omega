"""
Reportes periódicos de Sentinel Omega — comparativo diario, semanal y mensual.

Uso (lo agenda rutinas_locales.sh, timer cada 15 min):
  python deploy/reporte_periodico.py --comparativo   # 12pm/12am MX: hoy vs ayer
  python deploy/reporte_periodico.py --semanal       # domingo 12:15 MX
  python deploy/reporte_periodico.py --mensual       # día 1 del mes, 0 h MX (cubre el mes recién terminado)

Cada reporte:
  - Se escribe en estado/ (versionado por el vigilante).
  - Genera gráficas PNG (matplotlib, fail-soft si no está) en estado/graficas/.
  - Se envía por Telegram (vía Consenso Vigilante) con las gráficas adjuntas.
"""

import argparse
import sqlite3
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from deploy.aciertos_reporte import obtener_estadisticas_aciertos
from sentinel_omega.core.precursor.baseline import (
    BLANCO_REPORTE_MAGNITUD,
    BLANCO_REPORTE_VENTANA_H,
    evaluar_veredictos,
)
# D1 2026-11-12: los umbrales del Fantasma se LEEN del motor, no se
# copian. (generar_reporte.py ya lo hacía así; este archivo no.)
from sentinel_omega.core.precursor.risk_calculator import (
    RISK_THRESHOLDS as _UMB,
    classify_risk,
)

DB_DEFAULT = str(RAIZ / "sentinel_omega" / "data" / "SENTINEL_OMEGA_PRO.db")
DIR_ESTADO = RAIZ / "estado"
DIR_GRAFICAS = DIR_ESTADO / "graficas"

MX_UTC_OFFSET = -6  # CDMX, sin horario de verano desde 2022

# Paleta sobria (una sola familia de azules para magnitud, gris para contexto,
# rojo reservado a lo crítico — nunca arcoíris).
COLOR_SERIE = "#2563a8"
COLOR_CONTEXTO = "#9aa5b1"
COLOR_CRITICO = "#b3261e"


def _ahora_mx() -> datetime:
    return datetime.now(timezone.utc) + timedelta(hours=MX_UTC_OFFSET)


def _dias_resumen(conn, n_dias: int):
    """Series diarias combinando tbl_resumen_diario (compactado) y TBL_CICLOS
    (días aún no barridos) — lo compactado no se pierde, se resume."""
    desde = (_ahora_mx() - timedelta(days=n_dias)).strftime("%Y-%m-%d")
    filas = {
        d: {"dia": d, "n_ciclos": n, "fantasma_media": fm, "fantasma_max": fx,
            "breaches": b, "alertas": a, "senal": s}
        for d, n, fx, fm, b, a, s in conn.execute(
            "SELECT dia, n_ciclos, fantasma_max, fantasma_media, breaches, "
            "alertas, senal_dominante FROM tbl_resumen_diario "
            "WHERE dia >= ? ORDER BY dia", (desde,))
    }
    for d, n, fm, fx, b, a in conn.execute(
        "SELECT date(timestamp, 'unixepoch'), COUNT(*), AVG(fantasma), "
        "MAX(fantasma), SUM(muro_breach), SUM(alerts_dispatched) "
        "FROM TBL_CICLOS WHERE date(timestamp,'unixepoch') >= ? "
        "GROUP BY 1 ORDER BY 1", (desde,)
    ):
        if d not in filas:
            filas[d] = {"dia": d, "n_ciclos": n, "fantasma_media": fm,
                        "fantasma_max": fx, "breaches": b or 0,
                        "alertas": a or 0, "senal": ""}
    return [filas[d] for d in sorted(filas)]


def _viva_en_rango(conn, desde_ts: float, hasta_ts: float):
    """Asertividad viva del rango, Y SU GANANCIA. Nunca una sin la otra.

    Dos cosas que faltaban (2026-10-08):

    1. **El filtro `en_vivo`.** `CLAUDE.md` lo dice como trampa de dato: la
       vista `viva_real` es solo `fase='viva'`, no filtra `en_vivo`, y arrastra
       los 603 veredictos duplicados del 27-sep. Hoy no cambia el numero ---
       medido: 324 filas, todas con `en_vivo=1` --- pero es el seguro para
       cuando vuelvan, y la regla pide el filtro en TODA metrica de
       asertividad.
    2. **La ganancia.** `CLAUDE.md`: «La asertividad nunca se muestra sola:
       cuenta como acierto cada silencio en calma y excluye los falsos
       positivos del denominador. Va siempre junto a `ganancia_real`
       (Molchan)». Este reporte la ponia SOLA en la «Lectura rapida», que es
       la primera linea que alguien lee.
    """
    filas = conn.execute(
        "SELECT verdad, resultado FROM viva_real "
        "WHERE resultado != 'PENDIENTE' AND COALESCE(en_vivo, 1) = 1 "
        "AND timestamp >= ? AND timestamp < ?", (desde_ts, hasta_ts)).fetchall()
    tot = len(filas)
    if not tot:
        return None, 0, None
    aciertos = sum(1 for _, r in filas if r == "ACIERTO")
    ganancia = muda = None
    con_evento = None
    try:
        m = evaluar_veredictos([(v or "", r or "") for v, r in filas])
        if m is not None:
            ganancia = m.ganancia
            muda = m.asertividad_muda
            con_evento = m.con_evento
    except Exception:  # noqa: BLE001 — el reporte sale igual, sin ganancia
        pass
    return aciertos / tot, tot, {"ganancia": ganancia, "muda": muda,
                                 "con_evento": con_evento}


def _grafica_serie(dias, campo, titulo, ylabel, nombre, resalta_max=False):
    """Gráfica de línea sobria: una serie, un color, grid tenue."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return None
    if len(dias) < 2:
        return None
    xs = [d["dia"][5:] for d in dias]          # MM-DD
    ys = [d.get(campo) or 0 for d in dias]

    fig, ax = plt.subplots(figsize=(8, 3.2), dpi=120)
    ax.plot(xs, ys, color=COLOR_SERIE, linewidth=2, marker="o",
            markersize=4, zorder=3)
    if resalta_max and ys:
        i = ys.index(max(ys))
        ax.plot(xs[i], ys[i], "o", color=COLOR_CRITICO, markersize=7,
                zorder=4)
        ax.annotate(f"{ys[i]:.1f}", (xs[i], ys[i]), textcoords="offset points",
                    xytext=(0, 8), ha="center", fontsize=8,
                    color=COLOR_CRITICO)
    ax.set_title(titulo, fontsize=11, loc="left")
    ax.set_ylabel(ylabel, fontsize=9)
    ax.grid(axis="y", color=COLOR_CONTEXTO, alpha=0.25, linewidth=0.7)
    for lado in ("top", "right"):
        ax.spines[lado].set_visible(False)
    ax.tick_params(labelsize=8)
    if len(xs) > 14:
        ax.set_xticks(xs[:: max(1, len(xs) // 10)])
    fig.tight_layout()
    DIR_GRAFICAS.mkdir(parents=True, exist_ok=True)
    ruta = DIR_GRAFICAS / nombre
    fig.savefig(ruta)
    plt.close(fig)
    return ruta


def _delta_txt(hoy, ayer, fmt="{:+.1f}"):
    if hoy is None or ayer is None:
        return "—"
    d = hoy - ayer
    flecha = "▲" if d > 0 else ("▼" if d < 0 else "＝")
    return f"{flecha} {fmt.format(d)}"


def _barra(pct: float, ancho: int = 10) -> str:
    """Barra visual ▓▓▓░░ para porcentajes."""
    if pct is None:
        return ""
    llenos = round(max(0.0, min(1.0, pct)) * ancho)
    return "▓" * llenos + "░" * (ancho - llenos)


def _nivel_fantasma(v) -> str:
    """Etiqueta de riesgo del índice Fantasma (escala del MOTOR,
    D1 2026-11-12: 11.5/28.6/77.7, percentiles 50/90/98)."""
    if v is None:
        return "—"
    nivel = classify_risk(float(v))
    return {"LOW": "LOW · calma", "MODERATE": "MODERATE · atención",
            "HIGH": "HIGH · avisar",
            "CRITICAL": "CRITICAL · protocolo"}[nivel]

def _seccion_cobertura_schumann(conn) -> list:
    """Cobertura Schumann (D4 H3, 2026-11-12): días con dato vs NULL, último
    día con dato, fuente del corte. Fail-soft: si la tabla no existe, lo dice
    en vez de romper el reporte. NULL es ausencia, no cero (D4)."""
    hoy = _ahora_mx().strftime("%Y-%m-%d")
    try:
        tot, con_dato, sin_dato = conn.execute(
            "SELECT COUNT(*), "
            "SUM(CASE WHEN actividad IS NOT NULL THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN actividad IS NULL THEN 1 ELSE 0 END) "
            "FROM tbl_schumann_diario"
        ).fetchone()
        ult = conn.execute(
            "SELECT fecha, actividad, fuente FROM tbl_schumann_diario "
            "WHERE actividad IS NOT NULL ORDER BY fecha DESC LIMIT 1"
        ).fetchone()
        ult_corte = conn.execute(
            "SELECT fecha, actividad, fuente FROM tbl_schumann_diario "
            "ORDER BY fecha DESC LIMIT 1"
        ).fetchone()
        n_hz, n_prec = conn.execute(
            "SELECT SUM(CASE WHEN schumann_hz IS NOT NULL THEN 1 ELSE 0 END), "
            "COUNT(*) FROM TBL_PRECURSORES_COSMICOS"
        ).fetchone()
    except Exception:
        return ["## 📻 Cobertura Schumann", "",
                "Sin datos de cobertura (tabla `tbl_schumann_diario` no "
                "disponible en esta DB).", ""]
    tot = tot or 0
    con_dato = con_dato or 0
    sin_dato = sin_dato or 0
    lineas = ["## 📻 Cobertura Schumann — días con dato vs NULL (D4)", ""]
    lineas.append(
        f"Corte diario (`tbl_schumann_diario`): **{tot} días** registrados, "
        f"**{con_dato} con dato** / **{sin_dato} NULL**.")
    if ult:
        try:
            dias_sin = (datetime.strptime(hoy, "%Y-%m-%d").date()
                        - datetime.strptime(ult[0], "%Y-%m-%d").date()).days
        except Exception:
            dias_sin = None
        estado = ("🟢 LIVE — el corte es de hoy" if ult[0] == hoy else
                  f"sin dato desde hace {dias_sin} días" if dias_sin is not None else
                  "sin dato reciente")
        lineas.append(
            f"Último día con dato: **{ult[0]}** ({ult[1]:.2f} %, fuente "
            f"`{ult[2] or '—'}`) — {estado}.")
    else:
        lineas.append("Último día con dato: — (ningún día con dato registrado).")
    if ult_corte:
        act = f"{ult_corte[1]:.2f} %" if ult_corte[1] is not None else "NULL"
        lineas.append(
            f"Último corte registrado: **{ult_corte[0]}** (fuente "
            f"`{ult_corte[2] or '—'}`, actividad {act}).")
    lineas.append(
        f"`schumann_hz` en `TBL_PRECURSORES_COSMICOS`: **{n_hz or 0} no-nulos "
        f"de {n_prec or 0}** — la regla Schumann sigue deshabilitada "
        f"(ítem 19) mientras no haya Hz calibrada.")
    lineas.append("")
    return lineas




# Glosario común: hace el reporte legible para cualquiera, no solo para el operador.
# P-CV-1 (2026-11-13): el muro financiero se retiró con D11 (2026-11-12):
# son 4 paredes, no 5. El glosario va al pie del comparativo, del semanal
# y del mensual (lineas += ["", GLOSARIO]): un solo literal, tres salidas.
GLOSARIO = f"""## ℹ️ Cómo leer este reporte

- **Fantasma** — índice de *riesgo cósmico* (TITAN V32). **No es un sismo**: mide la
  tensión del sistema combinando campo magnético (Bz), viento solar, resonancia
  Schumann, presión y más. Escala del MOTOR (D1 2026-11-12, percentiles
  50/90/98): **LOW <11.5** (calma) · **MODERATE 11.5–28.6** (atención)
  · **HIGH 28.6–77.7** (avisar) · **CRITICAL ≥77.7** (protocolo).
- **Muro de los 4** — cuatro "paredes" de correlación (geofísica, atmosférica,
  oceánica y solar/geomagnética). Hay *breach* cuando **3 o más** se activan a la vez.
- **Asertividad viva** — de las predicciones ya verificadas contra la realidad (USGS),
  qué porcentaje resultó **ACIERTO**. El conteo impreso conserva la `ventana_h`
  almacenada en cada fila; no es todavía un filtro de **M>={BLANCO_REPORTE_MAGNITUD:.1f}
  dentro de {BLANCO_REPORTE_VENTANA_H} h** ni una relabelización del histórico.
  Ese es el blanco objetivo para reportes nuevos. El umbral del muro no cambia.
  El Juez audita aparte (nunca predice).
- **Cimática** — patrones de telemetría que el sistema ve repetirse; si un patrón
  antecede a un evento real se etiqueta con su clase (SISMO_M4…M7, ERUPCION_VEI…).
  La frecuencia es cuántas veces se ha visto ese patrón.
- **Anticipación** — días de adelanto promedio entre la señal y el evento.
"""


def _gan_txt(m) -> str:
    """La ganancia, o el comparador que la sustituye cuando no hay eventos."""
    if not isinstance(m, dict):
        return "—" if m is None else f"{m:.2f}×"
    g, muda, con_ev = m.get("ganancia"), m.get("muda"), m.get("con_evento")
    if g is not None:
        return f"{g:.2f}×"
    if con_ev == 0:
        return ("sin eventos" if muda is None
                else f"sin eventos (callarse: {muda:.0%})")
    return "—"


def _lectura_rapida(fant_media, breaches, viva, ganancia=None) -> str:
    """Una línea en lenguaje llano que resume el estado del periodo.

    La asertividad va SIEMPRE con su ganancia. Sola es engañosa: cuenta como
    acierto cada silencio en calma, que es casi todo el tiempo. Una ganancia
    <= 1x significa que alarmar a ciegas lo habría hecho igual de bien.
    """
    # D1 2026-11-12: "en calma" es la banda LOW del motor (<11.5).
    # El 15 anterior era el HIGH de V32.
    tranquilo = (fant_media or 0) < _UMB["MODERATE"] and not breaches
    partes = [f"el sistema estuvo **{'en calma' if tranquilo else 'inquieto'}**"]
    if fant_media is not None:
        partes.append(f"Fantasma medio **{fant_media:.1f}** ({_nivel_fantasma(fant_media)})")
    partes.append("Muro **sin roturas**" if not breaches else f"Muro con **{breaches} breach(es)**")
    m = ganancia if isinstance(ganancia, dict) else {"ganancia": ganancia}
    g, muda, con_ev = m.get("ganancia"), m.get("muda"), m.get("con_evento")
    if viva is not None:
        if g is not None:
            juicio = "no supera al azar" if g <= 1.0 else "aporta"
            partes.append(f"asertividad viva **{viva:.0%}** con ganancia "
                          f"**{g:.2f}×** ({juicio})")
        elif con_ev == 0:
            # La ganancia es indefinida con todo derecho: sin un solo evento en
            # la ventana no hay nada que detectar, asi que «mejor que el azar»
            # no significa nada. Pero el comparador honesto SI existe, y es
            # devastador: `asertividad_muda` es lo que habria sacado un bot que
            # se calla. Medido el 2026-10-08: el sistema 56 %, callarse 100 %.
            extra = "" if muda is None else f"; **callarse habría dado {muda:.0%}**"
            partes.append(f"asertividad viva **{viva:.0%}** — pero **no hubo "
                          f"ningún evento que detectar** en el periodo, así que "
                          f"la ganancia es indefinida{extra}")
        else:
            partes.append(f"asertividad viva **{viva:.0%}** (sin ganancia "
                          "medida: no se puede leer sola)")
    return "> **Lectura rápida:** " + " · ".join(partes) + "."


def _grafica_aciertos_pastel(stats: dict, nombre: str) -> str:
    """Gráfica de pastel: Aciertos vs Fallos vs Falsos Positivos."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return ""

    aciertos = stats["aciertos_totales"] or 0
    fallos = stats["fallos_totales"] or 0
    falsos = stats["falsos_positivos_totales"] or 0

    if aciertos + fallos + falsos == 0:
        return ""

    fig, ax = plt.subplots(figsize=(7, 5), dpi=120)
    sizes = [aciertos, fallos, falsos]
    labels = [f"Aciertos\n{aciertos}", f"Fallos\n{fallos}", f"Falsos positivos\n{falsos}"]
    colors = ["#059669", "#dc2626", "#f59e0b"]  # verde, rojo, ámbar

    wedges, texts, autotexts = ax.pie(
        sizes, labels=labels, colors=colors, autopct="%1.1f%%",
        startangle=90, textprops={"fontsize": 9, "weight": "bold"}
    )
    for autotext in autotexts:
        autotext.set_color("white")
        autotext.set_fontsize(8)

    ax.set_title("Distribución de Veredictos", fontsize=11, weight="bold", pad=20)
    fig.tight_layout()
    DIR_GRAFICAS.mkdir(parents=True, exist_ok=True)
    ruta = DIR_GRAFICAS / nombre
    fig.savefig(ruta)
    plt.close(fig)
    return str(ruta)


def _grafica_aciertos_barras(stats: dict, nombre: str) -> str:
    """Gráfica de barras: Tasa de acierto por bot."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return ""

    if not stats.get("por_bot"):
        return ""

    bots = list(stats["por_bot"].keys())
    tasas = [stats["por_bot"][bot]["tasa_acierto"] * 100 for bot in bots]

    fig, ax = plt.subplots(figsize=(8, 4), dpi=120)
    bars = ax.barh(bots, tasas, color=COLOR_SERIE, height=0.6)

    # Anotar porcentajes
    for i, (bar, tasa) in enumerate(zip(bars, tasas)):
        ax.text(tasa + 1, bar.get_y() + bar.get_height() / 2,
                f"{tasa:.0f}%", va="center", fontsize=9, weight="bold")

    ax.set_xlabel("Tasa de acierto (%)", fontsize=9)
    ax.set_title("Desempeño por Bot", fontsize=11, weight="bold")
    ax.set_xlim(0, 110)
    ax.grid(axis="x", color=COLOR_CONTEXTO, alpha=0.3, linewidth=0.7)
    for lado in ("top", "right"):
        ax.spines[lado].set_visible(False)

    fig.tight_layout()
    DIR_GRAFICAS.mkdir(parents=True, exist_ok=True)
    ruta = DIR_GRAFICAS / nombre
    fig.savefig(ruta)
    plt.close(fig)
    return str(ruta)


def _seccion_aciertos(db_path: str, dias: int, titulo: str) -> tuple:
    """Genera sección de aciertos con gráficas para reportes periódicos.

    Retorna: (markdown_text, list_of_image_paths)
    """
    try:
        stats = obtener_estadisticas_aciertos(db_path, dias)
    except Exception:
        return "", []

    if stats["total_predicciones"] == 0:
        return f"## ✅ {titulo}\n\n**No hay predicciones auditadas en este período.**\n", []

    imagenes = []
    lineas = [
        f"## ✅ {titulo}",
        "",
        "| Métrica | Valor |",
        "|---------|-------|",
        f"| **Aciertos** | {stats['aciertos_totales']} |",
        f"| **Fallos** | {stats['fallos_totales']} |",
        f"| **Falsos positivos** | {stats['falsos_positivos_totales']} |",
        f"| **Tasa de acierto** | {stats['tasa_acierto_global']:.1%} `{_barra(stats['tasa_acierto_global'], 12)}` |",
        f"| **Total predicciones** | {stats['total_predicciones']} |",
        "",
    ]

    # Gráfica de pastel
    sufijo = f"aciertos_{dias}d_pastel.png"
    grafica_pastel = _grafica_aciertos_pastel(stats, sufijo)
    if grafica_pastel:
        imagenes.append(grafica_pastel)
        lineas.append(f"![Distribución de veredictos](graficas/{sufijo})")
        lineas.append("")

    if stats["por_bot"]:
        lineas += [
            "### 🤖 Desempeño por Bot",
            "",
            "| Bot | Aciertos | Tasa | Confianza | Anticipación |",
            "|-----|----------|------|-----------|---------------|",
        ]
        for bot, datos in stats["por_bot"].items():
            tasa_bot = datos["tasa_acierto"]
            conf = datos["confianza_promedio"] or 0
            dias_ant = datos["dias_anticipacion_promedio"] or 0
            lineas.append(
                f"| {bot} | {datos['aciertos']}/{datos['total']} | "
                f"{tasa_bot:.0%} `{_barra(tasa_bot, 8)}` | "
                f"{conf:.2f} | {dias_ant:.1f}d |"
            )
        lineas.append("")

        # Gráfica de barras
        sufijo_barras = f"aciertos_{dias}d_barras.png"
        grafica_barras = _grafica_aciertos_barras(stats, sufijo_barras)
        if grafica_barras:
            imagenes.append(grafica_barras)
            lineas.append(f"![Desempeño por bot](graficas/{sufijo_barras})")
            lineas.append("")

    return "\n".join(lineas), imagenes


def comparativo(conn) -> tuple:
    """Hoy vs ayer (corre 12pm y 12am hora MX)."""
    ahora = _ahora_mx()
    dias = _dias_resumen(conn, 3)
    hoy_str = ahora.strftime("%Y-%m-%d")
    ayer_str = (ahora - timedelta(days=1)).strftime("%Y-%m-%d")
    hoy = next((d for d in dias if d["dia"] == hoy_str), None)
    ayer = next((d for d in dias if d["dia"] == ayer_str), None)

    ts_hoy0 = datetime(ahora.year, ahora.month, ahora.day,
                       tzinfo=timezone.utc).timestamp() - MX_UTC_OFFSET * 3600
    viva_hoy, n_hoy, gan_hoy = _viva_en_rango(conn, ts_hoy0, ts_hoy0 + 86400)
    viva_ayer, n_ayer, gan_ayer = _viva_en_rango(conn, ts_hoy0 - 86400, ts_hoy0)

    cim = conn.execute(
        "SELECT COUNT(*), SUM(primera_vez >= datetime('now','-1 day')) "
        "FROM tbl_cimatica_patrones").fetchone()

    def _v(d, k):
        return d.get(k) if d else None

    # GOES X-ray (Alfa-2 solar) — últimas 24 h
    cim_goes = ""  # M2: default ANTES del try; si la ventana 24 h esta vacia,
    # goes_row=(None, None) no asigna y no hay excepcion -> el 'if cim_goes:'
    # de abajo levantaba UnboundLocalError. Con el default, ventana vacia
    # simplemente no agrega seccion (variante Datos: renderizar 'SIN DATO').
    try:
        goes_row = conn.execute(
            "SELECT MAX(flux_max), MAX(timestamp_blk) FROM tbl_xray_vivo "
            "WHERE banda='0.1-0.8nm' "
            "AND timestamp_blk >= datetime('now', '-24 hours')"
        ).fetchone()
        if goes_row and goes_row[0] is not None:
            flux_max = float(goes_row[0])
            goes_ts = goes_row[1]
            if flux_max >= 1e-6:
                clase = "X" if flux_max >= 1e-4 else "M" if flux_max >= 1e-5 else "C"
                emoji = "☀️" if clase in ("M", "X") else "🌤️"
                cim_goes = f"## {emoji} GOES X-ray — Fulguración solar (Alfa-2)\n\n"
                cim_goes += f"> Clase NOAA: **{clase}** (flux máx {flux_max:.1e} W/m²) a las {goes_ts}.\n"
                cim_goes += f"> **M-class → WATCH**, **X-class → ALERT** (Alfa-2 vivo desde 2026-10-18).\n"
            else:
                cim_goes = f"## 🌤️ GOES X-ray — Sin fulguración significativa\n\n"
                cim_goes += f"> Flux máx 24 h: **{flux_max:.1e} W/m²** a las {goes_ts} (< clase C).\n"
    except Exception:
        cim_goes = ""

    # Alfa-2 Térmico — anomalías por precedente de zona
    try:
        cob = conn.execute(
            "SELECT zona, thermal_anomalies, coverage_score, clear_passes, total_passes "
            "FROM tbl_cobertura_satelital "
            "WHERE timestamp_blk = (SELECT MAX(timestamp_blk) FROM tbl_cobertura_satelital)"
        ).fetchall()
        if cob:
            zonas_sp = [(r[0], r[1], r[2], r[3], r[4]) for r in cob if r[1] and r[1] > 0]
            if zonas_sp:
                cim_alfa2 = "## 🛰️ Alfa-2 · Anomalías térmicas por precedente de zona\n\n"
                cim_alfa2 += "| Zona | Anomalías | Cobertura | Pases limpios / totales |\n"
                cim_alfa2 += "|---|---:|---:|---:|\n"
                for z, anom, cov, clear, tot in zonas_sp:
                    cim_alfa2 += f"| {z} | **{anom}** | {cov:.2f} | {clear} / {tot} |\n"
            else:
                cim_alfa2 = ""
        else:
            cim_alfa2 = ""
    except Exception:
        cim_alfa2 = ""

    lineas = [
        f"# 🔄 Comparativo diario — {hoy_str} vs {ayer_str}",
        f"*Corte {ahora.strftime('%H:%M')} hora MX*", "",
        "| Métrica | Hoy | Ayer | Cambio |",
        "|---|---:|---:|---:|",
        f"| Fantasma medio | {(_v(hoy,'fantasma_media') or 0):.1f} | "
        f"{(_v(ayer,'fantasma_media') or 0):.1f} | "
        f"{_delta_txt(_v(hoy,'fantasma_media'), _v(ayer,'fantasma_media'))} |",
        f"| Fantasma máx | {(_v(hoy,'fantasma_max') or 0):.1f} | "
        f"{(_v(ayer,'fantasma_max') or 0):.1f} | "
        f"{_delta_txt(_v(hoy,'fantasma_max'), _v(ayer,'fantasma_max'))} |",
        f"| Ciclos corridos | {_v(hoy,'n_ciclos') or 0} | "
        f"{_v(ayer,'n_ciclos') or 0} | "
        f"{_delta_txt(_v(hoy,'n_ciclos'), _v(ayer,'n_ciclos'), '{:+.0f}')} |",
        f"| Breaches del Muro | {_v(hoy,'breaches') or 0} | "
        f"{_v(ayer,'breaches') or 0} | "
        f"{_delta_txt(_v(hoy,'breaches'), _v(ayer,'breaches'), '{:+.0f}')} |",
        f"| Asertividad viva (resuelta en el día) | "
        f"{f'{viva_hoy:.0%} (n={n_hoy})' if viva_hoy is not None else '—'} | "
        f"{f'{viva_ayer:.0%} (n={n_ayer})' if viva_ayer is not None else '—'} | "
        f"{_delta_txt(viva_hoy, viva_ayer, '{:+.0%}') if None not in (viva_hoy, viva_ayer) else '—'} |",
        # La ganancia va PEGADA a la asertividad, nunca en otra parte del
        # reporte: leer el 97 % sin el 1,04x es lo que sostuvo la idea de que
        # el sistema acertaba.
        f"| …y su ganancia (Molchan) | {_gan_txt(gan_hoy)} | "
        f"{_gan_txt(gan_ayer)} | "
        f"{_delta_txt(gan_hoy.get('ganancia'), gan_ayer.get('ganancia'), '{:+.2f}') if gan_hoy and gan_ayer and None not in (gan_hoy.get('ganancia'), gan_ayer.get('ganancia')) else '—'} |",
        f"| Patrones cimáticos (total / nuevos 24h) | "
        f"{cim[0]} | — | +{cim[1] or 0} |",
        "",
        _lectura_rapida(_v(hoy, "fantasma_media"), _v(hoy, "breaches"), viva_hoy,
                        gan_hoy), "",
    ]

    if cim_goes:
        lineas.append(cim_goes)
        lineas.append("")
    if cim_alfa2:
        lineas.append(cim_alfa2)
        lineas.append("")

    aciertos_sec, aciertos_imgs = _seccion_aciertos(DB_DEFAULT, 1, "Aciertos — Últimas 24 horas")
    if aciertos_sec:
        lineas.append(aciertos_sec)

    grafica = _grafica_serie(
        _dias_resumen(conn, 7), "fantasma_media",
        "Fantasma medio — últimos 7 días", "índice fantasma",
        "comparativo_fantasma.png", resalta_max=True)
    if grafica:
        lineas.append("![Fantasma 7 días](graficas/comparativo_fantasma.png)")
    lineas += [""] + _seccion_cobertura_schumann(conn)
    lineas += ["", GLOSARIO]
    ruta = DIR_ESTADO / "REPORTE_COMPARATIVO.md"
    ruta.write_text("\n".join(lineas), encoding="utf-8")

    adjuntos = [str(grafica)] if grafica else []
    adjuntos.extend(aciertos_imgs)
    return ruta, lineas, adjuntos


def _resumen_rango(conn, n_dias, titulo, archivo, prefijo_grafica):
    ahora = _ahora_mx()
    dias = _dias_resumen(conn, n_dias)
    ahora_ts = datetime.now(timezone.utc).timestamp()
    viva, n_viva, gan_viva = _viva_en_rango(conn, ahora_ts - n_dias * 86400, ahora_ts)

    cim = conn.execute(
        "SELECT ambito, COUNT(*), MAX(frecuencia) FROM tbl_cimatica_patrones "
        "GROUP BY ambito").fetchall()
    consistentes = conn.execute(
        "SELECT patron_id, ambito, id_nodo, event_class, frecuencia "
        "FROM tbl_cimatica_patrones WHERE frecuencia >= 3 "
        "ORDER BY frecuencia DESC LIMIT 10").fetchall()

    tot_ciclos = sum(d["n_ciclos"] or 0 for d in dias)
    tot_breach = sum(d["breaches"] or 0 for d in dias)
    fant = [d["fantasma_media"] for d in dias if d["fantasma_media"]]
    fant_media_val = (sum(fant) / len(fant)) if fant else None

    lineas = [
        f"# {titulo}",
        f"*Generado {ahora.strftime('%Y-%m-%d %H:%M')} hora MX — "
        f"ventana {n_dias} días*", "",
        _lectura_rapida(fant_media_val, tot_breach, viva, gan_viva), "",
        "## Resumen",
        f"- Ciclos corridos: **{tot_ciclos}**",
        f"- Fantasma medio del periodo: "
        f"**{(sum(fant)/len(fant)):.1f}**" if fant else
        "- Fantasma medio del periodo: —",
        f"- Fantasma máximo: "
        f"**{max((d['fantasma_max'] or 0) for d in dias):.1f}**"
        if dias else "- Fantasma máximo: —",
        f"- Breaches del Muro: **{tot_breach}**",
        f"- Asertividad viva del periodo: "
        f"**{f'{viva:.0%}' if viva is not None else '—'}** "
        f"(n={n_viva} resueltas)",
        "",
    ]

    # GOES X-ray (Alfa-2 solar) — últimas 24 h
    try:
        goes_row = conn.execute(
            "SELECT MAX(flux_max), MAX(timestamp_blk) FROM tbl_xray_vivo "
            "WHERE banda='0.1-0.8nm' "
            "AND timestamp_blk >= datetime('now', '-24 hours')"
        ).fetchone()
        if goes_row and goes_row[0] is not None:
            flux_max = float(goes_row[0])
            goes_ts = goes_row[1]
            if flux_max >= 1e-6:
                clase = "X" if flux_max >= 1e-4 else "M" if flux_max >= 1e-5 else "C"
                emoji = "☀️" if clase in ("M", "X") else "🌤️"
                lineas.append(f"## {emoji} GOES X-ray — Fulguración solar (Alfa-2)")
                lineas.append("")
                lineas.append(f"> Clase NOAA: **{clase}** (flux máx {flux_max:.1e} W/m²) a las {goes_ts}.")
                lineas.append(f"> **M-class → WATCH**, **X-class → ALERT** (Alfa-2 vivo desde 2026-10-18).")
                lineas.append("")
            else:
                lineas.append(f"## 🌤️ GOES X-ray — Sin fulguración significativa")
                lineas.append("")
                lineas.append(f"> Flux máx 24 h: **{flux_max:.1e} W/m²** a las {goes_ts} (< clase C).")
                lineas.append("")
    except Exception:
        pass

    # Alfa-2 Térmico — anomalías por precedente de zona
    try:
        cob = conn.execute(
            "SELECT zona, thermal_anomalies, coverage_score, clear_passes, total_passes "
            "FROM tbl_cobertura_satelital "
            "WHERE timestamp_blk = (SELECT MAX(timestamp_blk) FROM tbl_cobertura_satelital)"
        ).fetchall()
        if cob:
            zonas_sp = [(r[0], r[1], r[2], r[3], r[4]) for r in cob if r[1] and r[1] > 0]
            if zonas_sp:
                lineas.append("## 🛰️ Alfa-2 · Anomalías térmicas por precedente de zona")
                lineas.append("")
                lineas.append("| Zona | Anomalías | Cobertura | Pases limpios / totales |")
                lineas.append("|---|---:|---:|---:|")
                for z, anom, cov, clear, tot in zonas_sp:
                    lineas.append(f"| {z} | **{anom}** | {cov:.2f} | {clear} / {tot} |")
                lineas.append("")
    except Exception:
        pass

    lineas.append("## Cimática")
    for ambito, n, fmax in cim:
        lineas.append(f"- Patrones `{ambito}`: {n} (frecuencia máx {fmax})")
    if consistentes:
        lineas += ["", "| Patrón | Ámbito | Evento asociado | Frecuencia |",
                   "|---|---|---|---:|"]
        for pid, amb, nodo, ec, frec in consistentes:
            lugar = f"nodo {nodo}" if nodo else "general"
            lineas.append(f"| {pid} | {lugar} | {ec or '—'} | {frec} |")
    lineas.append("")

    aciertos_titulo = f"Aciertos — Últimos {n_dias} días"
    aciertos_sec, aciertos_imgs = _seccion_aciertos(DB_DEFAULT, n_dias, aciertos_titulo)
    if aciertos_sec:
        lineas.append(aciertos_sec)

    adjuntos = list(aciertos_imgs)
    for campo, tit, ylab, nombre, resalta in (
        ("fantasma_media", "Fantasma medio diario", "índice",
         f"{prefijo_grafica}_fantasma.png", True),
        ("alertas", "Alertas por día", "alertas",
         f"{prefijo_grafica}_alertas.png", False),
        ("breaches", "Breaches del Muro por día", "breaches",
         f"{prefijo_grafica}_breaches.png", False),
    ):
        g = _grafica_serie(dias, campo, tit, ylab, nombre, resalta_max=resalta)
        if g:
            adjuntos.append(str(g))
            lineas.append(f"![{tit}](graficas/{nombre})")
    lineas += [""] + _seccion_cobertura_schumann(conn)
    lineas += ["", GLOSARIO]
    ruta = DIR_ESTADO / archivo
    ruta.write_text("\n".join(lineas), encoding="utf-8")
    return ruta, lineas, adjuntos


#: Secciones de mantenimiento: quedan en el .md, no en el teléfono.
_SECCIONES_SOLO_MD = ("Cobertura Schumann",)


def _texto_telegram(lineas: list) -> str:
    """Resumen para Telegram: sin tablas, imágenes, glosario ni secciones
    técnicas, y sin títulos que quedaron vacíos al quitar su tabla."""
    from html import escape
    bloques: list = [[]]
    for ln in "\n".join(lineas).split("\n"):
        if ln.startswith("![") or ln.startswith("|"):
            continue
        if ln.startswith("## ℹ️"):        # corta antes del glosario
            break
        if ln.startswith("#"):
            bloques.append([ln])
        else:
            bloques[-1].append(ln)
    out = []
    for i, b in enumerate(bloques):
        titulo = b[0].lstrip("# ").strip() if b and b[0].startswith("#") else ""
        cuerpo = "\n".join(b[1:] if titulo else b).strip()
        es_portada = bool(titulo) and not b[0].startswith("##")
        if not cuerpo and not es_portada:
            continue
        if any(x in titulo for x in _SECCIONES_SOLO_MD):
            continue
        cuerpo = escape(re.sub(r"[*`]|^> ", "", cuerpo, flags=re.M), quote=False)
        cab = f"<b>{escape(titulo.replace('*', ''), quote=False)}</b>\n" if titulo else ""
        out.append((cab + cuerpo).strip())
    txt = "\n\n".join(out)
    while "\n\n\n" in txt:
        txt = txt.replace("\n\n\n", "\n\n")
    return txt.strip()[:3900]


def _patron_top_cimatica(conn):
    """El patrón top del reporte (diseño §2): frecuencia >= 2, el más
    consistente, desempatado por el más reciente. None si no hay."""
    try:
        return conn.execute(
            "SELECT patron_id, clave, ambito, id_nodo, event_class, frecuencia, ultima_vez "
            "FROM tbl_cimatica_patrones WHERE frecuencia >= 2 "
            "ORDER BY frecuencia DESC, ultima_vez DESC LIMIT 1"
        ).fetchone()
    except Exception as e:
        print(f"Cimática dinámica: no se pudo leer el patrón top: {e}")
        return None


def _zona_patron(conn, ambito, id_nodo):
    """Nombre del nodo o GLOBAL (diseño §1.3). Sin resolver: NODO {id}."""
    if ambito != "nodo":
        return "GLOBAL"
    try:
        row = conn.execute(
            "SELECT nombre FROM TBL_NODOS_TOPOLOGIA WHERE node_id = ?",
            (id_nodo,),
        ).fetchone()
    except Exception:
        row = None
    if row and row[0]:
        return str(row[0])
    return f"NODO {id_nodo}"


def _figura_cimatica_dinamica(conn):
    """Genera la figura Chladni del patrón top para el reporte (diseño §§1-2).

    Devuelve la ruta o None (sin patrón, sin tono o fallo: visible en el log
    del reporte; el reporte sigue sin la figura).
    """
    patron = _patron_top_cimatica(conn)
    if patron is None:
        print("Cimática dinámica: sin patrón con frecuencia >= 2 — sin figura")
        return None
    _pid, clave, ambito, id_nodo, _ec, frecuencia, ultima_vez = patron
    try:
        from sentinel_omega.core.firmas.cimatica_espectral import tono_actual
        tono = tono_actual(conn)
    except Exception as e:
        print(f"Cimática dinámica: tono_actual ilegible: {e}")
        return None
    if not tono or not tono.get("tono"):
        print("Cimática dinámica: sin tono medido — sin figura")
        return None
    try:
        ultima = datetime.strptime(str(ultima_vez), "%Y-%m-%d %H:%M:%S").replace(
            tzinfo=timezone.utc
        )
    except Exception:
        print(f"Cimática dinámica: ultima_vez ilegible ({ultima_vez!r}) — sin figura")
        return None
    # ultima_vez se escribe con datetime('now') de SQLite = UTC (cimatica.py:144).
    ahora = datetime.now(timezone.utc)
    lag = max(0.0, (ahora - ultima).total_seconds() / 3600.0)
    zona = _zona_patron(conn, ambito, id_nodo)
    try:
        from sentinel_omega.infrastructure.messaging.charts import cimatica_dinamica
        ruta = cimatica_dinamica(str(tono["tono"]), lag, zona, float(frecuencia))
    except Exception as e:
        print(f"Cimática dinámica: generación falló: {e}")
        return None
    if ruta is None:
        print("Cimática dinámica: cimatica_dinamica devolvió None — sin figura")
        return None
    print(f"Cimática dinámica: figura {ruta} (patrón {clave}, tono {tono['tono']}, lag {lag:.1f}h)")
    return ruta


def _enviar_telegram(lineas: list, adjuntos: list, ruta_md: Path, conn=None) -> bool:
    """Envía el reporte a Telegram: resumen + gráficas + el .md como documento.

    Fail-soft: sin TELEGRAM_BOT_TOKEN/CHAT_ID no envía (las funciones retornan
    False). Respeta SENTINEL_DRY_RUN para las fotos.
    conn (opcional): si se pasa, adjunta además la figura de cimática dinámica
    del patrón top (diseño §3); sin conn, sin patrón o sin tono, el reporte
    sigue sin ella.
    """
    try:
        from sentinel_omega.infrastructure.api.telegram import (
            send_alert, send_photo, send_document,
        )
    except Exception as e:
        print(f"Telegram no disponible: {e}")
        return False
    ok = send_alert(_texto_telegram(lineas))
    for img in adjuntos:
        try:
            send_photo(str(img), caption=Path(img).stem)
        except Exception:
            pass
    if conn is not None:
        fig = _figura_cimatica_dinamica(conn)
        if fig is not None:
            try:
                send_photo(str(fig), caption=Path(fig).stem)
            except Exception:
                pass
    try:
        send_document(str(ruta_md), caption=ruta_md.stem)
    except Exception:
        pass
    print(f"Telegram: resumen={'ok' if ok else 'no enviado (sin credenciales?)'}, "
          f"{len(adjuntos)} gráfica(s) + documento")
    return ok


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--comparativo", action="store_true")
    ap.add_argument("--semanal", action="store_true")
    ap.add_argument("--mensual", action="store_true")
    ap.add_argument("--db", default=DB_DEFAULT)
    ap.add_argument("--no-telegram", action="store_true",
                    help="No enviar a Telegram (solo archivo)")
    args = ap.parse_args()

    conn = sqlite3.connect(args.db)
    ahora = _ahora_mx().strftime("%Y-%m-%d %H:%M")

    if args.comparativo:
        ruta, lineas, adj = comparativo(conn)
    elif args.semanal:
        ruta, lineas, adj = _resumen_rango(
            conn, 7, "📅 Reporte semanal — Sentinel Omega",
            "REPORTE_SEMANAL.md", "semanal")
    elif args.mensual:
        ruta, lineas, adj = _resumen_rango(
            conn, 31, "🗓️ Reporte mensual — Sentinel Omega",
            "REPORTE_MENSUAL.md", "mensual")
    else:
        ap.error("indica --comparativo, --semanal o --mensual")
    print(f"Reporte generado: {ruta}")

    if args.comparativo:
        # Corre a las 0 y 12 h, junto con el corte de Telegram que ya trae lo
        # mismo con su gráfica (2026-12-15): aquí solo queda el archivo.
        print("Telegram: lo cubre el corte de las 0/12 h")
    elif not args.no_telegram:
        _enviar_telegram(lineas, adj, ruta, conn)
    else:
        print("Telegram: deshabilitado (--no-telegram)")


if __name__ == "__main__":
    main()
