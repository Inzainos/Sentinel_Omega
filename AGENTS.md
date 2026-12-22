# AGENTS.md — Sentinel Omega

Guía operativa para agentes de IA que trabajen en este repositorio (Claude Code,
Cursor, Copilot, Codex, etc.). Es el archivo neutral que leen todas las
herramientas; `sentinel_omega/CLAUDE.md` tiene detalle adicional y
`sentinel_omega/README.md` la descripción completa del proyecto.

> Si editas archivos dentro de `sentinel_omega/`, ese `CLAUDE.md` aplica también.

> **Orden deliberado:** arquitectura y reglas duras van PRIMERO porque el
> memory pack del Concilio trunca cada documento a 3.500 caracteres. Lo que
> quede más abajo no llega a la auditoría. Si añades secciones, no las metas
> entre el encabezado y estas dos.

## Reglas duras (no romper)

0. **REGLA CERO — nunca asumas, siempre revisa.** No des nada por hecho ni por
   conectado sin verificarlo contra el código y, cuando toque, **corriendo el
   flujo de punta a punta** (no basta con que pasen los tests unitarios).
   Antes de decir "ya está", compruébalo: ¿la tabla se pobló?, ¿el reporte lee
   la sección?, ¿el script corre sin error de verdad? Si no lo verificaste, no
   lo afirmes — di qué falta por comprobar. Esta regla manda sobre todas.
1. **Secretos solo por entorno.** Nunca hardcodear API keys/tokens. Usa
   `os.environ.get("NOMBRE", "")`. Los `.env` están en `.gitignore`; en CI van
   como GitHub Secrets. Las claves se rotan según se usan.
2. **Cero datos sintéticos.** Faltante = `NULL`. LOCF solo desde registros
   reales. El TEC derivado se etiqueta como *derived*, nunca como dato de sensor.
3. **`sentinel_omega/data/` está en `.gitignore`** — no existe en un checkout
   limpio (GitHub Actions). Crea la carpeta antes de abrir archivos ahí
   (`Path(...).parent.mkdir(parents=True, exist_ok=True)`).
4. **Reportes versionados, no sobrescritos.** `estado/REPORTE.md` es el último;
   cada corte se guarda en `estado/historial/AAAA/MM/` con hora local (UTC-6).
5. **Migración de esquema forward-only.** Columnas nuevas vía
   `EXPECTED_COLUMNS` / `_migrate_add_missing_columns`; no borrar columnas.
6. **Los tests deben pasar** antes de commitear cambios de código.
7. **Desconfía del default benigno.** `x or 0`, `.get(k, 0)`, `if vals else 0.0`,
   `float(x or 0)` — cada uno convierte "no tengo el dato" en un número
   plausible y el sistema aparenta funcionar. Falta de dato = `NULL`.
8. **Un umbral sin calibrar contra datos reales es numerología.** Mide qué % de
   los casos dispara: si es ~100% o ~0%, no discrimina nada.
9. **Verifica el índice de columna contra el dato, no contra el manual.** El
   backcast leyó `df[17]` de OMNI2 durante 280.377 filas creyendo que era el Bz
   GSM; era `sigma|B|`, una desviación típica que nunca es negativa. La huella
   estaba a la vista: 17 negativos en 280 mil filas cuando el Bz real es
   negativo la mitad del tiempo. Lo mismo con los protones, que eran el índice
   DST (47% de valores negativos en un flujo de partículas).
10. **Un descarte silencioso esconde el fallo indefinidamente.** Júpiter se
    saltaba el entrenamiento con un `continue` sin log y consumió dos rebuilds
    completos de ~16 h sin registrar una sola firma. Todo `continue` que
    descarte trabajo lleva un log que lo diga.
11. **Un número medido SOLO sobre eventos no mide nada.** Es el vicio central
    del proyecto y reaparece en cada capa: la calma es el ~97 % del tiempo, así
    que cualquier métrica que solo mire eventos se queda en el 95-100 % y no
    ordena nada. Todo número que juzgue al sistema necesita su **modelo nulo**
    al lado, y el nulo tiene que ser el bueno:
    * asertividad → contra **callarse siempre** (97,7 % contra 97,1 %: el
      sistema acierta porque casi siempre hay calma);
    * firma consolidada → contra **ventanas de calma** (`exigible`: 982 de
      23.248);
    * lag de una firma → contra **calma DEL MISMO NODO** (315 de 978; con un
      nodo al azar daba 69 % en vez de 32 %, porque medía «otro nodo», no
      «no antes del evento»);
    * AUC de un modelo → contra **la tasa base del nodo**, no contra 0,5 (el
      nodo solo predice a 0,899 y ningún rasgo global se le acerca).
12. **Un test anclado a una cadena literal del código fuente es una trampa.**
    El 2026-10-08 se pusieron rojos cinco tests DOS VECES sin que el
    comportamiento cambiara: uno cortaba una ventana fija de caracteres
    (`fuente[i-600:i+2000]`) y los otros buscaban un `SELECT` que se partió en
    varias líneas al añadirle columnas. Eso es buena parte de la sensación de
    «arreglo algo y se descompone otra cosa»: no era el código, era el
    instrumento. Ancla a la FUNCIÓN (`inspect.getsource(f)`) y a nombres de
    columna o de símbolo, nunca a la ortografía de una cadena.


## Arquitectura (para ubicarte rápido)

8 bots votantes + Juez auditor (separado, nunca predice):

