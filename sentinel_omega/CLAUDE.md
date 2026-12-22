# Sentinel Omega

**Plataforma de Detección de Anomalías Multi-Dominio** (pivote estratégico, 2026-10-11).
Author: Elan Zainos Corona (Fractal Core Research)

> **Estado 2026-12-13 (leer antes de auditar):** paquetes Delta 1–6 cerrados
> en cadena el 2026-12-09 (H11 desplegado después, el 2026-12-14 —README—; H12 NO-GO / GO
> CONDICIONAL; compuerta H10 negando, AUC 0.4630, ONNX de Delta apagado —
> su REGLA sigue votando: WATCH en 71 de 71 rondas vivas a 30 días, medido
> 2026-12-22); ingesta
> sísmica recuperada el 2026-12-10 (timer de mantenimiento 00:45 diario);
> fix H-FETCH D1–D6 desplegado el 2026-12-11 10:13 CST (dato faltante = NULL;
> hallazgo grave D-FIX-AUD-1 corregido: el artefacto de migración original
> recreaba la tabla con 3 columnas, la viva tiene 8 — no usar el artefacto
> anterior); vigilancia de 24 h firmada cumplida el 2026-12-13 (0 filas con
> la firma); reinicios del servicio por diseño (guarda CYCLE TIMEOUT 420 s).
> Detalle completo: `CHANGELOG.md` de la raíz, entrada 2026-12-13, y
> `AGENTS.md` de la raíz, sección "Estado medido 2026-12-13".

## ⛔ REGLA #0 — nunca asumas, siempre revisa

No des nada por hecho ni por "conectado" sin verificarlo contra el código y,
cuando aplique, **corriendo el flujo de punta a punta** — que pasen los tests
unitarios NO prueba que el pipeline completo quede conectado. Antes de decir
"ya está": ¿la tabla se pobló?, ¿el reporte lee la sección?, ¿el script corre
sin error real? Si no lo verificaste, no lo afirmes; di qué falta comprobar.
Esta regla manda sobre todo lo demás.

## What this project does (verificado con medición)

**Detecta y caracteriza anomalías naturales en cuatro dominios:**

| Dominio | Qué detecta | Señal | Estado |
|---|---|---|---|
| **Espacio** | Tormentas geomagnéticas, grietas de escudo, viento solar | Kp, Bz, GOES | 8.439 tormentas en 30 años · scanner vivo |
| **Tierra** | Enjambres sísmicos, actividad volcánica | USGS, SO2 | 503.227 eventos (`tbl_eventos_sismicos_fuente`) · 1.011 firmas de erupciones (medido 2026-12-22) |
| **Atmósfera** | Presión anómala, química, niebla | OWM (4 estaciones + 6 volcanes, campos NULL honestos + pronóstico 5d/3h observacional) | Vivo cada ciclo |
| **Financiero** | Estrés de mercado (contexto, no predicción) | VIX, FGI, BTC, atención pública (solo Google Trends en el rasgo, `fact_atencion_trends`; Wikipedia en `fact_atencion_wiki`, NO entra a `trends_mean`; las une por día `view_atencion_diaria`) | Vivo, techo WATCH |

**Lo que NO hace** (medido, no especulado):
- NO predice sismos M4.5+ vía Schumann (cerrado en negativo en dos estaciones)
- NO tiene modelos ONNX aprobados (la compuerta negó a los 7)
- NO mide la frecuencia Schumann en vivo (retirada 2026-10-09)

**Lo que está listo para experimentos dirigidos:**
`docs/EXPERIMENTO_DIRIGIDO.md` — plantilla con 4 reglas, 5 candidatos, paso a paso.

## Architecture — 8 Agents (SNT 5 + Omega + Loki + Padre), Single System

```
Orchestrator → GeodynamicLayerRunner → 8 Agents (SNT×5 + Omega + Loki) → Padre Consensus
│
├── Alfa-1 (Geodynamic: Bz, solar wind, seismic) — 30yr training
│       ↑ validates
├── Alfa-2 (Satélite: térmico por PRECEDENTE de zona + rayos X GOES M→WATCH/X→ALERT)
│         — acumula en vivo (2026-07→), sin backcast; xray era de jupiter (2026-10-18)
│
├── Beta-1 (The Artist — Cymatic Figure) — 30yr training  ← HEARTBEAT
│       ↑ validates
├── Beta-2 (The Analyst — réplica histórica + gas/presión OWM con NULLs
│           honestos + forecast 5d/3h observacional, sin regla aún) — 14yr training
│
├── Delta  (Fin stress — WATCH moderado si combined>0.35, fuerte si combined≥0.6; NUNCA ALERT; atención pública
│           trends_mean: solo fuente='trends'; las filas 'wiki' se guardan pero no
│           entran al rasgo, escalas no comparables — medido 2026-12-22) — 10yr training
│
├── Loki  (Resonancia de rotación solar: tormenta Kp≥5 hace 26–29 d,
│           ganancia 3,4× medida; el Gauss-Jordan→φ murió por ~1e-112)
├── Omega  (Memoria/correlación: ritmo cósmico — luna, Schumann, envolvente
│           solar, acoplamiento Schumann↔mercado) — 30yr, ejecuta en cada ciclo
│
└── Padre  (Hierarchical cross-family validator)
        ├── TITAN V32 Fantasma Risk Index
        ├── Precursor Scanner (15 types)
        └── Muro de los 4 Frentes
```

**Hierarchy**: #2 agents → report to #1 → Padre cross-validates across families.
**Schumann era «el latido» — y la hipótesis está MEDIDA Y CERRADA en negativo
(2026-10-09/11)**: con la frecuencia calibrada de Sierra Nevada (UGR, 4 años)
y la réplica en Eskdalemuir (BGS, 2025), NO hay señal precursora de Schumann
para M4.5+ — ni en nivel ni en forma, 24-336 h; los efectos aparentes eran
fuga estacional de la distribución de tormentas (bitácoras 10-09 §2, 10-11
§1-4). En VIVO la frecuencia NO se mide (retirada el 2026-10-09: la «fórmula»
7,83+act×0,02 era un derivado); lo único medido es la ACTIVIDAD (intensidad
WPC de Tomsk).

**Families**:
- `space_weather`: Alfa-1, Alfa-2
- `schumann_cymatics`: Beta-1, Beta-2
- `financial_sentiment`: Delta
- `cosmic_correlation`: Omega
- `unified_field`: Loki

En el cómputo, 3 familias SNT (`space_weather`, `schumann_cymatics`, `financial_sentiment`); omega y loki son 2 familias de referencia (`cosmic_correlation`, `unified_field`), fuera del conteo familiar pero con efecto en techo y confianza (B-13, MEDIDO: pop omega/loki antes de `_cross_family_check`, `padre/agent.py:248-252`; `active_families` máx 3).

**Consensus requires**: >= 2 families active + >= 2 alerts + corroboration
de la familia schumann_cymatics > 0.3 (beta1 O beta2 activos; renombrada el
2026-10-10 — la vieja «correlación Schumann» exigía beta1 específicamente
sin leer un dato de Schumann, y con su ruta viva al 0,02 % el sistema dio
0 ALERTs en 4.566 ciclos)

## H06 — saturación de las opciones A/B/C (2026-11-26, estudio M4 PASA)

**Pregunta (Elán, 2026-11-26 13:55):** medir A, B y C y encontrar cuál se
satura; la opción sale de la medición. **Veredicto: NINGUNA discrimina
ciclos hoy** — A satura por nivel (SAT-A1 = 100%, 6,028/6,028, media |Δ| =
0.4051); B es un interruptor de régimen (anomalía ~0.008 viejo → ~0.96
nuevo; τ* no identificable); C-i = 0 por construcción; C-ii dispara al
revés (100% en el régimen actual, ~1.4–1.7% en 23 días). El composite y el
miedo de Delta se mueven al revés (Spearman −0.7200); el composite alto ⟺
NEUTRAL, no WATCH (AUC 0.406 invertida). **El separador real es el segundo
WATCH:** con Delta en WATCH, consenso WATCH ⟺ exactamente 1 otro WATCH de
otro bot (372/372); segundo votante: beta2 (389/391, 99.5%). **Dirección
(Elán, 2026-11-28): la opción NO se elige — sale de la medición; el widget
A/B/C quedó anulado.** La sutura NO se construye todavía (el patrón cambió
con el código nuevo). Estudio completo: `docs/ESTUDIO_SATURA_H06_2026-11-26.md`
(280 l. / md5 `dfbd0561…`); entrada en el CHANGELOG 2026-11-30.

