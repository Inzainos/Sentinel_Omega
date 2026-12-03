#!/usr/bin/env python3
"""
Genera estado/REPORTE.md desde la base de datos — los "ojos" del sistema.

Lo usa el vigilante de GitHub Actions después de cada ciclo, y se puede
correr a mano. Sin argumentos usa la DB por defecto.

El reporte está escrito para que cualquier persona lo entienda sin haber
visto el sistema antes: cada sección lleva una explicación en lenguaje
llano y barras visuales donde ayuda.
"""

import json
import sqlite3
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

# Importar módulo de aciertos
sys.path.insert(0, str(Path(__file__).parent))
from aciertos_reporte import seccion_aciertos_markdown

# Las severidades del Juez, importadas y NO copiadas: si allí se retoca el
# castigo del silencio, el coste de este reporte tiene que moverse con él.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sentinel_omega.core.precursor.baseline import (
    evaluar_veredictos,
    BLANCO_REPORTE_MAGNITUD,
    BLANCO_REPORTE_VENTANA_H,
)
# Los umbrales del semáforo se LEEN de donde viven. Estaban escritos a mano en
# cuatro sitios de este archivo, así que recalibrarlos no habría llegado al
# texto: la misma familia de fallo que todo lo de hoy.
from sentinel_omega.core.precursor.risk_calculator import RISK_THRESHOLDS as _UMB
# F1-2 P2 (2026-11-25): la conexion de lote vive en schema; generar_reporte
# es el otro escritor del lock de las 00:26 (ver Fase 3, seccion 1.2).
from sentinel_omega.infrastructure.database.schema import conexion_de_lote

try:
    from sentinel_omega.core.juez.juez import (
        SEVERIDAD_FALLO_BASE as SEV_FALLO,
        SEVERIDAD_FALSO_POSITIVO as SEV_FALSO_POS,
    )
except Exception:  # noqa: BLE001 — el reporte corre aunque el paquete no cargue
    SEV_FALLO, SEV_FALSO_POS = 10.0, 1.0

DB_DEFAULT = str(
    Path(__file__).parent.parent / "sentinel_omega" / "data" / "SENTINEL_OMEGA_PRO.db"
)
OUT_DEFAULT = str(Path(__file__).parent.parent / "estado" / "REPORTE.md")

# Bots retirados del sistema: sus ventanas vivas SON historia del Juez
# (append-only, conservada en la DB), pero NO parte del sistema que los
# reportes describen. jupiter fuera desde el 2026-10-18 (ver bitacora).
BOTS_RETIRADOS = {"jupiter"}

# Traducción de variables técnicas a lenguaje llano (para la sección de factores)
NOMBRES_LLANOS = {
    "bz_min": "Campo magnético solar (Bz mínimo)",
    "bz_mean": "Campo magnético solar (Bz promedio)",
    "bz_mean_72h": "Campo magnético solar (Bz, últimas 72h)",
    "viento_max": "Velocidad máxima del viento solar",
    "viento_avg": "Velocidad promedio del viento solar",
    "kp_max": "Índice Kp máximo (tormenta geomagnética)",
    "kp_mean": "Índice Kp promedio",
    "kp_max_72h": "Tormenta geomagnética en las últimas 72h",
    "proton_max": "Lluvia de protones solares (máx)",
    "sismo_count_win": "Sismos en la ventana de 14 días",
    "sismo_count_72h": "Sismos en las últimas 72h",
    "sismo_max_mag_win": "Magnitud sísmica máxima en la ventana",
    "lod_mean": "Duración del día (rotación terrestre)",
    "fase_lunar": "Fase lunar",
    "dist_lunar": "Distancia a la Luna",
    "schumann_hz": "Resonancia Schumann (latido de la Tierra)",
    "schumann_wpc": "Perturbación Schumann",
    "btc_volatilidad": "Volatilidad de Bitcoin (nerviosismo del mercado)",
    "btc_vol_max": "Pico de volatilidad de Bitcoin",
    "btc_ret_win": "Rendimiento de Bitcoin en la ventana",
    "btc_vol_72h": "Volatilidad de Bitcoin (72h)",
    "so2_kt_win": "Gas volcánico SO₂ en la ventana (kilotones)",
    "erupciones_win": "Erupciones registradas en la ventana",
    "so2_kt_90d": "Gas volcánico SO₂ (90 días)",
    "erupciones_90d": "Erupciones (90 días)",
    "delta_cross_coupling": "Acoplamiento geofísico-financiero cruzado",
    "delta_geo_coupling": "Acoplamiento campo magnético-mercado",
    "delta_schumann_coupling": "Acoplamiento Schumann-mercado",
}


