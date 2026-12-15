from __future__ import annotations
import logging
from pathlib import Path
from typing import List, Dict, Optional
import os
logger = logging.getLogger(__name__)

def _ensure_mpl():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    return plt

CHARTS_DIR = Path(os.environ.get("SENTINEL_CHARTS_DIR", "/tmp/sentinel_charts"))
CHARTS_DIR.mkdir(parents=True, exist_ok=True)

def fantasma_timeline(valores: List[float], labels=None, titulo="Fantasma - ultimos ciclos"):
    try:
        plt = _ensure_mpl()
        fig, ax = plt.subplots(figsize=(8, 3), dpi=150)
        xs = list(range(len(valores)))
        ax.plot(xs, valores, marker="o", linewidth=2, markersize=4, color="#e74c3c")
        ax.axhline(11.5, color="#f39c12", linestyle="--", alpha=0.6, label="Umbral AMARILLO")  # H-M2: motor 11.5 (era V32 15)
        ax.axhline(28.6, color="#c0392b", linestyle="--", alpha=0.6, label="Umbral ROJO")  # H-M2: motor 28.6 (era V32 30)
        ax.set_title(titulo, fontsize=10)
        ax.set_ylabel("Fantasma")
        ax.set_xlabel("Ciclo")
        if labels:
            ax.set_xticks(xs)
            ax.set_xticklabels(labels, rotation=20, fontsize=7)
        ax.grid(alpha=0.3)
        ax.legend(fontsize=7, loc="best")
        fig.tight_layout()
        out = CHARTS_DIR / "fantasma.png"
        fig.savefig(out, bbox_inches="tight")
        plt.close(fig)
        return out
    except Exception as e:
        logger.warning(f"chart fantasma fail: {e}")
        return None

def cimatica_bars(patrones: List[Dict], titulo="Cimatica - patrones consistentes"):
    try:
        plt = _ensure_mpl()
        if not patrones:
            return None
        labels = [str(p.get("patron_id", p.get("clave","")[:8])) for p in patrones]
        freqs = [int(p.get("frecuencia",1)) for p in patrones]
        colors = ["#2ecc71" if p.get("event_class") else "#95a5a6" for p in patrones]
        fig, ax = plt.subplots(figsize=(8, 3), dpi=150)
        bars = ax.bar(labels, freqs, color=colors)
        for b, f in zip(bars, freqs):
            ax.text(b.get_x() + b.get_width()/2, b.get_height()+0.05, str(f), ha="center", fontsize=8)
        ax.set_title(titulo, fontsize=10)
        ax.set_ylabel("Frecuencia")
        ax.set_xlabel("Patron ID")
        fig.tight_layout()
        out = CHARTS_DIR / "cimatica.png"
        fig.savefig(out, bbox_inches="tight")
        plt.close(fig)
        return out
    except Exception as e:
        logger.warning(f"cimatica_bars fail: {e}")
        return None

def precursores_tabla_png(filas: List[Dict]):
    try:
        plt = _ensure_mpl()
        if not filas:
            return None
        fig, ax = plt.subplots(figsize=(8, max(2, 0.6*len(filas)+1)), dpi=150)
        ax.axis("off")
        cols = ["Tipo","Conf","Zona","Lag"]
        table_data = []
        for r in filas:
            conf = r.get("conf", r.get("value", ""))
            if isinstance(conf, float):
                conf = f"{conf:.0%}"
            table_data.append([r.get("tipo",""), str(conf), r.get("zona",""), r.get("lag","")])
        table = ax.table(cellText=table_data, colLabels=cols, loc="center", cellLoc="center")
        table.auto_set_font_size(False)
        table.set_fontsize(7)
        table.scale(1, 1.4)
        ax.set_title("Precursores detectados", fontsize=10, pad=12)
        out = CHARTS_DIR / "precursores.png"
        fig.savefig(out, bbox_inches="tight")
        plt.close(fig)
        return out
    except Exception as e:
        logger.warning(f"precursores_tabla fail: {e}")
        return None


# ── Cimática dinámica (lógica V1, decisión de Elán 2026-11-13 ~02:01) ──────────
# Generador V1: Sentinel_Orchestrator_Jobs.py::_generar_imagen_cimatica
# (Drive carpeta "v1"). Integrado actualizado/optimizado en los reportes:
# el pie lleva el TONO medido (familia de tono_actual()), NO una frecuencia —
# no hay Hz vivo (schumann_hz NULL 3,298/3,298). La geometría usa 7.83 como
# CONSTANTE FIJA DE DISEÑO (fundamental Schumann), documentada como tal:
# NO es una lectura viva (anti-P1).
CIMATICA_DINAMICA_F_HZ = 7.83  # constante de diseño, no lectura viva
CIMATICA_DINAMICA_SEED = 42  # figura de reporte reproducible
CIMATICA_DINAMICA_SIZE = 600
CIMATICA_DINAMICA_PANEL = 120