| Bot | Dominio | Memoria | Rol |
|-----|---------|---------|-----|
| `alfa1` | Clima espacial: Bz GSM, viento solar, Kp, protones | 1994→ | votante |
| `alfa2` | Satélites ESA Sentinel (cobertura, térmico por PRECEDENTE de zona) + **rayos X GOES** (clase M→WATCH, X→ALERT; desde 2026-10-18) | vivo (2026-07→) | votante («vota y avisa», 2026-10-02) |
| `beta1` | Resonancia Schumann — **el latido**; todo se correlaciona contra él | 1994→ | votante |
| `beta2` | Desgasificación volcánica / atmósfera (SO₂ sobre baseline natural) | 2012→ | votante |
| `delta` | Bolsa + cripto + **tendencias** (trends_mean desde 2026-10-18) | 2016→ | votante |
| `omega` | Ritmo cósmico: fase lunar/sicigias + Schumann + envolvente solar + acoplamiento Schumann↔mercado | 1994→ | votante |
| `loki` | Fractal-bayesiano: resonancia de rotación solar (Carrington, ganancia 3,4× medida) | 2014→ | votante |
| `padre` | Consenso jerárquico cruzado entre familias (aplica pesos) | — | árbitro |

**`jupiter` fue RETIRADO el 2026-10-18** (decisión del operador, sobre medición):
0 alertas en 168 ciclos vivos, 0 exigibles de 27 consolidadas, AUC no medible
(53 muestras) y 3 de 6 rasgos duplicando el dominio de alfa1. Sus señales únicas
se redistribuyeron: **xray → alfa2** (el bot satelital), **trends → delta**
(su dominio documentado). `tbl_xray_vivo`/`tbl_trends_vivo` siguen acumulándose.
Su historia en el Juez fase viva se conserva (append-only).

**El térmico de alfa2 es PRECEDENTE, no z-score** (2026-10-18): la distribución
histórica es inflada en ceros y el z-score daba 3σ a la p99 rutinaria de la
propia zona → ALERT en 168/168 ciclos. Ahora: zona con térmico > su PROPIO máx
histórico = sin precedente (≥1 → WATCH, ≥3 simultáneas → ALERT). Medido: 13%
de horas vivas no-neutral.

- **Escalas e instrumentos (2026-12-02):** WPC Tomsk (`wpc_tomsk_pct`) y
  ResonanceOne (`resonanceone_index`) no se calibran entre sí. Los cortes llevan
  `fuente_timestamp`/atraso y los eventos solo usan lecturas de 24 h; 487 filas
  históricas sin lecturas reales y la fila 2025 escrita con fuente viva están
  cuarentenadas, no borradas. GOES M/X exige banda 0.1–0.8 nm. `trends_mean`
  excluye Wikipedia. OWM no se convierte en kilotones NASA ni en erupciones.
  2026-10-28 fue recuperado como 2.08 WPC desde espectrograma real 00:00 UTC;
  `scripts/e2e_sandbox.py` es la vía de certificación aislada y
  `apply_schumann_archive.py` solo rellena huecos. Duplicados NASA con valores
  distintos se conservan en `tbl_desgasificacion_conflictos`, nunca se descartan.
- **Familias:** `space_weather` (alfa1/alfa2), `schumann_cymatics` (beta1/beta2),
  `financial_sentiment` (delta). Consenso: ≥2 familias + ≥2 alertas +
  **corroboración de la familia schumann_cymatics > 0.3** (beta1 O beta2
  activos; opción B del operador, 2026-10-10). (3 familias SNT en el cómputo; omega/loki son 2 familias de referencia — `cosmic_correlation` y `unified_field` — fuera del conteo familiar pero con efecto en techo y confianza; B-13.) Hasta esa fecha la compuerta
  decía «correlación Schumann» sin leer un dato de Schumann y exigía beta1
  específicamente (ruta viva al 0,02 %): **0 ALERTs en 4.566 ciclos**.
  Omega activo sube el techo de confianza; Loki solo sube confianza cuando
  confirma (rediseñado el 2026-10-12: su rama viva es la RESONANCIA de la
  rotación solar — tormenta Kp≥5 hace 26-29 d, ganancia 3,4× medida contra
  32 años; el SVD→FFT→φ de una fila salió, muerto por ~112 órdenes de
  magnitud. Ver `deploy/medir_loki_teoria.py`).
- **Firmas:** memoria de patrones por bot de la ventana de 14 días previa a cada
  evento. Estados `nueva → observada → recurrente → consolidada`.
  **`consolidada` NO es lo mismo que `exigible`** (separado el 2026-10-07): la
  promoción va solo por RECURRENCIA (`ESTADO_POR_RECURRENCIA`), así que un
  patrón que reaparece en calma se consolidaba igual que uno que precede
  eventos. `exigible` es el hecho MEDIDO de que la firma empareja eventos más
  que calma — desde el 2026-10-08 decide el **lift relativo**
  `(pe+1/n)/(pc+1/n) >= DISC_LIFT_MINIMO=2,0` más un suelo de aciertos
  (`mantenimiento`; el absoluto `discriminacion > 0,05` se JUBILÓ ese día:
  mataba al padre —con pe 0,0040 nunca podía pasarlo— y premiaba a alfa1
  por disparar mucho sin distinguir). Medido el 18-oct contra
  `TBL_FIRMAS`: **23.274 consolidadas, 11.377 exigibles (49 %)**
  (`COALESCE(exigible,1)=1`; NULL = sin medir, no se demota en silencio).
  `consolidadas()` devuelve las exigibles.
