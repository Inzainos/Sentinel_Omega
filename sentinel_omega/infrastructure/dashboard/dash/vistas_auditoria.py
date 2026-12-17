"""
Vistas D1–D4 de la auditoría de documentos originales (2026-12-14,
`estado/AUDITORIA_DOCS_ORIGINALES_2026-12-14.md`, Doc(6) del dashboard):

  D1  REPORTES            — repositorio vivo de reportes (estado/ + historial)
  D2  GALERÍA CIMÁTICA    — top-N de patrones recurrentes con su figura
  D3  CARGA TERRESTRE     — energía sísmica liberada contra su historia
  D4  TRAZABILIDAD        — qué dijo cada bot antes/durante/después de un evento

Reglas del repo que gobiernan este archivo:
  * Dato faltante = NULL y se DICE «sin dato»; nunca un número plausible.
  * D3 NO usa `TBL_NODOS_TOPOLOGIA.saturacion`: medido el 2026-12-14, está
    congelada desde 2026-08-16 (`update_nodo_energy` no tiene llamadores) y
    `tbl_nodo_estado_dinamico` tiene 0 filas. La carga se estima con la
    energía sísmica LIBERADA (Gutenberg-Richter, log10 E = 1.5 M + 4.8) del
    catálogo `tbl_historico_sismico_raw` (piso M4.5 homogéneo 1994→hoy), como
    percentil contra todas las ventanas de 30 días de la historia. La energía
    «todavía contenida» no se mide: se declara sin dato.
  * Las funciones de cálculo son puras (reciben DataFrames / rutas) para
    poder probarlas sin Dash ni base de producción.
"""
from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Callable, Dict, List, Optional

import pandas as pd
from dash import dcc, html
import dash
import plotly.graph_objects as go

# ─────────────────────────────────────────────────────────────────────
# D2 — figura cimática determinista (puerto 1:1 de CimaticaFigura.tsx)
# ─────────────────────────────────────────────────────────────────────

_M32 = 0xFFFFFFFF


def _imul(a: int, b: int) -> int:
    return (a * b) & _M32


def fnv1a(s: str) -> int:
    h = 0x811C9DC5
    # charCodeAt de JS = unidades UTF-16; se replican para claves no-BMP.
    datos = s.encode("utf-16-le")
    for i in range(0, len(datos), 2):
        h ^= datos[i] | (datos[i + 1] << 8)
        h = _imul(h, 0x01000193)
    return h


def prng(seed: int) -> Callable[[], float]:
    estado = [seed & _M32]

    def siguiente() -> float:
        a = (estado[0] + 0x6D2B79F5) & _M32
        estado[0] = a
        t = _imul(a ^ (a >> 15), 1 | a)
        t = ((t + _imul(t ^ (t >> 7), 61 | t)) & _M32) ^ t
        return ((t ^ (t >> 14)) & _M32) / 4294967296

    return siguiente


def figura_svg(clave: Optional[str], size: int = 140, puntos: int = 16) -> Optional[str]:
    """SVG de la figura del patrón; misma clave → misma figura (como el TSX)."""
    if not clave:
        return None
    rnd = prng(fnv1a(clave))
    c = size / 2
    R = size * 0.42
    nodos = []
    for i in range(puntos):
        ang = (i / puntos) * math.pi * 2 - math.pi / 2
        r = R * (0.55 + rnd() * 0.45)
        nodos.append((c + math.cos(ang) * r, c + math.sin(ang) * r))
    espejo = [(size - x, y) for x, y in nodos]
    poligono = nodos + list(reversed(espejo))
    d = ""
    n = len(poligono)
    for i in range(n):
        cur, nxt = poligono[i], poligono[(i + 1) % n]
        m = ((cur[0] + nxt[0]) / 2, (cur[1] + nxt[1]) / 2)
        if i == 0:
            d += f"M {m[0]:.1f} {m[1]:.1f}"
        else:
            d += f" Q {cur[0]:.1f} {cur[1]:.1f} {m[0]:.1f} {m[1]:.1f}"
    d += " Z"
    cuerdas = []
    for _ in range(4):
        i = int(rnd() * puntos)
        j = int(rnd() * puntos)
        cuerdas.append((nodos[i], espejo[j]))
    partes = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" '
        f'viewBox="0 0 {size} {size}">',
        f'<circle cx="{c}" cy="{c}" r="{size * 0.46}" fill="none" stroke="#2a3344" stroke-width="1"/>',
    ]
    for (x1, y1), (x2, y2) in cuerdas:
        partes.append(
            f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
            f'stroke="#56607a" stroke-width="0.7" opacity="0.5"/>'
        )
    partes.append(f'<path d="{d}" fill="rgba(122,140,180,0.14)" stroke="#7a8cb4" stroke-width="1.6"/>')
    for x, y in nodos:
        partes.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="1.7" fill="#b8c2d6"/>')
    partes.append("</svg>")
    return "".join(partes)


