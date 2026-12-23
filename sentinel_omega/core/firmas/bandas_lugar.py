"""Dos bandas por rasgo y por lugar: la de víspera y la de calma (diseño del Capitán).

«Cada uno con sus bandas independientes». Cada rasgo tiene, en cada nodo, su
centro y su ancho en la víspera de un sismo y otro centro y otro ancho en calma.
El voto del rasgo es cuánto mejor cabe la lectura en su banda de víspera que en
la de calma; ningún rasgo tapa a otro ni se promedia con una vara común.

El entrenamiento va por años y cada par se EXAMINA con bandas cerradas ANTES de ese
año. No basta con examinar antes de aprender: en un enjambre la banda ya aprendió
los sismos de esos mismos días, y entonces reconoce la fecha en vez de
anticiparla (medido 2026-12-15: delta, que está en el azar, salía en 0.62).

1. Preentrenamiento: `aprender` mueve las bandas del lugar (Welford).
2. Castigo: `Disciplina` sube o baja la voz de cada rasgo del bot según acierte.
   El rasgo que empujó hacia el error la pierde; así el castigo enseña.
3. Selección: solo habla el rasgo cuyo acierto propio supera al azar.

Un lugar con pocos datos se apoya en la banda del rasgo en todos los lugares: el
ancho con `K0_DOMINIO` observaciones (igual que `bandas.py`) y el centro según
cuánto difieren los lugares en ese rasgo (`_jalon`). Un rasgo sin lectura no
vota: NaN, nunca cero medido.
"""
from __future__ import annotations

import math
from typing import Dict, Sequence

import numpy as np

from sentinel_omega.core.firmas.bandas import K0_DOMINIO, MIN_GL_DOMINIO

VOTO_MAX = 3.0            # ningún rasgo decide solo
VISPERA, CALMA = 0, 1
JALON_MAX = 1000.0       # rasgo idéntico en todo el planeta
_EPS = 1e-9


class BandasLugar:
    """Bandas en línea por (lado, nodo, rasgo). Los vectores llegan en la
    escala de `bandas.transformar`."""

    def __init__(self, d: int, nodos: Sequence[int]) -> None:
        self.idx = {int(n): i for i, n in enumerate(sorted({int(n) for n in nodos}))}
        forma = (2, len(self.idx), d)
        self.n, self.media, self.m2 = (np.zeros(forma) for _ in range(3))
        # Dominio: centro global y varianza DENTRO de lugar, por lado y rasgo.
        self.gn, self.gmedia, self.gl, self.gm2 = (np.zeros((2, d)) for _ in range(4))

    def aprender(self, nodo: int, vispera: np.ndarray, calma: np.ndarray) -> None:
        i = self.idx[int(nodo)]
        # Solo lo que se leyó en los DOS lados: si un rasgo falta en uno, su
        # ausencia hablaría de la fuente, no del sismo.
        ok = ~(np.isnan(vispera) | np.isnan(calma))
        for lado, v in ((VISPERA, vispera), (CALMA, calma)):
            x = v[ok]
            n = self.n[lado, i, ok] + 1.0
            delta = x - self.media[lado, i, ok]
            media = self.media[lado, i, ok] + delta / n
            dm2 = delta * (x - media)
            self.n[lado, i, ok], self.media[lado, i, ok] = n, media
            self.m2[lado, i, ok] += dm2
            self.gm2[lado, ok] += dm2
            self.gl[lado, ok] += n > 1
            self.gn[lado, ok] += 1.0
            self.gmedia[lado, ok] += (x - self.gmedia[lado, ok]) / self.gn[lado, ok]

    def banda(self, nodo: int, lado: int):
        """(centro, varianza) del lugar, encogidos hacia el dominio; NaN sin él."""
        dom = np.where(self.gl[lado] >= MIN_GL_DOMINIO,
                       self.gm2[lado] / np.maximum(self.gl[lado], 1.0), np.nan) + _EPS
        i = self.idx.get(int(nodo))
        if i is None:
            return self.gmedia[lado], dom
        n = self.n[lado, i]
        k = self._jalon(lado, dom)
        centro = (n * self.media[lado, i] + k * self.gmedia[lado]) / (n + k)
        var = (self.m2[lado, i] + K0_DOMINIO * dom) / (np.maximum(n - 1.0, 0.0) + K0_DOMINIO)
        return centro, var

    def _jalon(self, lado: int, dom: np.ndarray) -> np.ndarray:
        """Cuántas observaciones pesa el centro mundial frente al del lugar:
        varianza dentro / varianza entre lugares. Kp es igual en todas partes y
        se comparte; el conteo de sismos no, y manda el lugar."""
        n = self.n[lado]
        total = np.maximum(self.gn[lado], 1.0)
        entre = (n * (self.media[lado] - self.gmedia[lado]) ** 2).sum(0) / total
        activos = (n > 0).sum(0)
        entre = np.maximum(entre - dom * activos / total, dom / JALON_MAX)
        return dom / entre

    def votos(self, nodo: int, *lecturas: np.ndarray):
        """Voto por rasgo de cada lectura: > 0 se parece a víspera, < 0 a calma."""
        cv, vv = self.banda(nodo, VISPERA)
        cc, vc = self.banda(nodo, CALMA)
        base = 0.5 * np.log(vc / vv)
        return [np.clip(base + 0.5 * ((x - cc) ** 2 / vc - (x - cv) ** 2 / vv),
                        -VOTO_MAX, VOTO_MAX) for x in lecturas]