## Key formulas

- **Fantasma**: `(abs(bz)^2) + (viento*0.02) + (sch_wpc*1.5)` + pressure/Kp/LOD modifiers.
  Los modificadores de presión/Kp se **saltan con None** (2026-10-19): sin
  dato de OWM o sin serie de Kp, `components` lleva NULL y el reporte dice
  «sin dato» — antes un default benigno (1013 hPa / Kp 0) persistía calma
  falsa en `TBL_PRECURSORES_COSMICOS` (regla 7/8). El valor del índice no
  cambia; la honestidad sí.
- **Risk levels** (escala del motor, `risk_calculator.RISK_THRESHOLDS`, percentiles 50/90/98
  del propio Fantasma): LOW (<11.5), MODERATE (11.5-28.6), HIGH (28.6-77.7), CRITICAL (>=77.7).
  Este archivo, el texto de Principal y el FAQ del tablero (`ask_faq.py`) decían la escala
  V32 (5/15/30) cuando el motor ya clasificaba con esta; corregido el 2026-12-22. El texto
  de Telegram usa aparte cortes de legibilidad 6/3 (`consenso_vigilante._nivel_from_fantasma`).
- **Asymmetric loss**: Miss penalty = 10x, False alarm = 1x
- **Beta-1 (honesto)**: FFT PLANO del Kp (`kp_spectral_features`) — su única
  ruta de decisión viva (0,02 % de las ventanas históricas, medido el
  2026-10-09 con `deploy/medir_reglas_beta1.py`). Las rutas de Schumann
  (>15 % / >30 % / comp_vib>0,5) están MUERTAS con la escala real de
  actividad (máx 8,3 %; la compuerta aritmética es inalcanzable) — los
  umbrales se calibraron contra la escala fabricada que se retiró. El viejo
  "filtro armónico"/coherencia era numerología y se eliminó.
- **Molchan**: ganancia = hit_rate ÷ tasa base (modelo nulo alertar-siempre,
  `core/precursor/baseline.py`). Ganancia ≤ 1 = sin habilidad real.
- **Sismos chicos (2026-12-16)**: la base tiene M2.5+ completo desde 2013 y
  M4.5+ desde 1994. Siempre por separado: `sismo_count` = M≥4.5,
  `chicos_count` = 2.5-4.5, y beta1 los ve en 20 rasgos de ritmo
  (`core/sismicidad.rasgos_por_tamano`). Antes de 2014 los `chicos_*` van
  ausentes: no hubo calma, no hubo catálogo. Todo lector de sismos filtra con
  `sismicidad.filtro_validos` (repetidos entre redes, avisos `pt`/`at`, voladuras).
- **Pisos** (tres cortes, fijados por `tests/test_cortes_firma.py`): el sistema
  MIDE desde M2.5 (M4.5 antes de 2013; `MIN_MAGNITUD_OBSERVAR`); la FIRMA
  exigible es desde M5.5 (`MIN_MAGNITUD_FIRMA`, Molchan gain > 1); los AVISOS
  por clase sísmica (cimática y señal viva, `entrenamiento.dispara_alerta`)
  salen desde **M6** (`MIN_MAGNITUD_ALERTA = 6.0`). Este archivo decía «alerta
  desde M5.5» y el código siempre ha usado M6 (desde el 2026-10-05; corregido
  en la auditoría del 2026-12-22). Solo el Padre avisa.
- **Vara de asertividad**: SOLO la vista `viva_real` (fase='viva', append-only);
  verdad POR FILA — ventana propia de 72h + nodos de la propia predicción.


## Dashboard (principal: Dash en 8128; también React Vite 5173 + FastAPI 8787)

> El tablero principal es el **Dash** (`infrastructure/dashboard/dash/`, puerto
> 8128, con login). La SPA React y el Streamlit (8510) siguen vivos; la lista
> de «Dashboard tabs» de más abajo es la del Streamlit viejo. Medido contra
> los servicios el 2026-12-22.

- Dev: Vite 6.4.6 (antes 5.4.21, vulnerable; decía «6.4.3» sin serlo — corregido el
  2026-12-22), proxy `/api`→8787. Build: 1,092 módulos → `dist/`. El muro de Principal
  sale de `/api/muro` vía `lib/muro.ts`, no de `/api/ciclos` (no traen los frentes).
- **La SPA muestra la vara canónica** (`vara_*` de `/api/bots`, 2026-12-22), no
  `asertividad_viva_individual/_global` (contadores de TBL_PESOS_BOTS sin falsas alarmas).
  Compilar: `npm ci --legacy-peer-deps && npm run build`. `spa_server.py` (5173, solo
  127.0.0.1 por la Decisión 10) sirve `dist/` y reenvía `/api/*` a 127.0.0.1:8787: la SPA
  pide `/api` relativo y hasta el 2026-12-22 recibía el `index.html` (no mostraba datos).
- API: `infrastructure/dashboard/api.py` + 13 compat aliases sin `/api`
  (`/health`, `/kpis`, `/telemetry/*`, `/consenso/*`, `/analysis/*`, `/agents/*`,
  `/system/*`). CORS para **8128** (Dash principal), 5173/5174/4173 (React legacy).
- **`/api/estado-vivo`** (2026-10-20): sirve el JSON unificado del launcher
  (`estado/miniapp_estado.json`, ≤5 min) — señales vivas con countdown,
  auditoría con ganancia, serie, cimática, sismos; `edad_s` explícito.
  El Principal lo usa para el panel «Señales vivas · lag restándose»
  (`SeñalesVivas.tsx`, tick client-side) y la cimática se dibuja como
  FIGURA determinista (`CimaticaFigura.tsx`, clave → SVG tipo Chladni).
- **Diseño y contratos de dato: `infrastructure/dashboard/README.md`.** Léelo
  antes de tocar un tab: tiene el sistema de color (saturado = riesgo, y nada
  más), las superficies por pestaña y los pozos conocidos.

### El padre y su memoria (2026-10-09)

El padre es quien ve y quien avisa, y hasta el 8-oct tenía **29.148 firmas**
---el 72 % de toda la memoria--- con **CERO exigibles**. Tres hechos medidos que
hay que tener antes de tocar nada suyo:

1. **El criterio de `exigible` ya es RELATIVO.** Era `pe - pc >= 0,05`, una
   diferencia ABSOLUTA, y con un `pe` de 0,0040 el padre no podía pasarla ni
   siendo perfecto. Ahora decide el lift `(pe+1/n)/(pc+1/n) >= 2,0` más un
   suelo de 20 aciertos (`mantenimiento.DISC_LIFT_MINIMO`). Padre 0 → **895**;
   alfa1 131 → 0, que es correcto: su lift es 1,09× y su AUC 0,490.
2. **`BOT_FEATURES["padre"] = None` a propósito**, aunque cueste. Su firma lleva
   el vector completo (42 claves) y `similitud` es un PROMEDIO: 42 dimensiones
   no bajan la similitud, encogen la varianza, y casi nada cruza el 0,80 fijo.
   Con 21 dims su lift sería 5,26× en vez de 1,77×.
3. **Y no se le dio una lista porque ese 5,26× es Omori.** Los rasgos que
   encabezan el ranking son `sismo_*_win` ---la sismicidad previa del propio
   nodo, 30-75× más en una ventana de evento--- y quitándolos el lift cae a
   **1,04×**. Darle una lista cocería un mapa de peligrosidad con cara de
   precursor. Detalle y comandos: bitácora del 8-oct §11.