def _svg_uri(svg: str) -> str:
    from urllib.parse import quote
    return "data:image/svg+xml;utf8," + quote(svg)


def top_patrones(df: pd.DataFrame, n: int = 10) -> pd.DataFrame:
    """Top-N por frecuencia, ámbito general primero que nodo a igualdad."""
    if df.empty:
        return df
    return df.sort_values(["frecuencia", "ultima_vez"], ascending=[False, False]).head(n)


# ─────────────────────────────────────────────────────────────────────
# D3 — carga terrestre estimada (energía sísmica liberada)
# ─────────────────────────────────────────────────────────────────────

MAG_PISO_CARGA = 4.5
VENTANA_CARGA_D = 30
MIN_DIAS_MEDIDOS = 27  # ≥ 90 % de la ventana con catálogo; si no → NULL


def energia_joules(m: float) -> float:
    return 10 ** (1.5 * m + 4.8)


def magnitud_equivalente(e: Optional[float]) -> Optional[float]:
    if e is None or not (e > 0):
        return None
    return (math.log10(e) - 4.8) / 1.5


def serie_energia_diaria(df: pd.DataFrame) -> pd.Series:
    """df: columnas `timestamp_blk` (texto 'YYYY-MM-DD HH:MM'), `sismo_max_mag`.

    Devuelve energía por día (J) en un índice diario continuo. Un día SIN
    ninguna fila en el catálogo es hueco de ingesta → NaN (no 0). Un día con
    filas pero sin M≥piso liberó ~0 J sobre el piso → 0.0 medido.
    """
    if df.empty:
        return pd.Series(dtype=float)
    dia = pd.to_datetime(df["timestamp_blk"].str.slice(0, 10))
    mags = pd.to_numeric(df["sismo_max_mag"], errors="coerce")
    energia = mags.where(mags >= MAG_PISO_CARGA).map(
        lambda m: energia_joules(m) if pd.notna(m) else 0.0
    )
    por_dia = energia.groupby(dia).sum()
    idx = pd.date_range(por_dia.index.min(), por_dia.index.max(), freq="D")
    return por_dia.reindex(idx)  # días ausentes → NaN


def carga_estimada(diaria: pd.Series, ventana: int = VENTANA_CARGA_D) -> Dict:
    """Percentil de la ventana actual contra todas las ventanas históricas."""
    vacio = {"energia_j": None, "mag_eq": None, "percentil": None,
             "n_ventanas": 0, "dias_medidos": 0, "fin": None, "serie": pd.Series(dtype=float)}
    if diaria.empty:
        return vacio
    medidos = diaria.notna().astype(int).rolling(ventana).sum()
    suma = diaria.fillna(0.0).rolling(ventana).sum()
    suma = suma.where(medidos >= MIN_DIAS_MEDIDOS)
    validas = suma.dropna()
    if validas.empty:
        return vacio
    actual = suma.iloc[-1]
    res = dict(vacio)
    res["serie"] = suma
    res["fin"] = str(diaria.index[-1].date())
    res["dias_medidos"] = int(medidos.iloc[-1]) if pd.notna(medidos.iloc[-1]) else 0
    res["n_ventanas"] = int(len(validas))
    if pd.isna(actual):
        return res
    res["energia_j"] = float(actual)
    res["mag_eq"] = magnitud_equivalente(float(actual))
    res["percentil"] = float((validas <= actual).mean() * 100.0)
    return res


# ─────────────────────────────────────────────────────────────────────
# D4 — trazabilidad por evento
# ─────────────────────────────────────────────────────────────────────

TRAZA_HORAS = 72


def fase_relativa(ts_voto: float, ts_evento: float) -> str:
    if ts_voto < ts_evento - 3600:
        return "antes"
    if ts_voto <= ts_evento + 3600:
        return "durante"
    return "después"