- **El lag de una firma anticipa o solo persiste**, y son cosas distintas
  (medido el 2026-10-08). `_lag_detectado` barre hacia atrás desde el evento y
  toma el offset más lejano donde el patrón aún se reconoce; sondeado también
  en ventanas de CALMA del mismo nodo, **315 de 978 firmas con lag (32 %) no
  emparejan en calma** --- ahí el lag es tiempo de aviso --- y 663 sí, con vida
  igual o mayor: su número mide cuánto DURA el patrón. El promedio por clase
  (`view_lag_anticipacion`, antes `tbl_lag_anticipacion`) cuenta **solo las específicas**, y `lag_calma_n`
  tiene tres valores (`0` específica, `>0` persiste, `NULL` sin medir) que hay
  que tratar como tres.
- **Entrenamiento en 3 fases:** Fase 1 reconocimiento sísmico (sin castigo) → Fase 1b reconocimiento no sísmico (erupciones VEI≥3 + tormentas solares Kp≥6) → Fase 2
  disciplina (el Padre castiga; el Juez audita con severidad asimétrica —
  omitir un evento pesa 10× más que una falsa alarma). Tras las fases calcula la
  **matriz de correlaciones** feature × event_class, y el **sesgo de
  aprendizaje** se mide antes (línea base, sin castigo) y después
  (disciplinario) para reportar la mejora causal por bot.
- **Omega sí ejecuta en vivo** (`layers/geodynamic/omega/agent.py`, llamado por
  `GeodynamicLayerRunner` en cada ciclo): es un bot de memoria/correlación como
  contrapeso del Padre. Sus campos están mapeados de la telemetría existente en
  `BOT_FEATURES["omega"]` (sin fetchers propios); entrena en las mismas fases
  que los demás, y sus correlaciones viven en `tbl_correlaciones_omega`
  (umbral n≥30, patrón con Schumann y fase lunar), independientes de las del
  Padre. Reporte propio: `reporte_omega()`.
- **Pérdida asimétrica:** el sistema prefiere sobre-alertar a sub-alertar.

## Estado medido 2026-10-11 (Pivote estratégico)

- **NO predice sismos M4.5+ vía Schumann**: hipótesis central cerrada en negativo en 2 estaciones independientes (Granada 2013-2017, Eskdalemuir 2025).
- **NO tiene modelos ONNX aprobados**: compuerta de habilidad negó a los 7 (AUC ~0.5 vs nulo-por-nodo 0.899).
- **NO mide frecuencia Schumann en vivo**: retirada 2026-10-09; solo ACTIVIDAD (intensidad WPC Tomsk).
- **Arquitectura viva**: 8 bots votantes + Juez. `jupiter` RETIRADO 2026-10-18 (0 alertas en 168 ciclos, 0 exigibles).
- **Firmas (medido 2026-12-22)**: 48.112 consolidadas, 12.860 exigibles (27 %) de 76.082. El 18-oct eran 23.274 / 11.377 (49 %). `exigible` = lift relativo ≥2.0 + suelo aciertos.
- **Familias**: `space_weather` (alfa1/alfa2), `schumann_cymatics` (beta1/beta2), `financial_sentiment` (delta). Consenso: ≥2 familias + ≥2 alertas + corroboración schumann_cymatics > 0.3.

## Estado medido 2026-12-13 (cadena Delta + fix H-FETCH D1–D6)

- **Dato faltante = NULL en la cadena Delta (fix H-FETCH D1–D6, desplegado
  2026-12-11 10:13 CST, firmado por el Vigía).** Cinco filas fixture
  históricas con la firma VIX 18.0 / FGI 50.0 / spread 0.8 / dominancia 0.54
  motivaron la investigación; el mecanismo no se identificó con evidencia
  positiva (hipótesis LOCF / código distinto / otro escritor descartadas) y
  el fix cierra los defaults benignos D1–D6 de la cadena. `volatilidad_24h`
  ya no tiene `DEFAULT 0.0` en la DB viva. Vigilancia de 24 h firmada
  cumplida el 2026-12-13: **0 filas nuevas con la firma**, incluida la
  ventana ciega por caída de la máquina.
- **Artefacto de migración D6: usar solo el corregido.** El original recreaba
  `tbl_psique_financiera` con 3 columnas; la viva tiene 8 (hallazgo grave
  D-FIX-AUD-1, corregido y re-verificado en cadena antes del despliegue). Un
  artefacto de migración se verifica contra el esquema que la tabla viva
  realmente tiene (PRAGMA sobre la tabla viva), nunca contra el DDL del repo.
- **Paquetes Delta 1–6 cerrados en cadena el 2026-12-09.** H11 (marcado del
  hueco de psique) y H18 (archivo de staging) **desplegados el 2026-12-14**
  (GO del Capitán), junto con el 2.º pase (H20-F4, O-ITEM5-6) y M4-M09. H12: trial NO-GO sobre
  historial consolidado / GO CONDICIONAL con 9 condiciones sobre el actual;
  la decisión es del Capitán, igual que P1 (sutura motor Delta ↔ bot Delta).
- **ONNX de Delta apagado por compuerta** (su REGLA sí vota: WATCH en 71 de
  71 rondas vivas a 30 días, medido 2026-12-22): vector 18 vivo desde el 2026-11-26, sin
  modelo en el vivo, AUC 0.4630 y ganancia −0.3807 (2026-12-08, cuarta
  medición que niega). No restaurar el fósil, no reencender por decreto, no
  `--sin-compuerta`.