### Reglas de dato del tablero (v3, 2026-09-28)

Cuatro trampas verificadas contra la DB de producción. Las cuatro son la misma
familia: un default benigno haciendo pasar «no hay dato» por un número.

1. **`tbl_locf_cache.updated_at` es REAL (epoch), no TEXT.** Un `strptime`
   directo lanza `TypeError`; con un `except: pass` alrededor se tragaba **5 de
   6 fuentes** y el strip de salud mostraba dos chips como si fueran todas.
   Usar el helper `_edad_horas`, que acepta epoch y texto.
2. **Frescura ≠ validez.** Tomsk reescribe el mismo valor cada hora (25 filas,
   1 valor distinto): por antigüedad parece `LIVE`. El estado `CONGELADO`
   existe para eso. Al añadir una fuente con serie, comprobar variación, no
   sólo `MAX(timestamp)`.
3. **`viva_real` NO filtra `en_vivo`.** La vista es sólo `fase='viva'`, así que
   arrastra los 603 veredictos duplicados del 27-sep. Toda métrica de
   asertividad necesita además `COALESCE(en_vivo,1)=1`.
4. **`aciertos_total` de `/api/bots` es suma POR BOT** (138.068: cada ventana
   contada una vez por cada bot que opinó). No es comparable con los conteos de
   `viva_real` (21.400/1.651/313). Para proporciones usar `veredictos_sistema`.

5. **Un número puede cambiar de SIGNIFICADO sin cambiar de nombre.** El
   2026-10-08 `tbl_lag_anticipacion` pasó de promediar todas las firmas con lag
   a promediar solo las específicas (`SISMO_M4`: 8,8 d con n=1.402 → 8,4 d con
   n=448) y las **cuatro** superficies que lo pintan siguieron igual. Al tocar
   el significado de un agregado, busca sus consumidores: `grep` del nombre de
   la tabla en `infrastructure/dashboard/`, `deploy/` y `pipeline/`.
6. **El universo de un porcentaje es el que CONSUME el número.** El reparto del
   nulo del lag salía 13 % dividiendo entre todas las filas con un valor de lag
   y 32 % dividiendo entre las exigibles --- y el aviso solo empareja
   exigibles (`match_estado_actual` itera `consolidadas()`). Las 1.442 firmas
   con lag rancio fuera de ese universo van nombradas aparte, no en el
   denominador.

La **asertividad nunca se muestra sola**: cuenta como acierto cada silencio en
calma y excluye los falsos positivos del denominador. Va siempre junto a
`ganancia_real` (Molchan). Medido el 2026-10-08 sobre `viva_real`: **ganancia
1,17× con asertividad 35,3 % contra 97,1 % de un bot que nunca alarma** --- el
sistema alarmó en 203 de 306 ventanas, así que su asertividad quedó POR DEBAJO
del silencio. Enseñar una sin la otra miente en los dos sentidos. El tablero
debe hacer esa contradicción imposible de ignorar.

### Superficies nuevas del tablero (2026-10-08)

- **`/api/modelos` + panel «Compuerta de habilidad» en MODELOS.** Los ocho ONNX
  con su AUC y su ganancia sobre el modelo nulo POR NODO. Tres estados, y
  `medido: false` se pinta distinto de aprobado y de negado (regla de diseño 3).
  Estado real tras el primer reentrenamiento con compuerta (8-oct-2026):
  **aprueban ninguno, niega los siete**; el caso de `beta1` es el que hay
  que entender --- AUC 0,800 negado porque la tasa base del nodo sola da
  0,899, así que el modelo dice QUÉ nodo y no CUÁNDO.
  **Las cifras son de la corrida del 8-oct** (repo CHANGELOG `2026-10-08`,
  «El modelo nulo, en todas las capas»): el reentrenamiento del 7-nov midió
  otras (beta1 AUC 0,758 / nulo 0,867 — repo CHANGELOG `2026-11-07`, tabla
  de re-entrenamiento) y el del 22-nov otras (beta1 AUC 0,758 / nulo 0,869
  — `models_meta.json`, `retrained_at 2026-11-22T09:06:03Z`). Son corridas
  distintas, no un error: cada reentrenamiento mide sobre ventanas nuevas
  y el nulo por nodo se mueve con los datos.
- **El nulo del lag en PADRE+JUEZ y PREDICCIONES.** Cuatro KPI (anticipan /
  solo persisten / sin nulo medido / medidas sin lag) puestos ANTES de la tabla
  de horas, porque deciden si esas horas significan algo.

- Troubleshooting: `ERR_CONNECTION_REFUSED` en 5173 = host 127.0.0.1 en WSL; fix
  host 0.0.0.0. DB desconectada falso = health sin wrapper `db.connected`; fix
  `health_alias`. Launcher `UnboundLocalError FormattedMessage` = import mal
  scope; fix `_FM2`. **Radix Tabs ignora `.click()` sintético** (escucha pointer
  events): para automatizar hay que despachar `Input.dispatchMouseEvent` por
  CDP, o parecerá que todas las pestañas muestran el mismo contenido.

## Running tests

```bash
# From the repo root (/home/deamon/Sentinel_Omega), with THE venv the service
# uses (`/home/deamon/Sentinel_Omega/.venv`; el `.venv` huérfano sin
# eodag/pytrends quedó borrado el 2026-11-06):
cd /home/deamon/Sentinel_Omega && .venv/bin/python -m pytest sentinel_omega/tests/ -q
# CONTEO REAL 2026-12-22 (noche): 2,232 pruebas; en copia congelada solo fallan las 2
# de alfa2 en test_pipeline.py (piden la base real). Historia del conteo:
# reemplazado 2026-11-13 por el resultado medido de la suite
# completa (ver `estado/BITACORA_2026-11-13.md`): antes decía "1.309 tests, 2
# red on purpose" desde el 2026-10-08 sin verificación; el archivo de alfa1 hoy
# da 1 passed / 3 skipped, no 2 rojos.

# Single test file:
python -m pytest sentinel_omega/tests/test_precursor.py -v
```

**Important**: Always run from `/home/deamon/Sentinel_Omega`, not from inside `sentinel_omega/`.

## Launcher / Shutdown / Reboot

```bash
# Launch orchestrator (continuous cycle mode)
python sentinel_omega/launcher.py

# Launch with dashboard + dry run (no Telegram)
python sentinel_omega/launcher.py --dashboard --dry-run

# Single cycle and exit
python sentinel_omega/launcher.py --once

# Historical backcast (one-time, 1994-2025)
python sentinel_omega/launcher.py --backcast

# Entrenamiento completo (sesgo PRE → Fase 1 + 1b → Fase 2 → lags →
# correlaciones → cimática histórica → sesgo POST)
python sentinel_omega/launcher.py --entrenar

# Preentrenamiento (definición del Capitán, 2026-12-07): Fase 1
# reconocimiento sin castigo. El segundo es el entrenamiento
# (Fase 2, disciplina con castigo, en adelante). Antes de esta
# definición el término no existía en el vocabulario del repo (H-CL-02).

# Disciplina de trasfondo (menores M3.3-4.49) y barrido diario
python sentinel_omega/launcher.py --disciplina
python sentinel_omega/launcher.py --barrido
# NOTA: los flags de tarea corren la tarea y SALEN (no entran al ciclo)

# Pasada del Juez (real vs predicción, ritmo auto-impuesto 4h)
python deploy/verificacion_juez.py

# Reportes periódicos con gráficas + despacho de correo
python deploy/reporte_periodico.py --comparativo   # (o --semanal / --mensual)
python deploy/enviar_correos.py

# Graceful shutdown (SIGTERM)
python sentinel_omega/shutdown.py

# Force shutdown (SIGKILL after 30s timeout)
python sentinel_omega/shutdown.py --force

# Reboot (stop + relaunch)
python sentinel_omega/reboot.py
python sentinel_omega/reboot.py --dashboard --dry-run
```