def resumen_traza(votos: pd.DataFrame, ts_evento: float) -> pd.DataFrame:
    """Por bot × fase: n votos, n no-neutrales, confianza máx, última predicción."""
    if votos.empty:
        return pd.DataFrame()
    v = votos.copy()
    v["fase_evento"] = v["timestamp"].map(lambda t: fase_relativa(float(t), ts_evento))
    v["alarma"] = v["prediccion"].astype(str).str.lower().ne("neutral")
    v = v.sort_values("timestamp")
    g = v.groupby(["bot_name", "fase_evento"], sort=False)
    out = g.agg(votos=("prediccion", "size"),
                no_neutrales=("alarma", "sum"),
                conf_max=("confianza", "max"),
                ultima=("prediccion", "last")).reset_index()
    orden = {"antes": 0, "durante": 1, "después": 2}
    out["_o"] = out["fase_evento"].map(orden)
    out = out.sort_values(["bot_name", "_o"]).drop(columns="_o")
    out["conf_max"] = out["conf_max"].round(4)
    return out


# ─────────────────────────────────────────────────────────────────────
# D1 — reportes
# ─────────────────────────────────────────────────────────────────────

_IMG_MD = re.compile(r"!\[([^\]]*)\]\(([^)]+)\)")


def listar_reportes(dir_estado: Path, max_historial: int = 60) -> List[Dict]:
    """Reportes periódicos + últimas entradas del historial versionado."""
    out: List[Dict] = []
    if not dir_estado.is_dir():
        return out
    for p in sorted(dir_estado.glob("REPORTE_*.md")):
        out.append({"label": f"{p.stem.replace('REPORTE_', '').lower()} · {p.name}",
                    "value": str(p.relative_to(dir_estado))})
    hist = dir_estado / "historial"
    if hist.is_dir():
        archivos = sorted(hist.rglob("*.md"), key=lambda q: q.name, reverse=True)[:max_historial]
        for p in archivos:
            out.append({"label": f"historial · {p.name}", "value": str(p.relative_to(dir_estado))})
    return out


def leer_reporte(dir_estado: Path, relativo: str) -> Optional[str]:
    """Lee SOLO archivos de la lista blanca (evita path traversal)."""
    permitidos = {r["value"] for r in listar_reportes(dir_estado, max_historial=10_000)}
    if relativo not in permitidos:
        return None
    texto = (dir_estado / relativo).read_text(encoding="utf-8", errors="replace")
    # Las gráficas son PNG locales que el servidor Dash no expone: se nombran.
    return _IMG_MD.sub(lambda m: f"*[gráfica: estado/{m.group(2)}]*", texto)


TIPOS_REPORTE = [("diario/comparativo", "REPORTE_COMPARATIVO.md"),
                 ("ejecutivo (6 h)", "REPORTE_EJECUTIVO.md"),
                 ("semanal", "REPORTE_SEMANAL.md"),
                 ("mensual", "REPORTE_MENSUAL.md"),
                 ("anual", None)]


# ─────────────────────────────────────────────────────────────────────
# Layouts
# ─────────────────────────────────────────────────────────────────────

def _card(*hijos, **kw):
    return html.Div(list(hijos), className="card", **kw)


