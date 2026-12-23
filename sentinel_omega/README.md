# Sentinel Omega — Plataforma de Detección de Anomalías Multi-Dominio

**Pivote estratégico (2026-10-11, GO del operador):** el proyecto pasa de
"predecir sismos vía Schumann" a **"detectar y caracterizar anomalías
naturales en cuatro dominios: espacio, tierra, atmósfera y financiero"**.

## Qué hace (verificado con medición)

| Dominio | Qué detecta | Sensores | Estado |
|---|---|---|---|
| **Espacio** | Tormentas geomagnéticas (Kp≥5), grietas de escudo (Bz≤−10), viento solar extremo, lluvia de protones | NOAA SWPC, OMNI2 (30 años), GOES X-ray | **8.439 tormentas en historia · scanner vivo · 429 firmas Kp6** |
| **Tierra** | Enjambres sísmicos, sismicidad por nodo, actividad volcánica (SO2, VEI) | USGS FDSN, NASA MSVOLSO2L4 | **2 enjambres activos ahora · 756+223 firmas de erupciones** |
| **Atmósfera** | Presión anómala, niebla, química atmosférica (CO/SO2), anticipación barométrica (pronóstico 5d, observacional) | OpenWeatherMap (4 estaciones + 6 volcanes + forecast 5d/3h) | **Vivo cada ciclo** |
| **Financiero** | Estrés de mercado (VIX, FGI, volatilidad BTC) + atención pública | Yahoo Finance, CoinGecko, Binance, Trends→Wikipedia | **Vivo cada ciclo** |

## Qué NO hace (medido, no especulado)

- **NO predice sismos M4.5+ vía Schumann**: hipótesis central medida y
  cerrada en negativo en DOS estaciones independientes (Granada 2013-2017,
  Eskdalemuir 2025) — bitácoras 2026-10-09 §2 y 2026-10-11 §1-4.
- **NO tiene modelos ONNX aprobados**: la compuerta de habilidad negó a los
  siete (AUC ~0,5 vs nulo-por-nodo 0,899 — "dicen QUÉ nodo, no CUÁNDO").
- **NO mide la frecuencia Schumann en vivo**: retirada el 2026-10-09; solo
  la ACTIVIDAD (intensidad WPC de Tomsk).

## Lo que está listo para un experimento dirigido (Opción A)

La infraestructura de medición está construida y probada:

```
hipótesis nueva → deploy/medir_schumann_precursor.py como plantilla
  → barrido de ventana (24-336 h) + semillas (11) + controles de época
  → calibración con el modelo nulo al lado
  → respuesta honesta (aunque sea negativa)
```

Candidatos con física más plausible que Schumann para precursores sísmicos:
radón, resistividad eléctrica, migración de enjambres, cambios de
velocidad Vp/Vs.

## Arquitectura (8 bots + Juez, con lo muerto documentado)

Vivos:
- `alfa1` (espacio: Bz, Kp, viento, protones) — votante
- `beta1` (cimático: espectro Kp + actividad Schumann) — votante
- `beta2` (atmosférico: presión, química, niebla) — votante
- `delta` (financiero: VIX, FGI, BTC, tendencias — contexto, techo WATCH) — votante
- `omega` (ritmo cósmico: luna, Schumann-actividad, acoplamientos) — votante
- `padre` (consenso jerárquico con corroboración por familia) — árbitro
- `alfa2` (satélites: térmico por precedente + rayos X GOES clase M/X) — votante
- `loki` (resonancia de rotación solar: tormenta Kp≥5 → tormenta recurrente 26–29 d; ganancia 3,4× medida — el fractal-bayesiano original murió por ~1e-112)

Retirados (medido, no especulado):
- `jupiter` (atención colectiva) — **fuera desde 2026-10-18**: 0 alertas en
  168 ciclos, 0 exigibles, kp redundante con alfa1; xray→alfa2, trends→delta

Muertos (medidos y documentados, no tocados):
- Frecuencia Schumann: retirada, NULL en toda la cadena
- ONNX: negados por la compuerta

## Auto-reparación (3 capas, 2026-10-11)

1. **Detección**: tests, journal, servicios, DB — timer cada 4 h
2. **Fix determinístico**: WAL grande → checkpoint; launcher caído → restart
3. **Fix vía Concilio**: codegemma escribe, verificador ejecuta (esqueleto)