- **Ingesta sísmica**: recuperada el 2026-12-10 (el puente de memoria solo
  corría en el barrido diario y su timer estaba deshabilitado). Timer
  `sentinel-omega-mantenimiento.timer` habilitado, 00:45 diario. Fuente MAX
  2026-12-12 12:38 UTC al medir el 2026-12-14 00:24 CST; verificar que el
  barrido de las 00:45 avance el MAX.
- **Reinicios por guarda de ciclo**: si un ciclo supera 420 s (red degradada),
  el launcher sale no-cero a propósito y systemd lo reinicia limpio
  (`CYCLE TIMEOUT`, ver sección 2). Pasó dos veces el 2026-12-13 sin pérdida
  de escritura; no es crash ni bucle. La máquina/WSL2 también reinicia sin
  aviso (2026-12-12 caída ~25 h; 2026-12-13 23:45 CST); el servicio arranca
  solo al boot. Estado medido 2026-12-14 00:24 CST: servicio active/running
  MainPID 651, psique 4,719, firma 0.
- Detalle completo con números y reportes: `CHANGELOG.md`, entrada
  2026-12-13. (Las rutas `~/workspace/sentinel-omega/` y `~/workspace/auditoria/`
  que se citaban aquí no existen: verificado el 2026-12-22.)

## Qué es este repo

**Sentinel Omega** — plataforma de detección de **anomalías naturales multi-dominio** (espacio, tierra, atmósfera, financiero) — **pivote estratégico 2026-10-11**: ya no "predecir sismos vía Schumann".  
Autor: Elán Zainos Corona (Fractal Core Research). Sucesor de la familia TITAN V32/V46/V53.

**Alcance**: **Anomalías naturales en 4 dominios**, NO predicción puntual de sismos. No mezclar aquí:
- **Genómica** → va en el repo *SNT Genómica* (separado).
- **Sentinel Titan** (lotería / "Elite") → va en otra rama, no en `main`. (Ojo,
  medido 2026-12-22: el Dash sí trae la pestaña «🎱 LOTERÍA TÁCTICA», `dash/app.py`.)
- De lo financiero, este repo **sí** usa bolsa, cripto y tendencias (el bot `delta`, "el humor de la tierra") como una señal precursora más.

**Estado medido (2026-10-11):**
- **NO predice sismos M4.5+ vía Schumann**: hipótesis central cerrada en negativo en 2 estaciones independientes (Granada 2013-2017, Eskdalemuir 2025).
- **NO tiene modelos ONNX aprobados**: compuerta de habilidad negó a los 7 (AUC ~0.5 vs nulo-por-nodo 0.899).
- **NO mide frecuencia Schumann en vivo**: retirada 2026-10-09; solo ACTIVIDAD (intensidad WPC Tomsk).

SNT (Shadow Node Theory) se usa **solo como framework matemático** (ley de potencia `R(t) = a·t^b`), no como propósito del sistema.

## Estructura de alto nivel

```
sentinel_omega/     El sistema (8 bots + notificador + Padre + Juez, pipeline, DB, dashboard)
data/               symlink: SENTINEL_OMEGA_PRO.db -> sentinel_omega/data/SENTINEL_OMEGA_PRO.db
deploy/             Operación: generar_reporte.py, systemd/Windows, atajo iOS, .env.example, archivos .service para systemd --user
estado/             Reportes publicados: REPORTE.md (último) + historial/AAAA/MM/ (versionado)
.github/workflows/  roy-vigilante.yml — DESHABILITADO desde 2026-11-12 (D6); los ritmos los corre el timer local sentinel-omega-rutinas
```

**Base de datos:** `data/SENTINEL_OMEGA_PRO.db` es un **enlace simbólico** a
`sentinel_omega/data/SENTINEL_OMEGA_PRO.db` (el archivo real con los datos).
Ambas rutas resuelven al mismo archivo; `ruta_db_canonica()` devuelve la ruta
canónica bajo `data/`.

## Comandos