def construir(query_df: Callable[..., pd.DataFrame], dir_estado: Path):
    """Devuelve (tabs_info_extra, builders, registrar_callbacks)."""

    def layout_reportes():
        opciones = listar_reportes(dir_estado)
        estado_tipos = []
        for nombre, archivo in TIPOS_REPORTE:
            if archivo is None:
                estado_tipos.append(html.Li(f"{nombre}: no se genera (sin dato)"))
                continue
            p = dir_estado / archivo
            if p.exists():
                from datetime import datetime
                ts = datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
                estado_tipos.append(html.Li(f"{nombre}: {archivo} — actualizado {ts}"))
            else:
                estado_tipos.append(html.Li(f"{nombre}: {archivo} — AUSENTE"))
        return html.Div([
            html.H2("📑 REPORTES", className="accent"),
            _card(html.H4("Cobertura de reportes"), html.Ul(estado_tipos)),
            _card(
                dcc.Dropdown(id="reporte-selector", options=opciones,
                             value=opciones[0]["value"] if opciones else None,
                             clearable=False, style={"color": "#000"}),
                html.Div(id="reporte-contenido", style={"marginTop": "12px"}),
            ),
        ])

    def layout_galeria():
        df = query_df(
            "SELECT patron_id, clave, ambito, id_nodo, event_class, frecuencia, "
            "primera_vez, ultima_vez FROM tbl_cimatica_patrones "
            "ORDER BY frecuencia DESC LIMIT 200")
        if df.empty:
            return html.Div([html.H2("🌀 GALERÍA CIMÁTICA", className="accent"),
                             _card("tbl_cimatica_patrones: sin datos.")])
        total = query_df("SELECT COUNT(*) n, SUM(frecuencia) f FROM tbl_cimatica_patrones")
        top = top_patrones(df, 10)
        tarjetas = []
        for rank, r in enumerate(top.to_dict("records"), start=1):
            svg = figura_svg(r["clave"])
            sitio = "general" if r["ambito"] == "general" else (f"nodo {int(r['id_nodo'])}" if pd.notna(r['id_nodo']) else "nodo sin id")
            tarjetas.append(html.Div([
                html.Img(src=_svg_uri(svg), style={"width": "140px", "height": "140px"}),
                html.Div(f"#{rank} · {r['frecuencia']} repeticiones", style={"fontWeight": "600"}),
                html.Div(f"{sitio} · {r['event_class'] or 'sin clase de evento'}",
                         style={"fontSize": "12px", "color": "var(--muted)"}),
                html.Div(f"{r['primera_vez']} → {r['ultima_vez']}",
                         style={"fontSize": "11px", "color": "var(--muted)"}),
            ], className="card", style={"display": "inline-block", "width": "180px",
                                        "margin": "8px", "textAlign": "center",
                                        "verticalAlign": "top"}))
        n_total = int(total["n"][0]) if not total.empty and pd.notna(total["n"][0]) else None
        return html.Div([
            html.H2("🌀 GALERÍA CIMÁTICA — top 10 patrones recurrentes", className="accent"),
            _card(html.P(
                f"Patrones distintos registrados: {n_total if n_total is not None else 'sin dato'}. "
                "La figura es determinista por clave (la misma telemetría discretizada "
                "siempre dibuja la misma figura). La frecuencia cuenta ciclos en que el "
                "patrón se repitió; no es evidencia predictiva por sí sola.")),
            html.Div(tarjetas),
        ])

    def layout_carga():
        raw = query_df("SELECT timestamp_blk, sismo_max_mag FROM tbl_historico_sismico_raw")
        diaria = serie_energia_diaria(raw)
        c = carga_estimada(diaria)
        congelada = query_df("SELECT MAX(updated_at) u FROM TBL_NODOS_TOPOLOGIA")
        u = congelada["u"][0] if not congelada.empty else None
        if c["percentil"] is None:
            gauge = _card(html.H4("Carga estimada"), html.P(
                f"Sin dato: la ventana de {VENTANA_CARGA_D} d tiene {c['dias_medidos']} días "
                f"medidos (< {MIN_DIAS_MEDIDOS})."))
        else:
            fig = go.Figure(go.Indicator(
                mode="gauge+number", value=c["percentil"],
                number={"suffix": " pct"},
                title={"text": f"Energía sísmica liberada {VENTANA_CARGA_D} d (M≥{MAG_PISO_CARGA}) — percentil histórico"},
                gauge={"axis": {"range": [0, 100]}, "bar": {"color": "#7a8cb4"},
                       "steps": [{"range": [0, 50], "color": "#13182a"},
                                 {"range": [50, 90], "color": "#1c2238"},
                                 {"range": [90, 100], "color": "#3a1f2a"}]}))
            fig.update_layout(paper_bgcolor="rgba(0,0,0,0)", font={"color": "#e8eef7"}, height=300)
            gauge = _card(dcc.Graph(figure=fig), html.P(
                f"Ventana que termina {c['fin']}: {c['energia_j']:.3e} J "
                f"(≈ un solo sismo Mw {c['mag_eq']:.2f}); comparada contra "
                f"{c['n_ventanas']:,} ventanas desde 1994."))
        serie = c["serie"].dropna()
        graf = None
        if not serie.empty:
            s = serie.iloc[-3650:]
            fig2 = go.Figure(go.Scatter(x=s.index, y=s.values, mode="lines",
                                        line={"color": "#7a8cb4", "width": 1}))
            fig2.update_layout(yaxis_type="log", height=280, margin={"t": 30},
                               title="Energía liberada en ventana móvil de 30 d (J, log) — últimos 10 años",
                               paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
                               font={"color": "#e8eef7"})
            graf = _card(dcc.Graph(figure=fig2))
        return html.Div([
            html.H2("⚖️ CARGA TERRESTRE ESTIMADA", className="accent"),
            gauge,
            graf if graf is not None else _card("Serie sin dato."),
            _card(html.H4("Qué es y qué no es"), html.Ul([
                html.Li("Estimación COMPARATIVA: cuánta energía sísmica se liberó en la ventana "
                        "contra la historia del propio catálogo (Gutenberg-Richter, "
                        "log10 E = 1.5·M + 4.8, máximo por nodo-hora, piso M4.5 homogéneo 1994→hoy)."),
                html.Li("Energía «todavía contenida»: no se mide — sin dato."),
                html.Li(f"Saturación por nodo (TBL_NODOS_TOPOLOGIA): congelada, última "
                        f"actualización {u or 'sin dato'}; ningún proceso la escribe. No se usa aquí."),
            ])),
        ])

    def layout_traza():
        ev = query_df(
            "SELECT event_id, timestamp, magnitude, region, lat, lon FROM TBL_HISTORICO_SISMICO "
            "WHERE magnitude >= 5.5 AND (duplicado_de IS NULL OR duplicado_de = '') ORDER BY timestamp DESC LIMIT 200")
        if ev.empty:
            return html.Div([html.H2("🧭 TRAZABILIDAD POR EVENTO", className="accent"),
                             _card("Sin eventos M≥5.5 en TBL_HISTORICO_SISMICO.")])
        from datetime import datetime, timezone
        opciones = [{"label": f"{datetime.fromtimestamp(r['timestamp'], timezone.utc):%Y-%m-%d %H:%M} UTC · "
                              f"M{r['magnitude']:.1f} · {r['region'] or 'sin región'}",
                     "value": r["event_id"]} for r in ev.to_dict("records")]
        return html.Div([
            html.H2("🧭 TRAZABILIDAD POR EVENTO", className="accent"),
            _card(html.P(f"Votos vivos del Juez (fase='viva', en_vivo=1) de cada bot en "
                         f"±{TRAZA_HORAS} h del evento: antes (< −1 h), durante (±1 h), después."),
                  dcc.Dropdown(id="traza-evento", options=opciones, value=opciones[0]["value"],
                               clearable=False, style={"color": "#000"})),
            html.Div(id="traza-contenido"),
        ])

    tabs_extra = [
        {"id": "tab-reportes", "label": "📑 REPORTES", "title": "REPORTES"},
        {"id": "tab-galeria", "label": "🌀 GALERÍA CIMÁTICA", "title": "GALERÍA CIMÁTICA"},
        {"id": "tab-carga", "label": "⚖️ CARGA TERRESTRE", "title": "CARGA TERRESTRE"},
        {"id": "tab-traza", "label": "🧭 TRAZABILIDAD", "title": "TRAZABILIDAD"},
    ]
    builders = {"tab-reportes": layout_reportes, "tab-galeria": layout_galeria,
                "tab-carga": layout_carga, "tab-traza": layout_traza}

    def registrar(app):
        @app.callback(dash.dependencies.Output("reporte-contenido", "children"),
                      dash.dependencies.Input("reporte-selector", "value"))
        def _mostrar_reporte(rel):
            if not rel:
                return "Sin reportes."
            texto = leer_reporte(dir_estado, rel)
            if texto is None:
                return "Reporte no permitido o inexistente."
            return dcc.Markdown(texto)

        @app.callback(dash.dependencies.Output("traza-contenido", "children"),
                      dash.dependencies.Input("traza-evento", "value"))
        def _mostrar_traza(event_id):
            ev = query_df("SELECT timestamp, magnitude, region, lat, lon FROM TBL_HISTORICO_SISMICO "
                          "WHERE event_id = ? AND (duplicado_de IS NULL OR duplicado_de = '')", (event_id,))
            if ev.empty:
                return _card("Evento no encontrado.")
            ts = float(ev["timestamp"][0])
            votos = query_df(
                "SELECT timestamp, bot_name, prediccion, confianza, resultado FROM TBL_JUEZ_AUDITORIA "
                "WHERE fase='viva' AND COALESCE(en_vivo,1)=1 AND timestamp BETWEEN ? AND ?",
                (ts - TRAZA_HORAS * 3600, ts + TRAZA_HORAS * 3600))
            if votos.empty:
                return _card("Sin votos vivos del Juez en la ventana (sin dato).")
            tabla = resumen_traza(votos, ts)
            from dash import dash_table
            return _card(
                html.P(f"{len(votos)} votos en la ventana."),
                dash_table.DataTable(
                    data=tabla.to_dict("records"),
                    columns=[{"name": c, "id": c} for c in tabla.columns],
                    style_table={"overflowX": "auto"},
                    style_cell={"backgroundColor": "#0f111a", "color": "#e8eef7",
                                "border": "1px solid #222"}))

    return tabs_extra, builders, registrar