PID file: `data/sentinel_omega.pid`
Log file: `data/sentinel_omega.log`

## Rebuild Completo

Ejecuta reconstrucción de punta a punta: limpia memoria aprendida, aplica `init_database` (migración forward-only + índices + vistas), entrena Fase 1+1b+Fase 2, disciplina, VACUUM y genera reportes.

```bash
# Background run (recomendado)
nohup python deploy/rebuild_completo.py > estado/rebuild.log 2>&1 &

# Ver progreso en vivo
tail -f estado/rebuild.log
```

El script:
1. Para launcher (graceful SIGTERM)
2. Vacía: TBL_FIRMAS, pesos, correlaciones, orden, sesgo, lags, cimática (conserva backcast + Juez viva)
3. `init_database`: migración forward-only + índices + vistas
4. ANALYZE + PRAGMA optimize
5. Entrenamiento: Fase 1 (sísmico) + Fase 1b (volcánico+solar+financiero) + Fase 2 (disciplina) + lags + correlaciones
   Después: bandas por lugar, y los hijos y el Padre (ONNX en sombra) aprenden de sus
   errores, de los 30 años y de las rondas vivas (`deploy/aprendizaje_semanal.sh`;
   el timer `sentinel-omega-aprendizaje` lo repite cada domingo a las 05:00)
6. Disciplina de trasfondo + barrido diario (todos los cruces)
7. VACUUM + ANALYZE final
8. Reportes: generar_reporte.py + reporte_ejecutivo.py

Reporte final: `estado/REPORTE_REBUILD.md` (pesos, sesgo pre/post, firmas, rutas, tamaño DB).

## Running the dashboard

```bash
streamlit run sentinel_omega/infrastructure/dashboard/app.py
```

## Project structure

```
sentinel_omega/
├── orchestrator.py              # Master orchestrator — single runner cycle
├── config/sentinel_config.py    # Central config (secrets via os.environ)
├── core/
│   ├── shared/
│   │   ├── agent_base.py        # BaseAgent, PadreAgent, SignalType, ConsensusResult
│   │   ├── data_pipeline.py     # Pipeline base class
│   │   └── geometria_uvg.py     # Static UVG-125 Becker-Hagens matrix in RAM
│   ├── precursor/
│   │   ├── risk_calculator.py   # TITAN V32 fantasma formula
│   │   ├── scanner.py           # 15-type precursor scanner
│   │   ├── muro_cinco_eventos.py # 4-front cross-correlation engine (antes 5-wall; el 5.º muro se retiró el 2026-11-12)
│   │   ├── precursor_types.py   # Type registry + detection functions
│   │   └── assertivity.py       # V46 prediction tracking
│   ├── firmas/                  # Signature engine: per-bot pattern memory
│   │   └── signature_engine.py  # Extract/promote/match firmas (nueva→consolidada)
│   ├── juez/                    # Cold auditor, SEPARATE from Padre
│   │   └── juez.py              # ACIERTO/FALLO/FALSO_POSITIVO, recidivism severity
│   └── snt_engine/              # SNT math framework (satellization, friction, ASI, N-Body)
├── layers/
│   └── geodynamic/              # 7 emitters + Padre arbiter: alfa1, alfa2, beta1, beta2, delta, omega, loki
├── infrastructure/
│   ├── api/                     # NOAA, USGS, Schumann, ESA, OWM, Crypto, Bolsa, Telegram
│   ├── pipeline/                # GeodynamicPipeline + runners + backcast + entrenamiento + mantenimiento + reportes
│   ├── database/                # SQLite schema, repository, 125-node seed
│   └── dashboard/               # Dash principal (8128) + API FastAPI (8787) + SPA React (5173) + Streamlit viejo (8510)
├── data/                        # SQLite databases
└── tests/                       # ~105 archivos de test (conteo real de la
                                 # suite completa medido el 2026-11-13 — ver
                                 # bitácora de ese día; las cifras viejas
                                 # "1.309 / 2 rojos" eran de 2026-10-08)
```

### Pipeline scripts (operational map)

- Core runtime:
  - `launcher.py` → `_build_live_features(runner, conn)` — **el vector que el
    modelo recibe en vivo**. Regla que gobierna este archivo: cada rasgo se
    calcula de la MISMA fuente y con la MISMA ventana que lo calcula la firma
    (`signature_engine.extraer_features_ventana`), o el modelo responde a una
    magnitud que no es la que aprendió. Desde el 2026-12-16 la LLAMA, en
    el nodo con más sismos grandes; `_rasgos_del_feed` (lo que sigue) es solo
    el respaldo, con aviso, y `bz_reciente` existe solo para la regla de
    tormenta de omega. Tres casos ya medidos y arreglados:
    los conteos sísmicos (globales y topados a 500 → del nodo, 336 h/72 h),
    `proton_max` (nunca llegaba) y el Kp. El del Kp es el ejemplo a recordar:
    `planetary_k_index_1m.json` es de **1 minuto** y trae ~6 h, así que
    `kp[-24:]` eran **24 minutos** con el nombre `kp_max_72h`, y los tres rasgos
    de Kp salían de 6 h donde el entrenamiento usa 336 h y 72 h. Ahora salen de
    `tbl_clima_espacial_raw`. Sin fuente el rasgo se OMITE: `vector_para` pone
    0,0, y ese 0,0 es «no lo sé» --- nunca se rellena.
  - `core/onnx_mixin.py` — `inferencia_de` **se niega a usar un modelo cuya
    entrada no coincida con `BOT_DIMS[bot]`** y manda la rama de reglas. Sin eso
    `pad_vector` recorta o rellena y la excepción de `onnxruntime` queda como un
    `None` indistinguible de «no hay modelo». Contrato:
    `tests/test_onnx_dims.py`.
  - `infrastructure/pipeline/data_pipeline.py` — ingesta multi-fuente + LOCF.
    Expone `proton_flux` (último) y `proton_flux_max` (máximo de ventana): el
    flujo de protones NO viaja como columna del `omni_dataframe`, así que sin
    esto la posición `proton_max` del vector de alfa1 llegaba siempre vacía.
  - `infrastructure/pipeline/layer_runners.py` — ciclo fetch→ingest→analyze→consensus.
    `_aplicar_modelos` es **el único sitio donde un modelo opina**: sustituye
    señal, confianza **y `reasoning`** (antes dejaba el texto de la regla junto
    al veredicto del modelo, y el registro se contradecía). Con `None` del
    modelo manda la regla y su texto queda intacto.
  - `infrastructure/pipeline/juez_cycle_register.py` — registro de predicciones por ciclo.
    Persiste `onnx` / `onnx_senal` / `onnx_conf` / `regla_senal` / `regla_conf`
    desde `sig.data`, así que **quién decidió —modelo o regla— es consultable**:

        WHERE json_extract(detalles_json,'$.onnx_senal')
           != json_extract(detalles_json,'$.regla_senal')

    Copia SOLO esas cinco claves, no `sig.data` entero, para que el
    `detalles_json` no crezca con lo que cada agente meta en su `data`. Las
    filas anteriores al 2026-09-27 no las tienen. **Solo se escriben cuando un
    modelo opina**: con los ONNX negados por la compuerta, 0 de las filas
    vivas de los últimos 7 días las traen (medido 2026-12-22) y la regla
    decide sola.