```bash
# Venvs (F-B-8/F-A-12, 2026-11-27): hay TRES, no uno — la línea anterior
# (que decía que el huérfano se había borrado en nov 2026 y que ya no
# había trampa de dos venv) era FALSA: el huérfano seguía existiendo y
# las units usan otro venv distinto al del repo. Reparto real:
#   - /home/deamon/.venv_unified — el que usan TODAS las units systemd
#     (launcher, watchdog, API, Dash, timers). Python 3.14.7.
#   - /home/deamon/Sentinel_Omega/.venv — el venv del repo; scripts
#     manuales y tests desde la raíz del repo. Python 3.14.7.
#   - /home/deamon/.venv — HUÉRFANO: 0 usos en repo/units/scripts y
#     solo pip instalado (nada que rescatar). Propuesto SE VA en el
#     paquete F P2 (respaldo verificado antes; el borrado es decisión
#     de Elán, como los demás SE VA del paquete).
# Tests — desde la raíz del repo (/home/deamon/Sentinel_Omega) con el venv
# del repo (NO es el de las units; las units usan .venv_unified).
cd /home/deamon/Sentinel_Omega && .venv/bin/python -m pytest sentinel_omega/tests/ -q
# Conteo y resultado REALES (2026-12-22, noche): 2,228 pruebas en la suite completa
# sobre copia congelada; solo fallan las 2 de alfa2 de test_pipeline.py, que
# piden la base real (pasan en producción). Antes: `estado/BITACORA_2026-11-13.md`. Las cifras
# anteriores ("1.309 tests; 2 fallan") eran del 2026-10-11 y no se habían
# vuelto a verificar: el archivo de alfa1 hoy da 1 passed / 3 skipped, no 2 rojos.

# Un solo archivo
python -m pytest sentinel_omega/tests/test_firmas.py -v

# Sistema en vivo
python sentinel_omega/launcher.py                  # ciclo continuo (default 300s)
python sentinel_omega/launcher.py --once           # un ciclo y salir
python sentinel_omega/launcher.py --backcast        # carga histórica 1994-2025 (one-time)
python sentinel_omega/launcher.py --entrenar        # entrenamiento completo (sesgo PRE → 3 fases → cimática → sesgo POST)
python sentinel_omega/launcher.py --disciplina      # castigo desde abajo (menores M3.3-4.49)
python sentinel_omega/launcher.py --barrido         # compactación diaria + correlaciones + poda cimática
# Los flags de tarea corren la tarea y SALEN (no entran al ciclo continuo)
python sentinel_omega/shutdown.py                  # parar (SIGTERM, 30s → SIGKILL)
python sentinel_omega/reboot.py                    # stop + relaunch

# Juez: real vs predicción (ritmo auto-impuesto de 4h)
python deploy/verificacion_juez.py

# Reporte (los "ojos" del sistema; lo corre el vigilante tras cada ciclo)
python deploy/generar_reporte.py
python deploy/reporte_ejecutivo.py                 # plantilla ejecutiva (cada 6h)
python deploy/reporte_periodico.py --comparativo   # hoy vs ayer (o --semanal / --mensual)
python deploy/enviar_correos.py                    # despacha por TELEGRAM pese al nombre (el correo se retiró el 2026-09-15)

# Dashboard — API primero, luego front

# Principal: Dash/Plotly (8128) — login + 17 tabs
python -m uvicorn sentinel_omega.infrastructure.dashboard.api:app --host 127.0.0.1 --port 8787
cd sentinel_omega/infrastructure/dashboard/dash && python app.py   # :8128

# Legacy: React/Vite (5173) — comentado/deshabilitado
cd sentinel_omega/infrastructure/dashboard/web && npm run dev   # :5173

# Legacy: Streamlit (8510) — 11 pestañas, no se amplía
streamlit run sentinel_omega/infrastructure/dashboard/app.py --server.port 8510
```

**Antes de tocar el dashboard React lee
`sentinel_omega/infrastructure/dashboard/README.md`.** Tiene el sistema de
diseño (color saturado = riesgo y nada más), la superficie asignada a cada
pestaña y los pozos de dato verificados contra producción: que
`tbl_locf_cache.updated_at` es epoch REAL —un `strptime` directo dentro de un
`except: pass` se tragaba 5 de 6 fuentes sin que se notara—, que `viva_real` NO
filtra `en_vivo` (arrastra 603 veredictos duplicados sin
`COALESCE(en_vivo,1)=1`), y que `aciertos_total` es suma por bot, no comparable
con los conteos del sistema.

## Git y PRs

- Rama de desarrollo: **`local/drift-2026-11-12`** (verificado el 2026-11-13 contra
  `git branch --show-current`). Repos remotos: `origin` = `Inzainos/workspaces`
  (histórico compartido) y **`origin-sentinel` = `Inzainos/Sentinel_Omega`**
  (repo dedicado, donde se empuja esta rama). La vieja
  `claude/sentinel-omega-architecture-j3c2kn` era la de los PR y figuraba aquí como
  si fuera la viva.
- No pushear a otra rama sin permiso explícito.
- Los PRs se abren como **draft**. Si un PR ya fue mergeado, no apiles trabajo
  nuevo encima: reinicia la rama desde `origin/main` y abre un PR nuevo.
- El cron de `roy-vigilante.yml` solo dispara en `main` → hay que mergear para
  activarlo.

## Fuentes de datos (todas públicas salvo donde se indica)

NOAA SWPC · USGS FDSN · NASA OMNI2 (backcast) · NASA MSVOLSO2L4 (SO₂ volcánico) ·
Tomsk (Schumann) · IERS (LOD) · Yahoo Finance (BTC, keyless) ·
OpenWeatherMap (`OPENWEATHERMAP_KEY`) · NASA NEO (`NASA_API_KEY`, fallback DEMO_KEY) ·
ESA Copernicus vía eodag.

## Servicios systemd de usuario (sin sudo)

Todos los servicios viven en `~/.config/systemd/user/` y se gestionan con
`systemctl --user`. Las rutas fueron corregidas el 2026-10-28:

| Servicio | Descripción | Estado | Puerto |
|----------|-------------|--------|--------|
| `sentinel-omega.service` | Ciclo principal (launcher.py) | activo | — |
| `sentinel-omega-dashboard-api.service` | FastAPI API | activo | 8787 |
| `sentinel-omega-dashboard-dash.service` | **Dash/Plotly principal** (login + 17 tabs) | activo | **8128** |
| `sentinel-omega-dashboard-web.service` | React/Vite (legacy) | **disabled/inactive** (medido 2026-12-22) | — |
| `sentinel-omega-dashboard-spa.service` | SPA React ya compilada, servida por `dashboard/web/spa_server.py`; reenvía `/api/*` a 8787 (desde 2026-12-22) | activo | 5173 (127.0.0.1) |
| `sentinel-omega-dashboard.service` | Streamlit legacy | activo | 8510 (127.0.0.1) |
| `sentinel-omega-d8.service` + `-d8-snapshots.timer` | Espacio D8 estático; publica 14 endpoints de :8787 en `estado/snapshots/` cada 15 min | activo | 8179 (127.0.0.1) |
| `sentinel-omega-reconciliar-usgs.timer` | Corrección contra el catálogo USGS (`--reconciliar --dias 7`) | activo | 00:00 y 12:00 |
| `cloudflared-experto.service` | Túnel quick HTTPS → :8003 (Mini App); reescribe `TELEGRAM_WEBAPP_URL` en el `.env` del experto | activo | — |
| `medic-api.service` (de `/watchdog`) | MEDIC: observa y reporta | activo | 8788 (127.0.0.1) |
| `watchdog-latido.timer` (de `/watchdog`) | Latido Kali → Windows cada minuto | activo | — |
| `sentinel-omega-watchdog.service` | Watchdog red + agente | activo | — |
| `sentinel-experto.service` | Despachador de la cola → Telegram (bot @SismoBio_Bot) | activo | — |
| `sentinel-experto-web.service` | Web del dashboard Mini App (loopback) | activo | 8003 |
| `vigia-sentinel.service` | Dead man's switch del ciclo (sidecar Elixir) | activo | — |
| `vigia.service` | Dead man's switch del watchdog (sidecar Elixir) | activo | — |
| `sentinel-omega-scheduler.service` | Scheduler viejo (DUPLICA el launcher) | **disabled** | — |
| oneshot periódicos | `autofix` (4h) / `autofix-full` (diario 03:30) / `rutinas` (15min) / `mantenimiento` (00:45) / `onnx-retrain` (dom 03:00) / `aprendizaje` (dom 05:00) / `rebuild-watch` | timers activos | — |
| **familia `mantenimiento-*`** (timers **apagados**, medido 2026-12-15) | `cola-alertas` (5min) · `salud-servicios` (5min) · `digest-snapshot` (1h) · `modelos` (1h) · `tuneles` (15min) · `watchdog` (15min) · `dead-letter` (00:45) · `logs` (01:00) · `disco-db` (01:30) · `temporales` (dom 02:00) · `respaldos` (dom 03:00) | timers apagados | — |
| `chequeo-experto` | Chequeo del despachador (diario 00:30) | timer apagado | — |

**Dashboard principal:** 8128 (Dash/Plotly, el único en 0.0.0.0). Credenciales por entorno
(`DASH_USER`/`DASH_PASS`, sin defaults: regla 1). Medido el 2026-12-22: la SPA
(5173) y el Streamlit (8510) son legacy y escuchan **solo en 127.0.0.1**, así
que no dan acceso remoto directo; el React/Vite de desarrollo está apagado.
Las units instaladas llevan drop-ins `*.service.d/memoria.conf` con
`MemoryHigh` de 1-2 GB (GO del Capitán 2026-12-15); no están en el repo.

**Correcciones aplicadas 2026-10-28:**
- `WorkingDirectory` corregido de `%h/workspaces/sentinel_omega/sentinel_omega` y `__REPO_DIR__` a `/home/deamon/workspaces/sentinel_omega` en todos los `.service`
- `ExecStart` corregido de `%h/workspaces/.venv/bin/python` a `/home/deamon/workspaces/sentinel_omega/.venv/bin/python`
- `dashboard-web.service`: `WorkingDirectory` corregido a `sentinel_omega/infrastructure/dashboard/web` y `PATH` agregado para encontrar `npm`
- `dashboard-dash.service`: nuevo servicio para Dash/Plotly en 8128 (`WorkingDirectory=/home/deamon/Sentinel_Omega/sentinel_omega/infrastructure/dashboard/dash`)
- `watchdog.service`: `EnvironmentFile` es **`/home/deamon/.env.deamon`** (NO `deploy/.env`: verificado contra el unit instalado 2026-11-13 — el `WATCHDOG_STREAMLIT_CHECK=0` que vive en `deploy/.env` **no aplica**, el chequeo por puerto del Streamlit sigue activo en vivo). `WATCHDOG_RESTORE_UNITS` por defecto = `sentinel-omega,sentinel-omega-dashboard-api,sentinel-omega-dashboard-dash` (Dash 8128 principal). Además vigila red + heartbeat + `medic:8788` + `health:8789`
- `vigia-sentinel.service`: el 2026-10-28 se puso `/bin/true`; **hoy corre `/usr/bin/mix run --no-halt`** (medido 2026-12-22, el journal reporta «ok · último ciclo»)
- **`sentinel-omega-dashboard-api.service`**: `EnvironmentFile` es `/home/deamon/.env.deamon` (verificado contra el unit instalado 2026-11-13; las correcciones de rutas antiguas apuntaban a `deploy/.env`, que ya no se usa)
- **`eskdalemuir-procesa.service`**: `ExecStart` corregido de `/home/deamon/workspaces/.venv/bin/python` a `/home/deamon/workspaces/sentinel_omega/.venv/bin/python`

```bash
systemctl --user daemon-reload          # tras editar .service
systemctl --user restart sentinel-omega.service
systemctl --user restart sentinel-omega-dashboard-api.service
systemctl --user restart sentinel-omega-dashboard-dash.service
systemctl --user status <servicio>
journalctl --user -u <servicio> --no-pager -n 20
```

## 2. Timeout del ciclo y de Alfa-2 (eodag) — CRÍTICO