def _seccion_cobertura_schumann(conn, ahora) -> list:
    """Cobertura Schumann (D4 H3, 2026-11-12): días con dato vs NULL, último
    día con dato, fuente del corte. Fail-soft: si la tabla no existe, lo dice
    en vez de romper el reporte. NULL es ausencia, no cero (D4)."""
    from datetime import timedelta as _td
    hoy = (ahora - _td(hours=6)).strftime("%Y-%m-%d")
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
    out = ["## 📻 Cobertura Schumann — días con dato vs NULL (D4)", ""]
    out.append(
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
        out.append(
            f"Último día con dato: **{ult[0]}** ({ult[1]:.2f} %, fuente "
            f"`{ult[2] or '—'}`) — {estado}.")
    else:
        out.append("Último día con dato: — (ningún día con dato registrado).")
    if ult_corte:
        act = f"{ult_corte[1]:.2f} %" if ult_corte[1] is not None else "NULL"
        out.append(
            f"Último corte registrado: **{ult_corte[0]}** (fuente "
            f"`{ult_corte[2] or '—'}`, actividad {act}).")
    out.append(
        f"`schumann_hz` en `TBL_PRECURSORES_COSMICOS`: **{n_hz or 0} no-nulos "
        f"de {n_prec or 0}** — la regla Schumann sigue deshabilitada "
        f"(ítem 19) mientras no haya Hz calibrada.")
    out.append("")
    return out


def _barra(pct: float, ancho: int = 10) -> str:
    """Barra visual ▓▓▓░░ para porcentajes en Markdown."""
    if pct is None:
        return ""
    llenos = round(max(0.0, min(1.0, pct)) * ancho)
    return "▓" * llenos + "░" * (ancho - llenos)


def generar(db_path: str = DB_DEFAULT, out_path: str = OUT_DEFAULT) -> str:
    # F1-2 P2: conexion_de_lote (busy_timeout 120 s + WAL + synchronous=NORMAL)
    # en vez de sqlite3.connect pelado (timeout 5 s, sin PRAGMA).
    conn = conexion_de_lote(db_path)
    ahora = datetime.now(timezone.utc)
    lineas = [
        "# 🌍 Sentinel Omega — Estado del Sistema",
        "",
        f"**Generado:** {ahora.strftime('%Y-%m-%d %H:%M')} UTC "
        f"({(ahora.hour - 6) % 24:02d}:{ahora.minute:02d} UTC-6)",
        "",
        "> **¿Qué es esto?** Sentinel Omega es un sistema que vigila señales "
        "físicas del planeta (campo magnético solar, resonancia de la Tierra, "
        "actividad sísmica, gases volcánicos, incluso el nerviosismo de los "
        "mercados) buscando *precursores*: condiciones que en 32 años de "
        "historia han aparecido **antes** de eventos naturales fuertes. "
        "No predice con certeza — reconoce parecidos con el pasado y avisa "
        "cuando el presente se parece demasiado a los días previos a un "
        "evento. Este reporte es una foto de lo que el sistema ve ahora.",
        "",
    ]

    # ── Último ciclo ──
    ciclo = conn.execute(
        "SELECT timestamp, geo_signal, geo_confidence, fantasma, nivel_riesgo, "
        "precursors_count, precursor_types, muro_walls_active, muro_breach "
        "FROM TBL_CICLOS ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if ciclo:
        ts = datetime.fromtimestamp(ciclo[0], tz=timezone.utc)
        emoji = {"LOW": "🟢", "MODERATE": "🟡", "HIGH": "🟠", "CRITICAL": "🔴"}.get(
            ciclo[4], "⚪"
        )
        # Escala visual del fantasma 0–100 (D1 2026-11-12): CRITICAL
        # del motor arranca en 77.7; el viejo /60 con CRITICAL en 30
        # era V32 y saturaba la barra antes de tiempo.
        fant_pct = min(1.0, ciclo[3] / 100.0)
        lineas += [
            "## 📡 Último ciclo — lo que el sistema midió hace un momento",
            "",
            "> El **Fantasma** es el termómetro principal: combina en un solo "
            "número la agitación del campo magnético, el viento solar y la "
            f"resonancia de la Tierra. Verde 🟢 <{_UMB['MODERATE']:.0f} = calma · "
            f"Amarillo 🟡 {_UMB['MODERATE']:.0f}-{_UMB['HIGH']:.0f} · "
            f"Naranja 🟠 {_UMB['HIGH']:.0f}-{_UMB['CRITICAL']:.0f} · "
            f"Rojo 🔴 ≥{_UMB['CRITICAL']:.0f} = condiciones muy cargadas. "
            "Umbrales recalibrados el 25-sep sobre 280.942 lecturas (percentiles "
            "50/90/98): los de antes dejaban el 69,8 % en amarillo y el verde "
            "era inalcanzable. "
            "El **Muro de los 4** son cuatro frentes de vigilancia "
            "(tierra, atmósfera, océano, sol); si 3 o más se activan "
            "a la vez, distintos dominios físicos están alterados al mismo "
            "tiempo — eso casi nunca es coincidencia.",
            "",
            f"| Métrica | Valor | Lectura |",
            f"|---|---|---|",
            f"| Fantasma | {emoji} **{ciclo[3]:.1f}** `{_barra(fant_pct)}` | "
            f"{ {'LOW': 'calma', 'MODERATE': 'actividad moderada', 'HIGH': 'actividad alta', 'CRITICAL': 'condiciones muy cargadas'}.get(ciclo[4], ciclo[4]) } |",
            f"| Consenso de los 8 bots | {ciclo[1].upper()} ({ciclo[2]:.0%}) | "
            f"{'los bots coinciden en que hay señal' if ciclo[1].upper() == 'ALERT' else 'sin acuerdo suficiente para alertar' if ciclo[1].upper() in ('WATCH', 'NORMAL') else 'evaluando'} |",
            f"| Muro de los 4 frentes | {ciclo[7]}/4 activos | "
            f"{'🚨 **BREACH** — varios dominios alterados a la vez' if ciclo[8] else 'estable — sin convergencia crítica'} |",
            f"| Precursores detectados | {ciclo[5]} | {ciclo[6] or '—'} |",
            f"| Hora de la medición | {ts.strftime('%Y-%m-%d %H:%M')} UTC | |",
            "",
        ]

        # ── De qué está hecho el Fantasma ──
        # Auditado el 2026-09-25. El índice es |Bz|² + viento×0,02 +
        # Schumann×1,5, y eso tiene tres consecuencias que el número solo no
        # deja ver:
        #   · El viento solar pone un piso de 4,6 a 8,1 él solo, y el umbral
        #     VERDE es <5: medido, VERDE salió 3 veces en 3.261 ciclos (0,1 %).
        #   · |Bz|² es SIMÉTRICO: un Bz norte (que SUPRIME el acoplamiento con
        #     la magnetosfera) puntúa igual que uno sur. El 49 % del 5 % de
        #     lecturas más altas viene de Bz norte.
        #   · Schumann aporta 1,5 como máximo sobre ~12-35, o sea un 4-10 %.
        # No se cambia la fórmula --- movería 3.261 ciclos de historia --- pero
        # el desglose se muestra para que nadie lea el número a ciegas.
        try:
            fila_bz = conn.execute(
                "SELECT bz_promedio, viento_solar_avg FROM tbl_clima_espacial_raw "
                "ORDER BY timestamp_blk DESC LIMIT 1"
            ).fetchone()
        except sqlite3.OperationalError:
            fila_bz = None
        if fila_bz and fila_bz[0] is not None:
            bz, viento = float(fila_bz[0]), float(fila_bz[1] or 0.0)
            ap_bz, ap_viento = bz ** 2, viento * 0.02
            total = ap_bz + ap_viento
            norte = bz > 0
            lineas += [
                "### De qué está hecho ese número",
                "",
                "| Término | Aporte | |",
                "|---|---:|---|",
                f"| Bz² (Bz = {bz:.1f} nT) | {ap_bz:.1f} | "
                + ("⚠️ **Bz NORTE**: esta orientación *suprime* el acoplamiento "
                   "con la magnetosfera, pero el índice la puntúa igual que la "
                   "sur porque eleva al cuadrado el valor absoluto |"
                   if norte else "Bz sur: la orientación que sí acopla |"),
                f"| Viento solar ({viento:.0f} km/s) × 0,02 | {ap_viento:.1f} | "
                "piso permanente: el viento nunca baja de ~300 km/s |",
                "| Schumann × 1,5 | ≤ 1,5 | como mucho un 4-10 % del total |",
                "",
                f"*El viento solar solo ya aporta {ap_viento:.1f}, y con el "
                f"umbral VERDE en 5 que había hasta el 25-sep eso bastaba para "
                f"salir de verde siempre: VERDE salió **6 veces en 280.942 "
                f"lecturas** y el 69,8 % del histórico caía en amarillo. Los "
                f"umbrales se recalibraron a los percentiles 50/90/98 de la "
                f"distribución real ({_UMB['MODERATE']:.0f} / "
                f"{_UMB['HIGH']:.0f} / {_UMB['CRITICAL']:.0f}), y ahora "
                f"reparten 50/40/8/2 %. La discriminación sigue siendo DÉBIL: "
                f"en el tramo rojo la tasa de M7+ a 72 h es 13,1 % contra 10,7 % "
                f"en verde, o sea 1,22x. Leerlo así.*",
                "",
            ]
            if norte:
                solo_sur = (min(bz, 0.0) ** 2) + ap_viento
                lineas += [
                    f"🔎 **Con este Bz norte, el índice marca {total:.1f}; "
                    f"contando solo el Bz sur marcaría {solo_sur:.1f}.** "
                    "Medido: el 49 % del 5 % de lecturas más altas del histórico "
                    "viene de Bz norte, o sea de la orientación tranquila.",
                    "",
                ]

    # ── 🚦 Semáforo: reglas duras de nivel de riesgo ──
    # Con los números del bloque principal cualquier lector infiere el nivel
    # sin interpretación subjetiva. Mismos umbrales que el reporte ejecutivo.
    mejor_sim = None
    try:
        _m = conn.execute(
            "SELECT detalles_json FROM TBL_JUEZ_AUDITORIA "
            "WHERE bot_name='padre' AND detalles_json LIKE '%firma_matches%' "
            "ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if _m:
            _fm = json.loads(_m[0]).get("firma_matches", [])
            mejor_sim = max((x.get("similitud", 0) for x in _fm), default=None)
    except sqlite3.OperationalError:
        pass
    if ciclo:
        f_, m_, b_ = ciclo[3] or 0, ciclo[7] or 0, bool(ciclo[8])
        s_ = mejor_sim or 0
        if b_ and f_ >= _UMB["CRITICAL"]:
            nivel_sem = "🔴 ROJO"
        elif b_ or (f_ >= _UMB["HIGH"] and s_ >= 0.85):
            nivel_sem = "🟠 NARANJA"
        elif f_ >= _UMB["MODERATE"] or s_ >= 0.80:
            nivel_sem = "🟡 AMARILLO"
        elif f_ > 0 or m_ > 0:
            nivel_sem = "🔵 AZUL"
        else:
            nivel_sem = "🟢 VERDE"
        lineas += [
            "## 🚦 Semáforo — reglas fijas del nivel de riesgo",
            "",
            "> Estas reglas son **cuantitativas y fijas** (revisables por "
            "versión, no por ciclo): con los números de arriba cualquiera "
            "puede inferir el nivel sin interpretación subjetiva. La fila "
            "marcada ➡ es la que dispara hoy.",
            "",
            "| Nivel | Regla (se evalúa de abajo hacia arriba) | Acción interna |",
            "|---|---|---|",
        ]
        filas_sem = [
            ("🔴 ROJO", f"Muro ≥3/4 (breach) **y** Fantasma ≥{_UMB['CRITICAL']:.0f}",
             "Escalamiento interno"),
            ("🟠 NARANJA",
             f"Muro ≥3/4 (breach) **o** (Fantasma ≥{_UMB['HIGH']:.0f} y firma ≥85%)",
             "Revisión manual inmediata"),
            ("🟡 AMARILLO",
             f"Fantasma {_UMB['MODERATE']:.0f}–{_UMB['HIGH']:.0f} **o** firma ≥80%",
             "Vigilancia reforzada"),
            ("🔵 AZUL", f"Fantasma <{_UMB['MODERATE']:.0f} con detecciones o muros 1–2",
             "Seguimiento ampliado"),
            ("🟢 VERDE", f"Fantasma <{_UMB['MODERATE']:.0f}, muro 0/4, sin firmas ≥80%",
             "Monitoreo base"),
        ]
        for nombre, regla, accion in filas_sem:
            marca = "➡ " if nombre == nivel_sem else ""
            lineas.append(f"| {marca}{nombre} | {regla} | {accion} |")
        lineas += [
            "",
            f"**Nivel del corte: {nivel_sem}** — con Fantasma {f_:.1f}, "
            f"muro {m_}/4{' (breach)' if b_ else ''} y firma máxima "
            f"{f'{s_:.0%}' if mejor_sim else '—'}.",
            "",
        ]

    # ── 🧱 Muro de los 4 frentes — detalle por pared ──
    # Cada pared se enciende si al menos una de sus señales está activa.
    # FANTASMA (en pared SOLAR) necesita ≥28.6 (HIGH del motor, D1
    # 2026-11-12) para encenderse; el ≥15 anterior era el HIGH de V32.
    try:
        muro_walls = {
            "GEOFÍSICO": {
                "señales": ["SEISMIC_CLUSTER", "VOLCANICO"],
                "activo": False,
                "detalle": [],
            },
            "ATMOSFÉRICO": {
                "señales": ["BLUE_JET", "SPRITE_ROJO", "NIEBLA_TULE"],
                "activo": False,
                "detalle": [],
            },
            "OCEÁNICO": {
                "señales": ["TSUNAMI", "HURACAN"],
                "activo": False,
                "detalle": [],
            },
            "SOLAR/GEOMAGNÉTICO": {
                "señales": ["TORMENTA_SOLAR", "PERTURBACION_GEOMAGNETICA", "SCHUMANN", "SILENT_TRIGGER", "GRB", "FANTASMA"],
                "activo": False,
                "detalle": [],
            },
        }

                # Check muro status from latest TBL_MURO_EVENTOS
        muro_row = conn.execute(
            "SELECT wall_geofisico, wall_atmosferico, wall_oceanico, wall_solar "
            "FROM TBL_MURO_EVENTOS ORDER BY timestamp DESC LIMIT 1"
        ).fetchone()

        if muro_row:
            muro_walls_list = ["GEOFÍSICO", "ATMOSFÉRICO", "OCEÁNICO", "SOLAR/GEOMAGNÉTICO"]
            for i, wall_name in enumerate(muro_walls_list):
                if muro_row[i]:
                    muro_walls[wall_name]["activo"] = True
                    muro_walls[wall_name]["detalle"].append(f"BD: {muro_row[i]}")

        lineas += ["## 🧱 Muro de los 4 frentes — detalle", ""]

        for wall_name, info in muro_walls.items():
            estado = "✅ ACTIVO" if info["activo"] else "⬜ INACTIVO"
            lineas.append(f"### {wall_name} {estado}")
            if info["detalle"]:
                for d in info["detalle"]:
                    lineas.append(f"- `{d}`")
            else:
                lineas.append("- Sin señales activas (calma actual)")
            lineas.append("")

        lineas += ["", "---", ""]

    except sqlite3.OperationalError:
        pass

    # ── 📈 Operación reciente: hoy vs cómo solía estar ──
    # No solo la foto: la posición contra las últimas semanas del propio
    # sistema en vivo (medias 7/30 días + percentil).
    try:
        ahora_ts = ahora.timestamp()
        c7 = conn.execute(
            "SELECT fantasma, muro_walls_active, precursor_types "
            "FROM TBL_CICLOS WHERE timestamp >= ?", (ahora_ts - 7 * 86400,)
        ).fetchall()
        c30 = conn.execute(
            "SELECT fantasma, muro_walls_active, precursor_types "
            "FROM TBL_CICLOS WHERE timestamp >= ?", (ahora_ts - 30 * 86400,)
        ).fetchall()
        # Días viejos ya compactados por el barrido → usar el resumen diario
        d30 = conn.execute(
            "SELECT fantasma_media, fantasma_max FROM tbl_resumen_diario "
            "WHERE dia >= date('now', '-30 days')"
        ).fetchall()

        f7 = [r[0] for r in c7 if r[0] is not None]
        f30 = ([r[0] for r in c30 if r[0] is not None]
               + [r[0] for r in d30 if r[0] is not None])
        fmax30 = ([r[0] for r in c30 if r[0] is not None]
                  + [r[1] for r in d30 if r[1] is not None])
        m7 = [r[1] for r in c7 if r[1] is not None]
        m30 = [r[1] for r in c30 if r[1] is not None]
        st7 = [1 if (r[2] and "SILENT" in r[2]) else 0 for r in c7]
        st30 = [1 if (r[2] and "SILENT" in r[2]) else 0 for r in c30]

        def _prom(xs, dec=1):
            return f"{sum(xs)/len(xs):.{dec}f}" if xs else "—"

        def _pctl(v, serie):
            serie = [s for s in serie if s is not None]
            if v is None or not serie:
                return "—"
            return f"P{round(100 * sum(1 for s in serie if s <= v) / len(serie))}"

        # Asertividad viva acumulada y de 7 días — vara canónica: viva_real
        viva_q = (
            "SELECT resultado, COUNT(*) FROM viva_real "
            "WHERE resultado != 'PENDIENTE' "
            "AND bot_name NOT IN ('jupiter') {extra} "
            "GROUP BY resultado")

        def _viva(extra="", params=()):
            t = dict(conn.execute(viva_q.format(extra=extra), params).fetchall())
            tot = sum(t.values())
            return (t.get("ACIERTO", 0) / tot) if tot else None

        viva_total = _viva()
        viva_7d = _viva("AND timestamp >= ?", (ahora_ts - 7 * 86400,))

        if ciclo and (f7 or f30):
            f_act = ciclo[3]
            st_act = 1 if (ciclo[6] and "SILENT" in ciclo[6]) else 0
            lineas += [
                "## 📈 Operación reciente — hoy vs cómo solía estar",
                "",
                "> La foto de arriba, puesta en contexto: ¿este corte está "
                "por encima, en el promedio o por debajo de la actividad "
                "usual de las últimas semanas? El **percentil** dice qué "
                "fracción de los cortes recientes fue igual o menor que hoy "
                "(P75 = hoy es más alto que el 75% del último mes).",
                "",
                "| Métrica | Actual | Prom. 7d | Prom. 30d | Máx 30d | Percentil |",
                "|---|---:|---:|---:|---:|---:|",
                f"| Fantasma | {f_act:.1f} | {_prom(f7)} | {_prom(f30)} | "
                f"{max(fmax30):.1f} | {_pctl(f_act, f30)} |"
                if fmax30 else
                f"| Fantasma | {f_act:.1f} | {_prom(f7)} | — | — | — |",
                f"| Muro de los 4 | {ciclo[7]} | {_prom(m7)} | {_prom(m30)} | "
                f"{max(m30) if m30 else '—'} | {_pctl(ciclo[7], m30)} |",
                f"| Silent Trigger | {'activo' if st_act else 'inactivo'} | "
                f"{_prom([x*100 for x in st7], 0)}% ciclos | "
                f"{_prom([x*100 for x in st30], 0)}% ciclos | — | — |",
                f"| Asertividad viva | "
                f"{f'{viva_total:.0%}' if viva_total is not None else '—'} | "
                f"{f'{viva_7d:.0%}' if viva_7d is not None else '—'} | — | — | — |",
                "",
                "*Los promedios de 30 días combinan los ciclos conservados y "
                "el resumen diario del barrido (lo compactado no se pierde, "
                "se resume).*",
                "",
            ]
    except sqlite3.OperationalError:
        pass

    molchan = None   # lo rellena el bloque de Molchan; se lee mas abajo
    # ── Ganancia sobre el modelo nulo (línea base de Molchan) ──
    #
    # El cálculo vive en sentinel_omega/core/precursor/baseline.py, que es el
    # dueño del concepto y tiene pruebas. Aquí solo se lee y se redacta.
    #
    # Corregido el 2026-09-25: antes se calculaba (aciertos / TODAS las
    # ventanas) ÷ tasa base. El numerador contaba cada «dije calma y hubo
    # calma», que es el 98% de las ventanas, así que un bot MUDO sacaba 56.70×
    # y el sistema 53.50×: la métrica premiaba callarse, justo lo contrario del
    # diseño del Juez, donde un FALLO cuesta 10 o 20 y un falso positivo 1.
    try:
        filas_nulo = conn.execute(
            "SELECT verdad, resultado FROM viva_real "
            "WHERE resultado != 'PENDIENTE' AND verdad != ''"
        ).fetchall()
        molchan = evaluar_veredictos(filas_nulo, SEV_FALLO, SEV_FALSO_POS)
        # Y lo mismo contado por EPISODIOS, que es la unidad honesta: el ciclo
        # corre cada 5 min y la ventana dura 2 h, así que un solo sismo
        # «confirma» hasta 24 predicciones seguidas y una alarma sostenida se
        # cuenta como decenas de falsas alarmas. Medido el 2026-09-25: las 37
        # ventanas-ciclo con evento de la fase viva eran 3 episodios reales.
        episodios = None
        try:
            from sentinel_omega.core.precursor.baseline import evaluar_episodios
            episodios = evaluar_episodios(conn.execute(
                "SELECT timestamp, verdad, resultado FROM viva_real "
                "WHERE resultado != 'PENDIENTE' AND verdad != ''"
            ).fetchall())
        except Exception:  # noqa: BLE001 — el reporte sale igual
            pass
        if molchan is not None:
            ganancia = molchan.ganancia
            veredicto = {
                "GANANCIA REAL: el sistema aporta información":
                    "✅ GANANCIA REAL: el sistema aporta información",
                "ganancia marginal sobre alertar a ciegas":
                    "🟡 ganancia marginal sobre alertar a ciegas",
                "SIN ganancia — alertar siempre habría rendido igual o mejor":
                    "🔴 SIN ganancia: alertar SIEMPRE habría rendido igual o "
                    "mejor — la asertividad de abajo aún no es habilidad",
            }.get(molchan.veredicto, molchan.veredicto)
            lineas += [
                "## 🎯 ¿Le ganamos a alertar siempre? — línea base de Molchan",
                "",
                "> La prueba de honestidad definitiva: un bot sin cerebro que "
                "alerta SIEMPRE acierta cada vez que hay un sismo cerca de la "
                "malla en la ventana de 72 h. Su tasa de acierto es la **tasa "
                "base**. Solo si el sistema supera esa tasa hay habilidad "
                "real; si no, el número bonito es geografía, no predicción.",
                "",
                "| Métrica | Valor | Qué dice |",
                "|---|---:|---|",
                f"| Ventanas evaluadas (viva) | {molchan.ventanas} | |",
                f"| Ventanas con evento real (**tasa base**) | {molchan.tasa_base:.1%} | "
                "el piso a superar |",
                f"| Ventanas en alarma | {molchan.alarmas} ({molchan.tau:.1%}) | cuánto tiempo "
                "el sistema se moja |",
                f"| Eventos detectados | {molchan.detectados} de {molchan.con_evento}"
                f"{f' ({molchan.deteccion:.1%})' if molchan.deteccion is not None else ''} | "
                "de los eventos reales, cuántos vio |",
                f"| **Precisión de la alarma** | "
                f"{f'{molchan.precision:.1%}' if molchan.precision is not None else '—'} | "
                "de sus alarmas, cuántas tenían evento |",
                f"| **Ganancia** (precisión ÷ tasa base) | "
                f"{f'{ganancia:.2f}×' if ganancia is not None else '—'} | "
                "1× = no aporta nada |",
                f"| Diagonal de Molchan (perdidos + alarma) | "
                f"{f'{molchan.diagonal:.3f}' if molchan.diagonal is not None else '—'} | "
                "1.000 = sin habilidad; menos = habilidad |",
                "",
                f"**Veredicto:** {veredicto}",
                "",
            ]
            if episodios is not None:
                prec_ep = episodios["precision"]
                lineas += [
                    "### Lo mismo, contado por EPISODIOS",
                    "",
                    "> La tabla de arriba cuenta CICLOS, y los ciclos se "
                    "solapan: el sistema mide cada 5 minutos con una ventana de "
                    "2 horas, así que un solo sismo confirma hasta 24 "
                    "predicciones seguidas y una alarma sostenida se cuenta como "
                    "decenas de falsas alarmas. Un episodio es una racha de "
                    "alarmas; un evento, un sismo. **Esta es la cuenta honesta.**",
                    "",
                    "| | contado por ciclos | contado por episodios |",
                    "|---|---:|---:|",
                    f"| Alarmas | {molchan.alarmas} | {episodios['episodios']} |",
                    f"| Eventos | {molchan.con_evento} | "
                    f"**{episodios['eventos_distintos']}** |",
                    f"| Precisión de la alarma | "
                    f"{f'{molchan.precision:.1%}' if molchan.precision is not None else '—'}"
                    f" | {f'{prec_ep:.1%}' if prec_ep is not None else '—'} |",
                    "",
                ]
                if not episodios["evidencia_suficiente"]:
                    lineas += [
                        "🔴 **Sin evidencia para concluir nada.** Hacen falta "
                        f"{episodios['minimo_eventos']} episodios de evento "
                        f"distintos y hay **{episodios['eventos_distintos']}**. "
                        "Cualquier ganancia calculada con esta muestra es ruido: "
                        "los números de arriba describen lo que pasó, no miden "
                        "habilidad. Por eso el peso por mérito de los bots se "
                        "queda quieto hasta que haya con qué juzgarlos.",
                        "",
                    ]
            lineas += [
                "### La asertividad, en su sitio",
                "",
                "> Este es el número que conviene no leer solo: cuenta como "
                "acierto cada «dije calma y hubo calma», y la calma es casi "
                "todo. Al lado va lo que sacaría un bot MUDO, que nunca abre "
                "la boca. Si el mudo empata o gana, la asertividad no es "
                "habilidad.",
                "",
                "| | Asertividad | Coste con las severidades del Juez |",
                "|---|---:|---:|",
                f"| Sistema | {molchan.asertividad:.1%} | {molchan.coste_sistema:.0f} |",
                f"| Bot MUDO (nunca alarma) | {molchan.asertividad_muda:.1%} | {molchan.coste_mudo:.0f} |",
                f"| Bot ALARMISTA (siempre alarma) | {1 - molchan.asertividad_muda:.1%} | "
                f"{molchan.coste_alarmista:.0f} |",
                "",
                f"*El coste pesa cada FALLO (callarse y que pase algo) "
                f"×{SEV_FALLO:.0f} y cada falsa alarma ×{SEV_FALSO_POS:.0f}, "
                "las severidades del propio Juez: castigar el silencio al "
                "décuplo es deliberado, para que los bots no se acostumbren a "
                "callar. Menos coste es mejor.*",
                "",
                f"*Esa asimetría fija el **umbral de rentabilidad de una "
                f"alarma**: alarmar sale a cuenta cuando la probabilidad de "
                f"evento en la ventana supera "
                f"{molchan.umbral_rentable:.1%}"
                f"{f'. Hoy las alarmas se disparan con un {molchan.precision:.1%}' if molchan.precision is not None else ''}"
                f"{', que es ' + f'{molchan.umbral_rentable / molchan.precision:.0f}' + ' veces menos' if (molchan.precision or 0) > 0 and molchan.precision < molchan.umbral_rentable else ''}.*",
                "",
                f"*El conteo de asertividad conserva la ventana_h almacenada "
                f"en cada fila: no es todavía un filtro M>={BLANCO_REPORTE_MAGNITUD:.1f} "
                f"en {BLANCO_REPORTE_VENTANA_H} h ni una relabelización del histórico. "
                f"Ese es el blanco objetivo para reportes nuevos. La vara vieja "
                f"(M4.5 en 72 h, 50 nodos, radio de 5°) es cierta casi siempre "
                f"y no mide habilidad. El umbral del muro no se toca: el breach "
                f"sigue en ≥3 de 4.*",
                "",
            ]
    except sqlite3.OperationalError:
        pass

    # ── Detecciones recientes (últimas 6h) ──
    dets = conn.execute(
        "SELECT tipo, display_name, confidence, station, timestamp FROM TBL_DETECCIONES "
        "WHERE timestamp >= ? ORDER BY id DESC LIMIT 8",
        (time.time() - 6 * 3600,)
    ).fetchall()
    if dets:
        lineas += [
            "## 🔭 Detecciones recientes — las señales individuales",
            "",
            "> Cada fila es una señal concreta que el escáner encontró en los "
            "datos: una perturbación magnética, un enjambre sísmico, un pico "
            "de gas volcánico… La **confianza** dice qué tan clara fue la "
            "señal (no la probabilidad de un evento). Una detección aislada "
            "es normal; varias juntas de tipos distintos es lo que sube el "
            "riesgo.",
            "",
            "| Precursor | Confianza | Zona |",
            "|---|---|---|",
        ]
        for d in dets:
            lineas.append(
                f"| {d[1]} | {d[2]:.0%} `{_barra(d[2], 5)}` | {d[3] or '—'} |"
            )
        lineas.append("")

    # ── GOES X-ray (Alfa-2 solar) ──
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
                lineas += [
                    f"## {emoji} GOES X-ray — Fulguración solar (Alfa-2)",
                    "",
                    f"> La clase NOAA se deriva del flujo X-ray máximo en la última "
                    f"hora: **X ≥ 1e-4**, **M ≥ 1e-5**, **C ≥ 1e-6** W/m². "
                    f"Una fulguración X/M puede preceder a una eyección de masa coronal "
                    f"(CME) que llegue a la Tierra en 24–72 h. Alfa-2 vigila esto en "
                    f"vivo: **M-class → WATCH**, **X-class → ALERT** (desde 2026-10-18).",
                    "",
                    f"| Clase | Flux máx (W/m²) | Ventana | Última lectura |",
                    f"|---|---:|---|---|",
                    f"| **{clase}** | **{flux_max:.1e}** | 24 h | {goes_ts} |",
                    "",
                ]
            else:
                lineas += [
                    "## 🌤️ GOES X-ray — Sin fulguración significativa",
                    "",
                    "> Flux X-ray máximo en las últimas 24 h por debajo de clase C "
                    f"(< 1e-6 W/m²). Valor: **{flux_max:.1e} W/m²** a las {goes_ts}.",
                    "",
                ]
    except sqlite3.OperationalError:
        pass

    # ── Alfa-2 Térmico (Sentinel-1/2 por precedente de zona) ──
    try:
        cob = conn.execute(
            "SELECT zona, thermal_anomalies, coverage_score, clear_passes, total_passes "
            "FROM tbl_cobertura_satelital "
            "WHERE timestamp_blk = (SELECT MAX(timestamp_blk) FROM tbl_cobertura_satelital)"
        ).fetchall()
        if cob:
            zonas_sp = [(r[0], r[1], r[2], r[3], r[4]) for r in cob if r[1] and r[1] > 0]
            if zonas_sp:
                lineas += [
                    "## 🛰️ Alfa-2 · Anomalías térmicas por precedente de zona",
                    "",
                    "> Alfa-2 (ESA Sentinel) detecta zonas donde la temperatura actual "
                    "supera su **PROPIO máximo histórico** (no un z-score global). "
                    "≥1 zona sin precedente → **WATCH**; ≥3 simultáneas → **ALERT**. "
                    "Medido: 13 % de horas vivas no-neutral (2026-10-18).",
                    "",
                    "| Zona | Anomalías | Cobertura | Pases limpios / totales |",
                    "|---|---:|---:|---:|",
                ]
                for z, anom, cov, clear, tot in zonas_sp:
                    lineas.append(
                        f"| {z} | **{anom}** | {cov:.2f} | {clear} / {tot} |"
                    )
                lineas.append("")
            else:
                lineas += [
                    "## 🛰️ Alfa-2 · Sin anomalías térmicas sin precedente",
                    "",
                    "> No hay zonas con temperatura por encima de su histórico en el "
                    "último bloque satelital. Alfa-2 en NEUTRAL.",
                    "",
                ]
    except sqlite3.OperationalError:
        pass

    # ── Firma matches (memoria de 30 años) ──
    matches = conn.execute(
        "SELECT detalles_json, timestamp FROM TBL_JUEZ_AUDITORIA "
        "WHERE bot_name = 'padre' AND detalles_json LIKE '%firma_matches%' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if matches:
        det = json.loads(matches[0])
        fm = det.get("firma_matches", [])
        if fm:
            lineas += [
                "## 🎯 Firma Match — la memoria reconoce el momento actual",
                "",
                "> Esta es la parte más importante del reporte. Durante el "
                "entrenamiento, el sistema estudió los **14 días previos** a "
                "cada sismo fuerte de los últimos 32 años y guardó el 'rostro' "
                "de esas vísperas como una **firma**. Aquí compara el estado "
                "actual del planeta contra esa memoria. Un match del 84% "
                "significa: *lo que estamos viendo hoy se parece en un 84% a "
                "cómo se veían los días previos a ese tipo de evento*. "
                "**Veces vista** = cuántas veces esa misma firma precedió a un "
                "evento real en el histórico — a más repeticiones, más "
                "confiable el parecido.",
                "",
                "| Parecido | Precedió a | Zona (nodo de la malla) | Veces vista | Suele avisar con |",
                "|---|---|---|---|---|",
            ]
            nodos = {
                r[0]: (r[1], r[2], r[3], r[4])
                for r in conn.execute(
                    "SELECT node_id, nombre, lat, lon, region "
                    "FROM TBL_NODOS_TOPOLOGIA"
                ).fetchall()
            }
            for m in fm[:5]:
                # Lag propio de la firma si ya lo tiene medido; si no, el
                # típico de su clase de evento (ventana_tipica_dias).
                lag_dias = None
                fid = m.get("firma_id")
                if fid is not None:
                    try:
                        r = conn.execute(
                            "SELECT lag_promedio_h, lag_n FROM TBL_FIRMAS "
                            "WHERE id = ?",
                            (fid,),
                        ).fetchone()
                        if r and r[0] and (r[1] or 0) > 0:
                            lag_dias = r[0] / 24
                    except sqlite3.OperationalError:
                        pass
                if lag_dias is None:
                    lag_dias = m.get("ventana_tipica_dias")
                if lag_dias is None:
                    try:
                        r = conn.execute(
                            "SELECT lag_promedio_h FROM tbl_lag_anticipacion "
                            "WHERE event_class = ?",
                            (m.get("event_class"),),
                        ).fetchone()
                        if r and r[0]:
                            lag_dias = r[0] / 24
                    except sqlite3.OperationalError:
                        pass
                lag_txt = f"~{lag_dias:.0f} días" if lag_dias else "—"
                nodo = nodos.get(m["id_nodo"])
                if nodo:
                    lugar = f"**{nodo[0]}** (Nodo {m['id_nodo']})"
                else:
                    lugar = f"Nodo {m['id_nodo']}"
                lineas.append(
                    f"| **{m['similitud']:.0%}** `{_barra(m['similitud'], 5)}` | "
                    f"{m['event_class']} | {lugar} | "
                    f"{m['recurrencia']:,} | {lag_txt} |"
                )
            lineas += [
                "",
                "*SISMO_M5 / M6 / M7 = sismo de magnitud 5+, 6+ o 7+. La zona "
                "es el punto de la malla global UVG-125 donde se aprendió la "
                "firma (nombre y coordenadas lat, lon); los nodos 'Ghost' son "
                "puntos teóricos de la malla sin estación física encima.*",
                "",
            ]

    # ── Muro de Lags: ventana temporal ACTIVA con countdown que decrementa ──
    try:
        ml = conn.execute(
            "SELECT clases, fecha_inicio, fecha_fin, detectado_en "
            "FROM tbl_muro_lags_estado WHERE id=1 AND activo=1"
        ).fetchone()
    except sqlite3.OperationalError:
        ml = None
    if ml:
        import json as _json
        from datetime import datetime as _dtn
        try:
            dini = _dtn.strptime(ml[1], "%Y-%m-%d").date()
            dfin = _dtn.strptime(ml[2], "%Y-%m-%d").date()
            hoy = _dtn.now(timezone.utc).date()  # P2 2026-11-10: utcnow() deprecado
            rini = max(0, (dini - hoy).days)
            rfin = max(0, (dfin - hoy).days)
            t0 = _dtn.strptime(ml[3], "%Y-%m-%d %H:%M")
            # P2 2026-11-10: utcnow() deprecado; t0 es naive -> se compara naive-equivalente
            transc = max(0, (_dtn.now(timezone.utc).replace(tzinfo=None) - t0).days)
            clases_ml = ", ".join(_json.loads(ml[0] or "[]"))
            lineas += [
                "## 🕐 Ventana temporal activa (muro de lags)",
                "",
                "> Varias firmas independientes convergen en las MISMAS fechas. "
                "La ventana se fijó al **detectarla** y el contador **baja** cada "
                "ciclo mientras la señal persiste — no se re-proyecta desde hoy.",
                "",
                f"- **Faltan ~{rini}–{rfin} días** (ventana {ml[1]} → {ml[2]})",
                f"- Detectada hace **{transc} días** · clases: {clases_ml or '—'}",
                "",
            ]
        except (ValueError, TypeError):
            pass

    # ── Lag de anticipación por tipo de evento ──
    try:
        lags = conn.execute(
            "SELECT event_class, lag_promedio_h, lag_max_h, lag_min_h, "
            "n_eventos FROM tbl_lag_anticipacion ORDER BY event_class"
        ).fetchall()
        if lags:
            # El nulo primero: sin él estas horas pueden ser la duración del
            # patrón en vez de su anticipación, y hasta el 2026-10-08 el
            # reporte no distinguía las dos cosas.
            from sentinel_omega.core.firmas.signature_engine import (
                resumen_nulo_lag,
            )
            _nl = resumen_nulo_lag(conn)
            lineas += [
                "## ⏱ Anticipación — con cuánto tiempo suele avisar",
                "",
                "> Medido sobre el histórico: ¿cuántos días **antes** del "
                "evento ya era reconocible su firma? No es un cronómetro "
                "exacto — es el promedio de lo que ha pasado. El hallazgo "
                "contraintuitivo: **los eventos más grandes avisan con más "
                "tiempo**. Un M7 se 'carga' durante más días que un M5.",
                "",
            ]
            if _nl and _nl.get("con_lag"):
                lineas += [
                    f"> **El promedio cuenta solo las firmas que anticipan de "
                    f"verdad.** De {_nl['con_lag']} firmas exigibles con lag, "
                    f"**{_nl['especificas']}** ({_nl['pct_especificas']} %) no "
                    f"aparecen también en ventanas de calma del mismo nodo. Las "
                    f"otras **{_nl['persisten']}** sí, con vida igual o mayor: "
                    f"su «lag» mide cuánto *dura* el patrón, no cuánto avisa, y "
                    f"quedan **fuera** de esta tabla."
                    + (f" Otras {_nl['con_lag_fuera_del_universo']} firmas "
                       f"conservan lag de corridas anteriores pero ya no son "
                       f"exigibles, así que el aviso no las empareja."
                       if _nl.get("con_lag_fuera_del_universo") else ""),
                    "",
                ]
            elif _nl is None:
                lineas += [
                    "> ⚠ Esta base aún **no tiene medido el comparador contra "
                    "calma**, así que estas horas pueden ser la duración del "
                    "patrón y no su anticipación. Se mide al entrenar "
                    "(`calcular_lags_anticipacion`).",
                    "",
                ]
            lineas += [
                "| Evento | Aviso promedio | Máximo | Mínimo | Casos medidos |",
                "|---|---|---|---|---|",
            ]
            for l in lags:
                lineas.append(
                    f"| {l[0]} | **{l[1]/24:.1f} días** | {l[2]/24:.1f} d | "
                    f"{l[3]/24:.1f} d | {l[4]} |"
                )
            lineas += [
                "",
                "*Medición in-sample sobre 32 años de histórico; la ventana "
                "de estudio llega a 14 días, así que los máximos pueden estar "
                "recortados.*",
                "",
            ]
    except sqlite3.OperationalError:
        pass

    # ── Factores: qué distingue firmas lentas de rápidas ──
    try:
        fact = conn.execute(
            "SELECT feature, media_rapidas, media_lentas, diferencia_norm "
            "FROM tbl_factores_lag ORDER BY ABS(diferencia_norm) DESC LIMIT 6"
        ).fetchall()
        if fact:
            lineas += [
                "## 🔍 ¿Qué acelera o retrasa un evento?",
                "",
                "> Comparamos las firmas que avisaron con **poco** tiempo "
                "(rápidas) contra las que avisaron con **mucho** (lentas). "
                "El patrón que salió: cuando hay tormenta geomagnética, el "
                "evento llega pronto — *la tormenta precipita*. Cuando el "
                "espacio está en calma, la corteza se carga despacio y avisa "
                "con más días — *la calma carga*.",
                "",
                "| Variable | En firmas rápidas | En firmas lentas | Qué indica |",
                "|---|---|---|---|",
            ]
            for f in fact:
                nombre = NOMBRES_LLANOS.get(f[0], f[0])
                sesgo = (
                    "más presente cuando el aviso es LARGO"
                    if f[3] > 0
                    else "más presente cuando el evento llega PRONTO"
                )
                lineas.append(
                    f"| {nombre} | {f[1]:.2f} | {f[2]:.2f} | {sesgo} |"
                )
            lineas += [
                "",
                "*Rápidas = tercio de firmas con menor anticipación; lentas = "
                "tercio con mayor.*",
                "",
            ]
    except sqlite3.OperationalError:
        pass

    # ── Memoria y disciplina ──
    firmas = conn.execute(
        "SELECT bot_name, COUNT(*), SUM(recurrencia) FROM TBL_FIRMAS "
        "GROUP BY bot_name ORDER BY bot_name"
    ).fetchall()
    pesos = {
        r[0]: r[1]
        for r in conn.execute("SELECT bot_name, peso FROM TBL_PESOS_BOTS").fetchall()
    }
    if firmas:
        lineas += [
            "## 🧠 Memoria entrenada — lo que el sistema ya aprendió",
            "",
            "> El sistema son **8 bots especializados**: `alfa1` vigila el "
            "clima espacial (30 años), `beta1` la resonancia Schumann — el "
            "latido electromagnético de la Tierra (30 años), `alfa2` los "
            "satélites Sentinel y las fulguraciones GOES (aprende en vivo, "
            "sin backcast), `beta2` la desgasificación volcánica y la "
            "atmósfera (14 años), `delta` el humor de los mercados y las "
            "tendencias (10 años), `omega` el ritmo cósmico (30 años), "
            "`loki` la resonancia de la rotación solar, y `padre` arbitra "
            "entre todos. Cada uno guarda sus propias **firmas** (patrones "
            "de vísperas de evento). El **peso** es su credibilidad ante el "
            "padre: 1.00 = normal; baja cuando falla y se recupera cuando "
            "acierta; puede superar 1.00 solo si detectó algo que el padre "
            "dejó pasar. `alfa2` acumula sus firmas desde los ciclos "
            "operativos, no desde el backcast histórico.",
            "",
            "| Bot | Firmas aprendidas | Veces confirmadas | Credibilidad |",
            "|---|---|---|---|",
        ]
        for f in firmas:
            p = pesos.get(f[0], 1.0)
            lineas.append(
                f"| {f[0]} | {f[1]:,} | {f[2]:,} | {p:.2f} `{_barra(p / 1.5, 6)}` |"
            )

        # alfa2 acumula firmas en vivo (sin backcast): si aún no tiene
        # firmas, mostrarla igual con su estado operativo para que no
        # "desaparezca". (jupiter fue retirado el 2026-10-18; su historia
        # viva se conserva en el Juez, no en la memoria activa.)
        mostrados = {f[0] for f in firmas}
        if "alfa2" not in mostrados:
            cob = conn.execute(
                "SELECT COUNT(DISTINCT timestamp_blk), COALESCE(SUM(total_passes), 0) "
                "FROM tbl_cobertura_satelital"
            ).fetchone()
            ciclos = (cob[0] if cob else 0) or 0
            pases = (cob[1] if cob else 0) or 0
            p = pesos.get("alfa2", 1.0)
            if not ciclos:
                estado = "en vivo · esperando cobertura satelital"
            elif pases == 0:
                estado = (f"en vivo · {ciclos} ciclos · sin feed satelital "
                          f"(instalar eodag + credenciales Copernicus)")
            else:
                estado = f"en vivo · {ciclos} ciclos · {pases} pases observados"
            lineas.append(f"| alfa2 | _{estado}_ | — | {p:.2f} `{_barra(p / 1.5, 6)}` |")

        lineas.append("")

    # ── Asertividad: global, histórica, individual y a 7 días ──
    try:
        # Histórica (backtest 30 años): contadores acumulados por bot
        hist = {
            r[0]: (r[1], r[2])
            for r in conn.execute(
                "SELECT bot_name, aciertos, fallos FROM TBL_PESOS_BOTS"
            ).fetchall()
        }
        # Viva (operación): SOLO filas fase='viva' — vara canónica viva_real
        viva_q = (
            "SELECT bot_name, resultado, COUNT(*) FROM viva_real "
            "WHERE resultado != 'PENDIENTE' "
            "AND bot_name NOT IN ('jupiter') {extra} "
            "GROUP BY bot_name, resultado"
        )

        def _tabla(rows):
            t = {}
            for bot, res, n in rows:
                d = t.setdefault(
                    bot, {"ACIERTO": 0, "FALLO": 0, "FALSO_POSITIVO": 0}
                )
                d[res] = n
            return t

        viva = _tabla(conn.execute(viva_q.format(extra="")).fetchall())
        hace7d = ahora.timestamp() - 7 * 86400
        viva7 = _tabla(
            conn.execute(
                viva_q.format(extra="AND timestamp >= ?"), (hace7d,)
            ).fetchall()
        )

        def _pct(a, f, fp=0):
            total = a + f + fp
            return f"{a/total:.1%}" if total else "—"

        def _viva_pct(t, bot=None):
            if bot is not None:
                d = t.get(bot)
                if not d:
                    return "—"
                return _pct(d["ACIERTO"], d["FALLO"], d["FALSO_POSITIVO"])
            a = sum(d["ACIERTO"] for d in t.values())
            f = sum(d["FALLO"] for d in t.values())
            fp = sum(d["FALSO_POSITIVO"] for d in t.values())
            return _pct(a, f, fp)

        ha = sum(v[0] for v in hist.values())
        hf = sum(v[1] for v in hist.values())

        lineas += [
            "## 🎯 Asertividad — ¿qué tan bien le ha ido?",
            "",
            "> Tres formas de medir lo mismo. **Histórica**: al repasar los "
            "32 años de datos como examen, ¿reconoció las vísperas de los "
            "eventos que ya sabemos que ocurrieron? **Viva**: desde que opera "
            "en tiempo real, cada aviso queda registrado y un auditor "
            "independiente (el Juez) lo califica 72 horas después contra los "
            "sismos que realmente ocurrieron — sin trampa posible. "
            "**7 días**: lo mismo, pero solo la última semana. La viva "
            "empieza en '—' hasta que las primeras ventanas de 72h se "
            "cierran.",
            "",
            "| Métrica | Valor |",
            "|---|---|",
            f"| **Histórica** (examen sobre 32 años) | {_pct(ha, hf)} |",
            f"| **Viva** (operación real, auditada) | {_viva_pct(viva)} |",
            f"| **Últimos 7 días** (viva) | {_viva_pct(viva7)} |",
            "",
            "### Por bot",
            "",
            "| Bot | Histórica | Viva | Viva 7d | Marcador | Voto | Exigibles |",
            "|---|---|---|---|---|---|---|",
        ]
        pesos_tbl = {
            r[0]: r[1]
            for r in conn.execute(
                "SELECT bot_name, peso FROM TBL_PESOS_BOTS"
            ).fetchall()
        }
        # ── El MARCADOR no es el VOTO, y «Credibilidad» era el marcador ──────
        #
        # `TBL_PESOS_BOTS.peso` es el paseo multiplicativo, alimentado de
        # aciertos/fallos, que estan al 95-100 % en los nueve porque el 98,9 %
        # de los «aciertos» son silencio en calma --- asi que se satura arriba.
        # La bitacora del 25-sep §4: «el castigo diferenciado llega al marcador
        # pero no llega al voto». Medido el 8-oct: beta2 en el techo (1,5) con
        # CERO firmas exigibles. Llamar a eso «Credibilidad» era el titulo mas
        # equivocado del reporte.
        voto_tbl, voto_origen = {}, None
        try:
            from sentinel_omega.config.sentinel_config import load_config
            from sentinel_omega.core.juez.pesos import cargar_pesos
            _j = getattr(load_config(), "juez", None)
            _pm = bool(getattr(_j, "peso_por_merito", False))
            _mv = int(getattr(_j, "minimo_ventanas", 50))
            _pv = cargar_pesos(conn, por_merito=_pm, minimo_ventanas=_mv)
            _ap = int(_pv.pop("_meritos_aplicados", 0) or 0)
            _co = int(_pv.pop("_competencias_aplicadas", 0) or 0)
            voto_tbl = {str(k).lower(): float(v) for k, v in _pv.items()}
            voto_origen = (f"mérito contra el silencio ({_ap} bots)" if _ap else
                           (f"competencia por clase ({_co} bots); el mérito pide "
                            f"≥{_mv} ventanas vivas y no las hay" if _co else
                            "el marcador almacenado — el mérito no tiene evidencia"))
        except Exception as e:  # noqa: BLE001 — el reporte sale igual
            voto_origen = f"no se pudo calcular ({type(e).__name__})"
        # Consolidada no es exigible: la promocion va por recurrencia.
        exig_tbl = {}
        try:
            _cf = {r[1] for r in conn.execute("PRAGMA table_info(TBL_FIRMAS)")}
            if "exigible" in _cf:
                for r in conn.execute(
                    "SELECT bot_name, "
                    " SUM(CASE WHEN estado='consolidada' THEN 1 ELSE 0 END), "
                    " SUM(CASE WHEN estado='consolidada' AND "
                    "          COALESCE(exigible,1)=1 THEN 1 ELSE 0 END) "
                    "FROM TBL_FIRMAS GROUP BY bot_name"
                ).fetchall():
                    exig_tbl[str(r[0]).lower()] = (int(r[1] or 0), int(r[2] or 0))
        except sqlite3.OperationalError:
            pass

        for bot in sorted((set(hist) | set(viva) | set(pesos_tbl)) - BOTS_RETIRADOS):
            h = hist.get(bot)
            bl = str(bot).lower()
            # Un bot sin peso ya NO sale con 1.00: eso le daba credibilidad
            # plena por no tener medicion (regla 7, el default benigno).
            marc = pesos_tbl.get(bot)
            vot = voto_tbl.get(bl)
            ex = exig_tbl.get(bl)
            lineas.append(
                f"| {bot} | {_pct(h[0], h[1]) if h else '—'} | "
                f"{_viva_pct(viva, bot)} | {_viva_pct(viva7, bot)} | "
                f"{'—' if marc is None else f'{marc:.2f}'} | "
                f"{'—' if vot is None else f'{vot:.2f}'}"
                f"{'' if (vot is None or marc is None or abs(vot - marc) < 1e-4) else ' ≠'} | "
                f"{'—' if not ex else f'{ex[1]}/{ex[0]}'} |"
            )
        lineas += [
            "",
            "*La histórica mide reconocimiento de patrones dentro de los "
            "mismos datos con que se entrenó (por eso es tan alta). La viva "
            "es la prueba honesta: predicciones a futuro calificadas contra "
            "la realidad.*",
            "",
            f"***Marcador** es `TBL_PESOS_BOTS`: un paseo multiplicativo que la "
            f"calma refuerza cada ventana, así que se satura arriba y deja de "
            f"informar. **Voto** es lo que el Padre aplica de verdad; si "
            f"coinciden, el mérito no se pudo calcular y el voto cayó al "
            f"marcador. Origen del voto ahora: {voto_origen}. **Exigibles** son "
            f"las firmas consolidadas que emparejan eventos MÁS que calma, de "
            f"las consolidadas totales — consolidar va por recurrencia, así que "
            f"un patrón que reaparece en calma se consolida igual.*",
            "",
        ]
    except sqlite3.OperationalError:
        pass

    # ── Reconocimiento, falsa alarma y GANANCIA ──
    #
    # Hasta el 2026-10-08 esta seccion mostraba solo in-sample / causal / sesgo
    # y ponia un ✅ verde con «sesgo < 5% = el bot generaliza de verdad». Medido
    # ese dia, `alfa1` reconocia el 95,0 % de los eventos Y emparejaba el
    # 94,5 % de la CALMA: sesgo 0,003, o sea ✅ --- con ganancia +0,005. El
    # sesgo mide MEMORIZACION; no dice nada de si la memoria distingue.
    #
    # Las columnas `falsa_alarma`/`ganancia` entraron el 2026-10-07. Hay que
    # preguntar si existen antes de pedirlas: el `except OperationalError: pass`
    # de abajo borraria la seccion entera en silencio.
    try:
        _cols_s = {r[1] for r in conn.execute(
            "PRAGMA table_info(tbl_sesgo_aprendizaje)")}
        _hay_g = {"falsa_alarma", "ganancia"} <= _cols_s
        _campos = "bot, recon_insample, recon_causal, sesgo"
        if _hay_g:
            _campos += ", falsa_alarma, ganancia, castigos"
        sesgo = conn.execute(
            f"SELECT {_campos} FROM tbl_sesgo_aprendizaje "
            f"ORDER BY {'ganancia' if _hay_g else 'sesgo'} DESC"
        ).fetchall()
        if sesgo and _hay_g:
            lineas += [
                "## 🪞 Reconocimiento, falsa alarma y **ganancia**",
                "",
                "> **Causal** son los eventos que su memoria reconoce con lo que "
                "ya tenía **antes** de que ocurrieran. **Calma** es cuánta "
                "calma empareja igual. La **ganancia** es la resta, y es el "
                "número que decide: reconocer el 95 % emparejando el 94,5 % es "
                "ganancia 0,005 — eso es alarmismo, no aprendizaje. El "
                "**sesgo** (in-sample − causal) solo mide memorización, y era "
                "lo único que esta sección mostraba hasta el 2026-10-07.",
                "",
                "| Bot | In-sample | Causal | Calma | **Ganancia** | Sesgo | Castigos |",
                "|---|---|---|---|---|---|---|",
            ]
        elif sesgo:
            lineas += [
                "## 🪞 Realidad vs fantasía — el sesgo de aprendizaje",
                "",
                "> ⚠️ Esta base **no tiene medida la falsa alarma**, así que "
                "`Causal` NO se puede leer como acierto: un bot cuya memoria "
                "empareje también la calma sale con causal alto sin aprender "
                "nada. Corre `evaluar_sesgo_aprendizaje` para tener la "
                "ganancia. Mientras tanto, el **sesgo** solo dice cuánto de la "
                "competencia era memorización.",
                "",
                "| Bot | In-sample | **Causal (real)** | Sesgo (fantasía) |",
                "|---|---|---|---|",
            ]
        def _p(v):
            # Los bots que no entrenan (BOTS_LIVE_ONLY) no tienen sesgo:
            # sus valores llegan en None y reventaban el formateo.
            return "—" if v is None else f"{v:.1%}"

        def _sp(v):
            return "—" if v is None else f"{v:+.1%}"

        for b in sesgo:
            if _hay_g:
                g = b[5]
                # El semaforo va sobre la GANANCIA, no sobre el sesgo.
                if g is None:
                    flag = ""
                elif g <= 0.02:
                    flag = " ⚠️ no discrimina"
                elif g < 0.20:
                    flag = " ⚠️"
                else:
                    flag = " ✅"
                lineas.append(
                    f"| {b[0]} | {_p(b[1])} | {_p(b[2])} | {_p(b[4])} | "
                    f"**{_sp(g)}**{flag} | {_sp(b[3])} | "
                    f"{'—' if b[6] is None else b[6]} |"
                )
            else:
                flag = "" if b[3] is None else (
                    " ⚠️" if b[3] > 0.20 else "")
                lineas.append(
                    f"| {b[0]} | {_p(b[1])} | **{_p(b[2])}** | "
                    f"{_sp(b[3])}{flag} |"
                )
        if _hay_g:
            lineas += [
                "",
                "*Ganancia ≤ 2 % = su memoria empareja la calma casi igual "
                "que los eventos, así que el reconocimiento alto no es "
                "aprendizaje. Ganancia alta = distingue de verdad. El sesgo "
                "se queda al lado porque mide otra cosa: memorización.*",
                "",
            ]
        else:
            lineas += [
                "",
                "*Sesgo alto = su competencia era comodidad in-sample. Y sin "
                "la falsa alarma medida, un sesgo bajo NO significa que el "
                "bot acierte: puede estar emparejando todo.*",
                "",
            ]
    except sqlite3.OperationalError:
        pass

    # ── Mapa de calor de correlaciones aprendidas ──
    try:
        corr_rows = conn.execute(
            "SELECT event_class, feature, ratio, n_firmas "
            "FROM tbl_patrones_correlacion ORDER BY event_class, feature"
        ).fetchall()
        if corr_rows:
            event_classes = sorted(set(r[0] for r in corr_rows))
            # Pick top 8 most discriminating features by max deviation from 1.0
            feat_dev: dict = {}
            for _, feat, ratio, _ in corr_rows:
                d = abs(ratio - 1.0)
                if d > feat_dev.get(feat, 0.0):
                    feat_dev[feat] = d
            top_feats = [f for f, _ in
                         sorted(feat_dev.items(), key=lambda x: -x[1])[:8]]

            lookup = {(r[0], r[1]): r[2] for r in corr_rows}

            def _celda(ratio):
                if ratio is None:
                    return "  —  "
                if ratio >= 2.0:
                    return f"🔴{ratio:.1f}"
                if ratio >= 1.5:
                    return f"🟠{ratio:.1f}"
                if ratio >= 1.2:
                    return f"🟡{ratio:.1f}"
                if ratio >= 0.8:
                    return f"⬜{ratio:.1f}"
                return f"🔵{ratio:.1f}"

            lineas += [
                "## 🗺 Correlaciones aprendidas — qué precede a cada evento",
                "",
                "> Mapa de calor: qué tan elevada está cada variable en los "
                "**14 días previos** a cada tipo de evento comparado con su nivel "
                "habitual. 🔴≥2× · 🟠≥1.5× · 🟡≥1.2× · ⬜~normal · 🔵↓bajo. "
                "Un 🔴 en 'SO₂' para 'ERUPCION_VEI4' significa que justo antes "
                "de esas erupciones el SO₂ estaba el doble de lo normal. "
                "Un 🔵 en 'Kp' para 'SISMO_M7' confirma el Silent Trigger: "
                "los grandes sismos a veces ocurren en calma geomagnética.",
                "",
            ]

            # Header row
            short = {
                ec: ec.replace("SISMO_M", "M").replace("ERUPCION_", "🌋VEI")
                       .replace("TORMENTA_", "☀️Kp")
                for ec in event_classes
            }
            header = "| Variable |" + "".join(
                f" {short[ec]} |" for ec in event_classes
            )
            sep = "|---|" + "---|" * len(event_classes)
            lineas += [header, sep]

            for feat in top_feats:
                nombre = NOMBRES_LLANOS.get(feat, feat)[:38]
                row = f"| {nombre} |"
                for ec in event_classes:
                    row += f" {_celda(lookup.get((ec, feat)))} |"
                lineas.append(row)
            lineas.append("")
    except sqlite3.OperationalError:
        pass

    # ── Top 10 patrones del sistema ──
    try:
        top_firmas = conn.execute(
            "SELECT firma_id, bot_name, event_class, id_nodo, recurrencia, "
            "estado, lag_promedio_h FROM TBL_FIRMAS "
            "WHERE estado IN ('consolidada','recurrente') "
            "ORDER BY recurrencia DESC LIMIT 10"
        ).fetchall()
        if top_firmas:
            nodos_top = {
                r[0]: r[1]
                for r in conn.execute(
                    "SELECT node_id, nombre FROM TBL_NODOS_TOPOLOGIA"
                ).fetchall()
            }
            lineas += [
                "## 🏆 Top 10 patrones del sistema",
                "",
                "> Los **patrones más vistos** en 32 años de historia: firmas "
                "que el sistema reconoció más veces antes de un evento. "
                "Cuantas más repeticiones, más confiable es el patrón como señal. "
                "El **aviso** es el tiempo de anticipación típico que esa firma "
                "da antes del evento.",
                "",
                "| # | Evento | Bot | Zona / Nodo | Veces | Estado | Aviso |",
                "|---|---|---|---|---|---|---|",
            ]
            estado_icon = {"consolidada": "✅", "recurrente": "🔁"}
            event_icon = {
                "SISMO": "🌎", "ERUPCION": "🌋", "TORMENTA": "☀️",
                "HURACAN": "🌀", "TSUNAMI": "🌊",
            }
            for i, (fid, bot, ec, nodo_id, rec, estado, lag_h) in \
                    enumerate(top_firmas, 1):
                zona = (nodos_top.get(nodo_id) or f"nodo {nodo_id}") \
                    if nodo_id else "global"
                lag_txt = f"~{lag_h/24:.0f}d" if lag_h else "—"
                eicon = next(
                    (v for k, v in event_icon.items() if ec.startswith(k)), "📍"
                )
                lineas.append(
                    f"| {i} | {eicon} **{ec}** | {bot} | {zona} | "
                    f"{rec:,} | {estado_icon.get(estado, '🆕')} {estado} | "
                    f"{lag_txt} |"
                )
            lineas.append("")
    except sqlite3.OperationalError:
        pass

    # ── Patrones por tipo de evento — top 5 por clase ──
    try:
        event_classes_all = [
            r[0] for r in conn.execute(
                "SELECT DISTINCT event_class FROM TBL_FIRMAS ORDER BY event_class"
            ).fetchall()
        ]
        if event_classes_all:
            nodos_ev = {
                r[0]: (r[1], r[2], r[3])
                for r in conn.execute(
                    "SELECT node_id, nombre, lat, lon FROM TBL_NODOS_TOPOLOGIA"
                ).fetchall()
            }
            lineas += [
                "## 📊 Patrones por tipo de evento — top 5 por clase",
                "",
                "> Para cada tipo de evento que el sistema ha aprendido, "
                "las 5 firmas más consolidadas: los patrones más reconocibles "
                "que preceden a ese tipo de evento. La **zona** es el nodo de "
                "la malla UVG-125 donde se aprendió la firma.",
                "",
            ]
            ev_icons = {
                "SISMO": "🌎", "ERUPCION": "🌋", "TORMENTA": "☀️",
                "HURACAN": "🌀", "TSUNAMI": "🌊",
            }
            estado_icon2 = {"consolidada": "✅", "recurrente": "🔁"}
            for ec in event_classes_all:
                firmas_ec = conn.execute(
                    "SELECT bot_name, id_nodo, recurrencia, estado, lag_promedio_h "
                    "FROM TBL_FIRMAS WHERE event_class = ? "
                    "ORDER BY recurrencia DESC LIMIT 5",
                    (ec,),
                ).fetchall()
                if not firmas_ec:
                    continue
                eicon = next(
                    (v for k, v in ev_icons.items() if ec.startswith(k)), "📍"
                )
                lineas += [
                    f"### {eicon} {ec}",
                    "",
                    "| Bot | Zona (nodo de la malla) | Veces vista | Estado | Aviso típico |",
                    "|---|---|---|---|---|",
                ]
                for bot, nodo_id, rec, estado, lag_h in firmas_ec:
                    if nodo_id and nodo_id in nodos_ev:
                        n = nodos_ev[nodo_id]
                        zona = f"{n[0]} ({n[1]:.1f}, {n[2]:.1f})"
                    else:
                        zona = f"nodo {nodo_id}" if nodo_id else "global"
                    lag_txt = f"~{lag_h/24:.0f} días" if lag_h else "—"
                    lineas.append(
                        f"| {bot} | {zona} | {rec:,} | "
                        f"{estado_icon2.get(estado, '🆕')} {estado} | "
                        f"{lag_txt} |"
                    )
                lineas.append("")
    except sqlite3.OperationalError:
        pass

    # ── Orden de los precursores: ¿la secuencia importa? ──
    try:
        ordenes = conn.execute(
            "SELECT conjunto, n_total, orden_dominante, frac_dominante, "
            "veredicto FROM tbl_orden_veredictos "
            "WHERE veredicto NOT LIKE 'SIN VEREDICTO%' "
            "ORDER BY n_total DESC LIMIT 6"
        ).fetchall()
        if ordenes:
            lineas += [
                "## 🔀 Orden de los precursores — ¿importa la secuencia?",
                "",
                "> El Padre también observa el **orden** en que se activaron "
                "los dominios en la víspera de cada evento (¿primero el gas y "
                "luego los sismos, o al revés?) y discierne contando: si una "
                "secuencia domina claramente, el orden IMPORTA; si las "
                "permutaciones se reparten parejo, es INDIFERENTE — lo que "
                "pesa es la convergencia, no la coreografía.",
                "",
                "| Conjunto de dominios | Casos | Secuencia dominante | % | Veredicto |",
                "|---|---:|---|---:|---|",
            ]
            for o in ordenes:
                lineas.append(
                    f"| {o[0]} | {o[1]:,} | {o[2]} | {o[3]:.0%} | "
                    f"**{o[4]}** |"
                )
            lineas.append("")
    except sqlite3.OperationalError:
        pass

    # ── Secuencia de nodos: la ruta por la que se mueve la energía ──
    try:
        rutas = conn.execute(
            "SELECT secuencia, frecuencia_total, n_clases, alcance, interpretacion "
            "FROM tbl_secuencia_veredictos ORDER BY (alcance='GLOBAL') DESC, "
            "frecuencia_total DESC LIMIT 8"
        ).fetchall()
        if rutas:
            n_global = sum(1 for r in rutas if r[3] == "GLOBAL")
            lineas += [
                "## 🌐 Cimática: cómo se mueve la energía por la malla",
                "",
                "> Más allá de *qué* nodos se activan, importa **en qué orden** "
                "espacial — la ruta por la que la energía se propaga antes de un "
                "evento. Una ruta que se repite ante **distintos tipos** de "
                "evento es **GLOBAL**: confirma una cimática organizada, un "
                "sistema liberando energía con precursores y gatillos "
                "identificables. Una ruta ligada a un solo tipo es **LOCAL** — "
                "una causa específica de ese nodo o región.",
                "",
                f"**{n_global}** de las {len(rutas)} rutas recurrentes mostradas "
                f"son globales (cimática organizada).",
                "",
                "| Ruta de propagación | Apariciones | Tipos de evento | Alcance |",
                "|---|---:|---:|---|",
            ]
            for r in rutas:
                marca = "🌐 **GLOBAL**" if r[3] == "GLOBAL" else "📍 LOCAL"
                lineas.append(
                    f"| {r[0]} | {r[1]:,} | {r[2]} | {marca} |"
                )
            lineas.append("")
    except sqlite3.OperationalError:
        pass

    # ── Auditoría del Juez — separada por fase (viva vs entrenamiento) ──
    try:
        juez_fases = conn.execute(
            "SELECT fase, resultado, COUNT(*) FROM TBL_JUEZ_AUDITORIA "
            "GROUP BY fase, resultado"
        ).fetchall()
    except sqlite3.OperationalError:
        juez_fases = [
            ("viva", r, n) for r, n in conn.execute(
                "SELECT resultado, COUNT(*) FROM TBL_JUEZ_AUDITORIA "
                "GROUP BY resultado").fetchall()
        ]
    if juez_fases:
        traduccion = {
            "ACIERTO": "ACIERTO — avisó y el evento ocurrió",
            "FALLO": "FALLO — el evento ocurrió sin aviso (lo más castigado)",
            "FALSO_POSITIVO": "FALSO POSITIVO — avisó y no pasó nada",
            "PENDIENTE": "PENDIENTE — ventana de 72h aún abierta",
        }
        vivas = {r: n for f, r, n in juez_fases if f == "viva"}
        entren = {}
        for f, r, n in juez_fases:
            if f != "viva":
                entren[r] = entren.get(r, 0) + n
        lineas += [
            "## ⚖️ El Juez — auditoría independiente",
            "",
            "> El Juez es un auditor que **nunca predice**: solo registra "
            "cada aviso de los bots y, cuando se cierra la ventana de 72 "
            "horas, lo compara contra el catálogo sísmico real (USGS) y "
            "dicta sentencia. Dejar pasar un evento castiga 10 veces más "
            "que una falsa alarma — preferimos un sistema nervioso a uno "
            "dormido. **Solo la fase viva puntúa asertividad**; el resto es "
            "bitácora de entrenamiento y no se mezcla.",
            "",
            "**Operación viva (lo que cuenta):**",
        ]
        for r in ("ACIERTO", "FALLO", "FALSO_POSITIVO", "PENDIENTE"):
            if vivas.get(r):
                lineas.append(f"- {traduccion[r]}: {vivas[r]:,}")
        if entren:
            lineas += [
                "",
                "**Bitácora de entrenamiento (reconocimiento/backtest/"
                "trasfondo — no puntúa):**",
            ]
            for r, n in sorted(entren.items()):
                lineas.append(f"- {r}: {n:,}")
        lineas.append("")

    # ── 🧾 Bitácora del sistema: versión, cambios y salud entre cortes ──
    # Cada corte guarda su instantánea en tbl_salud_sistema y se compara con
    # el corte anterior: así el reporte deja traza de la evolución del propio
    # Sentinel (¿el 43% vivo de hoy es mejor o peor que hace 10 ciclos?) y
    # permite post-mortems robustos.
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS tbl_salud_sistema ("
            "ts REAL PRIMARY KEY, version TEXT, fantasma REAL, viva REAL, "
            "aciertos INTEGER, fallos INTEGER, pendientes INTEGER, "
            "pesos_json TEXT, creada_at TEXT DEFAULT (datetime('now')))"
        )
        version_modelo = "—"
        try:
            import sys as _sys
            _sys.path.insert(0, str(Path(__file__).parent.parent))
            from sentinel_omega.config.sentinel_config import SentinelOmegaConfig
            version_modelo = SentinelOmegaConfig().version
        except Exception:
            pass

        pesos_now = dict(conn.execute(
            "SELECT bot_name, peso FROM TBL_PESOS_BOTS").fetchall())
        juez_now = dict(conn.execute(
            "SELECT resultado, COUNT(*) FROM viva_real "
            "GROUP BY resultado").fetchall())
        aciertos_now = juez_now.get("ACIERTO", 0)
        fallos_now = juez_now.get("FALLO", 0)
        pend_now = juez_now.get("PENDIENTE", 0)
        _tot = aciertos_now + fallos_now + juez_now.get("FALSO_POSITIVO", 0)
        viva_now = (aciertos_now / _tot) if _tot else None
        fant_now = ciclo[3] if ciclo else None

        previo_salud = conn.execute(
            "SELECT ts, version, fantasma, viva, aciertos, fallos, pendientes, "
            "pesos_json FROM tbl_salud_sistema ORDER BY ts DESC LIMIT 1"
        ).fetchone()
        historia = conn.execute(
            "SELECT viva FROM tbl_salud_sistema ORDER BY ts DESC LIMIT 5"
        ).fetchall()

        lineas += [
            "## 🧾 Bitácora del sistema — versión, cambios y salud",
            "",
            "> No solo el planeta: el propio Sentinel deja traza. Cada corte "
            "registra versión, pesos y métricas, y se compara con el corte "
            "anterior — así se ve si un cambio mejoró o empeoró el "
            "comportamiento, y los post-mortems tienen base.",
            "",
            f"| Campo | Este corte | Corte anterior | Cambio |",
            f"|---|---|---|---|",
        ]

        def _delta(a, b, fmt="{:+.1f}"):
            if a is None or b is None:
                return "—"
            return fmt.format(a - b)

        prev_ver = previo_salud[1] if previo_salud else None
        lineas.append(
            f"| Versión del modelo | {version_modelo} | {prev_ver or '—'} | "
            f"{'sin cambio' if prev_ver == version_modelo else ('**CAMBIÓ**' if prev_ver else '—')} |")
        lineas.append(
            # HERMANO del error de la ganancia: esta asertividad cuenta los
            # silencios acertados, o sea casi todo. La columna `viva` de
            # tbl_salud_sistema se sigue guardando con esta definición para no
            # romper la serie histórica (migración hacia delante), pero NO se
            # muestra sola: al lado va la ganancia honesta.
            f"| Asertividad viva *(cuenta los silencios)* | "
            f"{f'{viva_now:.1%}' if viva_now is not None else '—'} | "
            f"{f'{previo_salud[3]:.1%}' if previo_salud and previo_salud[3] is not None else '—'} | "
            f"{_delta(viva_now, previo_salud[3] if previo_salud else None, '{:+.1%}')} |")
        if molchan is not None:
            lineas.append(
                f"| **Ganancia real** (precisión ÷ tasa base) | "
                f"{f'{molchan.ganancia:.2f}×' if molchan.ganancia is not None else '—'} | "
                f"— | 1× = no aporta |")
        prev_aciertos = f"{previo_salud[4]:,} / {previo_salud[5]:,}" if (previo_salud and previo_salud[4] is not None and previo_salud[5] is not None) else "—"
        lineas.append(
            f"| Aciertos / Fallos (vivos) | {aciertos_now:,} / {fallos_now:,} | "
            f"{prev_aciertos} | "
            f"{_delta(float(aciertos_now), float(previo_salud[4]) if (previo_salud and previo_salud[4] is not None) else None, '{:+.0f}') } aciertos |")
        prev_pend = f"{previo_salud[6]:,}" if (previo_salud and previo_salud[6] is not None) else "—"
        lineas.append(
            f"| Pendientes de auditoría | {pend_now:,} | "
            f"{prev_pend} | "
            f"{_delta(float(pend_now), float(previo_salud[6]) if (previo_salud and previo_salud[6] is not None) else None, '{:+.0f}')} |")

        # Movimiento de pesos por bot (disciplina en acción)
        if previo_salud and previo_salud[7]:
            pesos_prev = json.loads(previo_salud[7])
            movidos = []
            for bot, p in sorted(pesos_now.items()):
                pp = pesos_prev.get(bot)
                if pp is not None and abs(p - pp) > 0.001:
                    movidos.append(f"{bot} {pp:.2f}→{p:.2f}")
            lineas.append(
                f"| Pesos de bots | {len(pesos_now)} bots | — | "
                f"{'; '.join(movidos) if movidos else 'sin movimiento'} |")
        else:
            lineas.append(
                f"| Pesos de bots | "
                f"{', '.join(f'{b} {p:.2f}' for b, p in sorted(pesos_now.items()))} "
                f"| — | primera bitácora |")

        if len(historia) > 1:
            trend = " → ".join(
                f"{h[0]:.0%}" if h[0] is not None else "—"
                for h in reversed(historia))
            lineas.append("")
            lineas.append(f"*Asertividad viva, últimos cortes: {trend}*")
        lineas.append("")

        # ── Mérito: quién le gana al silencio ──
        # El peso de arriba es un paseo multiplicativo topado en 1.0, y con la
        # calma reforzando cada ventana los bots se pegan al techo: medido el
        # 2026-09-25, 8 de 9 en 1.000 y un castigo borrado en 5,9 h de mediana.
        # Esto mide lo otro: cuánto AHORRA cada bot frente a callarse siempre,
        # en la moneda del Juez. Es informativo mientras `juez.peso_por_merito`
        # esté en false; encenderlo cambia cómo vota el consenso.
        try:
            from sentinel_omega.core.juez.pesos import pesos_por_merito
            merito = pesos_por_merito(conn, sev_fallo=SEV_FALLO,
                                      sev_falso_positivo=SEV_FALSO_POS)
        except Exception:  # noqa: BLE001 — el reporte sale igual
            merito = {}
        # ── Quién es bueno en QUÉ ──
        try:
            from sentinel_omega.core.juez.pesos import (
                competencia_por_clase,
                tendencia_competencia,
            )
            perfil = competencia_por_clase(conn)
            tend = tendencia_competencia(conn)
        except Exception:  # noqa: BLE001
            perfil, tend = {}, {}
        if perfil:
            clases = sorted({c for d in perfil.values() for c in d})
            lineas += [
                "### Quién ve QUÉ — competencia por clase de evento",
                "",
                "> Un solo número por bot aplasta al especialista. Aquí, la "
                "fracción de eventos de cada tamaño que cada bot SÍ vio. "
                "Sale de las fases que discriminan (trasfondo y viva): la de "
                "reconocimiento marca todo como acierto y no enseña nada. "
                "La flecha compara con el primer corte guardado.",
                "",
                "| bot | " + " | ".join(clases) + " |",
                "|---|" + "---:|" * len(clases),
            ]
            for bot in sorted(perfil, key=lambda b: -max(
                    (d["tasa"] for d in perfil[b].values()), default=0)):
                celdas = []
                for clase in clases:
                    d = perfil[bot].get(clase)
                    if not d:
                        celdas.append("—")
                        continue
                    txt = f"{d['tasa']:.0%} ({d['vistos']}/{d['total']})"
                    cam = (tend.get(bot, {}).get(clase) or {}).get("cambio")
                    if cam is not None and abs(cam) >= 0.02:
                        txt += " ↑" if cam > 0 else " ↓"
                    celdas.append(txt)
                lineas.append(f"| {bot} | " + " | ".join(celdas) + " |")
            mejores = {}
            for clase in clases:
                cand = [(b, perfil[b][clase]["tasa"]) for b in perfil
                        if clase in perfil[b]]
                if cand:
                    mejores[clase] = max(cand, key=lambda x: x[1])
            lineas += [
                "",
                "**El mejor de cada clase:** "
                + " · ".join(f"{c} → **{b}** ({t:.0%})"
                             for c, (b, t) in sorted(mejores.items())) + ".",
                "",
                "*El peso de cada bot en el consenso es el de su MEJOR clase: "
                "un experto que solo sirve para una cosa, sirve.*",
                "",
            ]
        if merito:
            lineas += [
                "### ¿Qué bot aporta algo? — mérito contra quedarse callado",
                "",
                "> El peso de disciplina premia sobrevivir a la calma, y la calma "
                "es casi todo. Esto pesa distinto: cada bot paga sus errores en "
                "la moneda del Juez (omitir ×10, falsa alarma ×1) y se compara "
                "con lo que habría pagado **sin abrir la boca**. Ahorro positivo "
                "= aporta. Cero = es indistinguible del silencio.",
                "",
                "| bot | peso actual | mérito | ahorro | detecta | falsas alarmas "
                "| precisión al alarmar |",
                "|---|---:|---:|---:|---:|---:|---:|",
            ]
            umbral = None
            for bot, m in sorted(merito.items(), key=lambda x: -x[1]["peso"]):
                actual = pesos_now.get(bot)
                umbral = m.get("umbral_rentable")
                prec = m.get("precision")
                marca = " ✅" if m.get("alarma_rentable") else ""
                lineas.append(
                    f"| {bot} | {f'{actual:.3f}' if actual is not None else '—'} "
                    f"| {m['peso']:.3f} | {m['ahorro']:+.1%} "
                    f"| {m['detectados']}/{m['eventos']} | {m['falsos_positivos']} "
                    f"| {f'{prec:.1%}' if prec is not None else '—'}{marca} |")
            if umbral is not None:
                lineas += [
                    "",
                    f"*Una alarma sale a cuenta cuando la probabilidad de evento "
                    f"en su ventana supera **{umbral:.1%}** --- eso es lo que fija "
                    f"castigar el silencio diez veces más que la falsa alarma. "
                    f"La columna de precisión dice quién llega al listón.*",
                ]
            gana = [b for b, m in merito.items() if m["ahorro"] > 0]
            mudos = [b for b, m in merito.items()
                     if m["falsos_positivos"] == 0 and m["detectados"] == 0]
            lineas += [
                "",
                f"**Le ganan al silencio:** {', '.join(sorted(gana)) if gana else 'ninguno'}."
                + (f" **Nunca alarman:** {', '.join(sorted(mudos))}." if mudos else ""),
                "",
            ]

        # Guardar la instantánea de ESTE corte (al final, para comparar el próximo)
        conn.execute(
            "INSERT OR REPLACE INTO tbl_salud_sistema "
            "(ts, version, fantasma, viva, aciertos, fallos, pendientes, pesos_json) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (ahora.timestamp(), version_modelo, fant_now, viva_now,
             aciertos_now, fallos_now, pend_now, json.dumps(pesos_now)))
        conn.commit()
    except sqlite3.OperationalError:
        pass

    total_ciclos = conn.execute("SELECT COUNT(*) FROM TBL_CICLOS").fetchone()[0]

    # ── Cobertura Schumann (D4 H3) ──
    lineas += _seccion_cobertura_schumann(conn, ahora)

    # ── Sección de aciertos ──
    try:
        lineas.append("")
        lineas.append(seccion_aciertos_markdown(db_path, dias=30))
    except Exception as e:
        import logging
        logging.warning(f"Error agregando sección de aciertos: {e}")

    lineas += [
        "---",
        "*Todos los datos provienen de fuentes públicas oficiales (NOAA, "
        "USGS, NASA, ESA). Nada aquí es un pronóstico oficial de protección "
        "civil: es investigación de precursores en curso.*",
        "",
        f"*Ciclos totales: {total_ciclos:,} · Sentinel Omega · Fractal Core Research*",
    ]

    conn.close()
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    contenido = "\n".join(lineas) + "\n"
    out.write_text(contenido, encoding="utf-8")

    # Versionado: cada corte queda guardado en estado/historial/AAAA/MM/
    # con fecha y hora local (UTC-6) en el nombre. El operador va vaciando
    # carpetas viejas cuando quiera; REPORTE.md siempre es el último.
    from datetime import timedelta
    local = ahora - timedelta(hours=6)
    version_dir = out.parent / "historial" / local.strftime("%Y") / local.strftime("%m")
    version_dir.mkdir(parents=True, exist_ok=True)
    version_file = version_dir / f"{local.strftime('%Y-%m-%d_%H-%M')}_MX.md"
    version_file.write_text(contenido, encoding="utf-8")

    print(f"Reporte generado: {out}")
    print(f"Versión guardada: {version_file}")
    return contenido


if __name__ == "__main__":
    db = sys.argv[1] if len(sys.argv) > 1 else DB_DEFAULT
    out = sys.argv[2] if len(sys.argv) > 2 else OUT_DEFAULT
    generar(db, out)