- One-time / batch:
  - `infrastructure/pipeline/backcast.py` — carga histórica one-time.
  - `infrastructure/pipeline/entrenamiento.py` + `entrenar_paralelo.py` — aprendizaje por fases.
    `BOT_FEATURES` decide qué rasgos llevan las firmas de cada bot. **Un rasgo que
    está en `features_onnx.FEATURE_ORDER[bot]` y no en `BOT_FEATURES[bot]` es una
    FUGA DE ETIQUETA POR PROCEDENCIA**, no un detalle: vale 0 en toda la mitad
    etiquetada como alarma (las firmas nacen de eventos) y un valor real en la
    mitad neutral (los ciclos vivos del Juez), así que el modelo aprende de qué
    TABLA vino la fila. Medido el 2026-09-27: 17 rasgos en 4 bots, con
    `P(alarma | rasgo=0)` entre 96,7 % y 100 % contra 1,2-1,5 % cuando el rasgo
    venía. Cerrado esa noche; lo fija `tests/test_fuga_de_procedencia.py`.
    Dos condiciones para declarar un rasgo, y las dos hacen falta:
    **(1)** que exista en `signature_engine.FEATURE_KEYS` --- si no, el filtro
    `if k in FEATURE_KEYS` lo descarta **en silencio** y el arreglo es falso; y
    **(2)** cobertura medida sobre las ventanas REALES de ese bot, no sobre el
    agregado (`padre` tiene el 73 % de las firmas y se traga cualquier promedio).
    `calcular_lags_anticipacion` aprende **cuánto avisa cada firma, en horas**:
    reprueba sus eventos con la ventana desplazada atrás y se queda con el
    desplazamiento más temprano en que aún emparejaba. Escribe
    `TBL_FIRMAS.lag_promedio_h`/`lag_n` (por firma) y, desde el 2026-12-22,
    cada sondeo en `calc_lag_sondeo` bajo su `calc_lag_corrida`; el agregado
    por clase lo calcula `view_lag_anticipacion` y el por bot
    `view_lag_anticipacion_bot` (antes, `tbl_lag_anticipacion`). Los nueve bots de entonces —la historia de jupiter
    (retirado 2026-10-18) se conserva en TBL_FIRMAS— y resolución de 1 h
    desde el 2026-09-27.
    **Tres cosas que cambiaron el 2026-10-08 y hay que saber antes de tocarlo**
    (corre en ~240 s, no en 21 s; se puede repoblar sin rebuild):
    * **El presupuesto se cuenta en FIRMAS, no en sondeos de evento.** Se
      contaba por evento y cada firma gasta hasta 3 (`LIMIT 3`), así que
      `LAG_MUESTRA_POR_CLASE = 150` eran **50 firmas** por (bot, clase) y el
      resto se saltaba con un `continue` sin log. La huella en los datos era
      del revés de un muestreo: cubos pequeños completos (`SISMO_M4_obs` 20/20)
      y grandes vacíos (`beta1 SISMO_M4` 417 exigibles → **9** con lag).
      Cobertura arreglada: **159/982 → 978/982**.
    * **La rejilla mira por debajo de 24 h.** Paraba ahí, y el emparejamiento
      no cae al acercarse al evento, SUBE: 33 % a 336 h, 58 % a 24 h, 80 % a
      1 h. Todo lo que anticipaba menos de un día salía como `None`.
    * **El lag tiene su MODELO NULO** (`lag_calma_h`/`lag_calma_n`): la misma
      firma sondeada en ventanas de calma **del mismo nodo**. Solo **315 de
      978 (32 %)** no emparejan en calma --- ahí el lag es tiempo de aviso; las
      663 restantes miden cuánto DURA el patrón. El promedio por clase cuenta
      solo las específicas. El nodo es la clave: con un nodo al azar daba 69 %,
      porque medía «otro nodo» y no «no antes del evento». `lag_calma_n` tiene
      TRES valores (`0`, `>0`, `NULL`) y un `(x or 0) > 0` mete el `NULL` en el
      saco de «específico» --- regla 7 en la línea que dice cuánto tiempo hay.
      Consulta compartida: `signature_engine.resumen_nulo_lag(conn)`, usada por
      `/api/lag` y los tres reportes para que no vuelvan a desincronizarse.
  - `infrastructure/pipeline/mantenimiento.py` — barrido diario/correlaciones/sesgo/poda.
  - `core/nodos.py` — EL formato canónico de sitio («Indonesia Java
    (Nodo 25 · -7.5, 110.0)»: nombre → nodo → coords) y el COUNTDOWN por
    señal (`lag_restante_h`: ancla en la primera detección continua del
    padre, derivada de la DB — sobrevive reinicios, no re-proyecta).
    Alertas, digesto, plantillas, MiniApp y tablero lo comparten.
  - `core/plausibilidad.py` — invariante de rango físico en ingesta
    (IMPOSIBILIDAD, no rareza; regla 7/8). Cableado en OWM, GOES y como
    primera línea de `compute_fantasma`. El piso de GOES flux se calibró
    CONTRA EL DATO REAL (1e-9 anulaba el sol quieto → 1e-11, medido).
  - `infrastructure/database/ruta_db.py` — el PUERTO de la DB:
    `ruta_db_canonica()` (SENTINEL_DB → prod → árbol, nunca workspaces-dev
    implícito) + `abrir_readonly()`. Vigilante, orquestador y dashboard
    lo usan; ningún default hardcodeado gemelo.
  - `infrastructure/messaging/plantillas_concilio.py` — la cascada
    P2H/P6H/P12H/P24H + `snapshot_miniapp()` (el JSON que sirve la
    MiniApp; lo refresca el launcher cada ciclo).
  - `deploy/medir_similitud_geometria.py` — geometría del umbral 0,80
    (EDG): P97 intra-nodo, ~26 dims efectivas, no euclidiano (Schoenberg).
    La mesa servida para calibrar el umbral por nodo.
- Reporting:
  - `infrastructure/pipeline/reporte_sentinel.py` — reportes general/padre/omega.
  - `infrastructure/pipeline/reporte_engine.py` — envoltura DRY + versionado estado/historial.
  - `infrastructure/pipeline/scheduler_reportes.py` — scheduler 2h/6h (normalmente deshabilitado para evitar duplicidad con `sentinel-omega.service`).
- Recovery / data fixes (on demand):
  - `infrastructure/pipeline/sismos_refetch_recent.py` — refetch incremental USGS.
  - `infrastructure/pipeline/topologia_cascada.py` — ETL/recalculo topológico.
  - `infrastructure/pipeline/clima_gapfill_2026.py` — fill puntual 2026 de clima espacial.
  - `infrastructure/pipeline/data_pipeline_locf_patch.py` — parche LOCF persistente.

> El repositorio raíz tiene un `AGENTS.md` (estándar neutral para cualquier
> agente de IA). Este `CLAUDE.md` es la guía específica de Claude Code y tiene
> prioridad para archivos dentro de `sentinel_omega/`.

## Security rules

- **NEVER hardcode API keys or tokens** — use `os.environ.get("KEY_NAME", "")`
- Keys will be rotated as used
- All secrets in `config/sentinel_config.py` use environment variables

## Environment variables

```
TELEGRAM_BOT_TOKEN    — Canal ÚNICO de alertas. Bot @SismoBio_Bot (verificado
                        contra getMe el 2026-09-27), COMPARTIDO con el
                        experto (`sentinel_experto`, :8003 — mismo valor,
                        verificado sin imprimirlo el 2026-12-22): rotarlo
                        exige actualizar los dos. @IngZainos_bot es el del
                        watchdog y del Concilio, otro.
TELEGRAM_CHAT_ID      — Chat destino
OPENWEATHERMAP_KEY    — Atmospheric data
BITSO_API_KEY         — Bitso exchange
BITSO_API_SECRET      — Bitso exchange
COINGECKO_API_KEY     — Market data
ALPHA_VANTAGE_KEY     — Stock market data
```

## Rutinas 24/7 (timer local `sentinel-omega-rutinas`, cada 15 min, hora MX)

> El workflow `roy-vigilante.yml` de GitHub Actions está DESHABILITADO desde
> el 2026-11-12 (D6). Los ritmos de abajo los corre `deploy/rutinas_locales.sh`
> desde el timer local. El mensual se recupera si se pierde el día 1
> (2026-12-22).

- **Cada 2 h** — ciclo del Padre: status, registro de predicción viva
  (con SUS nodos) y snapshot cimático.
