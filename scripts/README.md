# scripts/ — utilidades manuales (fuera de la suite de tests)

Probes manuales de conectividad/latencia contra **fuentes de datos reales** y
canales de salida. **No son tests unitarios**: golpean la red / servicios y por
eso viven fuera de `sentinel_omega/tests/` (que es `testpaths` de pytest) y usan
prefijo `probe_` para que pytest no los recoja.

> Regla del repo: cero datos sintéticos en producción. Estos probes solo
> **leen** de las fuentes reales para verificar que responden; no escriben en la
> DB. Ejecuta siempre desde la raíz del workspace para que `sentinel_omega` sea
> importable.

## smoke_fetch/ — fuentes de ingesta

Cada probe llama al fetcher real e imprime latencia + resultado:

| Script | Fuente / función |
|--------|------------------|
| `probe_kp_index.py`      | `fetch_kp_index` (NOAA SWPC Kp) |
| `probe_earthquakes.py`   | `fetch_earthquakes` (USGS FDSN) |
| `probe_schumann.py`      | `fetch_schumann_resonance` (Tomsk) |
| `probe_lod.py`           | `fetch_lod_series` (IERS LOD) |
| `probe_lunar_phase.py`   | `compute_lunar_phase_series` (efemérides) |
| `probe_beta1_pipeline.py`| `GeodynamicPipeline.fetch_beta1_data` (integración) |
| `probe_neo_hazard.py`    | `fetch_neo_hazard_summary` (NASA NEO) |

```bash
# desde /home/deamon/workspaces con el venv activo
python scripts/smoke_fetch/probe_kp_index.py
```

## Recuperación histórica Schumann — solo inspección

`dry_run_importer.py` valida un archivo histórico JSON/CSV y emite el lote
normalizado en JSON. **Siempre es dry-run**: no abre la base de datos, no descarga
la URL y no acepta una opción para persistir. Esto impide usar el valor vivo de
Tomsk/ResonanceOne para rellenar una fecha pasada.

Cada fila exige `fecha`, `actividad` y `escala`; admite `actividad_raw`, `calidad`
y `confianza`. La escala se conserva sin calibración para no mezclar WPC Tomsk con
`resonanceone_index`. Los campos desconocidos, fechas duplicadas, datos faltantes,
hash incorrecto y timestamps sin zona horaria abortan la importación.

```bash
HASH=$(sha256sum /ruta/schumann_2026-10-28.json | cut -d' ' -f1)
.venv/bin/python scripts/dry_run_importer.py \
  --archivo /ruta/schumann_2026-10-28.json \
  --sha256 "$HASH" \
  --url https://schumannresonance.today/archive/2026-10-28 \
  --fuente-timestamp 2026-10-29T00:00:00Z \
  --fecha 2026-10-28
```

La salida incluye `fuente="archive"`, hash real, URL, timestamp UTC y
`escrituras_bd=0`. Un archivo real y verificable para 2026-10-28 todavía debe
aportarse; el fixture usado en las pruebas no es evidencia histórica.

## Backfill y cuarentena Schumann

`backfill_schumann_missing.py --procesar` y `backfill_schumann_diario.py` solo
usan Tomsk/ResonanceOne para el **día UTC actual**. Las fechas pasadas no abren
la fuente viva; deben aportarse como archivo al importador anterior. ResonanceOne
conserva `resonanceone_index` (0–100), nunca se multiplica por 0.07 para fingir
WPC. Cada corte nuevo guarda `escala`, `fuente_timestamp` y `atraso_segundos`.

`cuarentena_schumann.py` abre en solo lectura por defecto:

```bash
.venv/bin/python scripts/cuarentena_schumann.py --dry-run
.venv/bin/python scripts/cuarentena_schumann.py --apply --db /ruta/copia.db
```

Marca `n_lecturas=0` en eventos y la fila 2025-11-08 escrita con fuente viva en
2026. También etiqueta las escalas legacy. Es idempotente y no borra ni cambia
las mediciones. El 2026-12-02 se verificó primero en copia y después en
producción: **487 eventos + 1 corte diario**, segunda corrida 0 cambios,
`PRAGMA integrity_check=ok`.

## Certificación E2E en sandbox

`e2e_sandbox.py` copia código y DB con SQLite Online Backup, redirige estado,
bloquea escrituras/SQLite de producción y atrapa Telegram. Usa fuentes reales y
reporta `verified`, `degraded` o `failed`; nunca interpreta `NEUTRAL` como prueba
de cobertura. Conserva el sandbox para auditoría y permite reutilizarlo.

```bash
.venv/bin/python scripts/e2e_sandbox.py \
  --work-dir /tmp/opencode/sentinel-e2e --with-nasa
```

Exit 0 = todos los dominios verificados; 2 = degradación externa; 1 = fallo.
Cada corrida guarda log y un JSON nuevo en `state/`.

## Aplicación de archivo Schumann validado

`apply_schumann_archive.py` usa los mismos argumentos del inspector. Por defecto
abre la BD en solo lectura; `--apply` exige que la fecha sea un hueco
`sin_dato_historico`/`tomsk_fallido`, vuelve a comprobar el estado dentro de la
transacción y rechaza cualquier medición existente o cuarentenada. Conserva
`archivo_sha256` (JSON/CSV) y `evidencia_sha256` (imagen original).

El 2026-10-28 se importó desde el espectrograma 00:00 UTC como 2.08 WPC, primero
en copia y luego en producción; segunda importación rechazada e integridad OK.

## NASA MSVOLSO2L4 — duplicados

`run_backfill_secundario` deduplica por `(timestamp_blk,id_nodo,volcan)`. Un
duplicado exacto se inserta una vez; valores SO₂ distintos se conservan todos en
`tbl_desgasificacion_conflictos.observaciones_json` con motivo explícito, sin
sobrescribir la primera medición principal. La fuente 2026-11-13 tiene 2.986
observaciones: 2.982 claves, 1 duplicado exacto y 3 conflictos. La operación fue
verificada dos veces en copia antes de aplicarse en producción.

## smoke_telegram/ — canal Telegram

| Script | Qué verifica |
|--------|--------------|
| `probe_telegram_dryrun.py` | `send_heartbeat` / `send_alert` en modo dry-run (sin token, no llama a la API) |

```bash
python scripts/smoke_telegram/probe_telegram_dryrun.py
```

---

*Origen: estos archivos estaban sueltos en la raíz del repo como `test_fetch*.py`
/ `test_telegram.py`. Se reubicaron y renombraron el 2026-09-14. Los scripts
de un solo uso y rotos (`add_test.py`, `fix_pipeline.py`, `fix_test.py`,
`debug_test.py`, `test_runner*.py`) se eliminaron por estar superados por la
suite real en `sentinel_omega/tests/`.*
