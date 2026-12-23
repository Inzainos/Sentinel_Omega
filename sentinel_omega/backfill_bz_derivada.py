"""OBSOLETO desde el 2026-12-22 (normalización del clima espacial).

Recalculaba `bz_derivada` sobre `tbl_clima_espacial_raw` con
`diff().fillna(0.0)`, que FABRICABA una derivada 0 tras cada hueco de Bz.
Hoy la derivada es un cálculo con su propia tabla (`calc_clima_bz_derivada`,
la escribe el ciclo vivo y el backcast de OMNI2) y la historia está congelada
en `fact_clima_legado` (decisión del Capitán, opción A). Este script ya no
escribe nada: correrlo solo explica por qué.
"""
import sys

if __name__ == "__main__":
    print(__doc__)
    sys.exit(2)