- **Cada 4 h** — el Juez verifica real vs predicción contra USGS (verdad
  por fila; ritmo auto-impuesto en `pipeline/verificacion.py`).
- **Cada 6 h** — reporte ejecutivo.
- **12am y 12pm MX** — comparativo contra el día anterior (con gráfica).
- **Domingo 12:15pm MX** — reporte semanal (gráficas de fantasma/alertas/breaches).
- **Fin de mes 12:30pm MX** — reporte mensual.
- **Cada corrida** — despacho del digest (`deploy/enviar_correos.py`, que pese al
  nombre despacha por **Telegram**).

### Plantillas cascada del Concilio (2026-10-20 — locales, no GitHub Actions)

Las genera el LAUNCHER cada ciclo si tocan (marca en
`data/estado_plantillas.json`, patrón del digesto), por la cola de
Telegram; los JSON de la cadena viven en `estado/plantillas/`:

- **P2H** (horas múltiplo de 3): estado de la Tierra + señales vivas con
  sitio completo (`core/nodos.py`) y **lag restándose**.
- **P6H** (múltiplo de 6): comportamiento — junta las P2H previas,
  tendencias del fantasma, señales que entran/salen/persisten.
- **P12H** (múltiplo de 12): comparativo de medio día. **P24H** (medianoche):
  comparativo del día.

Desde el 2026-12-15 las cuatro se GUARDAN, pero a Telegram va un solo corte
(el más largo que toca, nunca la P2H), con texto y gráfica de
`infrastructure/messaging/mensajes.py`, y sustituye al reporte de esa hora.

Y en CADA ciclo el launcher escribe `estado/miniapp_estado.json`
(≤5 min de frescura): TODO lo que sirve la MiniApp del Concilio
(estado, señales con countdown, auditoría con ganancia, serie, cimática,
sismos) — calculado con el código de ESTE paquete para que el formato de
nodos, el countdown y la vara del Juez vivan una sola vez. El endpoint
`/api/estado-vivo` del tablero también lo sirve (con `edad_s` explícito).

## Cimática (el canal es Telegram)

- `tbl_cimatica_patrones` — snapshot del sistema por ciclo: patrón NUEVO →
  telemetría completa guardada; patrón existente → frecuencia+1 (contar,
  no anotar). Ámbito `general` o `nodo`; `event_class` cuando se conoce.
  Todo alta/incremento dispara la revisión del Padre; patrón nuevo con
  Padre activo o frecuencia consistente (≥3) con evento asociado → alerta
  por Telegram. Módulo: `core/firmas/cimatica.py`.
- **Capa espectral** (2026-10-21, motor de la tela SNT sobre firmas):
  `core/firmas/cimatica_espectral.py` — el TONO de la ventana viva (14 d
  como serie → fase → detrend/Hann → FFT → huella → distancia a
  centroides de víspera por familia, `tbl_cimatica_tonos`). Entra como
  EVIDENCIA en P2H/MiniApp, nunca como compuerta. Medido (audit
  `estado/cimatica_firmas/`): LOO familia 46.8% vs placebo 32.9%,
  solo-clima 51.2% — pero holdout temporal y concordancia viva (94%
  «volcánico» en vísperas sísmicas) muestran que lee el RÉGIMEN de clima
  espacial (quietud Kp/viento), no la familia del evento. El vector de
  distancias es el payload; `audit_tono_eventos()` acumula la
  concordancia real de producción.
- **El correo ya no existe.** `infrastructure/api/correo.py` se borró el
  2026-09-15 y las variables SMTP están comentadas. `tbl_correo_salida` sigue en
  la base pero **cero código la referencia**: vestigio conservado a propósito
  (decisión del operador, 2026-09-27, «por si acaso»). No la rellenes ni la leas.
  Si lees una versión de este archivo que dice «el canal es correo» o «Telegram en
  pausa», está desactualizada --- corregido el 2026-09-27 **contra el código**,
  que es la autoridad, no contra la fecha del documento.

## Database (SQLite)

Operational tables in `data/SENTINEL_OMEGA_PRO.db`:
- `TBL_PRECURSORES_COSMICOS` — Bz, viento, protones, Kp, LOD, Schumann, fase lunar, fantasma
- `TBL_NODOS_TOPOLOGIA` — 125 nodes (50 real + 50 ghost + 25 geobattery)
- `TBL_HISTORICO_SISMICO` — USGS seismic catalog
- `TBL_DETECCIONES` — Precursor detection log
- `TBL_CICLOS` — Orchestrator cycle history
- `TBL_MURO_EVENTOS` — Muro breach history

Learning/audit tables:
- `TBL_FIRMAS` — per-bot signature memory. Estado: nueva → observada → recurrente → consolidada (by recurrence). Only consolidadas are enforceable knowledge.
- `TBL_JUEZ_AUDITORIA` — Juez discipline ledger: ACIERTO / FALLO / FALSO_POSITIVO, asymmetric severity (miss of known firma = 20 base, miss = 10, false alarm = 1), recidivism-scaled. Columna `fase` ESTRICTA; fase viva append-only, y desde el 2026-12-22 lo impone la base: `juez_guardas` pone dos triggers (no se borra una fila viva; una fila viva resuelta no se vuelve a resolver). Siguen permitidos resolver una PENDIENTE, sumar `$.ciclos`, `en_vivo` y pasar viva → `pre_*`.
- `viva_real` (vista) — vara canónica de asertividad: solo fase='viva'.
- `TBL_PESOS_BOTS` — pesos de credibilidad [0.3, 1.5]; Padre paga doble.

> **Evolución de los pesos (25-sep → 13-nov → 26-nov-2026, valores almacenados en `TBL_PESOS_BOTS`):** 25-sep — 9 bots, 8 en exactamente 1,0 y solo alfa1 en 0,525 (BITACORA_2026-09-25). 13-nov — 8 bots (júpiter retirado 18-oct), 5 en el suelo exacto 0,300 (alfa2, beta2, delta, omega, padre), alfa1 y loki en 0,306 (= 0,3 × 1,02, un refuerzo) y solo beta1 arriba (0,717). 26-nov — méritos por episodio Σ 8,5655 (alfa1 1,3552; alfa2 1,1621; loki 1,0552; omega 1,0345; beta1 1,0241; delta 1,0172; padre 0,9966; beta2 0,9207) con los almacenados todavía en 0,3/0,306 (el paseo). No hay contradicción: el techo 1,000 era el default pre-mérito y el suelo 0,300 es el piso del clamp (`PESO_MIN = 0.3`, `pesos.py`); entre ambos el mérito maduró — conteo por episodio desde el 25-sep (las «544 falsas alarmas» de alfa1 eran 8 episodios) y coste por episodio opción B (GO Elán 2026-11-26 00:28) — y el fix H09 (2026-11-26) hizo que el voto use el mérito, no el paseo almacenado.
- `tbl_firmas_menores` — disciplina de trasfondo (M3.3-4.49, temporal 90d).
- `tbl_correlaciones_padre` / `tbl_correlaciones_omega` — conteo patrón→evento (+1).
- `tbl_orden_precursores` / `tbl_orden_veredictos` — ¿el orden importa o es indiferente?
- `tbl_sesgo_aprendizaje` — realidad (causal) vs fantasía (in-sample) por bot.
- `tbl_cimatica_patrones` — snapshot de telemetría por ciclo: nuevo=telemetría completa, repetido=frecuencia+1; retro-etiquetado por eventos reales, poda del ruido a 30 días.
- `tbl_correo_salida` — VESTIGIO: el correo se borró el 2026-09-15 y ningún código la lee ni la escribe (ver «Cimática»).
- `tbl_salud_sistema` / `tbl_resumen_diario` — bitácora por corte y barrido diario.