Más **vigilante de rebuild**: cuando termina, verifica el log, sube
servicios, reancla timers, corre verificación — TODO sin intervención.

## Para el operador

El valor del proyecto ya no está en una predicción que no existe. Está en:
1. **La plataforma multi-dominio** — espacio + tierra + atmósfera + financiero
2. **La disciplina de medición honesta** — regla cero, modelo nulo, bitácoras
3. **El auto-diagnóstico y reparación** — un sistema que se vigila a sí mismo
4. **Las superficies operativas** (2026-10-20) — alertas individuales con
   sitio completo y **lag restándose**; plantillas cascada para el
   Concilio (P2H estado / P6H comportamiento / P12H / P24H comparativos);
   MiniApp informativa con chatbot del sistema (Concilio, vía el
   árbitro); tablero React con señales vivas con countdown y cimática
   dibujada como figura determinista

Autor: Elán Zainos Corona (Fractal Core Research)

## Estado 2026-11-13

- **Financiero:** el fetch (VIX, FGI, BTC) corre cada ciclo y
  `_persist_delta` lo escribe en `tbl_psique_financiera` desde el bloque
  2026-11-14 04:00 UTC (F-DELTA-1 + H-DBA1, reloj de 30 días hacia ~14 dic).
  El **muro** financiero está retirado desde el 2026-11-12 (el muro es de
  4 frentes, breach ≥3); la fila "Financiero: Vivo cada ciclo" de la tabla
  refiere al fetch/contexto delta, no a un quinto frente.
- **Rama viva:** `local/drift-2026-11-12`, HEAD `1a48fe3`.

## Estado 2026-12-02 — integridad de instrumentos

- **Schumann:** WPC Tomsk y `resonanceone_index` viajan en escalas separadas,
  con `fuente_timestamp` y atraso. Los eventos solo usan lecturas de sus 24 h
  previas. 487 filas sin lecturas reales y el corte anómalo 2025-11-08 están
  marcados en cuarentena, sin borrado ni cambio de sus valores.
- **GOES:** clases M/X únicamente con la banda 0.1–0.8 nm; la banda
  0.05–0.4 nm queda fuera de votos, rasgos, reportes y alertas.
- **Atención pública:** `trends_mean` solo usa Google Trends (0–100), nunca
  pageviews crudos de Wikipedia.
- **Volcánico:** OWM no se convierte en kilotones NASA ni en erupciones. La
  ausencia de SO₂ permanece `NULL` en ambos backfills.
- **Delta/ONNX:** el fósil de 16 entradas está archivado; el vector actual es
  de 18 y el modelo sigue deshabilitado/negado. Su ausencia no es un fallo.
- **Defaults:** Bz todo-NaN es `NO_SIGNAL`; Luna/LOD/SO₂ sin medir son `NULL`,
  no luna llena, rotación nominal ni baseline cero.
- **E2E en copia:** `scripts/e2e_sandbox.py` validó dos corridas consecutivas
  (`verified`) en espacio, tierra, atmósfera, finanzas, consenso, Juez,
  snapshots Concilio y NASA, sin Telegram ni escrituras en producción.
- **Archivo Schumann:** 2026-10-28 quedó recuperado como **2.08 WPC** desde el
  espectrograma público 00:00 UTC. `apply_schumann_archive.py` rellena solo
  huecos y conserva URL, timestamps y hashes independientes del JSON/PNG.
- **NASA:** 2.986 observaciones fuente = 2.982 claves + 4 duplicados; un
  duplicado exacto y tres conflictos SO₂ quedan íntegros en
  `tbl_desgasificacion_conflictos`. OWM sigue sin convertirse en kilotones.

## Scripts auxiliares del pipeline (auditados)

- `scripts/backfill_schumann_missing.py`: acumula huecos; con `--procesar` solo
  permite el corte UTC actual. Nunca escribe una lectura viva en una fecha pasada.
- `scripts/backfill_schumann_diario.py`: igual restricción temporal; conserva
  escala y procedencia de ResonanceOne.
- `scripts/dry_run_importer.py`: validación local JSON/CSV de historia, sin red
  ni escritura en BD. Requiere hash, URL y timestamp de la fuente.
- `scripts/cuarentena_schumann.py`: dry-run por defecto; `--apply --db ...`
  migra forward-only y marca cuarentena sin borrar filas. Verificado en copia
  antes de aplicarse a producción.
