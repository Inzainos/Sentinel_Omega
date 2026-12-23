#!/usr/bin/env python3
"""Tarjeta-imagen del DIGESTO HORARIO (D-7) — versión viva, parametrizada.

Recibe el snapshot del digesto y devuelve la ruta del PNG. El generador
del ejemplo (`construir_tarjeta_digesto.py`, 108 l., valores fijos 12:16 /
ciclo 30188) NO se toca: es la referencia verificada (PNG md5 `0ac16130…`,
reproducido byte por byte por Programación en la Kali). Esta versión es la
que Programación adapta para el enganche en `flush_digest`.

Procedencia de las entradas (P-D7-3, corregido 2026-12-05 — el docstring
anterior decía "las claves de `_load_snapshot`" para todas, y es falso):
  - De `ConsensoVigilante._load_snapshot` (clon HEAD c8b7443 (antes 683ebd7)): `fantasma`,
    `nivel`, `telemetry` ({bz_nT, kp, schumann_activity}), `muro_n`.
    (`_load_snapshot` también pone `muro_breach`, `ciclo_age_min`,
    `loop_alive` y `precursores`, que la tarjeta no usa.)
  - Del contexto de `flush_digest` (NO las pone `_load_snapshot`):
    `significado`, `fecha_hora`, `ciclo`, `tormenta`.
  - `muro_paredes` solo existe si se aplica la opción (a) EXTENDER al
    SELECT de `_load_snapshot` (decisión del Capitán pendiente).

Entradas (`snap`, dict):
  fantasma: float | None — valor mini (0–~100) de TBL_PRECURSORES_COSMICOS.
  nivel: str | None — `nivel_riesgo` (LOW / MODERATE / HIGH / CRITICAL).
  significado: str | None — el significado de la línea del Fantasma que
      `_build_digest` ya calculó (única fuente; tras el fix F-DIG-1 sigue
      al `nivel`, nunca a los cortes 3/6). El generador NUNCA lo calcula.
  telemetry: dict — {bz_nT, kp, schumann_activity} (los mismos del snapshot).
  muro_n: int | None — `walls_active` de TBL_MURO_EVENTOS.
  muro_paredes: dict | None — estado por pared, SOLO si `_load_snapshot`
      se extiende para leerlo (opción (a) EXTENDER, decisión del Capitán
      pendiente): {"Geofísico": bool, "Solar": bool,
      "Oceánico": bool, "Atmosférico": bool} desde las columnas
      `wall_geofisico`, `wall_solar`, `wall_oceanico`, `wall_atmosferico`
      de TBL_MURO_EVENTOS (mismo renglón, misma query — sin migración).
      Si es None, los segmentos dicen "sin dato" (nunca "inactivo":
      inactivo es un estado medido, sin dato es ausencia).
  fecha_hora: str — fecha/hora del digesto ("2026-12-05 12:16 CST"), de
      `rec.ts` en `flush_digest` (la hora del envío, no del snapshot).
  ciclo: int | None — ciclo en curso del launcher, del contexto de la
      llamada a `flush_digest` (si falta, no se muestra).
  tormenta: bool | dict — del argumento `tormenta` de `flush_digest` (bool,
      o el dict de `_tormenta_activa()` — se lee `.get("activa")`, F-DIG-5);
      si True, el encabezado añade "· TORMENTA" en rojo.

  `muro_breach` NO es entrada del generador (P-D7-4): `_load_snapshot` lo
  pone en el snapshot, pero la tarjeta no lo usa — el estado de brecha ya
  lo expresa el bloque del Muro (n/4 + segmentos por pared) y la palabra
  "rotos" vive en el texto del digesto, no en la tarjeta.

Reglas de honestidad (del diseño D-7, §3-§4):
  - Valor ausente -> "—" en gris, nunca 0. Fantasma ausente -> sin marcador.
  - Color saturado = riesgo y nada más: el valor del Fantasma va en el
    color de su banda mini; Bz/Kp van en neutro salvo que crucen su umbral
    (Bz <= -5 nT -> rojo; Kp >= 5 -> rojo).
  - Segmento activo: relleno con el color de su pared + texto oscuro
    #0f1011 (decisión UX ~12:50: los cuatro pasan AA normal; con blanco
    fallan los cuatro). Sin excepción, sin ramificar por pared.
  - Segmento inactivo: fondo de panel + borde en el color de la pared +
    "inactivo" en gris. Sin dato: igual, con "sin dato" en gris.
  - La tarjeta no lleva línea de loop (la regla 2h no la toca).
"""
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, Polygon