Backcast tables (1H resolution, 1994-2025):
- `tbl_clima_espacial_raw` — NASA OMNI2 (Bz, solar wind, Kp, proton flux)
- `tbl_astronomia_cinematica` — LOD, lunar phase, lunar distance, syzygy (ya no recibe
  filas desde el 2026-12-22: ver «Astronomía, normalizada» abajo)
- `tbl_historico_sismico_raw` — USGS seismic mapped to UVG-125 nodes (ya no recibe filas
  desde el 2026-12-22: ver «Sismicidad por hora y nodo, materializada» abajo)
- `tbl_psique_financiera` — BTC price, volatility (2014+)
- `tbl_enjambre_telemetria` — Schumann resonance per node
- `tbl_nodo_estado_dinamico` — Node charge/tension (capped at 1.0)

Live-feed tables (escritas por el ciclo, leídas por digesto/reports/dashboard):
- `tbl_xray_vivo` — GOES X-ray por hora (flux_max/avg/banda) desde 2026-09-17;
  alimenta a alfa2 (xray_*) vía `_persist_xray_trends`
- `fact_atencion_trends` / `fact_atencion_wiki` — atención solar diaria, UNA
  TABLA POR API (id + una fila por día; 2026-12-22, decisión del Capitán).
  Se piden las dos en cada ciclo de caché (6 h). `view_atencion_diaria` las une
  por fecha (`fecha, trends, wiki`). Solo Trends (0–100) entra a
  `trends_mean`; Wikipedia (vistas crudas) no es comparable. Módulo:
  `infrastructure/database/atencion.py`.
- `tbl_trends_vivo` — la tabla anterior (fecha PRIMARY KEY + `fuente`): la
  fila de Wikipedia tapaba la de Trends del mismo día y desde el 2026-11-13
  Trends no entraba. Ya no recibe filas; su historia (143 trends + 37 wiki)
  se copia a las tablas nuevas al crearlas. No se borra (forward-only).
- `tbl_cobertura_satelital` — cobertura/térmico por zona de la rotación alfa2
- `tbl_schumann_vivo` — actividad Schumann viva (hz retirado: NULL)
- **Corte diario de Schumann, normalizado (3NF, 2026-12-22)** — sustituye a
  `tbl_schumann_diario` (fecha PK + `fuente`, que mezclaba Tomsk, ResonanceOne
  e intentos fallidos; no se borra, ya no recibe filas). Módulo
  `infrastructure/database/schumann_diario.py`:
  `fact_schumann_tomsk` (fecha, via corte_diario|archivo, actividad),
  `fact_schumann_resonanceone` (con calidad/confianza/sesgo/escala POR
  medición), hijas `_archivo` (procedencia) y `_cuarentena` (anotación),
  `fact_schumann_intentos` (días sin dato: NO son medición),
  `dim_schumann_tomsk_metodo` (calidad/confianza/sesgo del corte, desde
  2026-11-14; antes quedan NULL) y la vista `view_schumann_diario` con la
  forma de siempre y `atraso_segundos` calculado. El 7.83 nominal de
  ResonanceOne no se copió.
- **Psique financiera, normalizada (3NF, 2026-12-22)** — sustituye a
  `tbl_psique_financiera` (seis datos de cinco fuentes por fila, histórico
  diario y vivo horario juntos; no se borra, ya no recibe filas). Módulo
  `infrastructure/database/finanzas.py`: `fact_fin_btc_{diario,vivo}`,
  `fact_fin_btc_coingecko`, `fact_fin_vix_{diario,vivo}`,
  `fact_fin_fear_greed_{diario,vivo}`, `fact_fin_dominancia_vivo`,
  `fact_fin_tasas_{diario,vivo}` (^TNX y ^IRX CRUDOS; el 10A−3M lo calcula la
  vista), `fact_fin_t10y2y_diario` (FRED 10A−2A: otra medida, otra columna,
  `spread_10y2y`), `calc_fin_btc_volatilidad` (la que no sale de lo
  guardado: la viva y el primer día), `calc_fin_spread_10y3m` (diferenciales
  vivos viejos sin tasas crudas) y `view_psique_financiera` con la forma y las
  cadenas de fecha de siempre (la volatilidad diaria la calcula con LAG,
  exacta en 4,124 de 4,125 días). Las 8 horas sin ningún dato (todas las
  fuentes fallaron) no se copiaron: el fallo ya queda en `tbl_delta_fetch_log`.
- **Clima espacial horario, normalizado (2026-12-22, opción A del Capitán)**
  — `tbl_clima_espacial_raw` la escribían 7 escritores rellenándose huecos
  con COALESCE y NUNCA guardó la fuente de cada valor (solo GFZ dejó 46 en
  `tbl_clima_relleno_auditoria`): la procedencia por valor no se puede
  reconstruir y no se inventa. Módulo `infrastructure/database/clima_espacial.py`:
  `fact_clima_legado` (las 288,862 horas tal cual, `procedencia =
  'mezcla_sin_rastro_por_valor'`), y lo vivo por API:
  `fact_noaa_rtsw_mag_hora`, `fact_noaa_rtsw_viento_hora` (+ densidad),
  `fact_gfz_kp_bloque` (UN valor por bloque de 3 h), `fact_goes_protones_hora`,
  `fact_omni2_hora` (backcast/reparación) y `calc_clima_bz_derivada`.
  `view_clima_espacial` conserva la forma; prioridad legado → vivo → OMNI2
  (nunca se pisa lo medido, como el COALESCE de antes). La opción B —rehacer
  la historia desde OMNI2 y GFZ— queda como fase aparte.
- **Astronomía, normalizada (2026-12-22)** — `tbl_astronomia_cinematica` juntaba una
  medición del IERS (LOD, un valor por día repetido 24 veces) con un cálculo de
  efemérides. Módulo `infrastructure/database/astronomia.py`:
  `fact_iers_lod_diario` (fecha → lod_ms), `calc_luna_hora` (fase 0-1, distancia,
  sicigia ±1 día, `metodo`) y `view_astronomia_cinematica` con la forma de siempre
  (LOD unido por fecha; día sin medición = NULL). El backcast ya no siembra filas
  vacías: la Luna la calculan el extensor horario del launcher y
  `scripts/db_backfill_astronomia.py`; el LOD, el mantenimiento y
  `scripts/db_backfill_lod.py`.
- **Sismicidad por hora y nodo, materializada (2026-12-22)** —
  `mat_sismicidad_hora_nodo` sustituye a `tbl_historico_sismico_raw`, que era un
  CÁLCULO con nombre de crudo (el conteo por hora y nodo del catálogo
  `tbl_eventos_sismicos_fuente`). La escribe SOLO el ETL de `core/sismicidad.py`:
  `refrescar_bloque` (por sismo) y `reconstruir_todo`; se llena sola desde el
  catálogo la primera vez. Un bloque sin sismos se BORRA (antes quedaba en
  ceros). El backcast da de alta los sismos en el catálogo y refresca el bloque
  (antes sumaba a mano: contaba doble si se repetía el año y contaba
  explosiones). Medido: idéntica a la vieja en los 412,375 bloques.
- **Lag de anticipación, en vistas (2026-12-22)** — `calc_lag_corrida` +
  `calc_lag_sondeo` (cada sondeo de evento y de calma) y las vistas
  `view_lag_anticipacion` (por clase, forma de siempre) y
  `view_lag_anticipacion_bot`. Sin corrida guardada, la vista por clase da la
  tabla vieja tal cual y la por bot da promedio y n desde `TBL_FIRMAS` con los
  extremos NULL (no se reconstruyen). Módulo `infrastructure/database/lags.py`.
- **Tablas por modelo, vistas primero (2026-12-22, camino B)** — las 7 tablas que
  guardan a todos los bots juntos se LEEN por vistas: `view_<tabla>` (todos) y
  `view_<tabla>_<bot>` (`por_modelo.vista(nombre, bot)` valida el nombre). Los
  escritores siguen en la tabla base hasta la separación física, bot por bot.
  `TBL_JUEZ_AUDITORIA` se queda ENTERA (es del Juez; decisión del Capitán del 2026-12-22)
  y tiene sus vistas por bot (`view_juez_auditoria_<bot>`); sus lectores siguen en la base.
  **Una vista solo existe si es válida** (`vistas_seguras.crear_si_valida`): una
  vista rota tumba cualquier `ALTER TABLE … RENAME/DROP COLUMN` de la base.
