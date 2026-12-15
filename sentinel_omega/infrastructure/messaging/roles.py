"""Roles y pack recortado — dos modelos Sentinel (retiro del Concilio).

System prompts literales del plan §6
(PLAN_IMPLEMENTACION_RETIRO_CONCILIO_DOS_MODELOS_2026-12-08.md).
Los roles son system prompts del llamador, NO modelfiles Ollama nuevos:
no se crean modelos ``sentinel-preguntas`` / ``sentinel-tareas``.

Modelos (decisión del Capitán 2026-12-08 ~02:46 CST):
- ligero  -> ``nemotron-mini`` (preguntas, ventana 4.096 tokens)
- pesado  -> ``gemma3:4b``     (tareas/auditorías, ventana 131.072 tokens)
"""
from __future__ import annotations

import math
import re

MODELO_LIGERO = "nemotron-mini"
MODELO_PESADO = "gemma3:4b"

SENTINEL_MODELS = {"ligero": MODELO_LIGERO, "pesado": MODELO_PESADO}

# --- System prompts literales (plan §6) -------------------------------------

SYSTEM_PREGUNTAS = (
    "Eres el asistente de preguntas de Sentinel Omega. Responde solo con lo "
    "que consta en el pack de contexto que se te da. Si la respuesta no "
    "consta en el pack, di 'No consta en el pack'. Respuestas cortas, en "
    "español, con los números exactos del pack."
)

SYSTEM_TAREAS = (
    "Eres el auditor/tareas de Sentinel Omega. Recibes texto (código, "
    "reporte, datos) y devuelves: veredicto, hallazgos ordenados por "
    "gravedad, y la evidencia exacta (archivo/línea o número) que los "
    "sostiene. No inventes datos. Si algo no se puede verificar con el "
    "texto dado, dilo. Las operaciones sobre archivos las hace el "
    "llamador, no tú."
)

# --- Presupuesto del pack recortado (plan §6, ligero) ------------------------

VENTANA_LIGERO_TOKENS = 4096
# Presupuesto del pack: ~3.000 tokens, dejando ~1.000 para pregunta +
# respuesta dentro de los 4.096 de Nemotron Mini.
PACK_PRESUPUESTO_TOKENS = 3000
RESERVA_PREGUNTA_RESPUESTA_TOKENS = 1000

# Estimación de tokens: ~4 caracteres por token (regla estándar para texto
# en español/inglés con tokenizadores BPE; es una ESTIMACIÓN, no un conteo
# exacto del tokenizador de Nemotron Mini). Se usa solo para decidir el
# recorte, con margen: el presupuesto se aplica sobre la estimación, así que
# un error de estimación del ±25 % sigue dejando el pack dentro de la
# ventana junto con la reserva de 1.000 tokens.
CHARS_PER_TOKEN = 4

AVISO_CONTEXTO_INSUFICIENTE = (
    "El contexto excede la ventana; pregunta por partes."
)

# Palabras de parada mínimas para puntuar relevancia (no se puntúan).
_STOPWORDS = frozenset(
    "el la los las de en y a un una con por para que es se su sus del al lo "
    "como más pero sus este esta esto eso esa son fue han hay qué cuál cuáles "
    "cuánto cuánta dónde cuándo cómo porqué porque".split()
)


def estimate_tokens(texto: str) -> int:
    """Estima tokens como ceil(len(texto) / 4). Ver CHARS_PER_TOKEN."""
    if not texto:
        return 0
    return math.ceil(len(texto) / CHARS_PER_TOKEN)


def _palabras_clave(pregunta: str) -> set[str]:
    palabras = re.findall(r"[a-záéíóúñ0-9]+", pregunta.lower())
    return {p for p in palabras if len(p) >= 3 and p not in _STOPWORDS}


def _partir_en_bloques(pack: str) -> list[str]:
    """Parte el pack en bloques (párrafos) conservando el orden original."""
    bloques = [b.strip() for b in re.split(r"\n\s*\n", pack.strip())]
    return [b for b in bloques if b]


def recortar_pack(
    pack: str, pregunta: str, presupuesto_tokens: int = PACK_PRESUPUESTO_TOKENS
) -> dict:
    """Recorta el pack de Sentinel a lo relevante para la pregunta.

    Devuelve dict con:
    - ``pack``: texto recortado efectivamente enviado al modelo.
    - ``recortado``: True si el pack original excedía el presupuesto.
    - ``tokens_estimados`` / ``tokens_originales``: estimación (~4 car/token).
    - ``aviso``: texto a incluir en el prompt (y en la respuesta) cuando se
      descartó contenido relevante, o None.

    Método: si el pack cabe entero, se envía entero. Si no cabe, cada bloque
    (párrafo) se puntúa por solape de palabras clave con la pregunta; se
    toman los bloques de mayor puntuación hasta agotar el presupuesto,
    reordenados a su orden original; si queda presupuesto tras los bloques
    con puntuación > 0, se rellena con los restantes en orden original.
    Los bloques descartados con puntuación > 0 activan el aviso de contexto
    insuficiente (plan §6: "si la pregunta necesita más contexto, el
    llamador lo dice").
    """
    pack = pack or ""
    tokens_originales = estimate_tokens(pack)
    if tokens_originales <= presupuesto_tokens:
        return {
            "pack": pack,
            "recortado": False,
            "tokens_estimados": tokens_originales,
            "tokens_originales": tokens_originales,
            "aviso": None,
        }

    claves = _palabras_clave(pregunta)
    bloques = _partir_en_bloques(pack)

    def _puntaje(bloque: str) -> int:
        texto = bloque.lower()
        return sum(1 for c in claves if c in texto)

    puntuados = [(i, _puntaje(b), b) for i, b in enumerate(bloques)]
    # Orden de selección: mayor puntaje primero, desempate por orden original.
    por_puntaje = sorted(puntuados, key=lambda t: (-t[1], t[0]))

    elegidos: list[tuple[int, str]] = []
    usados = 0
    descartados_relevantes = False
    for idx, puntaje, bloque in por_puntaje:
        coste = estimate_tokens(bloque) + 1  # +1 por el separador "\n\n"
        if usados + coste <= presupuesto_tokens:
            elegidos.append((idx, bloque))
            usados += coste
        elif puntaje > 0:
            descartados_relevantes = True
    # Si no se eligió nada con puntaje (pregunta sin solape), tomar el inicio
    # del pack hasta agotar el presupuesto, para no enviar un pack vacío.
    if not elegidos and bloques:
        for idx, bloque in enumerate(bloques):
            coste = estimate_tokens(bloque) + 1
            if usados + coste <= presupuesto_tokens:
                elegidos.append((idx, bloque))
                usados += coste
            else:
                break
        descartados_relevantes = True

    elegidos.sort(key=lambda t: t[0])
    texto = "\n\n".join(b for _, b in elegidos)
    return {
        "pack": texto,
        "recortado": True,
        "tokens_estimados": estimate_tokens(texto),
        "tokens_originales": tokens_originales,
        "aviso": AVISO_CONTEXTO_INSUFICIENTE if descartados_relevantes else None,
    }