def _colores_cimatica_por_lag(lag_horas: float):
    """(color_base, color_texto) en BGR por lag: >=60 verde, >=36 amarillo,
    si no rojo. Misma regla de color del V1 (lag 72 verde / 48 amarillo /
    24 rojo de las imágenes de Elán)."""
    if lag_horas >= 60:
        return (0, 255, 0), (0, 220, 0)
    if lag_horas >= 36:
        return (0, 255, 255), (0, 220, 220)
    return (0, 0, 255), (0, 0, 220)


def _pie_cimatica_dinamica(familia: str, lag_horas: float, zona: str, frecuencia: float):
    """Las 4 líneas del pie, en el orden exacto del diseño (§1.3)."""
    return (
        "SENTINEL OMEGA | CIMATICA DINAMICA",
        f"Tono: {familia} | Lag: {lag_horas:.0f}h",
        f"Zona: {zona[:45]}",
        f"Indice Precursor: {frecuencia:.4f}",
    )


def cimatica_dinamica(familia: str, lag_horas: float, zona: str, frecuencia: float):
    """Figura Chladni 600x720 del patrón top, para el reporte (lógica V1).

    familia: familia del tono medido (tono_actual()["tono"]).
    lag_horas: horas desde la ultima_vez del patrón (define el color).
    zona: nombre del nodo o "GLOBAL". frecuencia: frecuencia del patrón top.
    Guarda en CHARTS_DIR como cimatica_dinamica_{timestamp}.png.
    Falla con log (no tragado); retorna la ruta o None.
    """
    if not familia:
        logger.warning("cimatica_dinamica fail: sin familia de tono")
        return None
    try:
        import time
        import numpy as np
        import cv2
    except Exception as e:
        logger.warning(f"cimatica_dinamica fail: sin numpy/cv2: {e}")
        return None
    try:
        size = CIMATICA_DINAMICA_SIZE
        n = max(2.0, CIMATICA_DINAMICA_F_HZ / 2.0)
        m = max(1.0, CIMATICA_DINAMICA_F_HZ / 3.2)
        x = np.linspace(0, 1, size)
        y = np.linspace(0, 1, size)
        X, Y = np.meshgrid(x, y)
        Z = np.abs(
            np.sin(n * np.pi * X) * np.sin(m * np.pi * Y)
            + np.sin(m * np.pi * X) * np.sin(n * np.pi * Y)
        )
        zmax = float(Z.max())
        if zmax <= 0:
            logger.warning("cimatica_dinamica fail: campo degenerado (max 0)")
            return None
        Z_norm = (Z / zmax * 255).astype(np.uint8)
        color_base, color_text = _colores_cimatica_por_lag(lag_horas)
        img = np.zeros((size + CIMATICA_DINAMICA_PANEL, size, 3), dtype=np.uint8)
        rng = np.random.default_rng(CIMATICA_DINAMICA_SEED)
        ruido = (rng.random((size, size)) * (float(frecuencia) * 10)).astype(np.uint8)
        for c_idx in range(3):
            capa = (Z_norm * (color_base[c_idx] / 255.0)).astype(np.uint8)
            if color_base[c_idx] > 0:
                capa = cv2.add(capa, ruido)
            img[:size, :, c_idx] = capa
        panel_y = size + 5
        cv2.rectangle(img, (0, size), (size, size + CIMATICA_DINAMICA_PANEL), (15, 15, 15), -1)
        cv2.line(img, (0, size), (size, size), color_base, 2)
        font = cv2.FONT_HERSHEY_SIMPLEX
        for i, texto in enumerate(_pie_cimatica_dinamica(familia, lag_horas, zona, frecuencia)):
            cv2.putText(img, texto, (10, panel_y + 20 + 25 * i), font,
                        0.55 if i == 0 else 0.45,
                        color_text if i == 0 else (200, 200, 200), 1)
        ts = int(time.time())
        ruta = CHARTS_DIR / f"cimatica_dinamica_{ts}.png"
        if not cv2.imwrite(str(ruta), img):
            logger.warning("cimatica_dinamica fail: cv2.imwrite devolvió False")
            return None
        return ruta
    except Exception as e:
        logger.warning(f"cimatica_dinamica fail: {e}")
        return None
