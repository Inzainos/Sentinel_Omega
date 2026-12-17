"""A7 (GO del Capitán 2026-12-14): tablero organizado POR MÓDULO, como lo pide
Doc(6) «Especificación funcional del dashboard único»:

    Inicio · Operación · Red VG 3D · SNT · Beta · Alfa · Delta · Padre ·
    Reportes · Auditoría

Este módulo aporta las pestañas-eje nuevas de cada sección y el mapa de
secciones del menú lateral; las 21 pestañas existentes NO se borran, quedan
agrupadas bajo la sección a la que pertenecen.

Reglas que gobiernan las cifras:
  * La asertividad nunca va sola: siempre junto a la ganancia de Molchan
    (`tbl_veredictos_molchan`), y se lee solo de `viva_real` con en_vivo=1.
  * Dato faltante = «sin dato»; nada se rellena.
  * Las lecturas SNT se rotulan como lectura teórica, no evidencia.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Callable, Dict, List, Optional

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import dash
from dash import dcc, html, dash_table

BOTS = ["alfa1", "alfa2", "beta1", "beta2", "delta", "omega", "loki", "padre"]
COLOR_ESTADO = {"activo": "#7a8cb4", "atenuado": "#4a5470", "apagado_relativo": "#2a3040",
                "desplazado": "#ffb020", "sin_historial": "#1c2030", None: "#333a48"}
_LAYOUT = dict(paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
               font={"color": "#e8eef7"}, margin={"l": 10, "r": 10, "t": 40, "b": 10})

# ── secciones del menú (orden de Doc(6)) ──────────────────────────────
SECCIONES = [
    ("Inicio", ["tab-presentacion"]),
    ("Operación", ["tab-operacion", "tab-mando", "tab-graficas", "tab-predicciones", "tab-asertividad", "tab-logs"]),
    ("Red VG 3D", ["tab-red3d", "tab-mapas", "tab-globo"]),
    ("SNT", ["tab-snt", "tab-simulaciones", "tab-fungiverso"]),
    ("Beta", ["tab-beta", "tab-espectro", "tab-galeria"]),
    ("Alfa", ["tab-alfa"]),
    ("Delta", ["tab-delta"]),
    ("Padre", ["tab-padre", "tab-ml", "tab-corr", "tab-carga"]),
    ("Reportes", ["tab-reportes"]),
    ("Auditoría", ["tab-auditoria", "tab-traza", "tab-retro", "tab-huerfanos", "tab-tablas"]),
    ("Laboratorio", ["tab-loteria"]),
]


def ordenar_tabs(tabs_info: List[Dict]) -> List[Dict]:
    """Devuelve las pestañas en el orden de SECCIONES con su `seccion`; las no
    mapeadas van al final en «Otras» — nunca se pierde una pestaña."""
    por_id = {t["id"]: dict(t) for t in tabs_info}
    out, vistos = [], set()
    for sec, ids in SECCIONES:
        for i in ids:
            if i in por_id and i not in vistos:
                t = por_id[i]
                t["seccion"] = sec
                out.append(t)
                vistos.add(i)
    for t in tabs_info:
        if t["id"] not in vistos:
            t = dict(t)
            t["seccion"] = "Otras"
            out.append(t)
    return out


# ── cálculo puro ──────────────────────────────────────────────────────

def ganancia_molchan(df: pd.DataFrame) -> pd.DataFrame:
    """Por bot: tasa de acierto (eventos anticipados / eventos), fracción de
    alarma (predijo / ventanas) y ganancia = acierto ÷ alarma. Sin
    denominador → NaN (sin dato), nunca 0."""
    if df.empty:
        return pd.DataFrame(columns=["bot_name", "ventanas", "hit_rate", "alarma", "ganancia"])
    g = df.groupby("bot_name").agg(ventanas=("predijo_evento", "size"),
                                   predijo=("predijo_evento", "sum"),
                                   ocurrio=("evento_ocurrio", "sum"),
                                   ambos=("acierto_evento", "sum")).reset_index()
    g["hit_rate"] = np.where(g["ocurrio"] > 0, g["ambos"] / g["ocurrio"].where(g["ocurrio"] > 0), np.nan)
    g["alarma"] = np.where(g["ventanas"] > 0, g["predijo"] / g["ventanas"], np.nan)
    g["ganancia"] = np.where(g["alarma"] > 0, g["hit_rate"] / g["alarma"].where(g["alarma"] > 0), np.nan)
    return g[["bot_name", "ventanas", "hit_rate", "alarma", "ganancia"]]


def asertividad(df: pd.DataFrame) -> pd.DataFrame:
    """df: bot_name, resultado (solo resueltos). Asertividad = ACIERTO/total,
    con FP y FALLO visibles al lado."""
    if df.empty:
        return pd.DataFrame(columns=["bot_name", "resueltos", "ACIERTO", "FALLO", "FALSO_POSITIVO", "asertividad"])
    p = df.pivot_table(index="bot_name", columns="resultado", aggfunc="size", fill_value=0)
    for c in ["ACIERTO", "FALLO", "FALSO_POSITIVO"]:
        if c not in p:
            p[c] = 0
    p["resueltos"] = p[["ACIERTO", "FALLO", "FALSO_POSITIVO"]].sum(1)
    p["asertividad"] = p["ACIERTO"] / p["resueltos"].where(p["resueltos"] > 0)
    return p.reset_index()[["bot_name", "resueltos", "ACIERTO", "FALLO", "FALSO_POSITIVO", "asertividad"]]


def matriz_correlacion(votos: pd.DataFrame, metricas: Optional[pd.DataFrame] = None) -> pd.DataFrame:
    """Correlación de Spearman entre la confianza horaria de cada bot (y
    métricas del ciclo si se pasan). Columnas sin varianza quedan fuera:
    una correlación con una constante no existe."""
    if votos.empty:
        return pd.DataFrame()
    v = votos.copy()
    v["hora"] = (v["timestamp"] // 3600).astype(int)
    p = v.pivot_table(index="hora", columns="bot_name", values="confianza", aggfunc="mean")
    if metricas is not None and not metricas.empty:
        m = metricas.copy()
        m["hora"] = (m["timestamp"] // 3600).astype(int)
        p = p.join(m.drop(columns="timestamp").groupby("hora").mean(), how="outer")
    p = p.loc[:, p.nunique() > 1]
    if p.shape[1] < 2:
        return pd.DataFrame()
    return p.corr(method="spearman", min_periods=24)


def antipoda_mas_cercano(nodos: pd.DataFrame) -> pd.DataFrame:
    """Para cada nodo, el nodo más cercano a su antípoda (lectura «nodos simétricos» SNT)."""
    # Haversine local: el servicio Dash corre desde su carpeta y no tiene el
    # paquete sentinel_omega en el path.
    def haversine_km(la1, lo1, la2, lo2):
        la1, lo1, la2, lo2 = map(np.radians, (la1, lo1, la2, lo2))
        h = np.sin((la2 - la1) / 2) ** 2 + np.cos(la1) * np.cos(la2) * np.sin((lo2 - lo1) / 2) ** 2
        return 2 * 6371.0 * np.arcsin(np.sqrt(np.clip(h, 0, 1)))
    out = []
    lat, lon = nodos["lat"].to_numpy(), nodos["lon"].to_numpy()
    for i, r in nodos.reset_index(drop=True).iterrows():
        alat, alon = -r["lat"], ((r["lon"] + 360) % 360) - 180
        d = haversine_km(alat, alon, lat, lon)
        j = int(np.argmin(d))
        out.append({"node_id": int(r["node_id"]), "nombre": r["nombre"],
                    "simetrico_id": int(nodos.iloc[j]["node_id"]), "simetrico": nodos.iloc[j]["nombre"],
                    "dist_a_antipoda_km": round(float(d[j]), 0)})
    return pd.DataFrame(out).sort_values("dist_a_antipoda_km")


# ── layouts ───────────────────────────────────────────────────────────

def _card(*h, **kw):
    return html.Div(list(h), className="card", **kw)


def _tabla(df: pd.DataFrame, id_=None, page=15):
    kw = {"id": id_} if id_ else {}
    return dash_table.DataTable(
        data=df.to_dict("records"), columns=[{"name": str(c), "id": str(c)} for c in df.columns],
        page_size=page, style_table={"overflowX": "auto"}, sort_action="native",
        style_cell={"backgroundColor": "#0f111a", "color": "#e8eef7", "border": "1px solid #222",
                    "fontSize": "12px", "maxWidth": "420px", "whiteSpace": "normal"},
        style_header={"backgroundColor": "#1a1a2e", "fontWeight": "600"}, **kw)


def _kpi(titulo, valor, nota=""):
    return html.Div([html.Div(titulo, style={"fontSize": "12px", "color": "var(--muted)", "textTransform": "uppercase"}),
                     html.Div(valor, className="accent", style={"fontSize": "22px", "fontWeight": "700"}),
                     html.Div(nota, style={"fontSize": "11px", "color": "var(--muted)"})],
                    className="card", style={"display": "inline-block", "minWidth": "170px", "margin": "6px",
                                             "verticalAlign": "top"})


def _fmt(x, f="{:.3f}"):
    return "sin dato" if x is None or (isinstance(x, float) and np.isnan(x)) else f.format(x)


def construir(query_df: Callable[..., pd.DataFrame]):

    def _ahora_s():
        return datetime.now(timezone.utc).timestamp()

    def _votos(dias=7, bots=None):
        q = ("SELECT timestamp, bot_name, prediccion, confianza, resultado, detalles_json FROM TBL_JUEZ_AUDITORIA "
             "WHERE fase='viva' AND COALESCE(en_vivo,1)=1 AND timestamp > ?")
        p = [_ahora_s() - dias * 86400]
        if bots:
            q += f" AND bot_name IN ({','.join('?' * len(bots))})"
            p += bots
        return query_df(q, tuple(p))

    def _molchan(bots=None):
        q = ("SELECT bot_name, predijo_evento, evento_ocurrio, (predijo_evento*evento_ocurrio) AS acierto_evento "
             "FROM tbl_veredictos_molchan")
        df = query_df(q)
        if bots and not df.empty:
            df = df[df["bot_name"].isin(bots)]
        return ganancia_molchan(df)

    def _periodo_molchan():
        """De cuándo es la ganancia: se calcula aparte y puede estar vieja."""
        r = query_df("SELECT date(MIN(timestamp),'unixepoch') AS de, "
                     "date(MAX(timestamp),'unixepoch') AS a FROM tbl_veredictos_molchan")
        if r.empty or not r.iloc[0]["a"]:
            return "sin medición"
        return f"medida del {r.iloc[0]['de']} al {r.iloc[0]['a']}, NO de estos 7 días"

    def _bloque_bot(bots, titulo):
        v = _votos(7, bots)
        if v.empty:
            return _card(html.H4(titulo), "Sin votos vivos en 7 días (sin dato).")
        conteo = v.pivot_table(index="bot_name", columns="prediccion", aggfunc="size", fill_value=0).reset_index()
        res = asertividad(v[v["resultado"] != "PENDIENTE"])
        mol = _molchan(bots)
        t = res.merge(mol, on="bot_name", how="outer")
        for c in ["asertividad", "hit_rate", "alarma", "ganancia"]:
            if c in t:
                t[c] = t[c].round(3)
        return _card(html.H4(titulo),
                     html.P("Votos vivos 7 d por predicción:"), _tabla(conteo),
                     html.P("Asertividad (viva_real, 7 d) junto a la ganancia de Molchan histórica "
                            f"({_periodo_molchan()}) — nunca una sin la otra:", style={"marginTop": "10px"}),
                     _tabla(t))

    def _firmas(bots):
        f = query_df(
            f"SELECT bot_name, event_class, COUNT(*) firmas, SUM(exigible) exigibles, "
            f"ROUND(AVG(discrimina_lift),2) lift_medio, ROUND(AVG(lag_promedio_h),1) lag_h, "
            f"SUM(recurrencia) recurrencia FROM TBL_FIRMAS WHERE estado='consolidada' "
            f"AND bot_name IN ({','.join('?' * len(bots))}) GROUP BY 1,2 ORDER BY exigibles DESC, recurrencia DESC LIMIT 20",
            tuple(bots))
        return f

    # ── Operación ──
    def layout_operacion():
        ciclo = query_df("SELECT timestamp, geo_signal, geo_confidence, geo_consensus, fantasma, nivel_riesgo, "
                         "precursors_count, muro_walls_active, muro_breach FROM TBL_CICLOS ORDER BY id DESC LIMIT 1")
        kpis = []
        if not ciclo.empty:
            c = ciclo.iloc[0]
            edad = (_ahora_s() - float(c["timestamp"])) / 60
            kpis = [_kpi("Señal geodinámica", str(c["geo_signal"]), f"conf {_fmt(c['geo_confidence'], '{:.2f}')}"),
                    _kpi("Fantasma", _fmt(c["fantasma"], "{:.1f}"), str(c["nivel_riesgo"])),
                    _kpi("Muro", f"{c['muro_walls_active']}/4", "breach" if c["muro_breach"] else "sin ruptura"),
                    _kpi("Precursores", str(c["precursors_count"]), f"ciclo hace {edad:.0f} min")]
        pend = query_df("SELECT datetime(timestamp,'unixepoch') AS emitida_utc, bot_name, prediccion, "
                        "ROUND(confianza,3) confianza, ventana_h, detalles_json FROM TBL_JUEZ_AUDITORIA "
                        "WHERE fase='viva' AND COALESCE(en_vivo,1)=1 AND resultado='PENDIENTE' "
                        "AND prediccion NOT IN ('neutral','no_signal') ORDER BY timestamp DESC LIMIT 50")
        alertados = set()
        if not pend.empty:
            for dj in pend["detalles_json"]:
                try:
                    alertados |= {n["id"] for n in json.loads(dj or "{}").get("nodos", [])}
                except (ValueError, TypeError, KeyError):
                    pass
            pend = pend.drop(columns="detalles_json")
        nodos = query_df("SELECT node_id, nombre, lat, lon, estado_nodo, saturacion FROM TBL_NODOS_TOPOLOGIA")
        fig = go.Figure()
        if not nodos.empty:
            nodos["alertado"] = nodos["node_id"].isin(alertados)
            for est, sub in nodos.groupby(nodos["estado_nodo"].fillna("sin dato")):
                fig.add_trace(go.Scattergeo(lat=sub["lat"], lon=sub["lon"], mode="markers", name=est,
                                            text=sub["nombre"], marker={"size": 7, "color": COLOR_ESTADO.get(est, "#333a48")}))
            al = nodos[nodos["alertado"]]
            if not al.empty:
                fig.add_trace(go.Scattergeo(lat=al["lat"], lon=al["lon"], mode="markers", name="en predicción viva",
                                            text=al["nombre"], marker={"size": 14, "color": "rgba(0,0,0,0)",
                                                                        "line": {"color": "#ff4d4d", "width": 2}}))
        fig.update_geos(projection_type="natural earth", bgcolor="rgba(0,0,0,0)", showcountries=True,
                        countrycolor="#2a3344", coastlinecolor="#3a4458", landcolor="#12151f", showland=True)
        fig.update_layout(height=460, title="Puntos VG por estado · aro rojo = nodo en predicción viva pendiente", **_LAYOUT)
        verdad = query_df("SELECT datetime(timestamp,'unixepoch') AS emitida_utc, prediccion, ROUND(confianza,3) confianza, "
                          "resultado, verdad FROM TBL_JUEZ_AUDITORIA WHERE fase='viva' AND COALESCE(en_vivo,1)=1 "
                          "AND bot_name='padre' AND resultado!='PENDIENTE' ORDER BY timestamp DESC LIMIT 40")
        global_ = asertividad(query_df("SELECT 'sistema(padre)' AS bot_name, resultado FROM TBL_JUEZ_AUDITORIA "
                                       "WHERE fase='viva' AND COALESCE(en_vivo,1)=1 AND bot_name='padre' "
                                       "AND resultado!='PENDIENTE'"))
        mol = _molchan(["padre"])
        g = mol["ganancia"].iloc[0] if not mol.empty else None
        a = global_["asertividad"].iloc[0] if not global_.empty else None
        return html.Div([
            html.H2("🛰️ OPERACIÓN", className="accent"),
            html.Div(kpis + [_kpi("Asertividad Padre", _fmt(a, "{:.1%}"), "viva_real"),
                             _kpi("Ganancia Molchan Padre", _fmt(g, "{:.2f}×"), "≤1 = sin habilidad")]),
            _card(dcc.Graph(figure=fig)),
            _card(html.H4(f"Predicciones vivas pendientes no neutrales ({len(pend)})"),
                  _tabla(pend) if not pend.empty else html.P("Ninguna: el sistema está en silencio.")),
            _card(html.H4("Verdad contra predicción (Padre, últimas 40 resueltas)"),
                  _tabla(verdad) if not verdad.empty else html.P("sin dato")),
            _card(html.H4("Precauciones operativas"), html.Ul([
                html.Li("Solo el Padre ALERTA y solo desde M5.5; WATCH es vigilancia, no aviso."),
                html.Li("La asertividad cuenta los silencios en calma: léela siempre junto a la ganancia de Molchan."),
                html.Li("Un nodo en predicción viva no es un pronóstico de sitio: es el conjunto de nodos de la ventana."),
            ])),
        ])

    # ── Red VG 3D ──
    def layout_red3d():
        nodos = query_df("SELECT node_id, nombre, tipo, clase_geografica, estado_nodo, lat, lon, lat_ideal, lon_ideal, "
                         "dist_ideal_km, relieve_m, ROUND(saturacion,3) intensidad, estado_detalle FROM TBL_NODOS_TOPOLOGIA "
                         "ORDER BY node_id")
        enl = query_df("SELECT nodo_a, nodo_b, clase, n_saltos, ROUND(lift,2) lift, dist_km, vecinos FROM tbl_enlaces_nodos "
                       "WHERE clase IN ('fuerte','debil') ORDER BY clase='fuerte' DESC, lift DESC LIMIT 120")
        if nodos.empty:
            return _card("Sin nodos.")
        pos = nodos.set_index("node_id")[["lat", "lon"]]
        fig = go.Figure()
        for _, e in enl.iterrows():
            if e["nodo_a"] in pos.index and e["nodo_b"] in pos.index:
                a, b = pos.loc[e["nodo_a"]], pos.loc[e["nodo_b"]]
                fig.add_trace(go.Scattergeo(lat=[a["lat"], b["lat"]], lon=[a["lon"], b["lon"]], mode="lines",
                                            showlegend=False, hoverinfo="skip",
                                            line={"width": 2.5 if e["clase"] == "fuerte" else 0.8,
                                                  "color": "#00f2fe" if e["clase"] == "fuerte" else "rgba(122,140,180,0.35)"}))
        fig.add_trace(go.Scattergeo(lat=nodos["lat_ideal"], lon=nodos["lon_ideal"], mode="markers", name="ideal RTC-62",
                                    marker={"size": 4, "color": "#56607a", "symbol": "x"}, hoverinfo="skip"))
        for est, sub in nodos.groupby(nodos["estado_nodo"].fillna("sin dato")):
            fig.add_trace(go.Scattergeo(
                lat=sub["lat"], lon=sub["lon"], mode="markers", name=est,
                text=[f"{r.nombre} (#{r.node_id})<br>{r.clase_geografica or 'clase sin dato'} · {est}<br>"
                      f"intensidad {_fmt(r.intensidad, '{:.0%}')}" for r in sub.itertuples()],
                hoverinfo="text",
                marker={"size": 6 + 10 * sub["intensidad"].fillna(0), "color": COLOR_ESTADO.get(est, "#333a48"),
                        "line": {"color": "#e8eef7", "width": 0.5}}))
        fig.update_geos(projection_type="orthographic", showocean=True, oceancolor="#0a0f1c", showland=True,
                        landcolor="#141a28", coastlinecolor="#3a4458", bgcolor="rgba(0,0,0,0)")
        fig.update_layout(height=640, title="Red VG — globo; cian = hermano fuerte, gris = débil; tamaño = intensidad 30 d",
                          **_LAYOUT)
        opciones = [{"label": f"#{r.node_id} {r.nombre}", "value": int(r.node_id)} for r in nodos.itertuples()]
        resumen = query_df("SELECT clase, COUNT(*) n, SUM(vecinos) vecinos_lt_1000km FROM tbl_enlaces_nodos GROUP BY 1")
        return html.Div([
            html.H2("🌐 RED VG 3D", className="accent"),
            _card(dcc.Graph(figure=fig)),
            _card(html.H4("Enlaces por clase (saltos M≥4.5 a 48 h, nulo marginal + recurrencia en ambas mitades)"),
                  _tabla(resumen) if not resumen.empty else html.P("sin dato"),
                  html.P("Medido 2026-12-14: todos los hermanos fuertes son vecinos < 1,000 km — "
                         "compatible con réplicas (Omori), no con transferencia a distancia.",
                         style={"color": "var(--muted)"})),
            _card(html.H4("Ficha de nodo"),
                  dcc.Dropdown(id="red3d-nodo", options=opciones, value=opciones[0]["value"], clearable=False,
                               style={"color": "#000"}),
                  html.Div(id="red3d-ficha", style={"marginTop": "10px"})),
            _card(html.H4("Tabla georreferenciada de nodos"), _tabla(nodos.drop(columns=["estado_detalle"]), page=20)),
        ])

    # ── SNT ──
    def layout_snt():
        ghost = query_df("SELECT node_id, nombre, region, clase_geografica, estado_nodo, ROUND(saturacion,3) intensidad, "
                         "relieve_m FROM TBL_NODOS_TOPOLOGIA WHERE tipo='ghost' ORDER BY saturacion DESC")
        muro = query_df("SELECT datetime(timestamp,'unixepoch') utc, walls_active, muro_breach, wall_geofisico, "
                        "wall_atmosferico, wall_oceanico, wall_solar FROM TBL_MURO_EVENTOS ORDER BY id DESC LIMIT 1")
        brechas = query_df("SELECT COUNT(*) n, SUM(muro_breach) b FROM TBL_MURO_EVENTOS WHERE timestamp > ?",
                           (_ahora_s() - 7 * 86400,))
        her = query_df("SELECT e.nodo_a, a.nombre AS origen, e.nodo_b, b.nombre AS destino, e.clase, e.n_saltos, "
                       "ROUND(e.lift,2) lift, e.dist_km FROM tbl_enlaces_nodos e "
                       "JOIN TBL_NODOS_TOPOLOGIA a ON a.node_id=e.nodo_a JOIN TBL_NODOS_TOPOLOGIA b ON b.node_id=e.nodo_b "
                       "WHERE e.clase IN ('fuerte','debil') AND (a.tipo='ghost' OR b.tipo='ghost') "
                       "ORDER BY e.clase='fuerte' DESC, e.lift DESC LIMIT 40")
        nod = query_df("SELECT node_id, nombre, lat, lon FROM TBL_NODOS_TOPOLOGIA")
        sim = antipoda_mas_cercano(nod).head(20) if not nod.empty else pd.DataFrame()
        b = brechas.iloc[0] if not brechas.empty else None
        return html.Div([
            html.H2("👻 SNT — Shadow Node Theory", className="accent"),
            _card(html.P("Lectura teórica sobre el mismo dato base. Nada de esta pestaña es evidencia "
                         "predictiva por sí mismo; las cifras son medidas, la interpretación es SNT.")),
            html.Div([_kpi("Muro (último)", f"{muro.iloc[0]['walls_active']}/4" if not muro.empty else "sin dato",
                           "breach" if (not muro.empty and muro.iloc[0]["muro_breach"]) else "sin ruptura"),
                      _kpi("Rupturas 7 d", str(int(b["b"] or 0)) if b is not None and b["n"] else "sin dato",
                           f"de {int(b['n'])} evaluaciones" if b is not None and b["n"] else "")]),
            _card(html.H4("Nodos sombra (ghost) — estado e intensidad medidos"), _tabla(ghost)),
            _card(html.H4("Hermanos que tocan un nodo sombra"), _tabla(her) if not her.empty else html.P("Ninguno fuerte/débil.")),
            _card(html.H4("Nodos simétricos (nodo más cercano a la antípoda)"),
                  html.P("Geometría pura: la distancia dice qué tan simétrica es la malla real; no implica acoplamiento.",
                         style={"color": "var(--muted)"}), _tabla(sim)),
        ])

    # ── Beta ──
    def layout_beta():
        from vistas_auditoria import figura_svg, _svg_uri
        sch = query_df("SELECT timestamp_blk, schumann_activity, escala, atraso_horas FROM tbl_schumann_vivo "
                       "ORDER BY timestamp_blk DESC LIMIT 1")
        actual = query_df("SELECT clave, frecuencia, event_class, ultima_vez FROM tbl_cimatica_patrones "
                          "WHERE ambito='general' ORDER BY ultima_vez DESC LIMIT 1")
        cob = query_df("SELECT zona, coverage_score, thermal_anomalies, clear_passes, revisit_days, timestamp_blk "
                       "FROM tbl_cobertura_satelital WHERE timestamp_blk=(SELECT MAX(timestamp_blk) FROM tbl_cobertura_satelital)")
        fig_cim = None
        if not actual.empty:
            r = actual.iloc[0]
            fig_cim = html.Div([html.Img(src=_svg_uri(figura_svg(r["clave"], size=200)), style={"width": "200px"}),
                                html.P(f"Patrón vigente: visto {r['frecuencia']} veces · última {r['ultima_vez']} · "
                                       f"{r['event_class'] or 'sin clase'}")], style={"textAlign": "center"})
        s = sch.iloc[0] if not sch.empty else None
        return html.Div([
            html.H2("🎵 BETA — frecuencia, energía, cimática", className="accent"),
            html.Div([_kpi("Actividad Schumann", _fmt(float(s["schumann_activity"]) if s is not None and pd.notna(s["schumann_activity"]) else None, "{:.2f}"),
                           f"{s['timestamp_blk']} · escala {s['escala']}" if s is not None else ""),
                      _kpi("Frecuencia Schumann", "no se mide", "retirada 2026-10-09 (era un derivado)")]),
            _card(html.H4("Cimática actual de la Tierra"), fig_cim if fig_cim is not None else html.P("sin dato"),
                  html.P("Álbum completo: pestaña GALERÍA CIMÁTICA (top 10).", style={"color": "var(--muted)"})),
            _bloque_bot(["beta1", "beta2"], "Votos y asertividad — Beta-1 / Beta-2"),
            _card(html.H4("Patrones detectados (firmas consolidadas)"), _tabla(_firmas(["beta1", "beta2"]))),
            _card(html.H4("Firma satelital (cobertura/térmico por zona, última pasada)"),
                  _tabla(cob) if not cob.empty else html.P("sin dato")),
        ])

    # ── Alfa ──
    def layout_alfa():
        xr = query_df("SELECT timestamp_blk, flux_max, banda FROM tbl_xray_vivo ORDER BY timestamp_blk DESC LIMIT 168")
        fig = None
        if not xr.empty:
            xr = xr.sort_values("timestamp_blk")
            f = go.Figure(go.Scatter(x=xr["timestamp_blk"], y=xr["flux_max"], mode="lines", line={"color": "#7a8cb4"}))
            f.update_layout(yaxis_type="log", height=260, title="Rayos X GOES (flux máx horario, 7 d) — entrada de Alfa-2", **_LAYOUT)
            fig = dcc.Graph(figure=f)
        return html.Div([
            html.H2("⚡ ALFA — qué detona", className="accent"),
            _bloque_bot(["alfa1", "alfa2"], "Votos y asertividad — Alfa-1 / Alfa-2"),
            _card(html.H4("Gatillos frecuentes: firmas consolidadas por clase de evento"),
                  html.P("Ordenadas por exigibles (lift relativo ≥ 2 con ≥ 20 aciertos); lag = horas de anticipación medidas.",
                         style={"color": "var(--muted)"}), _tabla(_firmas(["alfa1", "alfa2"]))),
            _card(fig) if fig is not None else _card("Rayos X: sin dato."),
        ])

    # ── Delta ──
    def layout_delta():
        d = query_df("SELECT timestamp_blk, composite_score, cross_coupling, geomagnetic_coupling, sentiment_coupling, "
                     "regime_label, data_completeness, trends_stress, spy_close FROM tbl_delta_cross ORDER BY timestamp_blk")
        graf = None
        if not d.empty:
            f = go.Figure()
            for c in ["composite_score", "cross_coupling", "geomagnetic_coupling", "sentiment_coupling"]:
                f.add_trace(go.Scatter(x=d["timestamp_blk"], y=d[c], mode="lines+markers", name=c))
            f.update_layout(height=300, title="Acoplamientos Delta", **_LAYOUT)
            graf = dcc.Graph(figure=f)
        ult = d.iloc[-1] if not d.empty else None
        return html.Div([
            html.H2("💹 DELTA — cómo «se siente» la Tierra en mercados", className="accent"),
            _card(html.P("Delta es un módulo satélite de contexto económico/sentimiento: NUNCA emite ALERT "
                         "(techo WATCH). No es el corazón predictor de fenómenos naturales. Su confianza se "
                         "modula por el composite (opción A, 2026-12-14).")),
            html.Div([_kpi("Composite", _fmt(float(ult["composite_score"]) if ult is not None and pd.notna(ult["composite_score"]) else None),
                           str(ult["regime_label"]) if ult is not None else ""),
                      _kpi("Completitud de dato", _fmt(float(ult["data_completeness"]) if ult is not None and pd.notna(ult["data_completeness"]) else None, "{:.0%}"),
                           str(ult["timestamp_blk"]) if ult is not None else "")]),
            _card(graf) if graf is not None else _card("Sin serie Delta."),
            _bloque_bot(["delta"], "Votos y asertividad — Delta"),
            _card(html.H4("Patrones detectados"), _tabla(_firmas(["delta"]))),
            _card(html.H4("Pronóstico de corto plazo"),
                  html.P("Sin dato: Delta no tiene un pronóstico validado del día siguiente; mostrar uno sería "
                         "inventarlo. Se publicará cuando haya un modelo con ganancia > 1 medida.")),
        ])

    # ── Padre ──
    def layout_padre():
        v30 = _votos(30)
        res = asertividad(v30[v30["resultado"] != "PENDIENTE"]) if not v30.empty else pd.DataFrame()
        v7 = v30[v30["timestamp"] > _ahora_s() - 7 * 86400] if not v30.empty else v30
        res7 = asertividad(v7[v7["resultado"] != "PENDIENTE"]) if not v7.empty else pd.DataFrame()
        mol = _molchan()
        t = res.merge(mol, on="bot_name", how="outer") if not res.empty else mol
        if not res7.empty:
            t = t.merge(res7[["bot_name", "asertividad"]].rename(columns={"asertividad": "asertividad_7d"}),
                        on="bot_name", how="left")
        for c in t.columns:
            if t[c].dtype.kind == "f":
                t[c] = t[c].round(3)
        cic = query_df("SELECT timestamp, fantasma, geo_confidence FROM TBL_CICLOS WHERE timestamp > ?",
                       (_ahora_s() - 30 * 86400,))
        corr = matriz_correlacion(v30[["timestamp", "bot_name", "confianza"]] if not v30.empty else pd.DataFrame(), cic)
        heat = None
        if not corr.empty:
            h = go.Figure(go.Heatmap(z=corr.values, x=list(corr.columns), y=list(corr.index), zmin=-1, zmax=1,
                                     colorscale=[[0, "#3a1f2a"], [0.5, "#13182a"], [1, "#7a8cb4"]]))
            h.update_layout(height=460, title="Spearman 30 d: confianza horaria por bot + métricas del ciclo", **_LAYOUT)
            heat = dcc.Graph(figure=h)
        cons = query_df("SELECT geo_consensus, COUNT(*) n FROM TBL_CICLOS WHERE timestamp > ? GROUP BY 1",
                        (_ahora_s() - 7 * 86400,))
        import vistas_auditoria as va
        raw = query_df("SELECT timestamp_blk, sismo_max_mag FROM tbl_historico_sismico_raw")
        carga = va.carga_estimada(va.serie_energia_diaria(raw))
        g = go.Figure(go.Indicator(mode="gauge+number", value=carga["percentil"] if carga["percentil"] is not None else 0,
                                   number={"suffix": " pct"}, title={"text": "Carga terrestre estimada (energía liberada 30 d)"},
                                   gauge={"axis": {"range": [0, 100]}, "bar": {"color": "#7a8cb4"}}))
        g.update_layout(height=260, **_LAYOUT)
        return html.Div([
            html.H2("👑 PADRE — síntesis", className="accent"),
            _card(html.H4("Asertividad por bot (30 d y 7 d) con ganancia de Molchan"),
                  html.P("Ganancia ≤ 1 = sin habilidad sobre el nulo; la asertividad alta con ganancia ~1 es el "
                         "silencio en calma contando como acierto.", style={"color": "var(--muted)"}),
                  _tabla(t)),
            _card(html.H4("Consenso del Padre (7 d)"), _tabla(cons) if not cons.empty else html.P("sin dato")),
            _card(dcc.Graph(figure=g) if carga["percentil"] is not None else html.P("Carga: sin dato"),
                  html.P("Detalle: pestaña CARGA TERRESTRE.", style={"color": "var(--muted)"})),
            _card(heat) if heat is not None else _card("Correlación: sin varianza suficiente (sin dato)."),
        ])

    # ── Auditoría ──
    def layout_auditoria():
        v = _votos(30)
        res = v[v["resultado"] != "PENDIENTE"] if not v.empty else v
        por_bot = res.pivot_table(index="bot_name", columns="resultado", aggfunc="size", fill_value=0).reset_index() \
            if not res.empty else pd.DataFrame()
        recientes = query_df("SELECT datetime(timestamp,'unixepoch') AS emitida_utc, bot_name, prediccion, "
                             "ROUND(confianza,3) confianza, resultado, ROUND(severidad,2) severidad, verdad "
                             "FROM TBL_JUEZ_AUDITORIA WHERE fase='viva' AND COALESCE(en_vivo,1)=1 "
                             "AND resultado IN ('FALLO','FALSO_POSITIVO') ORDER BY timestamp DESC LIMIT 60")
        cic = query_df("SELECT timestamp, fantasma FROM TBL_CICLOS WHERE timestamp > ? ORDER BY timestamp",
                       (_ahora_s() - 30 * 86400,))
        ev = query_df("SELECT timestamp, magnitude, region FROM TBL_HISTORICO_SISMICO WHERE magnitude >= 5.5 AND timestamp > ? AND (duplicado_de IS NULL OR duplicado_de = '')",
                      (_ahora_s() - 30 * 86400,))
        pa = v[(v["bot_name"] == "padre") & (~v["prediccion"].isin(["neutral", "no_signal"]))] if not v.empty else v
        f = go.Figure()
        if not cic.empty:
            f.add_trace(go.Scatter(x=pd.to_datetime(cic["timestamp"], unit="s"), y=cic["fantasma"], mode="lines",
                                   name="fantasma", line={"color": "#7a8cb4", "width": 1}))
        if not ev.empty:
            f.add_trace(go.Scatter(x=pd.to_datetime(ev["timestamp"], unit="s"), y=[0] * len(ev), mode="markers",
                                   name="sismo M≥5.5", text=[f"M{m:.1f} {r}" for m, r in zip(ev["magnitude"], ev["region"])],
                                   marker={"symbol": "triangle-up", "size": 10, "color": "#ffb020"}))
        if not pa.empty:
            f.add_trace(go.Scatter(x=pd.to_datetime(pa["timestamp"], unit="s"), y=[-1] * len(pa), mode="markers",
                                   name="Padre no neutral", text=pa["prediccion"],
                                   marker={"symbol": "line-ns-open", "size": 10, "color": "#ff4d4d"}))
        f.update_layout(height=330, title="Línea de tiempo 30 d: fantasma · sismos M≥5.5 · votos no neutrales del Padre", **_LAYOUT)
        return html.Div([
            html.H2("⚖️ AUDITORÍA — el Juez", className="accent"),
            _card(dcc.Graph(figure=f)),
            _card(html.H4("Resultados por bot (viva_real, 30 d)"), _tabla(por_bot) if not por_bot.empty else html.P("sin dato")),
            _card(html.H4("Qué falló y por qué (últimos 60 FALLO / FALSO_POSITIVO con la verdad del Juez)"),
                  _tabla(recientes) if not recientes.empty else html.P("sin dato")),
            _card(html.P("Trazabilidad por evento: pestaña TRAZABILIDAD.", style={"color": "var(--muted)"})),
        ])

    tabs_extra = [
        {"id": "tab-operacion", "label": "🛰️ OPERACIÓN", "title": "OPERACIÓN"},
        {"id": "tab-red3d", "label": "🌐 RED VG 3D", "title": "RED VG 3D"},
        {"id": "tab-snt", "label": "👻 SNT", "title": "SNT"},
        {"id": "tab-beta", "label": "🎵 BETA", "title": "BETA"},
        {"id": "tab-alfa", "label": "⚡ ALFA", "title": "ALFA"},
        {"id": "tab-delta", "label": "💹 DELTA", "title": "DELTA"},
        {"id": "tab-padre", "label": "👑 PADRE", "title": "PADRE"},
        {"id": "tab-auditoria", "label": "⚖️ AUDITORÍA", "title": "AUDITORÍA"},
    ]
    builders = {"tab-operacion": layout_operacion, "tab-red3d": layout_red3d, "tab-snt": layout_snt,
                "tab-beta": layout_beta, "tab-alfa": layout_alfa, "tab-delta": layout_delta,
                "tab-padre": layout_padre, "tab-auditoria": layout_auditoria}

    def registrar(app):
        @app.callback(dash.dependencies.Output("red3d-ficha", "children"),
                      dash.dependencies.Input("red3d-nodo", "value"))
        def _ficha(nid):
            n = query_df("SELECT * FROM TBL_NODOS_TOPOLOGIA WHERE node_id=?", (nid,))
            if n.empty:
                return "Nodo no encontrado."
            r = n.iloc[0]
            campos = ["node_id", "nombre", "tipo", "clase_geografica", "estado_nodo", "estado_detalle", "lat", "lon",
                      "lat_ideal", "lon_ideal", "dist_ideal_km", "uvg_orientacion", "relieve_m", "relieve_fuente",
                      "saturacion", "energia_acumulada", "intensidad_at"]
            ficha = pd.DataFrame([{"campo": c, "valor": "sin dato" if pd.isna(r.get(c)) else str(r.get(c))}
                                  for c in campos if c in r.index])
            enl = query_df("SELECT CASE WHEN nodo_a=? THEN 'sale→' ELSE '←entra' END AS dir, "
                           "CASE WHEN nodo_a=? THEN nodo_b ELSE nodo_a END AS otro, clase, n_saltos, "
                           "ROUND(lift,2) lift, dist_km FROM tbl_enlaces_nodos WHERE (nodo_a=? OR nodo_b=?) "
                           "AND clase IN ('fuerte','debil') ORDER BY lift DESC LIMIT 15", (nid, nid, nid, nid))
            ev = query_df("SELECT datetime(substr(time_utc,1,19)) utc, mag, place FROM tbl_eventos_sismicos_fuente "
                          "WHERE id_nodo=? AND mag>=4.5 AND duplicado_de IS NULL "
                          "AND (event_type IS NULL OR event_type='earthquake') "
                          "ORDER BY time_utc DESC LIMIT 10", (nid,))
            return html.Div([_tabla(ficha, page=20),
                             html.H5("Hermanos (fuerte/débil)"), _tabla(enl) if not enl.empty else html.P("ninguno"),
                             html.H5("Eventos liberatorios recientes (M≥4.5)"), _tabla(ev) if not ev.empty else html.P("sin eventos")])

    return tabs_extra, builders, registrar