- **Capa ETL de salidas (2026-12-22)** — `infrastructure/etl/`: un número publicado,
  una definición, como vista `v_out_*` (SQL puro: el Dash corre sin el paquete).
  `v_out_vara_viva` (+ `_7d`, `_30d`; asertividad, bot mudo y ganancia del MISMO
  periodo), `v_out_sismos_vivos` / `_catalogo` (un solo filtro de vigentes),
  `v_out_muro_ultimo` (4 frentes), `v_out_resumen_dia` («alertas» = ciclos con señal
  ALERT; `alerts_dispatched` histórico es un total corrido, no se suma) y
  `v_out_cimatica_ciclo` (el patrón GENERAL vigente). **Una superficie nueva lee de
  aquí; no recalcula.** El esquema base vive comprimido en `schema_parts/*.b64`
  (zlib+base64): para saber si algo lo crea `init_database`, decodifícalo, un
  `grep` no lo ve.
- **Esquema v12 (2026-12-22): la normalización migra SOLA.** El primer `init_database`
  sobre una base en v11 corre `_asegurar_normalizadas` en UNA transacción y escribe la
  versión al final (si falla, nada queda a medias y se reintenta). Al añadir una migración
  nueva: va dentro de `_migrar_normalizadas`, sin commit ni executescript, y se sube
  `SCHEMA_VERSION` con un parche en `schema.py`.
- **Altas en las tablas normalizadas: `ON CONFLICT DO NOTHING`, nunca `INSERT OR
  IGNORE`.** El segundo también se traga las violaciones de CHECK y NOT NULL y el dato
  inválido desaparece sin aviso (medido el 2026-12-22 con la sicigia).
- **Dimensiones de etiqueta (2026-12-22)** — `dim_bot` (familia, activo) y
  `dim_clase_evento` (dominio, unidad, umbrales, prioridad, exigible), DERIVADAS
  del código: los clasificadores viven en `core/clases_evento.py` (la única
  definición; `entrenamiento` los reexpone). `view_etiquetas_sin_dim` lista cada
  `bot_name`/`event_class` escrito que no está en su dimensión: vacía = sano.
  Clase nueva = se agrega en el clasificador y en `lenguaje_claro`, nunca a mano
  en la tabla. Módulo `infrastructure/database/etiquetas.py`.
- `dim_fuentes_api` — dimensión de fuentes (escala, unidad, endpoint), del
  diseño 3NF documentado (`docu/01_ARQUITECTURA_SISTEMA` v6.0: `dim_*` +
  `fact_*` + `view_*`). Lo nuevo se nombra así; lo viejo `tbl_*` se migra por
  fases (`_trabajo/investigaciones/INVENTARIO-TABLAS-2026-12-22/`).

Triggers: `trg_nodo_saturacion` + `trg_procesar_saturacion` cap saturation at 1.0

## Muro de los 4 Frentes

Four fronts of cross-correlation (antes «Muro de los 5 Eventos»; el quinto frente, financiero/social, se retiró el 2026-11-12 y no vota). Breach when >= 3 fronts active (umbral absoluto 3, denominador 4):

1. **GEOFISICO**: Seismic Cluster, Volcanico, Fantasma
2. **ATMOSFERICO**: Blue Jet, Sprite Rojo, Niebla Tule
3. **OCEANICO**: Tsunami, Huracan
4. **SOLAR/GEOMAGNETICO**: Tormenta Solar, Perturbacion, Schumann, Silent Trigger, GRB

Retirado el 2026-11-12: **FINANCIERO/SOCIAL** (Correlacion Financiera) — 0 activaciones en 13,135 evaluaciones del muro desde 2026-10-04 (`TBL_MURO_EVENTOS`, medido 2026-11-29); la columna `wall_financiero` se conserva en el esquema, pero el frente ya no cuenta para el breach.

## Orchestrator cycle order

1. GeodynamicPipeline fetches data for all agents (alfa1, beta1, beta2, delta, alfa2)
2. Precursor risk computed (TITAN V32 fantasma)
3. Hurricane data fetched (non-blocking)
4. Scanner evaluates 15 precursor types
5. Muro evaluates 4-front correlation
6. All agents ingest + analyze → signals
7. Padre evaluates consensus (hierarchical + Schumann correlation)
8. Alerts dispatched via Telegram

## Dashboard tabs

1. Precursor Risk — Fantasma gauge + waterfall + risk distribution
2. Muro 4 Frentes — Wall status cards + radar + activation timeline
3. Scanner — Detection table + type frequency + confidence stats
4. Topologia — World map 125 nodes + saturation ranking
5. Sismico — Seismic map + depth vs magnitude + region charts
6. Schumann — Frequency trend + activity + Hz vs WPC scatter
7. Layer Signals — Agent consensus per layer
8. SNT Analysis — Satellization exponent + power law fits
9. Ciclos — Timeline + alert/breach rate gauges

## Branch

Rama viva: **`local/drift-2026-11-12`** (verificado contra `git branch --show-current`
el 2026-11-13). Remotos: `origin` = `Inzainos/workspaces` (histórico),
`origin-sentinel` = `Inzainos/Sentinel_Omega` (repo dedicado — se empuja aquí).
`claude/sentinel-omega-architecture-j3c2kn` fue la rama de
los PR de Claude y este archivo la citaba como si siguiera siendo la de trabajo.
Nunca push a `main`.

## Telegram (consenso Padre, 2026-09-03)

Canal Telegram ya no dispara cada ciclo. El Padre (`consenso_vigilante.py`):

1. **Reporte horario siempre** (`TG_DIGEST_MINUTES=60`) — Fantasma+nivel, muro n/4, telemetría, top precursores, loop, botón Mini App (`TELEGRAM_WEBAPP_URL` HTTPS público a `/mini`). No se omite la hora en calma. No es un pile de "precursores revisar".
   **La cadencia se cumple entre procesos** desde el 2026-10-07: la marca del
   último envío vive en `data/estado_digesto.json`, no en memoria. Hasta
   entonces el oneshot de rutinas (`enviar_correos.py`, cada 15 min) mandaba
   **4 digestos por hora** con el `60` declarado, porque la marca nacía en
   `0.0` en cada proceso nuevo y `force=True` saltaba el temporizador.
   **Ojo: son DOS las rutas que despachan, no una.** Medido sobre los 18
   envíos del 2026-10-08: **11 del launcher** (cada ciclo) y **7 del oneshot**.
   Gana quien llegue primero a la hora, y la marca compartida es justo lo que
   lo hace posible. Antes de afirmar cuál envía, míralo:
   `journalctl --user -u sentinel-omega.service -u sentinel-omega-rutinas.service | grep "digest horario (sent"`.
   Dos cosas que NO hay que hacer al tocar esto: poner la compuerta de minuto
   en `rutinas_locales.sh` (sería una segunda fuente de verdad) y dejar que un
   test escriba la marca de producción — lo impide el fixture de sesión de
   `tests/conftest.py`, y un test que lo hiciera dejaría al operador una hora
   sin reporte. Contrato: `tests/test_cadencia_digesto.py` y
   `tests/test_aislamiento_estado_vivo.py`.
2. **Page inmediato solo si no hay registro** (`is_unprecedented`): patrón cimática NUEVO, firma `TBL_FIRMAS` nueva, tipo de muro no visto, `SYSTEM_DEAD`. Firmas recurrentes y watches de precursores van al digest. Rojo/naranja rutinario NO pagina.
3. No hay correo (vestigio, ver «Cimática»). `SENTINEL_DRY_RUN=1` no envía. Mini App exige HTTPS; este repo no crea túnel.