class Disciplina:
    """La voz de cada rasgo de UN bot, y su castigo.

    Un par es la misma pregunta que decide un aviso: en este lugar, ¿cuál de
    las dos fechas era la víspera? La corrección es mayor cuanto más seguro
    estaba el bot de lo equivocado.

    El examen usa la voz FIRME, la del último `cerrar()`. La que se corrige par a
    par no se examina: dentro de un enjambre ya habría visto la respuesta.
    """

    def __init__(self, k: int, paso: float, seleccionar: bool) -> None:
        self.voz = np.full(k, 1.0 / max(k, 1))
        self.paso, self.seleccionar = paso, seleccionar
        self.aciertos, self.n = np.zeros(k), np.zeros(k)      # por rasgo
        self.ok = self.total = 0.0                            # del bot
        self.cerrar()

    def cerrar(self) -> None:
        """Fin de un periodo: lo aprendido pasa a ser la voz que se examina."""
        self.firme = (np.where(self.exigibles(), self.voz, 0.0)
                      if self.seleccionar else self.voz.copy())

    def exigibles(self) -> np.ndarray:
        """Rasgos cuyo acierto supera al azar por 3 errores estándar."""
        n = np.maximum(self.n, 1.0)
        return (self.n >= 100) & (self.aciertos / n - 1.5 / np.sqrt(n) > 0.5)

    def puntaje(self, votos: np.ndarray) -> np.ndarray:
        return np.nan_to_num(votos) @ self.firme

    def corregir(self, vispera: np.ndarray, calma: np.ndarray) -> float:
        """Examina el par y después castiga o refuerza. Devuelve 1, 0 o 0.5."""
        crudo = vispera - calma
        dif = np.nan_to_num(crudo)
        margen = float(dif @ self.firme)
        acierto = 1.0 if margen > 0 else 0.0 if margen < 0 else 0.5
        self.ok += acierto
        self.total += 1.0
        hay = ~np.isnan(crudo)
        self.n += hay
        self.aciertos += np.where(hay, (dif > 0) + 0.5 * (dif == 0), 0.0)
        if self.paso:
            seguro = float(dif @ self.voz)
            error = 1.0 / (1.0 + math.exp(max(-50.0, min(50.0, seguro))))
            self.voz = np.maximum(self.voz + self.paso * error * dif, 0.0)
        return acierto

    def peso(self) -> Dict[str, float]:
        """Peso = aciertos / los que daría el azar (la regla de `castigo_azar`)."""
        p = self.ok / self.total if self.total else 0.5
        return {"acierto": p, "peso": min(1.5, max(0.3, 2.0 * p)), "pares": self.total}