**El módulo `esa_sentinel.py` usa `eodag` (EODataAccessGateway) SIN timeout.** La llamada
a `dag.search()` puede colgarse indefinidamente esperando respuesta de la API de
ESA Copernicus, bloqueando todo el ciclo antes de llegar a `insert_ciclo()`.

**Historial de fixes (cada uno medido, no supuesto):**

| Fecha | Mecanismo | Por qué salió |
|---|---|---|
| 2026-10-28 | `signal.alarm(60)` + `Alfa2Timeout` (SIGALRM) | primer corte; chocaba con el manejo de señales del launcher |
| 2026-11-09 | thread con `join(60s)` → **180s** (6-9 llamadas API secuenciales × 15-20 s por zona × 3 zonas) | 60 s era menos que el tiempo típico de las búsquedas |
| 2026-11-12 (A1/P0-C) | **corte REAL del ciclo**: el ciclo corre en un worker daemon; el hilo principal hace `join(CYCLE_TIMEOUT_S)`; si el worker sigue vivo → heartbeat `cycle_timeout` + `sys.exit(1)` para que systemd reinicie limpio | el `threading.Event` anterior solo detectaba el timeout A POSTERIORI: 133 "Cycle failed" medidos (80×300 s + 53×420 s) y un `run_cycle()` colgado dejaba el launcher atascado para siempre |

**Estado vigente (verificado contra el código 2026-11-13):**
- `layer_runners.py` (bloque satellite): thread daemon + `join(timeout=180)`. Si eodag cuelga, el ciclo sigue sin datos satelitales (`Alfa-2 timeout (180s)` en el log). **Ya no hay `Alfa2Timeout` ni `signal.alarm` en Alfa-2.**
- `launcher.py`: `CYCLE_TIMEOUT_S = int(os.environ.get("SENTINEL_CYCLE_TIMEOUT_S", "420"))`. El worker corre dentro de `SentinelRepository.defer_commit()` (una transacción por ciclo, Turno 2). Al expirar: escribe `phase: "cycle_timeout"` en el heartbeat y sale con código 1 (`Restart=always` lo levanta). **El worker es daemon: sus fds/locks se liberan con el proceso.**
- Heartbeat con fases: `cycle_start` / `cycle_end` / `cycle_timeout` en `data/sentinel_omega_heartbeat.json`.

```python
# launcher.py — corte real del ciclo (resumen)
_worker.start()
_worker.join(timeout=CYCLE_TIMEOUT_S)
if _worker.is_alive():
    # heartbeat phase=cycle_timeout + sys.exit(1) → systemd reinicia
    ...
    sys.exit(1)
```

**Endpoints de verificación (levantados por el launcher, loopback):**
- `GET :8789/health` — heartbeat + `heartbeat_age_s` + `uptime_s` + `status`.
- `GET :8788/` — salud médica del sistema (watchdog).

**Verificar tras cada ciclo:** `TBL_CICLOS` con registro nuevo
(`SELECT id, timestamp FROM TBL_CICLOS ORDER BY id DESC LIMIT 1` — cada ~5 min,
ciclo de 300 s) y `journalctl --user -u sentinel-omega | grep -c "Cycle failed\|CYCLE TIMEOUT"`.

## 3. Concilio (consensus-expert-agent) — agente de uso general local

El Concilio vive en `/home/deamon/consensus-expert-agent/` y usa modelos locales
(Ollama) para resolver tareas con verificación por ejecución.

**Modelo `capitan-deamon`** (creado 2026-10-28, basado en `llama3.2:3b`):
- Inyecta la personalidad del Capitán desde `/home/deamon/Capitan.md`
- Tono español latino mexicano, verdad técnica, foco estricto, integridad de código
- Se creó con: `modelfiles/capitan-deamon.Modelfile` → `curl .../api/create`
- Se usa como `worker_model` del Concilio (reemplaza `concilio-investigador`)

**Cambios en `config.yaml` (2026-10-28):**
- `worker_model`: `concilio-investigador` → `capitan-deamon`
- `inject_sentinel_architecture`: `false` (sin memoria de Sentinel inyectada)
- `telegram_preload_sentinel_pack`: `false` (sin pre-carga de Sentinel)

**Cambios en `engine/orchestrator.py` (2026-10-28):**
- `_augment_system()` inyecta la personalidad del Capitán como system prompt base
  para TODOS los agentes (investigador, coder, optimizador)
- Carga `/home/deamon/Capitan.md` y lo antepone al system prompt de cada agente

**Cambios en `web_ui.py` (2026-10-28):**
- Quitado el panel de Sentinel Omega (modo solo lectura, comunicación segura)
- Quitados endpoints `/api/sentinel/health` y `/api/alerts/stats`
- Interfaz ahora es de uso general local, sin restricciones de miniapp
- 0 referencias a Sentinel en la página servida (HTTP 200, puerto 8002)

```bash
# Verificar modelo en Ollama
curl -s http://127.0.0.1:11434/api/tags | python3 -c "import sys,json; [print(m['name']) for m in json.load(sys.stdin).get('models',[])]"

# Probar el modelo capitan-deamon
curl -s http://127.0.0.1:11434/api/generate -d '{"model":"capitan-deamon","prompt":"Hola","stream":false}'

# Servicios del Concilio
systemctl --user status consensus-web.service        # puerto 8002
systemctl --user status consensus-telegram.service
```

## Alertas y reportes (canal: TELEGRAM — el correo se eliminó)