W, H = 1200, 675
BG, PANEL, BORDER = "#0f1011", "#17191c", "#2a2e33"
TEXT, MUTED, DARK = "#f7f8f8", "#8a8f98", "#0f1011"
GREEN, AMBER, ORANGE, RED = "#00c853", "#ffc107", "#ff9100", "#ff1744"
WALL = {"Geofísico": "#e85d4f", "Solar": "#ffc107", "Oceánico": "#00acc1",
        "Atmosférico": "#4fbf8f"}
SANS, MONO = "DejaVu Sans", "DejaVu Sans Mono"
M = 36          # margen
R = W - M       # 1164


def _fmt1(v):
    """Un decimal, con el menos tipográfico U+2212 (igual que el ejemplo)."""
    return ("%.1f" % v).replace("-", "−")


def _banda_fantasma(v):
    """Color de la banda mini del valor (12 / 29 / 78)."""
    if v < 12:
        return GREEN
    if v < 29:
        return AMBER
    if v < 78:
        return ORANGE
    return RED


def build_tarjeta(snap, out_path):
    """Dibuja la tarjeta desde el snapshot y la guarda en out_path (PNG)."""
    fantasma = snap.get("fantasma")
    nivel = snap.get("nivel")
    significado = snap.get("significado")
    tel = snap.get("telemetry") or {}
    bz = tel.get("bz_nT")
    kp = tel.get("kp")
    sch = tel.get("schumann_activity")
    muro_n = snap.get("muro_n")
    paredes = snap.get("muro_paredes")  # dict | None
    fecha_hora = snap.get("fecha_hora", "")
    ciclo = snap.get("ciclo")
    _t = snap.get("tormenta")
    # F-DIG-5 (defensivo): puede llegar el dict de _tormenta_activa()
    # ({"activa": bool, ...}); leer .get("activa"), no la verdad del dict.
    tormenta = bool(_t.get("activa")) if isinstance(_t, dict) else bool(_t)

    fig = plt.figure(figsize=(W / 100, H / 100), dpi=100)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, W)
    ax.set_ylim(H, 0)  # y crece hacia abajo, como píxeles
    ax.axis("off")
    fig.patch.set_facecolor(BG)
    ax.set_facecolor(BG)

    def panel(x, y, w, h, fc=PANEL, ec=BORDER, lw=1.5, r=10):
        p = FancyBboxPatch((x, y), w, h, boxstyle=f"round,pad=0,rounding_size={r}",
                           fc=fc, ec=ec, lw=lw)
        ax.add_patch(p)
        return p

    def txt(x, y, s, size, color=TEXT, weight="normal", family=SANS,
            ha="left", va="top"):
        ax.text(x, y, s, fontsize=size, color=color, weight=weight,
                family=family, ha=ha, va=va)

    # ---- Encabezado ----
    txt(M, 30, "SENTINEL OMEGA", 27, weight="bold")
    subtitulo = "REPORTE HORARIO"
    if tormenta:
        subtitulo += "  ·  TORMENTA"
    txt(M, 62, subtitulo, 19, color=RED if tormenta else MUTED)
    if fecha_hora:
        txt(R, 34, fecha_hora, 19, color=MUTED, family=MONO, ha="right")
    if ciclo is not None:
        txt(R, 60, "ciclo %s" % ciclo, 17, color=MUTED, family=MONO, ha="right")
    ax.plot([M, R], [86, 86], color=BORDER, lw=1.5)

    # ---- Fantasma ----
    txt(M, 104, "FANTASMA", 19, color=MUTED, weight="bold")
    if fantasma is None:
        txt(M, 128, "—", 62, color=MUTED, weight="bold")
        txt(265, 150, "sin lectura", 27, color=MUTED)
        txt(265, 184, "escala mini 0–100 · bandas 12 / 29 / 78", 17, color=MUTED)
    else:
        txt(M, 128, _fmt1(fantasma), 62, color=_banda_fantasma(fantasma),
            weight="bold")
        desc = (nivel or "").strip()
        if significado:
            desc = (desc + " · " + significado) if desc else significado
        if desc:
            txt(265, 150, desc, 27, color=TEXT)
        txt(265, 184, "escala mini 0–100 · bandas 12 / 29 / 78", 17, color=MUTED)

    # Barra del medidor: 4 bandas mini (verde <12, amarillo 12–29,
    # naranja 29–78, rojo ≥78)
    bx, bw, by, bh = M, R - M, 212, 34
    edges = [(0, 12, GREEN), (12, 29, AMBER), (29, 78, ORANGE), (78, 100, RED)]
    for lo, hi, c in edges:
        ax.add_patch(plt.Rectangle((bx + bw * lo / 100, by),
                                   bw * (hi - lo) / 100, bh, fc=c, ec="none"))
    for v in (0, 12, 29, 78, 100):
        x = bx + bw * v / 100
        ax.plot([x, x], [by + bh, by + bh + 6], color=MUTED, lw=1.2)
        txt(x, by + bh + 10, str(v), 15, color=MUTED, family=MONO, ha="center")
    if fantasma is not None:
        mx = bx + bw * float(fantasma) / 100
        ax.plot([mx, mx], [by - 8, by + bh + 2], color="#ffffff", lw=3)
        ax.add_patch(Polygon([(mx - 9, by - 8), (mx + 9, by - 8), (mx, by - 20)],
                             closed=True, fc="#ffffff", ec="none"))

    # ---- Muro ----
    # El "/4" es el fallback de `_build_digest` :1038
    # (`muro_den = snap.get("muro_den") or 4`, constante 4 desde D11) — no
    # viene un `total_walls` del snapshot (P-D7-2; `total_walls` vive en
    # `muro_cinco_eventos.py:279`, `len(WALL_MEMBERS)`).
    muro_txt = "MURO  %s/4" % (muro_n if muro_n is not None else "n/d")
    txt(M, 306, muro_txt, 23, weight="bold")
    txt(R, 310, "Financiero · retirado (D11)", 17, color=MUTED, ha="right")
    seg_w, seg_h, gap = 264, 62, 24
    for i, (name, color) in enumerate(WALL.items()):
        x = M + i * (seg_w + gap)
        estado = None if paredes is None else paredes.get(name)
        if estado is True:  # activo: relleno pared + texto oscuro (decisión UX)
            panel(x, 336, seg_w, seg_h, fc=color, ec=color, lw=2)
            txt(x + seg_w / 2, 348, name, 20, color=DARK, weight="bold",
                ha="center")
            txt(x + seg_w / 2, 372, "activo", 16, color=DARK, ha="center")
        else:  # inactivo o sin dato: panel + borde en color de pared
            panel(x, 336, seg_w, seg_h, fc=PANEL, ec=color, lw=2)
            txt(x + seg_w / 2, 348, name, 20, weight="bold", ha="center")
            txt(x + seg_w / 2, 372,
                "inactivo" if estado is False else "sin dato",
                16, color=MUTED, ha="center")

    # ---- Tres números clave ----
    def _val_bz(v):
        if v is None:
            return "—", MUTED
        return _fmt1(v) + " nT", (RED if v <= -5 else TEXT)

    def _val_kp(v):
        if v is None:
            return "—", MUTED
        return _fmt1(v), (RED if v >= 5 else TEXT)

    def _val_sch(v):
        if v is None:
            return "—", MUTED
        return _fmt1(v) + "%", TEXT

    nums = [
        ("BZ · CAMPO MAGNÉTICO",) + _val_bz(bz) + ("grieta si ≤ −5 nT",),
        ("KP · GEOMAGNÉTICA",) + _val_kp(kp) + ("tormenta si ≥ 5  ·  escala 0–9",),
        ("SCHUMANN · ACTIVIDAD",) + _val_sch(sch) + ("frecuencia sin medir",),
    ]
    nw, nh = 360, 132
    for i, (label, value, vcolor, note) in enumerate(nums):
        x = M + i * (nw + gap)
        panel(x, 432, nw, nh)
        txt(x + 20, 448, label, 16, color=MUTED, weight="bold")
        txt(x + 20, 474, value, 46, color=vcolor, weight="bold")
        txt(x + 20, 532, note, 16, color=MUTED)

    # ---- Pie ----
    txt(W / 2, 612, "Vista rápida — el texto del mensaje es el contenido",
        17, color=MUTED, ha="center")
    txt(W / 2, 638, "Esto no es un pronóstico de sismo",
        17, color=MUTED, ha="center")

    fig.savefig(out_path, dpi=100, facecolor=BG)
    plt.close(fig)
    return out_path


def snapshot_ejemplo_12_16():
    """Snapshot del digesto de las 12:16 CST, ciclo 30188 (valores vivos)."""
    return {
        "fantasma": 13.3,
        "nivel": "MODERATE",
        "significado": "actividad elevada",
        "telemetry": {"bz_nT": -1.8, "kp": 0.8, "schumann_activity": 2.6},
        "muro_n": 0,
        "muro_paredes": {"Geofísico": False, "Solar": False,
                         "Oceánico": False, "Atmosférico": False},
        "fecha_hora": "2026-12-05 12:16 CST",
        "ciclo": 30188,
        "tormenta": False,
    }


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else "tarjeta-digesto-viva-demo.png"
    print("ok", build_tarjeta(snapshot_ejemplo_12_16(), out))
