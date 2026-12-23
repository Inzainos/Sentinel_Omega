# Archivo — copias viejas de `staging/snt_delta/` (H18, 2026-12-09)

Copias pre-mudanza del pipeline enriquecido, anteriores a la mudanza a
`sentinel_omega/core/delta_enriched/`. Archivadas, no borradas (regla de
limpieza 2026-11-21: nada se elimina sin respaldo verificado). No es código
vivo: nada las importa (verificado por grep en el repo el 2026-12-09).

| Archivo | Bytes | md5 |
|---|---|---|
| `delta_composite.py` | 17,325 | `6007d9cf8d95a7dd88ccc724cb4afe4b` |
| `delta_cross.py` | 12,248 | `893f98760650ec2046c1029189d83379` |
| `delta_fetchers.py` | 16,160 | `1ae99ffd58166cbcee1d87712497676c` |

## Por qué son viejas (medido, no supuesto)

- `delta_cross.py`: 0 menciones de `_agrega_composite` / renormalización
  (el vivo tiene 7) — anterior al fix H20 (2026-11-26) que renormaliza el
  composite sobre componentes finitos.
- `delta_fetchers.py`: 828 líneas de diff contra el vivo; sin
  `timeframe = "today 3-m"` (el vivo lo usa desde el fix H20).
- `delta_composite.py`: 128 líneas de diff contra el vivo.
- El `__init__.py` de `core/delta_enriched/` documenta la mudanza:
  "Encapsula la correlación cruzada ... que vivía en staging/snt_delta/".

## Referencias restantes a `snt_delta` (históricas, no imports)

- `sentinel_omega/core/delta_enriched/__init__.py:5` (docstring de la mudanza).
- `sentinel_omega/infrastructure/pipeline/data_pipeline.py:687`
  (comentario "Usa delta_enriched (ex staging/snt_delta)").

Ninguna de las dos es un import ni una lectura de estos archivos.