**El correo ya no existe.** `infrastructure/api/correo.py` se borró el
2026-09-15, `deploy/enviar_correos.py` despacha por Telegram, y las variables
SMTP están comentadas. `tbl_correo_salida` sigue en la base pero **cero código la
referencia**: vestigio, no canal. Se conserva a propósito (decisión del operador,
2026-09-27, «por si acaso»); está vacía y no se consulta. No la rellenes ni la
leas — si vuelve el correo, se decide entonces. Su DDL está en la bitácora. Si lees una versión de este archivo que dice
«canal: correo, Telegram en pausa», está desactualizada — corregido el 2026-09-27
contra el código, no contra la fecha del documento.

**El bot NO es de este repo.** Es **`@SismoBio_Bot`** (verificado contra `getMe`
el 2026-09-27, id 8460857489, y de nuevo el 2026-12-22 por huella: el
`TELEGRAM_BOT_TOKEN` de `~/.env.deamon` y el de `sentinel_experto/.env` son el
mismo y responden como @SismoBio_Bot). Lo despacha **`sentinel_experto/`**
(`sentinel-experto.service`), que es un **repo git aparte** (rama
`local/experto-v1`) e ignorado por este (`.gitignore`), con su propio `.env`.
`@IngZainos_bot` es el del watchdog y del Concilio (`TELEGRAM_WATCHDOG_TOKEN` en
`~/.env.deamon` y `TELEGRAM_BOT_TOKEN` en `/watchdog/.env`), canal distinto a
propósito. Consecuencias que importan:

- Sentinel es **solo saliente** — `sendMessage`/`sendPhoto`/`sendDocument`, sin
  `getUpdates` ni webhook, así que no compite con el poller de allá.
- Los comandos entrantes (`/start`, `/task`, `/audit`) viven **allá**, no aquí.
- `TELEGRAM_BOT_TOKEN` es **compartido**: rotarlo desde este repo rompe el otro.
  Coordinar antes. (Es el mismo token cuyos valores viejos se purgaron del
  historial de git el 2026-09-27.)

Rutinas del vigilante (hora MX=UTC-6): ciclo del Padre cada 2 h · Juez verifica
real vs predicción cada 4 h · reporte ejecutivo cada 6 h · comparativo diario
12am/12pm · semanal domingo 12:15pm · mensual fin de mes 12:30pm. La cimática
(`tbl_cimatica_patrones`) toma un snapshot de telemetría por ciclo: patrón nuevo
guarda todo, patrón repetido suma +1 a la frecuencia; cualquier alta/incremento
dispara la revisión del Padre y, si amerita, aviso por Telegram.

## Telegram — consenso Padre (2026-09-03)

- **Digest horario SIEMPRE** (`TG_DIGEST_MINUTES=60`): concentrado Fantasma,
  muro, telemetría, precursores, loop, **la vara del Juez** y **la habilidad
  medida de los ONNX**. No saltar la hora.
- **DOS rutas despachan el digesto, y comparten la marca.** Medido sobre los 18
  envíos reales del 2026-10-08: **11 del launcher** (`sentinel-omega.service`,
  cada ciclo) y **7 del oneshot de rutinas** (`deploy/enviar_correos.py`, cada
  15 min). Gana quien llegue primero a la hora, y por eso la marca compartida
  en `data/estado_digesto.json` es lo que hace cumplir la cadencia: con la
  marca en memoria, el oneshot la estrenaba en `0.0` en cada proceso y salían
  **4 digestos por hora** con el `60` declarado (2026-10-07). Al tocar esto,
  **no supongas cuál de las dos envía**: `journalctl --user -u
  sentinel-omega.service -u sentinel-omega-rutinas.service | grep "digest
  horario (sent"`. Verificado el 2026-10-08 sobreviviendo a un apagado COMPLETO
  del sistema.
- **Lo que el digesto dice de los modelos es su habilidad MEDIDA**, no que el
  archivo exista (2026-10-08). Antes ponía `✅ ALFA1 (791KB)` por
  `os.path.exists` y los ocho `.onnx` en disco no habían pasado nunca por la
  compuerta. Tres estados: aprobado con su AUC, negado con el motivo, y **sin
  medir** --- que no es ninguno de los dos. Sale de `models/models_meta.json`.
- **La vara del Juez va en el digesto** — OJO (2026-12-22): `get_vara_juez` y
  `get_model_status` existen en `consenso_vigilante.py` pero NADIE las llama;
  hoy la vara viaja por las plantillas y la MiniApp (`baseline.vara_viva`).
  La regla de fondo sigue: asertividad JUNTO a
  su ganancia, nunca una sola. Medido: ganancia 1,17× con asertividad 35,3 %
  contra **97,1 % de un bot que nunca alarma**.
- **Inmediato SOLO sin precedentes** (`is_unprecedented`): cimática NUEVO, firma nueva, muro kind nuevo, SYSTEM_DEAD. Precursores/firmas recurrentes → digest.
- Mini App: la sirve `sentinel-experto-web` en :8003 y la expone el túnel
  `cloudflared-experto` (quick tunnel; la URL cambia al reiniciar y el script
  reescribe `TELEGRAM_WEBAPP_URL`). El `/mini` del FastAPI (`api.py`) existe pero
  no es el que usa Telegram. Medido el 2026-12-22.
- Código: `infrastructure/messaging/consenso_vigilante.py`. `SENTINEL_DRY_RUN=1` no llama a la API de Telegram. No imprimir tokens.
