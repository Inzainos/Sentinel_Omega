# Changelog — Sentinel Omega

## [Unreleased] - 2026-12-22 (noche, 8) — Revisión de seguridad: Dash en solo lectura y escaneos que sí corren

Rama local `local/endurecer-1222` (worktree `wt_deamonx/sentinel-endurecer`), unida a
`local/drift-2026-11-12` y a la rama por defecto con #6 (`f9b1003`) y **desplegada el 2026-12-22 a
las 23:41 CST con GO del Capitán** (reinicio de `sentinel-omega-dashboard-dash`, PID 651 → 1965425,
sin errores). Verificado en producción: el Dash responde con su login y un callback del explorador
de tablas devuelve 100 filas de `TBL_CICLOS` (último ciclo 34023) por la conexión de solo lectura.

- **Primeros escaneos en un PR y en un push a la rama por defecto:** en #6 pasaron CodeQL y
  Bandit. Sobre `f9b1003`, 4 alertas de CodeQL (incluida la crítica de `agent_bridge.py`) y 78 de
  Bandit quedaron como corregidas. Abiertas: CodeQL 14 (6 altas, 8 medias) y Bandit 189. Las 6
  altas son falsos positivos o código que no corre:
  - `py/path-injection` en `/api/reportes` (×2): `Path(name).name` + solo `.md` en `estado/`.
  - `py/path-injection` en `d8/spa_server_d8.py`: `realpath` contra `snapshots/`, manejador de la
    biblioteca estándar y solo 127.0.0.1.
  - `py/clear-text-logging-sensitive-data` en `assertivity.py` (lat/lon de nodos sísmicos) y en
    `archive/2026-11-10/ssn_catalogo.py` (archivado, no corre).
  - `py/incomplete-url-substring-sanitization` en `tests/test_redact.py` (una prueba).
  Las 8 medias son `py/stack-trace-exposure` del API (mensaje de la excepción, solo 127.0.0.1).
- **Ramas:** se borró en GitHub la rama del PR #1 de Dependabot y en local las 7 ramas de diciembre
  anteriores a la reescritura (el contenido de cada punta es idéntico a un commit de la rama de
  trabajo). Quedan sin tocar `dev`, `test`, `backup-prod-before-reset-20260822-115046` y
  `local/recuperacion-datos-2026-09-limpia`, que tienen commits propios.

- **Escaneos que no corrían.** CodeQL y Bandit se disparaban con push o PR a `main`, que en este
  repo no existe (la rama por defecto es `local/recuperacion-datos-2026-09`): solo corría el cron
  semanal, y ningún push ni PR del 2026-12-22 se analizó. Las 69 alertas abiertas de code scanning
  venían de análisis del 17-18 dic sobre `419e3cc`, anterior a #3. Ahora apuntan a la rama por
  defecto y tienen `workflow_dispatch` para correrlos a mano.
- **Diagnóstico de esas alertas contra el código actual:**
  - CodeQL crítica `py/command-line-injection` en `agent_bridge.py`: ya no aplica; el módulo dejó de
    lanzar procesos y habla con Ollama por HTTP.
  - CodeQL altas `py/path-injection` en `/api/reportes`: falso positivo (`Path(name).name` + solo
    `.md` dentro de `estado/`; no hay forma de salir de la carpeta).
  - CodeQL altas `py/clear-text-logging-sensitive-data`: falsos positivos (`assertivity.py` registra
    lat/lon de nodos sísmicos; `ssn_catalogo.py` ya no existe).
  - CodeQL medias `py/stack-trace-exposure` (7): el API devuelve el mensaje de la excepción
    (`str(exc)`), no la traza, y escucha solo en 127.0.0.1. Riesgo bajo; no se cambió.
  - Bandit local sobre el código de hoy (1.9.4, mismos parámetros que el workflow): 191 MEDIUM+, de
    ellas 178 B608 (SQL armado con texto). Revisadas las de las superficies web (API y Dash): todas
    usan nombres del código o listas blancas (`DATA_LAKE_TABLES`) y `?` para los valores. Los
    B602 `shell=True` son de `deploy/rebuild_watchdog.py` con órdenes fijas; el B102 `exec` es el
    esquema embebido de `schema.py`; el B104 es el Dash en 0.0.0.0, decisión documentada (acceso
    remoto con login).
- **Endurecimiento: el Dash abre la base en solo lectura.** Es la superficie más expuesta (0.0.0.0) y
  no escribe nada, pero `get_conn` abría en lectura y escritura. Ahora `file:…?mode=ro`, segunda
  barrera además de las listas blancas. `test_dash_solo_lectura.py` (2; la de escritura fallaba con
  el código viejo). Verificado contra la base real (WAL): lee tablas y vistas (`TBL_CICLOS`,
  `v_out_vara_viva`, `view_lag_anticipacion_bot`, `tbl_delta_cross`) y la escritura se rechaza.
  Pruebas del Dash en `.venv_unified`: 14 en verde.
- Suite completa en copia congelada: 2,240 pruebas (2,238 + 2); solo fallan las 2 de alfa2.

## [Unreleased] - 2026-12-22 (noche, 7) — Storybook 8 → 11 y `react-is` declarado (GO del Capitán)

Rama local `local/storybook-1222` (worktree `wt_deamonx/sentinel-storybook`). Cierra las 3 alertas
de Dependabot que quedaban tras #3 (`minimatch` ×2 y `uuid`, cadena de storybook 8).

- **Salto por versiones mayores, con la migración oficial** (`npx storybook@9 upgrade`, luego @10 y
  @11.1.0; storybook no deja saltar más de una). Quedan `storybook`, `@storybook/react-vite`,
  `addon-docs`, `addon-links` y `addon-a11y` en 11.1.0. Essentials, interactions y `@storybook/test`
  se fueron porque desde la 9 están en el núcleo. `main.ts` sin `docs.autodocs` (obsoleto); en
  `preview.tsx`, `backgrounds.options` + `initialGlobals` sustituyen a `values`, `default` y
  `defaultValue` (mismo fondo «deep» y tema «dark»), y el tipo `Preview` viene de
  `@storybook/react-vite`.
- **Lo que la migración agregó sin pedirlo, y se quitó:** `@storybook/addon-mcp` (expone storybook a
  agentes de IA desde el servidor de desarrollo), `eslint-plugin-storybook` con su cambio en
  `eslint.config.js`, `storybook.lock`, y la migración «skills» de la 11: un bloque de instrucciones
  para agentes en el `AGENTS.md` de la raíz, `skills-lock.json` y 6 skills copiadas en `.claude/skills/`
  y `.agents/skills/` (todo dentro del worktree; nada fuera de él). Storybook manda telemetría
  anónima de uso por defecto; las compilaciones de esta tarea corrieron con
  `STORYBOOK_DISABLE_TELEMETRY=1`.
- **Defecto destapado: faltaba declarar `react-is`.** `recharts` 3.10.1 lo pide como dependencia de
  pares, y con `--legacy-peer-deps` npm no la instala; llegaba de rebote (17.0.2) por `pretty-format`,
  de las herramientas de prueba de storybook 8. Al quitarlas, la SPA dejó de compilar («Rollup failed
  to resolve import "react-is"»). Se declara `react-is` ^18.3.1, la de nuestro React 18.3.1.
- **Verificado:**
  - `npm audit`: **0 en total** (antes 7 moderadas de desarrollo); producción 0.
  - Storybook 11 compila con las mismas 44 entradas que la 8 (37 historias y 7 páginas de
    documentación), y las 37 historias pintan igual en Chromium. Las 4 de `KpiGauge` diferían solo
    por el instante de su animación; con `animate:false` salen idénticas.
  - La SPA (`index-6NSxiE8b.js`, distinto por `react-is` 18) pinta igual que producción en las 12
    pestañas (texto idéntico salvo números vivos) y sin errores. Pruebas de la SPA en verde.
- No hay que desplegar nada para cerrar las alertas: el `dist/` de producción sigue sirviendo; la
  próxima compilación en producción usará `react-is` 18.
- **Telemetría de storybook apagada** en `main.ts` (`core.disableTelemetry: true`). Verificado con
  `STORYBOOK_TELEMETRY_DEBUG=1`: sin el cambio, compilar preparaba los eventos «boot» y «build»; con el
  cambio, ninguno. Storybook la trae encendida por defecto.
- Unido a la rama por defecto con #4 (`95aa144`): Dependabot queda en 17 alertas corregidas y 0
  abiertas. #3 (`65d4fa2`) había unido los 67 commits anteriores.

## [Unreleased] - 2026-12-22 (noche, 6) — Investigación y limpieza de los defaults del histórico de Delta (GO del Capitán)

- **Investigación (solo lectura).** Los 1,900 `sentiment_coupling` y los 843 `composite_score` en
  0.0 exacto de `tbl_delta_cross_historico` eran todos defaults escritos como dato:
  - **820 filas vacías** (2026-07-24 → 2026-09-10): completitud 0, sin acoplamientos, Kp, Trends
    ni SPY; sentimiento 0.0, composite 0.0, confianza fija 0.15 y régimen «EQUILIBRIUM». Delta
    escribía la fila sin datos; hoy el filtro «refusing junk» del repositorio la rechaza.
  - **1,080 ceros de sentimiento** (septiembre → 2026-12-15 18:00): el defecto H20-F4 (el launcher
    no pasaba el sentimiento y la tabla ponía su default 0.0). 810 en días que también tienen horas
    con valor real (la alternancia por hora); 270 en días sin otro valor. Los 17 últimos son las 42 h
    entre el commit de H20-F4 y el reinicio que lo cargó. El sentimiento es |FGI−50|/50 y en ningún
    día con FGI medido del periodo el índice valió 50.
  - **23 filas** (octubre-noviembre) con composite 0.0, confianza 0.0 y régimen «»: los `.get(…,
    0.0)` del launcher corregidos en `a876bba`.
  - Corrección: las firmas leen `tbl_delta_cross` (la tabla viva), no el histórico. El histórico es
    un archivo (el mantenimiento le pasa las filas viejas); ningún cálculo vivo ni el tablero lo
    leen y `historico.py` nunca se corrió. Estos ceros no cambiaban el sistema en vivo.
- **Limpieza** (2026-12-22 19:44:05 CST, una transacción; los conteos de antes tenían que ser
  exactamente 820 / 1,080 / 23 o se abortaba):
  - A) 820 filas vacías: sentimiento, composite y confianza → NULL; régimen → «INCOMPLETE» (la regla
    actual para completitud baja). La completitud 0 se conserva: es honesta.
  - B) 1,080 ceros de sentimiento → NULL.
  - C) 23 filas: composite, confianza y régimen «» → NULL.
  - Después: 0 ceros de sentimiento, composite, confianza y acoplamientos en el histórico; mismas
    2,678 filas.
- **Respaldo:** `_trabajo/respaldos/delta-historico-antes-defaults-20261222/delta_cross_historico.db`
  (verificado con conteo y SHA-256 de todas las filas; `integrity_check` ok), con el script y
  `limpieza.log`. El ciclo de las 19:45 escribió normal.
- **Corrección sobre el régimen (al preparar el cambio).** «» NO es un default engañoso: es el valor
  canónico de «sin régimen» que fijó D9 (H-FETCH, 2026-12-10: DDL `regime_label TEXT DEFAULT ''`,
  default del repositorio y `(regime_label or "")`; «se documenta, no se cambia»). Un texto vacío no
  se lee como medición, a diferencia de un 0.0. Por eso el launcher NO se cambia. Pero el paso C de
  esta limpieza pasó a NULL el régimen «» de 23 filas y el histórico quedó con dos formas de «sin
  régimen» (23 NULL, 7 «»), contra D9. No afecta nada en vivo (el histórico no lo lee ningún cálculo
  ni el tablero). **Corregido con GO del Capitán** (2026-12-22 20:17:08 CST): las 23 marcas de
  tiempo salieron del respaldo y su régimen volvió a «» en una transacción que exigía exactamente 23
  (`restaurar_regimen_d9.py` y su bitácora, junto al respaldo). Después: 0 regímenes NULL, 30 «»
  (todo «sin régimen» con el valor de D9) y los ceros siguen limpios.

## [Unreleased] - 2026-12-22 (noche, 5) — Limpieza de los 0.0 inventados en el cruce de Delta (GO del Capitán)

- **Qué:** los 0.0 exactos de `schumann_coupling`, `geomagnetic_coupling` y `cross_coupling` pasan a
  NULL en `tbl_delta_cross` y `tbl_delta_cross_historico`. Eran «sin dato» escrito como
  «correlación cero» (el viejo «sin pares = 0.0» de `cross.py` y el `.get(k, 0.0)` del launcher):
  una correlación de Pearson, o un promedio de |r|, que dé 0.0 exacto no ocurre en la práctica.
  `signature_engine` promedia estas columnas para los rasgos `delta_*_coupling` de las firmas.
- **Cuánto** (2026-12-22 19:34:22 CST, una sola transacción, `BEGIN IMMEDIATE`):
  - `tbl_delta_cross` (43 filas): `schumann_coupling` 20 → NULL.
  - `tbl_delta_cross_historico` (2,678 filas): `schumann_coupling` 1,019, `geomagnetic_coupling` 939 y
    `cross_coupling` 939 → NULL.
  - Antes del COMMIT el script comprobó que cada cero pasó a NULL, que no cambió el número de filas y
    que los demás NULL seguían iguales. Después, por fuera: 0 ceros exactos en las tres columnas de
    las dos tablas.
- **No se tocaron:** `sentiment_coupling` (1,900 ceros en el histórico; un 0.0 real es posible con
  FGI = 50, aunque muchos serán el viejo default que corrigió H20-F4) y `composite_score` (843
  ceros). Quedan para medir aparte.
- **Respaldo:** `_trabajo/respaldos/delta-cross-antes-ceros-20261222/delta_cross_tablas.db` (las dos
  tablas completas, verificadas contra la base con conteo y SHA-256 de todas las filas;
  `integrity_check` ok), con el script y su bitácora (`limpieza.log`). Revertir: copiar de vuelta
  los valores desde ese archivo por `timestamp_blk`.
- El ciclo siguiente (19:35) escribió normal (schumann 0.2956, geo 0.3255, cross 0.3302), sin errores
  ni bloqueos.

## [Unreleased] - 2026-12-22 (noche, 4) — `tbl_delta_cross`: el launcher ya no inventa 0.0

Rama local `local/delta-cross-null-1222` (worktree `wt_deamonx/sentinel-schumann`), unida con
fast-forward a `local/drift-2026-11-12` y **desplegada el 2026-12-22 a las 19:29 CST con GO del
Capitán** (reinicio de `sentinel-omega.service`, PID 1512518 → 1523553, arranque 19:29:47, sin
errores). Primer ciclo (19:30:04): la fila de la hora en `tbl_delta_cross` con los valores de los
dos escritores (schumann 0.2953, geo 0.3258, cross 0.334, composite 0.537), sin «sin pares
válidos» ni «refusing junk». El caso sin dato (NULL) no se ve en vivo mientras Schumann se calcula;
lo cubren las pruebas. Revertir: `git revert` del commit y reiniciar el launcher.

- **Hallado al verificar en producción el arreglo de la amplitud.** La primera fila tras el reinicio
  trajo `schumann_coupling = 0.295`, pero las anteriores tenían 0.0, no NULL. `data_pipeline` deja
  fuera del caché de Delta todo acoplamiento no finito (D4, «no zero write»); el launcher
  (`_log_cycle_summary`) lo leía con `delta_cache.get("schumann_coupling", 0.0)` y lo volvía a
  escribir como 0.0. Los dos escritores hacen INSERT OR REPLACE sobre la misma hora y gana el último:
  la base guardaba «correlación cero» donde no había dato (regla 7). Igual con `geo_coupling`,
  `cross_coupling`, `composite_score`, `confidence` y `data_completeness`. Es el mismo patrón que
  H20-F4 corrigió solo para el sentimiento. Ahora van sin default: sin dato = None = NULL.
- **Medido en la base viva (solo lectura):** `tbl_delta_cross` (43 filas desde el 2026-12-21) tiene
  20 con `schumann_coupling = 0.0`, 22 NULL y 1 real. `tbl_delta_cross_historico` (2,678 filas desde
  2026-07-24) tiene 1,019 con `schumann_coupling` exactamente 0.0 (316 positivos) y 939 con
  `geomagnetic_coupling` y `cross_coupling` exactamente 0.0: la huella del viejo «sin pares =
  0.0» que el propio `cross.py` documenta. `signature_engine` promedia esas columnas para los rasgos
  `delta_*_coupling` de las firmas. **No se tocaron:** limpiar el histórico es decisión del Capitán.
- Pruebas: `test_delta_cross_sin_cero_inventado.py` (3), con el patrón de `test_h20f4_sentiment`;
  dos fallaban con el código viejo (`0.0 is None`). Mutación: volver el default de Schumann a 0.0;
  cae. Barrido: no queda otro `.get(…, 0.0)` sobre acoplamientos o valores de Delta.
- Suite completa en copia congelada: 2,238 pruebas (2,235 + 3); solo fallan las 2 de alfa2.

## [Unreleased] - 2026-12-22 (noche, 3) — Delta: el cruce Schumann→mercado vuelve a calcularse

Rama local `local/schumann-amplitud-1222` (worktree `wt_deamonx/sentinel-schumann`), unida con
fast-forward a `local/drift-2026-11-12` y **desplegada el 2026-12-22 a las 19:16 CST con GO del
Capitán** (reinicio de `sentinel-omega.service`, PID 677 → 1512518, arranque 19:16:22, sin errores).
Primer ciclo: «Delta enriquecido: composite=0.5375, cross_coupling=0.3363, completeness=1.0» (antes
~0.545 / ~0.362), `tbl_delta_cross` guarda `schumann_coupling = 0.295` y 0 avisos «sin pares válidos
para {'schumann_amplitude'}» desde el reinicio. Revertir: `git revert` del commit y reiniciar el
launcher.

- **Defecto (regla 7, default benigno).** `core/delta_enriched/fetchers.py` convertía la actividad
  de Tomsk con `max(0.05, act/100)` en sus cuatro rutas (corte diario, WPC, LOCF de la base y serie
  diaria). El 0.05 venía de la escala fabricada (>30 %); la actividad real va de ~1.7 a ~8 %, así
  que el piso aplanaba todo día por debajo de 5 %. Medido en producción: en la ventana viva de 14
  días (2026-12-09 → 23) los 14 valores salían en 0.05 exacto, la serie era constante, Pearson
  daba NaN y el cruce registraba «sin pares válidos para {'schumann_amplitude'}» en cada ciclo (982
  + 1,150 + 84 veces en los logs desde el 2026-12-11). Era intermitente: el histórico
  `tbl_delta_cross_historico` sí tiene `schumann_coupling` en 1,335 de 2,678 filas (la última el
  2026-12-20 10:00), las ventanas que incluían algún día con 5 % o más.
- **Arreglo.** Una sola conversión, `_amplitud_de_actividad` (= `act/100`, sin dato = NaN), en las
  cuatro rutas. `test_cross_h20.py::test_schumann_from_diario_14_dias` fijaba el defecto
  («2.17 → 0.05») y se corrige a 0.0217.
- **Verificado con datos reales** (código nuevo, base de producción en solo lectura): la serie de
  14 días tiene 14 valores distintos (0.0169 a 0.0498) y el cruce contra el VIX y BTC diarios
  guardados da `schumann_coupling` 0.417 (r 0.403 con el VIX, −0.431 con el retorno de BTC,
  n = 13-14). Con n = 14 un r de 0.4 tiene p ≈ 0.15: es contexto, no habilidad.
- **Efecto en el voto.** Delta modula su confianza con `composite_score` (opción A de H06), que
  suma 0.30 × `composite_coupling`. Con los valores vivos del 2026-12-21 (geo 0.2476, sentimiento
  0.72) el acoplamiento compuesto pasaría de 0.444 (renormalizado sin Schumann) a ~0.434 y el
  `composite_score` cambiaría ~−0.003. La señal de Delta (WATCH/NEUTRAL) la decide el miedo de
  mercado y no cambia. `delta_schumann_coupling` de las firmas vuelve a tener dato en vivo.
- Pruebas: `test_schumann_amplitud_sin_piso.py` (3), con la actividad real de diciembre; las tres
  fallaban con el código viejo (la serie salía en 0.05 y el cruce en NaN).
- **Prueba intermitente corregida** (`test_vivo_igual_que_entrenamiento.py`). Fijaba `AHORA` al
  importar el módulo y el vivo toma la hora al correr: si la suite cruza un cambio de hora entre las
  dos (tarda ~4.5 min), las ventanas quedan desfasadas una hora y fallaban alfa1, beta2, loki y
  omega sin que el código tuviera nada (visto en la suite de esta rama; reproducido a voluntad
  corriéndola con `AHORA` una hora atrás). Ahora compara contra la misma hora y el mismo nodo que usó
  el vivo (espía sobre `extraer_features_ventana`) y sigue exigiendo el nodo 7 y la hora actual (o
  la siguiente). Mutaciones: nodo equivocado y hora 6 h atrás; las dos caen.
- Suite completa en copia congelada: 2,235 pruebas (2,232 + 3); solo fallan las 2 de alfa2.
- **Dependencias de desarrollo de la SPA** (`npm audit fix`, sin cambios mayores; solo cambia el
  lockfile): 17 → 7 avisos, ninguno alto. `ws` 8.23.4 (era alta), `eslint` 10.17.0,
  `typescript-eslint` 8.77.0 y `postcss-selector-parser` 6.1.6. Quedan 7 moderadas, todas de la
  cadena de storybook (`uuid`, `glob`, `minimatch` y los paquetes de storybook), que piden saltar de
  storybook 8 a 11. El compilado sale idéntico byte a byte al de producción (`index-Bjhf8n49.js`):
  no hay que desplegar nada por esto. Dependencias de producción: 0.

## [Unreleased] - 2026-12-22 (noche, 2) — SPA: números redondeados y sin ceros de calma inventados

Rama local `local/fantasma-eje-1222` (worktree `wt_deamonx/sentinel-fantasma-eje`), unida con
fast-forward a `local/drift-2026-11-12` y **desplegada el 2026-12-22 a las 18:15 CST con GO del
Capitán**: respaldo en `_trabajo/respaldos/spa-dist-antes-eje-20261222` (comparado, idéntico),
SPA compilada aparte (`index-Bjhf8n49.js`, el mismo hash del worktree) y cambiada con `mv`. Sin
reinicio de servicios. Verificado en producción: 12 pestañas sin errores y sin números de 6+
decimales; FANTASMA 6.89, eje 0-90, Umbral rentable 0.091. Revertir:
`mv dist dist-roto && cp -a _trabajo/respaldos/spa-dist-antes-eje-20261222 dist`.

- **Eje del Fantasma:** el tope era `max(valor, 77.7) × 1.15` = 89.35499999999999 y recharts lo
  ponía tal cual como última etiqueta. `lib/fantasma.ts` (`dominioFantasma`) lo redondea hacia
  arriba a la decena: el eje queda 0 / 30 / 60 / 90.
- **Barrido de hermanos** (Chromium sobre las 12 pestañas, buscando números con 6 o más
  decimales):
  - Tarjeta FANTASMA de Principal: `Number(data?.fantasma?.value ?? 0)` daba «6.915844672567268»
    y un 0 de calma sin dato; ahora `fmtNum` (2 decimales, «—» sin dato).
  - Tarjeta MURO de Principal: `walls_active ?? 0` pintaba «0 / 4» sin dato; ahora `fmtNum(…, 0)`.
  - `Sparkline` (el `<title>` de las barras, p. ej. Predicciones «SISMO_M7 · dias:
    9.181623931623932»): hasta 2 decimales, como ya hacía el pastel del mismo archivo.
  - Padre+Juez, «Umbral rentable»: `String(0.09090909090909091)` → `fmtNum(…, 3)` = 0.091.
  - Queda sin tocar `PresentacionTab` (`Number(n ?? 0)` en los conteos por nivel de riesgo: la
    clave existe solo si el API trae el conteo).
- Pruebas: 4 casos nuevos en `test_spa_fantasma_principal.py` (10 en total). Mutaciones: 4 del tope
  del eje y 1 de la tarjeta; todas caen.
- Verificado en el puerto de prueba 5199 contra el API vivo: 12 pestañas sin errores y sin
  números largos; FANTASMA 6.91, MURO 1 / 4, eje 0-90, Umbral rentable 0.091, «SISMO_M7 · dias:
  9.18».
- Suite completa en copia congelada: 2,232 pruebas (2,228 + 4); solo fallan las 2 de alfa2.

## [Unreleased] - 2026-12-22 (noche) — Principal con la hora real del Fantasma, la escala del motor y 0 vulnerabilidades en las dependencias de producción de la SPA

Rama local `local/spa-deps-fantasma-1222` (worktree `wt_deamonx/sentinel-spa-fantasma`), unida con
fast-forward a `local/drift-2026-11-12` y **desplegada el 2026-12-22 a las 17:16 CST con GO del
Capitán**.

- Despliegue: respaldos en `_trabajo/respaldos/spa-dist-antes-fantasma-20261222` (comparado,
  idéntico) y `_trabajo/respaldos/ask_faq-antes-20261222.py`; SPA compilada aparte
  (`index-CZkZ5l4D.js`, el mismo hash del worktree) y cambiada con `mv`, conservando
  `auditoria_delta.json` y los assets anteriores; `sentinel-omega-dashboard-api` reiniciado para
  el FAQ (PID 681 → 751163, `/api/health` 200 al segundo, sin errores en el journal). Launcher,
  Dash, SPA, Streamlit, watchdog y experto no se tocaron.
- Verificado en producción: `POST /api/ask` por 5173 devuelve los textos nuevos (escala del motor,
  muro de 4 frentes, pisos 2.5/5.5/M6); las 12 pestañas con el compilado nuevo y sin errores;
  Principal con la escala del motor y el Fantasma de 13:30 a 17:16 con hora real.
- Revertir: `mv dist dist-roto && cp -a _trabajo/respaldos/spa-dist-antes-fantasma-20261222 dist`
  y `ask_faq.py` desde su respaldo + reinicio del API.

- **Eje del Fantasma inventado.** Principal armaba el tiempo con `performance.now()/1000`
  (segundos desde que cargó la página) y la gráfica lo leía como milisegundos de 1970: todas las
  etiquetas decían «17:59» (31-dic-1969 en hora de México). Además `Number(r.fantasma ?? 0)`
  pintaba como calma un ciclo sin Fantasma (regla 7). Nuevo `lib/fantasma.ts`
  (`fantasmaDesdeCiclos`): hora real del ciclo, orden cronológico, ciclo sin dato omitido. Medido
  en un puerto de prueba contra el API vivo: el eje va de 13:00 a 16:46 y se ve el hueco real
  14:50 → 15:36 del reinicio de la máquina.
- **Escala del Fantasma.** El motor clasifica con `RISK_THRESHOLDS` 11.5/28.6/77.7 (percentiles
  50/90/98) y la gráfica ya dibujaba esas rayas, pero el texto de Principal decía la escala V32
  («LOW >5 … CRITICAL ≥30», con el signo al revés), igual que `CLAUDE.md` y el FAQ del tablero.
  Corregidos los tres.
- **FAQ del tablero (`ask_faq.py`, lo sirve `/api/ask`):** además de la escala (dos respuestas),
  el muro decía «de los 5 Eventos» con el financiero (son 4 frentes desde el 2026-11-12), los
  sismos decían «mide desde 3.3, alerta desde M4.5» (mide desde 2.5, firma desde 5.5, el Padre
  avisa desde M6) y el Juez definía la asertividad con los contadores de `TBL_PESOS_BOTS` (la
  vara de hoy: aciertos / ventanas juzgadas, con el bot mudo y la ganancia al lado).
- **Dependencias de la SPA:** `react-router-dom` 6.30.6 → 7.18.8 (4 avisos: open redirect en
  `<Link>`/`useNavigate`, ReDoS en `matchPath`, dos de SSR que no aplican; la SPA solo usa
  `BrowserRouter`, `Routes`, `Route`, `Navigate` y `NavLink`, que no cambian en v7, y React es
  18.3.1). `cross-spawn` 7.0.6 → 7.1.2 dentro de su rango (entra por `cross-env`, que
  `@react-three/drei` declara como dependencia; solo Windows, no llega al navegador).
  `npm audit --omit=dev`: **0**. Quedan 17 solo de desarrollo (eslint, storybook y sus
  dependencias). Corrección: el reporte anterior ponía `uuid` en el código de la SPA; solo lo usa
  storybook.
- Pruebas: `test_spa_fantasma_principal.py` (6), con las cifras tomadas del código
  (`RISK_THRESHOLDS`, `MIN_MAGNITUD_*`). 10 mutaciones, las 10 caen (una sobrevivía —el «6»
  suelto del piso de alerta— y se endureció el caso).
- Verificado en el puerto de prueba 5199: las 12 pestañas sin errores; Principal con la escala
  del motor, el Fantasma con hora real y el muro con sus 4 frentes. Las respuestas nuevas del FAQ,
  con `answer_question` de verdad.
- Suite completa en copia congelada: 2,228 pruebas (2,222 + 6); solo fallan las 2 de alfa2.

## [Unreleased] - 2026-12-22 (tarde) — SPA: Principal ya no truena con el muro, y vite 6.4.6

Rama local `local/deps-vite-1222` (worktree `wt_deamonx/sentinel-deps-vite`), unida con
fast-forward a `local/drift-2026-11-12` y **desplegada el 2026-12-22 a las 16:34 CST con GO del
Capitán**. Sin subir a GitHub.

- Despliegue: respaldo del `dist/` anterior en `_trabajo/respaldos/spa-dist-antes-muro-20261222`
  (comparado, idéntico); `npm ci --legacy-peer-deps` y compilado en `dist-nuevo/` (mismo hash
  que en el worktree, `index-BsXvJP4P.js`), luego cambio de carpeta con `mv`: la SPA nunca se
  quedó sin archivos. Se conservaron `auditoria_delta.json` (copia suelta; D8 sirve la suya
  desde `d8/`) y los assets anteriores, para que un `index.html` viejo en caché siga cargando.
  `spa_server` sirve del disco: sin reinicio de servicios.
- Verificado en producción (5173, Chromium headless): las 12 pestañas con el compilado nuevo y
  sin errores; Principal pinta el muro (44 barras, 4 frentes), asertividad 68.0 %, mudo 80.5 %,
  ganancia 0.84x, muro 1/4. `/api/health` y `/api/muro` responden JSON por el reenvío.
- Revertir: `mv dist dist-roto && cp -a _trabajo/respaldos/spa-dist-antes-muro-20261222 dist`.
- Con `!src/lib/` apareció un archivo que el `.gitignore` tapaba: `src/lib/ui.ts`
  (2026-10-23), sin git y sin quien lo importe. No se tocó.

- **Principal tronaba entera en producción** con «Cannot read properties of undefined (reading
  'Geofísico')». Se vio en Chromium headless (`--dump-dom`) sobre el `dist/` de producción
  (`index-qq5f2y8I.js`, el mismo hash al recompilar con vite 5). Causa: desde `218c065`
  (2026-11-12) Principal le pasaba a `MuroChart` las filas de `/api/ciclos`, que traen
  `muro_walls_active` pero no el objeto `walls` que la gráfica lee. Mientras la SPA no llegaba
  al API la lista venía vacía («Sin datos del Muro») y no se veía; el reenvío de `/api` de hoy
  trajo los datos y lo destapó. Las otras 11 pestañas no fallaban.
  - Arreglo: el muro sale de `/api/muro` (`TBL_MURO_EVENTOS`) con `lib/muro.ts`
    (`muroDesdeApi`, función pura): los 4 frentes que votan, el tiempo en ms, el total es
    `walls_active` del muro (no la suma de barras: antes del 2026-11-12 contaba el financiero) y
    un frente sin dato se omite, no se pone en 0.
  - Verificado de punta a punta en un puerto de prueba (5198, `spa_server` del worktree con el
    `dist/` nuevo, API vivo en solo lectura): Principal pinta, 44 barras del muro con los 4
    frentes, asertividad global 68.0 %, bot mudo 80.5 %, ganancia 0.84x, 0 errores en las 6
    pestañas revisadas.
  - Pruebas: `test_spa_muro_principal.py` (4). Transpila `muro.ts` con el `esbuild` de la SPA y
    lo corre con Node (el Node de Debian viene sin TypeScript nativo; requiere el
    `node_modules` de la SPA). 5 mutaciones, las 5 caen (una sobrevivía —total = suma de
    barras— y se añadió el ciclo con el financiero).
- **`.gitignore` de la SPA:** la regla `lib/` de la plantilla de Python tapaba `src/lib/`
  (`api.ts` y `utils.ts` habían entrado forzados); `muro.ts` se habría quedado fuera de git sin
  aviso. Se añade `!src/lib/`. Hoy no hay otro archivo de `src/` ignorado.
- **vite 5.4.21 → 6.4.6.** Las 12 alertas de Dependabot (2 críticas) son de `main`; en esta rama
  `esbuild` (0.25.12) y `source-map-js` (1.2.2) ya estaban corregidos y solo quedaba vite (el
  esbuild 0.21.5 anidado bajo vite 5 también se va). 6.4.6 es la mínima corregida y aguanta el
  `@vitejs/plugin-react` 4.7 actual; Dependabot proponía saltar a la 8. Las 12 pestañas pintan
  igual con vite 5 y con vite 6 (texto idéntico salvo números vivos). Las alertas de GitHub no
  se cierran hasta que esto llegue a `main` (decisión del Capitán).
- **Pendiente, no tocado:** `npm audit` marca 20 más que GitHub aún no lista (`react-router`
  alta y `uuid` moderada van en el código de la SPA; `cross-spawn` crítica, `ws`, `glob`,
  `minimatch`… solo en eslint/storybook). El eje de tiempo del Fantasma en Principal se arma con
  `performance.now()`, no con la hora del ciclo: todas sus etiquetas dicen la misma hora.
- Suite completa en copia congelada: 2,222 pruebas (2,218 + 4); solo fallan las 2 de alfa2 que
  piden la base real.

## [Unreleased] - 2026-12-22 — Historial reescrito para poder subir la rama (GO del Capitán)

- GitHub rechazó subir `local/drift-2026-11-12`. El commit «Initial state for H-CL
  application» (2026-12-03) había metido al historial dos copias de la base de 3.0 y
  2.3 GB: `data/SENTINEL_OMEGA_PRO.db.vacuum-2026-11-12` y `…-paso26`. Otro commit las
  borró el 2026-12-15, pero seguían en el historial, y el límite de GitHub es 100 MB.
- Se reescribieron los 43 commits locales que no estaban en GitHub, quitando SOLO esos dos
  archivos. El árbol final, los mensajes, los autores y los 5 merges quedaron iguales;
  cambiaron los hashes. Por ejemplo, `23abde4` → `7737758`, `26bc2c0` → `bb5ff9b` y
  `a3119e1` → `969e8f7`.
- La punta vieja se conserva en la rama local `respaldo/drift-antes-reescritura-20261222`
  y no se sube. Las citas a hashes viejos en la documentación se actualizaron.

## [Unreleased] - 2026-12-22 — Decisiones del inventario (Capitán): el Juez entero y protegido

Las decisiones, con su evidencia, están en `_trabajo/investigaciones/INVENTARIO-TABLAS-2026-12-22/DECISIONES.md`.

- **`TBL_JUEZ_AUDITORIA` se queda entera, con vistas por bot y triggers.**
  - Vistas por bot: `view_juez_auditoria_<bot>`, por el índice `idx_juez_bot_id`.
  - Nuevo `infrastructure/database/juez_guardas.py`, dentro de la migración v12. Hasta
    hoy ningún trigger protegía la fase viva (medido); ahora la base prohíbe dos cosas:
    borrar una fila viva y volver a resolver una fila viva ya resuelta.
  - Revisado en el código: los borrados del rebuild, del entrenamiento en paralelo y del
    backtest filtran por fases de entrenamiento. Los tres UPDATE legítimos siguen
    permitidos: resolver una PENDIENTE, sumar `$.ciclos` y pasar viva → `pre_*`.
  - Pruebas: `test_juez_guardas.py` (5), con 6 mutaciones y las 6 caen. La suite completa da
    2,218 pruebas y solo fallan las 2 de alfa2: ninguna prueba del Juez choca con los triggers.
    `test_por_modelo::test_el_juez_no_se_parte` se rehízo para la decisión.
- **`TBL_PRECURSORES_COSMICOS` se queda como foto del ciclo.** No se puede rehacer: en 30
  días difiere del promedio horario en el 73 % de los ciclos para Bz, el 88 % para el
  viento y el 52 % para Kp.
- **InSAR sigue acumulando cada semana** y se vuelve a medir con n ≥ 100.
- **Clima espacial, opción B:** fase aparte, después del despliegue.
- **Corrección:** el inventario decía que nadie leía GLM y era falso. GLM alimenta
  BLUE_JET y SPRITE_ROJO del escáner: 322 + 128 detecciones desde el 2026-12-20.
- **Enjambre:** `signature_engine` lee de ella solo `schumann_hz`, que es NULL siempre. Por
  eso 0 de 76,082 firmas tienen `schumann_mean`, aunque beta1, omega y loki lo declaran.
  Queda documentado y no se toca.

## [Unreleased] - 2026-12-22 — Inventario, fase 5: vestigios marcados, dimensiones de etiqueta y huérfanos del Dash

- **Vestigios marcados, nada borrado.** `_trabajo/investigaciones/INVENTARIO-TABLAS-2026-12-22/VESTIGIOS.md`
  clasifica 30 tablas: vestigio, sustituida, bitácora, se conserva o decisión del Capitán.
  Incluye los dos duplicados verificados y las 31 tablas de respaldo (1,127,239 filas), que
  NO tienen GO para borrarse.
  - `tbl_desgasificacion_raw` es `tbl_eventos_volcanicos_fuente` sin lat/lon: 2,982 filas
    y 0 diferencias.
  - `tbl_enjambre_telemetria` es la actividad Schumann global copiada al nodo 0.
- **Dash, huérfanos (roto).** El panel comparaba contra `tbl_eventos_catalogo`, que está
  vacía, y daba por huérfanos los 500 sismos más recientes. Ahora compara
  `v_out_sismos_vivos` contra el catálogo real (`SQL_HUERFANOS`). En producción hay 1
  huérfano: el M5.4 de Islandia de hoy a las 17:43, que aún no se promueve.
- **Dimensiones de etiqueta (3NF).** Nuevo módulo `infrastructure/database/etiquetas.py`:
  - `dim_bot`: familia y activo.
  - `dim_clase_evento`: dominio, unidad, umbrales, prioridad, rango, exigible y texto.
  - `view_etiquetas_sin_dim`: lista cada etiqueta escrita que falta en su dimensión.

  Las clases se DERIVAN de los clasificadores, no se copian. Por eso esos clasificadores
  pasaron sin cambios a `core/clases_evento.py`: importar `entrenamiento` arranca el
  pipeline. `entrenamiento` los sigue exponiendo con los mismos nombres. Los escritores no
  cambian; la vista es la comprobación. Va dentro de la migración v12.
  - Medido en producción con tablas TEMP: 9 bots, 14 clases y 0 etiquetas fuera de su
    dimensión; la vista tarda 0.36 s.
- **Pruebas.**
  - `test_etiquetas.py` (6): 6 mutaciones, las 6 caen.
  - `test_roto_1222.py` + huérfanos: la mutación cae.
- **Suite con v12:** 2,206 pruebas; con esta fase, 2,213. En las dos solo fallan las 2 de alfa2. De las 8 saltadas, 7 piden
  la base real y se corren en producción después de migrar. `test_umbral_calibrado` ya lee
  `mat_sismicidad_hora_nodo`, así que en producción solo pasa con la base migrada. La
  octava, `test_dash_vistas_auditoria`, pasa en `.venv_unified` (12 de 12 con
  `test_dash_vistas_por_bot`).

## [Unreleased] - 2026-12-22 — Esquema v12: la normalización migra sola y atómica (GO del Capitán)

- `SCHEMA_VERSION` 11 → 12: el primer `init_database` sobre la base viva (el launcher lo
  llama al arrancar) corre la ruta completa y con ella `_asegurar_normalizadas` (tablas por
  API, sismicidad materializada, lags, vistas por modelo, capa ETL). Antes de esto había que
  migrar a mano o los lectores se quedaban sin vistas (varios devuelven vacío sin avisar).
- Tres riesgos encontrados y cerrados antes de subirla:
  - **La versión se escribía ANTES de las migraciones** (dentro del init expandido). Si una
    fallaba, la base quedaba en v12 sin migrar y el atajo por versión no lo reintentaba nunca.
    Ahora la escribe `_registrar_version` al final, en la misma transacción.
  - **Migración a medias:** todo `_asegurar_normalizadas` corre en `BEGIN IMMEDIATE` (ningún
    `asegurar` hace commit ni usa executescript). Si algo falla se deshace todo —no quedan
    tablas nuevas vacías que el siguiente intento saltaría— y se reintenta en el arranque
    siguiente.
  - **`idx_juez_ts` e `idx_juez_bot` volvían:** se quitaron de la base viva por duplicados
    (`deploy/quitar_indices_duplicados.py`) pero seguían en el esquema, y la ruta completa los
    habría reconstruido sobre ~40 M filas. Se reemplazan por los que los cubren
    (`idx_juez_ts_bot`, `idx_juez_bot_id`), que la base viva ya tiene (en una base nueva no los
    creaba nadie: `idx_juez_ts_bot` venía de una migración manual).
- Revisado sobre la base viva: ninguna tabla ni índice del esquema falta salvo esos dos, y la
  migración 1NF de `eventos_json` tiene 0 pendientes (no dispara su VACUUM).
- Verificado sobre una COPIA COMPLETA de producción (7.06 GB): migra sola en **3.0 s**, queda
  en v12, índices del Juez intactos, 90 vistas y 0 rotas, cada vista igual a su tabla vieja
  (clima 288,871; astronomía 288,896; sismicidad 412,390; lags; 76,082 firmas); la segunda
  apertura toma el atajo (0.01 s). La copia se borró.
- Pruebas: `test_migracion_v12.py` (4); 5 mutaciones: 4 caen y «sin BEGIN IMMEDIATE» es
  equivalente hoy (la primera sentencia es un INSERT y abre la transacción implícita); se
  conserva para no depender de ese orden y tomar el candado desde el inicio.

## [Unreleased] - 2026-12-22 — La SPA de React muestra la vara canónica (decisión del Capitán)

- Las cuatro pestañas que dibujaban asertividad (Principal, Padre+Juez, Síntesis, Loki)
  leían `asertividad_viva_individual/_global` de `/api/bots`: aciertos/(aciertos+fallos) de
  los CONTADORES de `TBL_PESOS_BOTS`, sin falsas alarmas. Con los veredictos vivos reales:
  **global 99.8 % contra 66.6 %** de la vara (bot mudo 78.4 %, ganancia 0.84); **Delta 99.8 %
  contra 21.6 %**. `/api/bots` añade `vara_asertividad_global`, `_muda_global` y
  `vara_ventanas_global`; las pestañas leen `vara_*` y ponen al lado el bot mudo y la ganancia
  (columnas nuevas en las tablas de Padre+Juez y Síntesis). Los campos viejos siguen en el
  API para quien los lea.
- Compilado en el worktree (`npm ci --legacy-peer-deps`: el `npm ci` normal choca por
  `eslint-plugin-react` contra eslint 10, solo del linter; `package.json` y el lockfile no
  cambian) y verificado de punta a punta: API del worktree sobre una copia con los veredictos
  vivos reales + `dist/` nuevo en Chromium headless (CDP): Principal 66.6 % / mudo 78 % /
  0.84x; Padre 59.5 % · mudo 78.4 % · 0.51×; Loki 78.4 % · ganancia indefinida.
- Hallazgo: **la SPA de producción no llegaba al API.** `spa_server.py` (5173) solo servía
  estáticos y la SPA pide `/api/...` relativo (`VITE_API_BASE` está comentado en `.env`):
  `/api/health` en 5173 devolvía el `index.html` (200, text/html) y la SPA no mostraba ningún
  dato. Con GO del Capitán: `spa_server.py` reenvía `/api/*` (GET y POST) a 127.0.0.1:8787,
  destino fijo, e incorpora la **Decisión 10** (bitácora 2026-09-26, `2a35bc5`: los puertos
  del tablero solo en loopback; era el cambio sin commit de otra persona, una línea). El
  reenvío no abre puertos ni cambia lo expuesto: los dos lados siguen en 127.0.0.1. Sin API
  responde 502 en 3 s (en WSL un puerto local cerrado no se rechaza: se cuelga); POST de más
  de 1 MiB, 413; el anti-traversal E-G2 queda igual. Ahora es `ThreadingHTTPServer` (la SPA
  pide varios endpoints a la vez). Verificado de punta a punta en puertos de prueba
  (8899/5198): `/api/health` devuelve JSON y la SPA pinta 66.6 % / Padre 59.5 %.
  `test_spa_server.py` (7); 3 mutaciones, las 3 caen.
- `dist/` está ignorado por git: al desplegar hay que compilar en producción (o copiar este).
- Pruebas: `test_spa_vara.py` (2): el API trae la vara por bot y global igual a `vara_viva`,
  y ninguna pestaña lee los campos del marcador; 2 mutaciones, las 2 caen.

## [Unreleased] - 2026-12-22 — Capa ETL de salidas: un número publicado, una definición

- Nuevo paquete `infrastructure/etl/` con vistas `v_out_*` (SQL puro, para que el Dash —que
  corre sin el paquete— las lea igual que el API, la MiniApp, Telegram y los reportes):
  `v_out_vara_viva` (+ `_7d`, `_30d`), `v_out_sismos_vivos`, `v_out_sismos_catalogo`,
  `v_out_muro_ultimo`, `v_out_resumen_dia` y `v_out_cimatica_ciclo`. Se crean al final del
  arranque y solo si son válidas.
- Divergencias medidas en producción y cerradas:
  - **Vara:** la pestaña ASERTIVIDAD del Dash daba ACIERTO/(ACIERTO+FALLO), sin falsas
    alarmas: **Delta 100 % contra 21.6 %**; beta2 y padre 75.9 % contra 59.5 %. La pestaña
    «Por bot» ponía la asertividad de 7 días junto a la ganancia de todo el periodo.
    `/api/consenso` publicaba `asertividad_viva` desde los contadores de `TBL_PESOS_BOTS`. El
    vigilante y los conteos del API y la MiniApp no excluían las verdades vacías (latente: 0
    hoy). La vista reproduce `evaluar_veredictos` campo por campo (117 campos, 0 diferencias;
    prueba aleatoria con verdades vacías, duplicados, pendientes y entrenamiento).
  - **Resumen por día:** «alertas» tenía dos definiciones; el respaldo del reporte periódico
    sumaba `alerts_dispatched`, que guardaba un total corrido: **577,276 «alertas» en 8 días
    con 0 ciclos en ALERT**. La vista usa ciclos con señal ALERT en los dos tramos.
  - **Cimática del ciclo:** el API y la evidencia de la MiniApp tomaban el último patrón sin
    mirar el ámbito y devolvían uno de NODO (empate de segundo). El Dash filtraba bien pero
    con un plan de 4.4 s (76 s en frío); la vista usa el índice de `ultima_vez`: 0.1 ms.
  - **Lag por bot en el Dash:** promediaba todas las consolidadas, persistencia incluida
    (omega SISMO_M4 177 h contra 80 h): ahora `view_lag_anticipacion_bot`.
  - **Sismos y muro:** sin diferencia hoy (mismo resultado con los dos filtros y los dos
    órdenes), pero ya leen una sola definición.
- `en_vivo` no estaba en el esquema base (revisado el esquema decodificado): en una base nueva
  toda la vara fallaba. `etl.vara.asegurar` la añade si falta (en producción ya existe).
- `/api/bots` conserva `asertividad_viva_individual/_global` (de TBL_PESOS_BOTS, sin falsas
  alarmas: decisión documentada para la SPA) y AÑADE `vara_asertividad`, `vara_ganancia`… por
  bot. Pasar la SPA a la vara es decisión del Capitán (requiere recompilarla).
- Se quitó la tarjeta «ROC AUC — placeholder» del Dash (no mostraba nada medido).
- Pruebas: `test_etl_vara.py` (6), `test_etl_salidas.py` (7); 11 mutaciones, todas caen (dos
  sobrevivían y se añadieron los casos). Corregida una afirmación mía: `viva_real` SÍ la crea
  `init_database` (el esquema está comprimido y la búsqueda de texto no lo veía).
- Suite completa en copia congelada: 2,193 pruebas, solo fallan las 2 de alfa2 que piden la
  base real.

## [Unreleased] - 2026-12-22 — Tablas por modelo, vistas primero (camino B)

- Siete tablas guardaban a todos los bots juntos (`TBL_FIRMAS`, `tbl_firma_eventos`,
  `TBL_PESOS_BOTS`, `tbl_sesgo_aprendizaje`, `tbl_peso_sombra`, `tbl_competencia_historico`,
  `tbl_bandas_lugar_lectura`). Camino B: una vista de todos (`view_firmas`, …) y una por bot
  (`view_firmas_padre`, …; los 8 activos más jupiter, retirado) — 70 en total, módulo
  `infrastructure/database/por_modelo.py`. 94 lecturas en 26 archivos pasan a las vistas;
  los escritores, `entrenar_paralelo` y el parche de `schema.py` siguen en la tabla base.
  Cuando se separe cada bot en su tabla física, la vista de todos pasa a ser la unión y los
  lectores no se vuelven a tocar.
- Verificado sobre producción (solo lectura, vistas TEMP): en las 7 tablas la vista de
  todos y la suma de las vistas por bot dan lo mismo que la base (76,082 firmas, 488,825
  eventos…); ningún bot fuera de la lista (`bots_sin_vista`). El plan de consulta usa el
  mismo índice (`idx_firmas_bot_estado`).
- `TBL_JUEZ_AUDITORIA` NO se parte: es la tabla del Juez. Queda pendiente la decisión del
  Capitán; mientras tanto, entera.
- Hallazgo: `ALTER TABLE … RENAME` y `… DROP COLUMN` revisan TODAS las vistas, y una sola
  vista rota tumba la migración de cualquier tabla. En una base nueva
  `view_lag_anticipacion_bot` nacía rota (sin `TBL_FIRMAS.lag_medido_at`) y rompió el
  `DROP COLUMN` de un test. Ahora `vistas_seguras.crear_si_valida` solo deja una vista si
  es válida (y quita las rotas de antes); `lags.asegurar` añade las columnas de lag que
  falten; los cuatro creadores de tablas al vuelo vuelven a asegurar las vistas.
- Riesgo de despliegue: sin la migración, los lectores que tragan errores devolverían
  VACÍO en silencio (visto en 11 fixtures). La migración completa (`_asegurar_normalizadas`)
  debe correr ANTES de reiniciar los servicios. No se subió `SCHEMA_VERSION` (decisión del
  Capitán).
- Pruebas: `test_por_modelo.py` (7); 8 mutaciones, las 8 caen; fixtures de 11 archivos
  aseguran las vistas y 2 pruebas de texto fuente se actualizan.

## [Unreleased] - 2026-12-22 — Cálculos a vistas: lag de anticipación y sismicidad materializada

- Lag de anticipación. Medido sobre producción: el promedio y `n_eventos` de las 11 clases
  de `tbl_lag_anticipacion` salen exactos de `TBL_FIRMAS`; el máximo y el mínimo no (son de
  sondeos sueltos que nunca se guardaban). Ahora `calcular_lags_anticipacion` guarda cada
  sondeo (`calc_lag_sondeo`, de evento y de calma, bajo su `calc_lag_corrida`) y las vistas
  `view_lag_anticipacion` (por clase, forma de siempre) y `view_lag_anticipacion_bot`
  calculan promedio, máximo, mínimo y n. Sin corrida guardada la vista por clase da la tabla
  vieja tal cual (verificado: idéntica en las 11 clases) y la por bot da promedio y n desde
  `TBL_FIRMAS` con los extremos NULL. Con 99,089 sondeos simulados sobre las firmas reales,
  el promedio y el n coinciden y la vista tarda 76 ms. Los 13 lectores pasan a la vista; el
  rebuild vacía las dos tablas nuevas.
- Hallazgo: la sección O4 del reporte («Ventana de anticipación — Solo Omega») leía una
  tabla que nunca existió (`tbl_lag_anticipacion_omega`) y caía al promedio de TODOS los
  bots (~170 h) bajo ese título. Omega, con sus 295 firmas específicas, mide 90.4 h. Ahora
  lee `view_lag_anticipacion_bot` y dice «rango sin medir» mientras no haya sondeos.
- Sismicidad: `tbl_historico_sismico_raw` era el conteo por hora y nodo del catálogo con
  nombre de crudo. Medido: se reproduce exacto desde `tbl_eventos_sismicos_fuente`
  (412,375 bloques, 0 valores distintos; solo sobraban 10 bloques en cero). Pasa a
  `mat_sismicidad_hora_nodo`, que escribe SOLO el ETL de `core/sismicidad.py` y se llena
  sola desde el catálogo la primera vez (2.1 s sobre la copia real; consulta por ventana
  0.15 ms con índice). Un bloque que se queda sin sismos se borra. El backcast ya no suma a
  mano: da de alta en el catálogo (`usgs_catalogo.fila_de_csv` + `upsert_fila`) y refresca
  el bloque; antes contaba doble si el año se repetía y contaba explosiones. 24 archivos de
  código y 14 de pruebas pasan a la tabla nueva; la vieja no se borra.
- Pruebas: `test_lags_normalizado.py` (5), `test_sismicidad_materializada.py` (7);
  mutaciones: lag 8/8 caen, sismicidad 7/7 (una sobrevivía —el NaN en textos del CSV— y se
  añadió el caso).

## [Unreleased] - 2026-12-22 — Normalización: astronomía (LOD por día + Luna por hora) y altas que no tragan errores

- Medido: `tbl_astronomia_cinematica` (288,887 horas desde 1994) juntaba una MEDICIÓN del
  IERS (`lod_ms`, un valor por día repetido en las 24 horas: 12,042 días, ninguno con dos
  valores) con un CÁLCULO de efemérides (fase, distancia y sicigia; la sicigia no sale de
  la fase, usa la hora exacta de la luna nueva o llena ±1 día).
- Normalizado: `fact_iers_lod_diario` (una fila por día), `calc_luna_hora` (por hora, con
  `metodo`) y `view_astronomia_cinematica` con la forma de siempre (LOD unido por fecha).
  Verificado sobre una copia real: 0 diferencias en las 288,891 horas; la consulta tarda lo
  mismo que la tabla. La tabla vieja no se borra y deja de recibir filas.
- El backcast ya no siembra filas vacías (solo `timestamp_blk`) para que otro script las
  llenara. `db_backfill_astronomia.py` calcula la Luna para las horas del clima que no la
  tengan (con la misma función que el extensor vivo) y `db_backfill_lod.py` guarda el LOD por
  día; los dos aceptan `--db` y no reescriben lo ya guardado.
- Hallazgo y barrido: `INSERT OR IGNORE` no solo ignora el repetido, también se traga las
  violaciones de CHECK y NOT NULL — una sicigia inválida desaparecía sin aviso. Los 12 altas
  de los módulos normalizados (atención, Schumann, finanzas, clima, astronomía y la dimensión
  de fuentes) pasan a `ON CONFLICT DO NOTHING`: el repetido se ignora y el dato inválido
  truena. Las cinco migraciones se volvieron a correr sobre la copia real sin un solo error.
- Pruebas: `tests/test_astronomia_normalizado.py` (7) y 2 nuevas en
  `test_astronomia_extension.py`; 8 mutaciones, las 8 caen. Ajustados los fixtures de
  `test_auditoria_1222`, `test_entrenar_paralelo` y `test_rasgos_juez`.
- Test frágil arreglado: `test_reconciliar_usgs` buscaba la subcadena «7.0» (el sismo
  retirado) en todo el texto de la salida, y hoy el epoch de `ts` (1797837257.0) la contenía.
  Ahora compara id y magnitud; validado por mutación (sin `filtro_validos` cae).
- Suite completa en copia congelada: 2,161 pruebas, solo fallan las 2 de alfa2 que piden la
  base real.

## [Unreleased] - 2026-12-22 — Normalización: clima espacial con legado honesto y una tabla por API viva

- Medido: `tbl_clima_espacial_raw` (288,862 horas desde 1994) la escribían 7 escritores
  (backcast OMNI2, ciclo vivo NOAA/GFZ/GOES, relleno GFZ, gapfill NOAA 2026, densidad
  OMNI2, reparación OMNI2 y la derivada de Bz) rellenándose huecos con COALESCE, sin
  columna de procedencia. Solo GFZ dejó auditoría (46 valores); en jul-sep de 2026 hay 744
  horas con Kp y 645 con Bz. La procedencia por valor no se puede reconstruir.
- Decisión del Capitán (opción A): la historia pasa intacta a `fact_clima_legado` (las 288,862
  horas idénticas en la vista, verificado sobre una copia) y lo vivo va por API:
  `fact_noaa_rtsw_mag_hora`, `fact_noaa_rtsw_viento_hora`, `fact_gfz_kp_bloque` (Kp una vez
  por bloque de 3 h; antes se repetía en 3 horas y en dos columnas), `fact_goes_protones_hora`,
  más `fact_omni2_hora` para el backcast/reparación y `calc_clima_bz_derivada`.
  `view_clima_espacial` con la forma de siempre, en dos ramas UNION ALL: la consulta por
  ventana usa índices (0.47 ms contra 0.23 ms de la tabla; la de Loki sobre todo el
  histórico 0.18 s contra 0.05 s).
- Hallazgos: `backfill_bz_derivada.py` fabricaba una derivada 0 tras cada hueco
  (`fillna(0.0)`); queda retirado (explica y sale) y la derivada viva tiene su tabla de
  cálculo. Si una hora trae Kp con máximo ≠ media, no es un bloque GFZ: se registra y no se
  guarda un Kp ambiguo.
- Lectores (24 archivos) pasan a la vista; la etiqueta `'tbl_clima_espacial_raw'` de las
  tormentas en `tbl_eventos_no_sismicos` NO cambia (es dato). Pruebas:
  `tests/test_clima_normalizado.py` (5), validadas por mutación; ajustados los fixtures de
  16 archivos de prueba (la historia simulada va al legado).
- Pendiente (opción B, fase aparte): rehacer la historia desde OMNI2 y el Kp definitivo de
  GFZ, cada uno a su tabla, comparando contra el legado antes de cambiar nada.

## [Unreleased] - 2026-12-22 — Normalización 3NF: psique financiera por API (fase 1 del inventario)

- `tbl_psique_financiera` (4,886 filas) juntaba seis datos de cinco fuentes por fila, 4,125
  filas diarias (2014-09-17 → 2026-01-01) con 761 horarias vivas, en dos formatos de fecha.
  Hallazgos: `volatilidad_24h` es un cálculo (exacto desde los cierres en 4,124 de 4,125
  días); `yield_spread` vivo es Yahoo ^TNX−^IRX (10A−3M) y el relleno de `historico.py`
  lo llenaba con FRED T10Y2Y (10A−2A), otra medida en la misma columna (el relleno nunca
  corrió: hoy no hay mezcla en los datos); `db_backfill_vix`, si se corría hoy, habría sobrescrito con el cierre
  diario TODAS las filas del día, también las vivas; 8 horas sin ningún dato vivían como fila.
- Queda en tablas por API, histórico y vivo (`fact_fin_*`), cálculos que no salen de lo
  guardado (`calc_fin_*`) y `view_psique_financiera` con la forma y las cadenas de fecha de
  siempre. Las tasas de Yahoo se guardan crudas desde hoy (`bolsa.fetch_tasas_yahoo`); FRED
  va a su tabla y a su columna (`spread_10y2y`).
- Verificado sobre una copia de la historia real: las 4,878 filas con dato son idénticas en
  la vista (volatilidad a < 1e-9) y los días con dato no cambian (4,164).
- Escritores pasados: `_persist_delta`, backcast (Yahoo y CoinGecko), `historico.backfill`,
  `db_backfill_vix`. Lectores: firma, rasgos del Juez, mantenimiento, API del tablero,
  e2e_sandbox. `init_database` crea las tablas normalizadas en bases NUEVAS (no en el atajo
  por versión: no se agregan escrituras a cada conexión de lectura).
- Pruebas: `tests/test_finanzas_normalizado.py` (5), validadas por mutación (una mutante
  equivalente: el orden de COALESCE de la volatilidad, porque cálculo guardado y derivado
  nunca coinciden en un día); ajustadas 7 pruebas que armaban la tabla vieja.

## [Unreleased] - 2026-12-22 — Normalización 3NF: corte diario de Schumann (fase 1 del inventario)

- Directriz del Capitán: «toda la base de datos tuvo que estar normalizada». El diseño
  documentado (Drive `docu/01_ARQUITECTURA_SISTEMA` v6.0 y `SCHEMA_CEREBRO_OMEGA`) es
  relacional 3NF: `dim_*`, `fact_*` por fuente y `view_*` para lo calculado. Lo nuevo sigue
  esos nombres; las tablas de atención de hoy pasan a `fact_atencion_trends` /
  `fact_atencion_wiki` / `view_atencion_diaria`.
- `tbl_schumann_diario` (59 filas) mezclaba Tomsk y ResonanceOne en una columna (escalas no
  comparables), guardaba 10 intentos fallidos como filas de medición, repetía en 43 filas
  constantes del método (calidad/confianza/sesgo/escala), guardaba el atraso (derivable) y
  4 filas con el 7.83 nominal de ResonanceOne. Queda en: `dim_fuentes_api`,
  `fact_schumann_tomsk` (+`_archivo`, `_cuarentena`), `fact_schumann_resonanceone`
  (+`_archivo`, `_cuarentena`), `fact_schumann_intentos`, `dim_schumann_tomsk_metodo` y
  `view_schumann_diario`. La tabla vieja no se borra; su historia se copia una vez.
- Verificado sobre una copia de la historia real: la vista reproduce las 59 filas en todas
  las columnas. Solo difieren, a propósito, las 4 frecuencias nominales (ya no se copian) y
  el atraso de la fila de archivo (calculado: −0.75 s).
- Error propio corregido antes de cerrar: la primera versión rellenaba calidad/confianza/
  sesgo del corte en las 6 filas anteriores al 2026-11-14, que se guardaron sin esos datos.
  Ahora el método tiene fecha de inicio y esas filas quedan NULL.
- Escritores y lectores pasados: `schumann_vivo` (corte y `actividad_del_dia`), fetchers de
  Delta, los tres reportes, la API del tablero y los scripts de archivo, relleno, cuarentena
  y backtests. Pruebas: `tests/test_schumann_normalizado.py` (6), validadas por mutación;
  ajustadas 8 pruebas que armaban la tabla vieja, sin cambiar lo que verifican salvo una:
  `test_cross_h20` ya no espera el 7.83 como «Hz real».

## [Unreleased] - 2026-12-22 — Lo roto sin cambiar decisiones, Trends por API y documentación

- **Molchan por bot del tablero (Dash)**: leía `tbl_veredictos_molchan`, una carga única
  congelada el 2026-11-06. Ahora sale de los veredictos vivos (`viva_real`, `en_vivo`), la
  misma vara que `/api/bots`, la MiniApp y los reportes; comparado bot por bot contra
  `baseline.vara_viva`: idéntico.
- **Centroides del tono cimático**: se construyeron una vez el 2026-10-21 y ningún rebuild
  los rehacía. `entrenar_cimatica` los reconstruye al final (~12 s).
- **Alertas por ciclo en `TBL_CICLOS`**: guardaba el acumulado del proceso (76, 71, 66…) y
  `reporte_periodico` lo sumaba por día. Ahora cada ciclo guarda solo las suyas
  (`SystemStatus.alerts_cycle`). Las filas viejas no se reescriben.
- **Reporte mensual**: su ventana era de 15 min al mes; el de diciembre salió el 12-08.
  Ahora corre en la primera rutina del mes si `REPORTE_MENSUAL.md` no es de ese mes.
- **Atención pública, una tabla por API** (decisión del Capitán): `fact_atencion_trends` y
  `fact_atencion_wiki` (id + una fila por día) y la vista `view_atencion_diaria` que las une por
  fecha. Las dos fuentes se piden cada ciclo de caché. En `tbl_trends_vivo` (fecha PRIMARY
  KEY) la fila de Wikipedia tapaba la de Trends, y Wikipedia era primaria desde el 11-13:
  `trends_mean` de Delta llevaba sin dato desde el 2026-11-13. La tabla vieja no se borra;
  su historia (143 trends + 37 wiki) se copia al crear las nuevas (probado sobre una copia
  de la historia real). Firma, respaldo del launcher, rasgos del Juez, tablero y auditoría
  de frescura leen ya las tablas nuevas. El respaldo del launcher usa además la misma
  ventana que la firma (media de 14 días); antes tomaba la última fila aunque tuviera semanas.
- **No estaba roto**: el SO₂ volcánico lo baja el mantenimiento cada día, pero NASA no ha
  publicado versión nueva desde `MSVOLSO2L4_20261113` (datos hasta el 11-06).
  `tbl_salud_sistema.asertividad_viva` es una columna vestigial sin lectores (el dato va en `viva`).
- **Muro de lags por nodo** (complemento de la entrada de abajo): 4,588 filas del Padre,
  409 ventanas cerradas; M5.5+ ganancia 1.115, IC [0.663, 1.319]; todas las clases 1.065,
  IC [1.003, 1.184]. Dice dónde, no cuándo. Su diseño no está en ningún documento de Drive;
  nació el 2026-07-02 (`b934752`) y el ancla con memoria es del 2026-09-15.
- **Documentación**: pisos M2.5 / M5.5 / M6 (el aviso por clase siempre fue M6; CLAUDE.md
  decía M5.5), conteos de firmas y eventos, Delta (su ONNX está apagado, su regla vota WATCH
  71/71), rutinas en timer local (GitHub Actions deshabilitado desde el 11-12), token
  compartido con el experto (no con el Concilio), `tbl_correo_salida` vestigio, tablero
  principal Dash 8128, `onnx_senal` solo cuando un modelo opina, `get_vara_juez` sin
  llamador, ventana del Juez fija de 72 h.
- Pruebas: `tests/test_roto_1222.py` (11), validadas por mutación: cada arreglo revertido
  tumba su prueba.

## [Unreleased] - 2026-12-22 — Muro de lags: auditoría retroactiva, sin habilidad

- 110 anuncios distintos de «ventana de atención» en `estado/historial/` (del 2026-09-28
  al 2026-12-22); 81 con la ventana ya cerrada. Los anuncios no dicen DÓNDE, solo fechas
  y clases de sismo, así que se juzgan contra el catálogo global (TBL_HISTORICO_SISMICO
  sin repetidos). Nulo: la misma ventana, mismo largo y clases, puesta en cada día.
- Todas las clases anunciadas: 81 de 81 aciertos (100 %) contra 99.2 % esperado por el
  nulo, ganancia 1.008. Solo la clase mayor: 73/81 (90.1 %) contra 92.4 %, ganancia 0.976.
- Lectura: una ventana global de 3-4 días con clase M4-M5 acierta casi siempre por pura
  frecuencia de sismos. El anuncio, tal como sale hoy por Telegram, la MiniApp y el
  ejecutivo, no aporta información. Script y salida:
  `_trabajo/investigaciones/MURO-LAGS-2026-12-22/`. No se cambió código.

## [Unreleased] - 2026-12-22 — Auditoría completa: cambios sin aplicar, datos, salidas y documentación

**Cambios sin aplicar (investigados):**
- **Entran** (`7eb3989 (antes ac27a1b)`): las correcciones del 19-20 dic que corrían en vivo sin commit
  (timeout por etapa del ciclo tras los 93 reinicios del 18-dic, fuentes de Delta en
  paralelo, Schumann sin el TXT caído primero, redacción global del token, historial de
  alertas, precursor fallido como warning). **Entra con cambios:** el JSON tolerante de
  NOAA rompía 4 pruebas RTSW; ahora usa `resp.json()` y solo si falla recorta el texto.
  Pruebas nuevas validadas por mutación.
- **Entra:** `models_meta.json` del reentrenamiento semanal del 2026-12-20.
- **No entran:** las ramas `dev`, `test`, `local/recuperacion-datos-2026-09-limpia` y
  `backup-prod-before-reset-20260822-115046` (jul-sep): su contenido ya está en HEAD con
  versiones posteriores. No se borró ninguna.
- **Pendiente de decisión:** `spa_server.py` (5173 a 127.0.0.1), cambio de otra persona
  del 2026-12-16 que ya está en vivo; no se commitea sin su dueño.

**Arreglos (rama `local/auditoria-1222`):**
- alfa2: una zona SIN pasadas se guardaba con `coverage_score` 0.3 y revisita 0
  («revisita perfecta» fabricada; 1,035 filas de nodo044). Ahora ambos NULL, y el
  agregado no promedia zonas sin pasadas. Las filas viejas NO se reescribieron.
- Luna al día cada hora en el launcher (sin red); el vector vivo la leía con hasta 24 h
  de atraso. El LOD del IERS sigue en el mantenimiento diario.
- Dash ASERTIVIDAD y RETRO-ANÁLISIS: solo fase viva con `en_vivo` (antes contaban las
  2.5 M filas de entrenamiento: alfa1 412 mil aciertos contra 177 vivos) y la tasa va con
  su ganancia. Los medidores ya no pintan 0 sin dato (la frecuencia Schumann marcaba 0 Hz).
- Reportes: `baseline.vara_viva` es la vara única (la misma de `/api/bots` y la MiniApp).
  El ejecutivo y `reporte_sentinel` muestran la asertividad junto al bot mudo y la
  ganancia; se quitaron las «metas» de 95 %/70 %, que cumple un bot que nunca alarma.
  Medido hoy: asertividad viva 67.0 % contra 75.8 % del bot mudo, ganancia 0.96×.
- `reporte_sentinel` deja de ser el segundo escritor de `tbl_salud_sistema`: nunca llegó
  a escribir (ordenaba por `id`, la tabla no tiene `id`).
- MiniApp/Telegram: «264 predicciones juzgadas» eran 33 ventanas × 8 bots; ahora se dice.
- «Muro de los 5» → 4 en el reporte ejecutivo.
- Documentación: tabla de servicios de AGENTS.md con las piezas que faltaban (D8, SPA,
  reconciliar-usgs, cloudflared, medic-api, latido, drop-ins de memoria), puertos solo en
  loopback, bots verificados por huella con `getMe`, rutas inexistentes, README y CLAUDE.md.

**Medido y NO cambiado (decisión del Capitán):**
- Alertas ADVERTENCIA desde Fantasma 6.0 (en LOW): 694 al digesto en 3 días. Lo fija a
  propósito la prueba D-CRIT-1 del 2026-12-07.
- El muro de lags re-ancla casi a diario: 121 ventanas anunciadas en 81 días (cubren los
  81). Funciona como «alertar siempre»; falta medirlo contra su nulo.
- `/api/modelos` no muestra los modelos en sombra; `get_vara_juez` y `get_model_status`
  no tienen llamador (el digesto ya no trae la vara ni la habilidad de los ONNX).
- Variables: `SENTINEL_TG_DIGEST_MINUTES` está definida pero el código lee
  `TG_DIGEST_MINUTES`; `SENTINEL_API_TOKEN` no está definida.
- VACUUM no recupera espacio hoy (`freelist_count` 26); `tbl_alertas_historial` guarda dos
  filas por alerta (~2,500/día) sin índice ni poda.

## [Unreleased] - 2026-12-17 — Cimática: índices sobre clave_h, la base baja de 9.98 a 7.03 GB

- La clave de cada patrón (~911 caracteres) se guardaba en la tabla y otra vez entera en
  los índices únicos: 1.8 GB en `tbl_cimatica_patrones` y 1.0 GB en la biblioteca.
- Ahora la unicidad va sobre `clave_h` (número de 64 bits, `cimatica.clave_hash`). La
  búsqueda de patrones compara además la clave completa: una colisión no suma al patrón
  ajeno y su alta la rechaza el índice a la vista. El upsert de la biblioteca solo ve el
  número (probabilidad de juntar dos figuras ~4e-9).
- `schema.py` (parche en carga) y `_ensure_tabla` crean el formato nuevo; una base vieja
  falla a la vista con el nombre del script: `deploy/migrar_cimatica_clave_h.py`.
- Migración en producción 17:54–18:05: Sentinel y su watchdog detenidos, respaldo
  verificado (`respaldos-rebuild/SENTINEL_OMEGA_PRO_20261217_174916_antes_clave_h.db`,
  quick_check ok, conteos iguales). 720,052 patrones y 379,951 figuras migrados, mismos
  conteos y mismo contador de patron_id (8004990), clave_h verificada fila por fila, la
  búsqueda usa `idx_cimatica_clave_h`, VACUUM, quick_check ok. Base 9.98 -> 7.03 GB.
  Levantados a las 18:05; ciclo completo sin errores y patrones viejos encontrados.
- Suite completa sobre copia congelada: 2,115 pruebas, solo las 2 de alfa2 que piden la
  base real. Pruebas nuevas `test_cimatica_clave_h.py` validadas por mutación.

## [Unreleased] - 2026-12-17 — Cuatro pendientes medidos: beta2, Padre, alfa2, Schumann, y la biblioteca cimática

- **Biblioteca cimática (arreglado):** `_scan_biblioteca` hacía `fetchall()` de 379,951 filas
  y un dict por fila en CADA ciclo: +663 MB y 8.7 s en una máquina de 7 GB. Ahora lee por
  cursor y guarda solo las 20 mejores prioritarias y la mejor chica, con el mismo orden
  (medido idéntico contra producción; pico 689 -> 148 MB, 9.6 -> 7.1 s). Prueba de
  equivalencia con empates validada por mutación (`test_biblioteca_barrido_acotado.py`).
  En vivo tras reiniciar (17:30): ciclos completos, pico del proceso 648 MB.
- **Tamaño de la cimática (medido, sin cambio):** 6.9 GB; la clave de ~911 caracteres se
  guarda en la tabla y otra vez en su índice único (patrones 2.7 GB + 1.8 GB de índice;
  biblioteca 1.4 GB + 1.0 GB). Reducirlo exige reconstruir la tabla con una clave hash
  (cambio de esquema) y el disco está al 17 %: no se hace sin decisión del Capitán.
- **Figura de beta2 (Fase 4 / A-18) medida, NO construida:** espectro del Kp de 7 días, fase
  lunar y LOD sobre 11,997 días (1994-2026) contra sismo M6+/M6.5+ en 72 h: todas las AUC
  entre 0.486 y 0.536, ninguna sobre 0.55, y son globales (no dicen dónde).
  `_trabajo/investigaciones/BETA2-FIGURA-2026-12-17/`.
- **El Padre no alerta (medido, sin cambio):** 0 ALERT en 2,667 ciclos desde el 15-oct. La
  regla pide >= 2 hijos en ALERT y los hijos casi nunca alertan (septiembre: beta1 58 y
  jupiter 8 de ~3,500; desde el rebuild, ninguno). No se baja la regla: el camino es el
  meta-modelo en sombra, que ya opina en vivo y vota cuando el Juez le mida ganancia.
- **alfa2 con pocas ventanas (medido, sin cambio):** el sorteo toma 7,000 horas de 30 años y
  alfa2 solo tiene datos desde el 2026-07-24 (~1 %), de ahí sus 79. Con 3,000 ventanas de
  su propio periodo: AUC 0.509 [0.167, 0.686] contra 0.640 del nulo por nodo; sus rasgos
  satelitales son globales (sin filtro de zona). El límite es la historia, no el sorteo.
  `_trabajo/investigaciones/ALFA2-VENTANAS-2026-12-17/`.
- **Schumann de beta1:** las rutas siguen muertas y además la fuente viva se está apagando:
  el TXT de Tomsk responde 404 (760 avisos desde el 13-dic) y las lecturas archivadas bajaron
  de 249 en octubre a 21 en noviembre y 15 en diciembre; solo 2 de 285 pasaron el 15 %.

## [Unreleased] - 2026-12-17 — La cimática prioriza del mínimo de los bots para arriba

- **Hallazgo:** cada patrón cimático se quedaba con la clase del PRIMER evento que lo vio.
  Con 280 mil sismos M2.5-4.4, 17,424 de los 22,948 patrones consistentes quedaron como
  víspera de un sismo chico, y beta2 cargaba solo los 10 mil más frecuentes.
- La etiqueta ahora es la del evento de mayor prioridad (M4.5+ y no sísmicos, el mayor
  gana). Beta2 carga y compara primero esos; el Padre reporta la víspera grande. Los
  chicos se siguen registrando y se identifican aparte (`identifica_chico`).
- Reentrenada la cimática (2026-12-17 11:17): patrones consistentes de M4.5+ 3,524 -> 5,178
  (M6 51 -> 282, M7 2 -> 26, M5 196 -> 666); 15,768 siguen siendo de sismos chicos porque
  solo precedieron chicos. Beta2 carga primero los 5,178. Padre en vivo: «similar 0.77 a
  víspera de SISMO_M4».
- **Conexiones con espera del candado:** el reentrenamiento cimático moría con «database is
  locked» (5 s por defecto contra un volcado de WAL de 2.7 GB). Arreglado allí y en cinco
  hermanos; `test_conexiones_esperan` lo vigila.
- **Corrección contra el USGS dos veces al día** (00:00 y 12:00, últimos 7 días):
  `sentinel-omega-reconciliar-usgs.timer`. El repaso semanal de 45 días sigue.

## [Unreleased] - 2026-12-16 (noche) — Sismos chicos, y el vivo con la vara del entrenamiento

- **Carga:** 279,744 sismos nuevos del USGS, M2.5+ de 2013 a hoy (conteos iguales a los
  del USGS). Respaldo previo verificado. Grandes y chicos van separados en cada bloque.
- **Repetidos:** 2,138 de los 3,466 sismos del SSN ya estaban por USGS; se marcan
  (`duplicado_de`), no se borran. Solo cuenta como repetido si viene de otra red:
  sin esa condición se marcaban 1,745 réplicas reales.
- **`reconciliar_catalogo`** (semanal): corrige magnitudes contra el USGS, sustituye
  preliminares y retira avisos falsos.
- **beta1** pasa de 16 a 36 rasgos: ritmo de 7 y 30 días de grandes y de chicos contra lo
  normal de su nodo.
- **El vivo no medía lo mismo que el entrenamiento:** Bz y viento de 6 h contra 336 h,
  magnitud máxima del mundo contra la del nodo, rayos X de una hora, VIX instantáneo,
  beta2 sin erupciones ni SO2, y `trends_mean` repitiendo un valor de noviembre. Ahora el
  ciclo llama a `extraer_features_ventana` (133 ms); el feed queda de respaldo, con aviso.
- omega: su regla de tormenta sigue mirando el Bz de las últimas horas (`bz_reciente`).
- `--fuente firmas` deja fuera a beta1: sus rasgos de ritmo no están en las firmas.
- **Reentrenado en sombra y verificado en vivo** (21:26): beta1 AUC .795 -> .887, Padre
  .783 -> .882. Siguen por debajo de saber solo qué lugar tiembla más (.901 y .898): mejoró
  el DÓNDE; el CUÁNDO no está demostrado. Los demás, en el azar. En la primera ronda viva,
  los rasgos de las 8 filas del Juez salen idénticos a los del entrenamiento.
- Índices del entrenamiento en el código: `idx_sismico_raw_nodo_blk` e
  `idx_fuente_nodo_tiempo_mag`.

## [Unreleased] - 2026-12-16 — El Padre y sus hijos aprenden de sus errores, en el rebuild y cada semana

- **Hueco encontrado:** el rebuild no armaba el ONNX del Padre ni los de sombra; se
  quedaban los anteriores. Nuevo paso «Hijos y Padre aprenden de sus errores», después
  de las bandas por lugar. Si falla, siguen los modelos anteriores y el reporte lo marca.
- **Errores en vivo:** el Padre ya aprende de sus rondas calificadas por el Juez, igual
  que los hijos. Cada desenlace cuenta una vez (3,001 rondas = 170 desenlaces).
- **Errores de los 30 años** (`castigar_repaso`): cada modelo repasa la historia sin
  castigo y luego sus errores pesan ×1, ×2 o ×3, lo que mejor le salga en el último
  30 %. Medido hoy: al Padre no le sirve (AUC .786 sin castigo, .780 con ×2, .776 con
  ×3, .750 con ×5) y a beta1 tampoco (.795 / .787 / .779 / .763): ven más sismos, pero
  porque avisan más. Los demás siguen cerca del azar (.49 a .53).
- El Padre aprendía desde M5.5 y sus hijos desde M4.5: ahora los dos desde M4.5.
- **Tarea semanal** `sentinel-omega-aprendizaje.timer` (domingos 05:00): primero los
  hijos, después el Padre, solo en `models/sombra/`, con respaldo del anterior.
- `medir_sombra`: las ventanas de 72 h que se enciman cuentan 1/N.
- **Ideas de los documentos, medidas y no adoptadas** (M5.5+ a 72 h, examen 2016-2026,
  base AUC .8415): energía liberada .8415, Kp/Bz .8413, luna .8408, red de nodos .8386.
- Pruebas: `test_oitem56` corría un paso real contra la base en vivo (solo lectura, no
  escribió); ahora ningún paso del rebuild se ejecuta en las pruebas.

## [Unreleased] - 2026-12-15 — Medición: bandas propias por rasgo y lugar, y datos locales

Solo medición: no cambia votos, alertas ni pesos. Pares = mismo lugar, otra fecha a
menos de un año; 0.50 = azar. Bandas aprendidas antes de 2015, probadas desde 2015.

- **La comparación del 14-dic que apagó las bandas era entre lugares distintos.**
  En el mismo lugar, sobre los mismos 4.000 pares M5.5+: beta1 0.509 (método en uso)
  -> **0.592** con bandas propias; padre 0.478 -> **0.596**. M4.5+: 0.522 -> 0.624 y
  0.494 -> 0.608. Aquí cada rasgo lleva DOS bandas por nodo (víspera y calma); no es
  el quórum de `bandas.py`, que sigue apagado.
- El acierto del padre viene solo de la sismicidad: sin esos rasgos, 0.508.
- alfa1, alfa2 (solo rayos X), beta2, delta, omega y loki: en el azar también así.
  Delta y loki se repitieron con corte en 2021.
- **Sismos chicos (M2.5-4.4, 100 km, USGS 2013-2026):** 0.658 para M5.0+; fuera de su
  banda 22.8 % en víspera y 2.6 % en calma. Sin M4.5+ en los 30 días previos: 0.577
  desde 2020, pero 0.555 antes, sin distinguirse del azar: NO confirmado.
- **Calor en volcanes (FIRMS) antes de una erupción del mismo volcán:** 0.637 (274
  pares, 106 volcanes); sin los 7 días previos, 0.602.
- Sin historia suficiente: InSAR (28 medidas válidas), rayos GLM (36 h), FRP (80 días)
  y cobertura satelital (desde julio).

## [Unreleased] - 2026-12-15 — Resultado del entrenamiento desde cero con piso M4.5

19:53 a 21:24, 48.868 firmas, 0 fallas de memoria. Sentinel arriba a las 21:28.

- **beta1** (causal / falsa alarma / ganancia): 18-oct .89 / .235 / .655; hoy con
  parecido 0.70 .975 / .725 / .250; hoy con 0.75 **.900 / .260 / .640**.
- **padre:** .945 / .875 / .070, igual que en la corrida anterior. Los otros seis
  bots siguen sin una sola firma exigible: aprender desde M4.5 no los cambió.
- **Mismo lugar en otra fecha** (2.500 pares): beta1 reconoce 81 % antes del sismo
  y 76 % en calma con M4.5+ (81 % y 77 % con M5.5+). Sin sismos previos en el lugar
  (184 pares) no reconoció ninguno. El Padre no distingue: 261 contra 283 pares, y
  215 contra 355 con M5.5+.
- **Modelos en sombra:** ninguno aprueba. beta1 AUC .796, menos que la tasa base
  por nodo (.890); Padre-meta .716 contra .859; el resto indistinguible del azar.

## [Unreleased] - 2026-12-15 — Fallas silenciosas que cambiaban decisiones

Una tabla ausente es normal; una base bloqueada o dañada no. Se atrapaban juntas.

- `core/errores_sql.py::falta_esquema`: solo «no such table/column» es benigno.
- **Pesos:** con la base bloqueada todos los bots votaban 1.0. Ahora se conservan
  los pesos que ya estaban cargados y queda el aviso en el log.
- **Aprendizaje diario:** el mismo error se leía como «nada aprendido» y volvía a
  empezar desde el principio de la historia. Ahora esa corrida falla y se reintenta.
- **Rasgos de las firmas** (VIX, SO2, satélite, tendencias, delta, rayos X),
  dominios y umbrales de bandas, filtro de exigibles y de lecturas en vivo, y unión
  del entrenamiento paralelo: el error se propaga en vez de faltar el dato.
- **Cola de avisos:** un archivo ilegible se guarda aparte (`.ilegible-*`); antes se
  leía como vacío y el siguiente aviso lo borraba.
- **Protones:** sin lectura queda NULL; antes 0.0 (663 de 3.581 filas en 0, sin
  corregir: no se puede saber cuáles fueron lectura).
- En 14 días de log no hay ningún «database is locked»: es prevención, no explica
  la ganancia de los bots. 8 de 8 mutaciones detectadas.

## [Unreleased] - 2026-12-15 — Aprender desde M4.5, alertar igual; parecido de beta1

Orden del Capitán: aprender de todas las magnitudes, alertar solo las grandes.

- **Lo que hundió a beta1 no fue el piso.** Ganancia 0.655 (18-oct) -> 0.250 hoy,
  las dos medidas con M4.5+. Bajar su parecido de 0.75 a 0.70 (5-dic) fue la causa
  medida: la calibración juzgó cada firma por separado y el bot reconoce si
  empareja cualquiera de ~2.700. En ventanas ajenas a la selección, calma
  emparejada 0.695 -> 0.217 al volver a 0.75. Contra el MISMO nodo en otra fecha la
  ventaja es solo ~+0.06: casi toda la ganancia es saber dónde, no cuándo.
- `MIN_MAGNITUD_APRENDER = 4.5`: castigo de Fase 2, calma del nulo del lag y tope
  de la disciplina de trasfondo, como en los rebuilds de sep-oct.
  `MIN_MAGNITUD_FIRMA` 5.5 y `MIN_MAGNITUD_ALERTA` 6.0 no cambian.
- Modelos en sombra: etiqueta desde M4.5 (antes un M5.4 era «calma»). Producción
  sigue en 5.5. En ambos la etiqueta es el sismo MAYOR de la ventana, no el primero.
- **Juez en vivo sin bajar:** con la regla de castigo vigente y M4.5, los ocho
  pesos caen a 0.30 en un mes y el Padre degrada avisos por debajo de 0.6.
- Suite exit 0; 3 de 3 mutaciones del piso detectadas.

## [Unreleased] - 2026-12-15 — Castigo contra el azar y lecciones del error (sombra)

GO del Capitán, sin cambiar alertas ni votos. Suite: exit 0; 5 de 5 mutaciones.

- `core/juez/castigo_azar.py`: peso = sismos vistos / los que se verían por azar
  avisando lo mismo en esas fechas. Se recalcula de todo el historial vivo
  (también `pre_*`), así que reentrenar no lo borra. Cada noche en `tbl_peso_sombra`.
- `models/lecciones_juez.py`: donde el bot se equivocó, esa ventana pesa 3 veces
  más en el entrenamiento de sombra. Misma extracción y etiqueta que el resto. Si
  empeora al bot no entra (beta1: AUC 0.764 -> 0.608, entrena sin ella).
- **Primera foto:** ninguno de los nueve supera al azar en 68 rondas con sismo.
- **Hallazgo sin corregir:** desde el 2026-11-12 el Juez exige M5.5+ con ventana
  de 2 h en 5 nodos: cero sismos en 33 días, callar siempre «acierta» y nadie
  recibe castigo por perder un sismo.

## [Unreleased] - 2026-12-15 — La suite escribía en la base viva

- **Dato falso en producción.** `test_pipeline` simula las fuentes pero no la
  escritura: 8 horas de `tbl_psique_financiera` (12-14 21:00 a 12-15 18:00 UTC)
  quedaron con VIX 18 / miedo 50 marcados como medidos, y filas vacías en
  `tbl_delta_cross`. Entraron al reentrenamiento de hoy. Las 8 filas se
  pasaron a NULL con GO del Capitán (copia en respaldos).
- `tests/conftest.py` abre en solo lectura todo lo que viva en `data/`.
- El tablero por bot dice de qué fechas es la ganancia de Molchan: se quedó en
  el 2026-11-06 y ningún programa la actualiza.

## [Unreleased] - 2026-12-15 — Reentrenamiento desde cero, índices y memoria

Orden del Capitán. Suite completa: exit 0. Detalle de consultas en
`estado/planes-2026-12-15.log`; corrida en `estado/reentreno_20261215.log`.

- **Entrenar parte de cero.** `core/memoria_aprendida.py` es la lista única de lo
  que se borra (pesos, patrones, firmas, Juez de entrenamiento). `entrenar` se
  niega a correr sobre memoria previa salvo `continuar=True`. Las predicciones
  vivas guardadas como `pre_*` no se tocan: el borrado anterior se las llevaba.
- **RAM.** Cada verificación leía 66 GB por falta de índices en cimática y eso
  llenaba la caché de Kali. Nuevos: `idx_cimatica_clase_ultima`,
  `idx_cimatica_ultima`, `idx_sismos_fuente_nodo_time`, `idx_juez_discrimina`,
  `idx_juez_bot_res_sev`, `idx_juez_pendientes`.
- **Error propio corregido.** `idx_juez_bot_res_sev` desvió la consulta de la
  racha y la Fase 1 llegó a 4 min por 1,000 sismos. Ahora va con `INDEXED BY`;
  la prueba usa las estadísticas reales y cae con la versión anterior.
- **4 índices duplicados fuera** (`deploy/quitar_indices_duplicados.py`).
- **Patrones con la fecha del evento**, no la del entrenamiento.
- **Resultado:** DB 7.2 -> 3.55 GB; patrones 524,414 -> 352,286; firmas 48,868.
  La ganancia NO cambió (beta1 0.2501, padre 0.0701) y seis bots siguen sin
  firmas exigibles: limpiar no los hizo discriminar mejor.

## [Unreleased] - 2026-12-15 — Limpieza de archivos que ya no aplican

Con GO del Capitán. 31 GB liberados: 9 copias viejas de la DB (quedan 3,
verificadas con `quick_check`), 13 entornos de `_trabajo`, 3 logs viejos, 175
archivos chicos (`.bak`, `.orig`, `respaldo_fase2_*`), copias de `.env` y las
unidades y el script del Concilio retirado. Copia de lo chico y listas en
`~/backups/Sentinel_Omega/limpieza_2026-12-15/`.

## [Unreleased] - 2026-12-15 — Mensajes de Telegram: cortos, sin repetir, y el color exige muros

Suite completa: exit 0 (2 archivos de `dash` saltados en `.venv`; pasan con
`.venv_unified`). Mutaciones: 17/17 (mensajes) y 5/5 (muros). Sin commit.
Respaldos: `_trabajo/respaldo_mensajes_20261215/` y `_trabajo/respaldo_muros_20261215/`.

### Mensajes (pedido del Capitán; antes ~85 notificaciones en un día normal)

- Nuevo `messaging/mensajes.py`. **Reporte de cada hora:** un mensaje corto en
  hora de México. La foto que repetía el texto queda apagada
  (`TG_TARJETA_HORARIA=1` la devuelve).
- **Cortes:** P2H–P24H se siguen guardando, pero se manda UNO: el más largo que
  toca a las 0, 6, 12 y 18 h, con gráfica, y sustituye al reporte de esa hora.
  La P2H ya no se manda. El comparativo de las 0/12 h queda solo como archivo.
- **Alertas por episodio** (`estado_episodios.json`): GRIETA, TORMENTA, CRITICO y
  FULGURACION_M/X avisan al empezar, si empeoran o si vuelven tras 3 h. Antes,
  cada ~30 min. Umbrales de disparo sin cambio.
- **Cimática nueva:** contada en el reporte horario en vez de aviso suelto.
- **Nuevo:** aviso al subir a «Aviso» o «Crítico», y uno por sismo M6+ que dice
  si Sentinel traía esa zona, contra el corte ANTERIOR al sismo
  (`estado_avisos.json`; la primera corrida solo marca).
- **Avisos del watchdog:** se quedaban en la espera de un proceso que nunca manda
  digesto (7 perdidos en 14 días). Ahora son inmediatos
  (`sentinel-omega-watchdog` reiniciado con GO a las 09:13).
- **Cola perdida:** sin `SENTINEL_DATA_DIR` (rutinas, watchdog), `alert_queue`
  escribía en `messaging/data/`, que nadie lee, y daba el aviso por enviado. Ahí
  quedaron 114 del 8 al 15 de diciembre (incluye los que dejó la suite; no se
  reenvían ni se borran). El default es ahora la cola del despachador, y la suite
  usa una temporal. Detectado con un aviso de prueba que no llegó. Confirmado
  con fallas reales: 3 avisos del watchdog entregados en el corte de red de las 09:33.
- **Doble reporte por hora:** el launcher leía la marca del digesto solo al
  arrancar y no veía el que mandaban las rutinas. Ahora la relee.
- `reporte_periodico`: sin títulos vacíos ni secciones técnicas en el teléfono.
  `reporte_ejecutivo`: decía «/5» muros; son 4.
- La suite ya no deja tarjetas en `estado/tarjetas-digesto/` de producción.

### Muros y color

- **AMARILLO o más exige al menos un muro activo** (regla del Capitán). Una sola
  regla en `core/precursor/semaforo.py`, usada por la mini app y los reportes.
- **El muro Océano se apagaba antes de tiempo:** la consulta al USGS trae 500
  sismos como máximo y el M7.4 de Attu salió de la lista a los 4.5 de 7 días. Los
  M7+ de 7 días se piden ahora aparte.
- Mini app: tarjeta «Los cuatro muros» arriba, con causa, última vez y máximo de
  24 h.

## [Unreleased] - 2026-12-15 — Mini app en lenguaje claro y botón con URL viva

Suite completa: exit 0 (siguen los 2 archivos de `dash` saltados en `.venv`).
7 mutaciones, 7 atrapadas. Verificado por el túnel público. Sin commit.

- **Botón muerto:** `consenso_vigilante.webapp_url()` leía una URL fija de
  `.env.deamon` cuyo túnel ya no existe. Ahora toma la última URL del log del
  túnel del experto en cada envío; sin log, la variable. El segundo botón iba a
  `/mini/models` (404) y ahora abre la tarjeta de los bots (`?ver=bots`).
- **`esc()` no escapaba** en `mini.html` (cambiaba «&» por «&»): corregido.
- **Frescura:** 90 s o más se leían como «0 h». Ahora min/h/días, y aviso visible
  si el snapshot pasa de 15 min.
- **GOES:** un Sol en clase A o B salía «—». Nuevo `goes_txt` (p. ej. «B9.8»).
- Nuevo `messaging/lenguaje_claro.py`: clases, niveles, señales, bots y resumen
  en español, para reusar en alertas y reportes.
- Snapshot: `resumen`, `umbrales`, `nivel_txt`, `goes_txt`, `bots` (con sombra),
  `volcanes` (FIRMS 7 d, contexto), `lag_n`/`evento_txt`/`exigible` por señal,
  `juzgadas`/`con_evento`/`desde` en auditoría.
- Respaldos: `_trabajo/respaldo_miniapp_20261215/`.

## [Unreleased] - 2026-12-15 — A3, A5, FIRMS térmico, doble conteo cimático, candado de entrenamiento

Suite: 1,836 pasadas, 0 fallas, 2 archivos saltados en `.venv` (sin `dash`); esos
2 pasan 13/13 con `.venv_unified`. Modelos de producción sin cambios (md5). Sin commit.

### A5 — bloques de 3 meses mezclados: implementado, medido, y NO ayuda

- `entrenamiento.mezclar_por_bloques` (semilla 20261214) en Fase 1 y 1b;
  `primera_vista`/`ultima_vista` pasan a mínimo/máximo; validación cruzada por
  bloques con purga de 526 h (`cv_bloques`) en el entrenador ONNX.
- Primera corrida cortada por Windows Update (23:06, 192,000/194,254). Segunda:
  01:25 → 04:51, completa, 0 tracebacks, 48,872 firmas, 24,427 consolidadas.
- **Memoria A2 contra A5, mismas ventanas** (`_trabajo/comparar_memorias.py`;
  beta1 n=1,500 por grupo, padre n=500; memoria causal, umbral de producción):

| | reconoce víspera de evento | reconoce calma | ganancia |
|---|---|---|---|
| beta1 A2 | 0.970 | 0.709 | 0.261 |
| beta1 A5 | 0.980 | 0.844 | 0.136 |
| padre A2 | 0.944 | 0.910 | 0.034 |
| padre A5 | 0.946 | 0.902 | 0.044 |

  Con calmas en los mismos nodos que los eventos, beta1 pasa de 0.138 a 0.085.
  Medido con UNA semilla: no prueba que toda mezcla dañe, sí que esta memoria no
  mejora a la anterior. A2 completa en `TBL_FIRMAS_pre_a5_20261214` (48,861).
- Los ONNX en sombra y el Padre-meta salen **idénticos** a los de A2: entrenan con
  ventanas, no con firmas. A5 no podía cambiarlos.
- `cv_bloques` (AUC media ± sd de 5 pliegues; nulo por nodo 0.837, delta 0.820, meta 0.835):
  alfa1 0.489 ± 0.013 · beta1 0.747 ± 0.023 · beta2 0.508 ± 0.039 · delta 0.501 ± 0.054 ·
  omega 0.455 ± 0.010 · loki 0.466 ± 0.018 · padre_meta 0.676 ± 0.032. Ninguno supera a su nulo.

### A3 — InSAR volcánico (COMET-LiCSAR)

`pipeline/insar_licsar.py`, en el barrido con cadencia semanal. Corregido tras la
primera corrida real: rejillas unw/cc desfasadas un píxel (se alinean por el
volcán), pares listados pero no publicados (403/404 → siguiente par, hasta 3) y
descargas cortadas (`http.client.IncompleteRead` no es `OSError` y tumbaba la
corrida). No entra al vector de ningún bot.

Corrida real 2026-12-15: 40 pares (16 medidos, 24 NULL por coherencia, 17 listados
sin publicar), 0 errores de red. Total 106 filas, 35 con dato, 12 volcanes.
Habilidad a 180 d: n=28, 7 positivos, AUC 0.510 contra nulo por volcán 0.847:
**sin habilidad**, con muestra chica. **Mayon sigue en NULL**: sus rejillas unw/cc
difieren en paso (0.0010004 contra 0.001) o en fase de píxel, no solo en un píxel
de extensión; el alineado las rechaza con motivo. Haría falta remuestrear.

### A4 — focos térmicos NASA FIRMS (MODIS) en cumbres volcánicas

`pipeline/firms_volcanes.py`; `FIRMS_MAP_KEY` en `.env.deamon`. Historia 2001–2025
del archivo anual público, 2026 por API; 24,661 días-volcán, 92,271 focos. El
barrido trae los días nuevos. No es comparable con `thermal_anomalies` (Sentinel-3).

Habilidad para el INICIO de erupción, dentro de cada volcán, con 90 d de reposo
previo y nulo por rotación circular: AUC 0.526 (30 d/30 d, p=0.0015) y 0.549
(14 d/14 d, p=0.002). Con foco en los 14 d previos: 18.5 % antes de un inicio
contra 6.3 % en calma. Con 7 d de brecha sigue: AUC 0.527, p=0.003. **Señal real y
débil**: 4 de cada 5 inicios no traen foco previo. No entra a Alfa-2 todavía.
La llave viaja en la ruta de la URL: `_redact.py` ya la enmascara.

### Defecto: reentrenar contaba dos veces la cimática

`entrenar_cimatica` sumaba la historia encima de la del entrenamiento anterior; los
patrones cruzaban solos `FRECUENCIA_CONSISTENTE` (3). Ahora `frec_entrenada`
(columna nueva) guarda lo que puso el entrenamiento y se descuenta al repetir,
aunque la corrida se corte. Datos reparados con un recuento completo: patrones con
frecuencia ≥ 3, general 29,203 → 18,872 y nodo 9,236 → 2,624. Respaldos:
`tbl_cimatica_frec_pre_doble_20261215`, `tbl_cimatica_huerfanas_a2_20261215`.
**Queda:** 172,101 patrones generales anteriores a A2 (suma 391,707, unas dos
historias completas) con claves que la extracción actual ya no produce.

### Candado: no se vigila con memoria a medias

El reinicio de Windows levantó el launcher (unidad `enabled`) sobre firmas
incompletas de 23:13 a 01:23 y despachó. `core/marca_entrenamiento.py`:
`entrenar()` deja `data/entrenamiento_incompleto.json` y solo la borra al terminar;
con ella, ciclo, disciplina y barrido salen con 75 (`RestartPreventExitStatus=75`).

### Otros

- `copia.db` (prueba de bandas) borrada: 6.3 GB.
- **GO del Capitán (05:20):** memoria de vuelta a A2 (`TBL_FIRMAS`; A5 en
  `TBL_FIRMAS_a5_20261215`) + 33 eventos nuevos aprendidos (5 firmas); 16 filas
  vivas de la memoria parcial → fase `pre_memoria_parcial_20261215`; Sentinel arriba.
  `MEZCLAR_AL_ENTRENAR = False`: los bloques quedan solo para validar. Pesos y
  `tbl_lag_anticipacion` siguen siendo los que dejó A5.
- `ultimo_bloque_aprendido` contaba eventos de firmas ya retiradas y el incremental
  se saltaba sismos tras restaurar una memoria: ahora exige que la firma exista.
- Cierre autónomo: `_trabajo/cierre_20261215.sh`, resultado en `estado/cierre-2026-12-15.log`.

## [Unreleased] - 2026-12-14 — Despliegue del 2.º pase + M4-M09 + H11 + H18, fix del histórico Delta, rutas post-reorganización

GO del Capitán (2026-12-14 ~07:47): "todo de una vez, arregla y ya él vigila".
Cada cambio con respaldo, test contra el vivo y **mutación** (revertir el fix
hace caer el test). Sin commit (árbol del repo ya traía cambios ajenos).

| ítem | qué | estado |
|---|---|---|
| **O-ITEM5-6** (C15) | `deploy/rebuild_completo.py`: aborta si "Parar launcher" falla (antes seguía al wipe) | aplicado tal cual (vivo == orig `bd4ca903…` → `e517c086…`); aplicador con `PKG` actualizado a `_trabajo/paquetes/O-ITEM5-6`; test 2/2 en `sentinel_omega/tests/test_oitem56_parar_launcher.py` |
| **M4-M09** (C20) | `beta2/agent.py`: `None` explícito en `atmospheric_readings` / `global_node_scan` tumbaba el ciclo | aplicador **rebasado** (el vivo cambió el 12-03, H-CL; los 3 textos viejos intactos); + hermano: nodo `None` en `_global_node_anomalies` se descarta; `test_m4_m09_beta2_none.py` 3/3 |
| **H20-F4** (C14) | launcher no pasaba `sentiment_coupling` → 0.0 inventado alternando con el real | parche **rebasado** sobre el launcher vivo (bloque idéntico); `test_h20f4_sentiment.py` 3/3; **vivo:** fila 13:00 UTC = 0.88 (=\|6−50\|/50) tras el reinicio 07:52 CST |
| **H11** | marcado del hueco psique (2026-01-02 → 2026-11-14) para Delta: cuenta y loguea ventanas descartadas | aplicado tal cual (vivo == orig); md5 `35b74433…`/`00dd809f…`; `test_h11_marcado_hueco.py` 9/9 |
| **H18** | copias viejas `staging/snt_delta/` (no importadas) | archivadas en `archive/2026-12-09-snt_delta/` con `MANIFEST.md` (md5 3/3 == manifiesto); `staging/` ya no existe |

### Defecto nuevo: el histórico Delta perdía `trends_stress` y `spy_close`

H06-3 agregó las dos columnas a `tbl_delta_cross`, pero el volcado vivo →
`tbl_delta_cross_historico` (`mantenimiento.volcar_telemetria_viva`, cada
día) copiaba solo 12 columnas: a las 24 h los dos valores desaparecían, justo
lo que H06-3 quería medir (p95 diario). Fix: migración forward-only de las dos
columnas en el histórico (`_ensure_hist_tables` y `delta_enriched/historico.py`)
y el volcado archiva las columnas que la tabla viva tenga. Lo ya archivado
queda NULL (no se inventa). `test_volcado_delta_spy_trends.py` 2/2.

### Delta: re-medición de la sutura (P1) con historia completa

Ojo al medir: `tbl_delta_cross` solo guarda 24 h; la historia está en
`tbl_delta_cross_historico` (329 filas desde el 26-nov). Con vivo+histórico,
1,653 ciclos desde el cambio de código del 26-nov 11:30 UTC: composite medio
WATCH 0.5657 vs NEUTRAL 0.5623 (Δ 0.003), AUC 0.620 global pero **inestable
dentro del día** (0.08 a 1.0). El composite sigue sin separar ciclos: la
sutura composite→voto no tiene base medida. El bot Delta **sí vota** por su
miedo combinado (hoy 0.40 vs umbral WATCH moderado 0.35). El ONNX de Delta
sigue negado por la compuerta (AUC 0.463, 12-08).

### Delta — opción A del estudio H06 (decisión del Capitán, 2026-12-14)

`layers/geodynamic/delta/agent.py`: el composite enriquecido
(`delta_composite_score`, leído con `valor_medido`, solo si es finito) modula la
confianza de las dos ramas WATCH: `conf = clamp(conf_regla × composite, 0, 1)`.
Sin composite medido el voto queda con `conf_regla` y
`signal_data["conf_modulada_opcion_a"] = False` (no se inventa composite).
Se registran `conf_regla`, `delta_composite` y `conf_modulada_opcion_a` en el
voto para poder medir el efecto. El techo sigue siendo WATCH y la compuerta
ONNX no se toca (sin `--sin-compuerta`). Nota: con la medición de arriba el
composite no separa ciclos (Δ 0.003); la opción A se aplica por decisión
expresa y debe re-medirse con el histórico en 2–4 semanas.
`tests/test_delta_opcion_a.py` 4/4 (mutación cae). Respaldo
`_trabajo/delta_agent.py.bak-opcionA-*`.

### `tbl_astronomia_cinematica` extendida a 2026

La tabla terminaba el 2025-12-31 18:00 (`backcast.py YEAR_END = 2025`): los
eventos de 2026 no tenían rasgos astronómicos (signature_engine, rasgos_juez,
dashboard). Se insertaron 8,348 filas horarias 2025-12-31 19:00 → 2026-12-14
14:00 con NULL explícito (no los DEFAULT benignos `lod_ms 0.0` /
`distancia 384400`) y se corrieron `db_backfill_astronomia.py` (PyEphem,
288,700 filas; sicigias 13.5 %) y `db_backfill_lod.py` (IERS finals2000A.all;
solo filas `I` traen LOD — las 372 de predicción `P` vienen vacías, verificado).
LOD medido hasta 2026-12-09; 111 horas (12-10 → 12-14) quedan NULL. En filas
viejas solo cambió `lod_ms` en 2,323 horas (revisiones del IERS, máx. 0.024 ms,
+24 horas antes NULL); fase y sicigia idénticas. Respaldo
`~/backups/Sentinel_Omega/astronomia-20261214-0820.db`. Paso diario nuevo:
`core/astronomia_extension.extender_astronomia`, llamado por `barrido_diario`
antes de aprender (horas nuevas con NULL → PyEphem → LOD solo IERS medido;
IERS caído = NULL). `tests/test_astronomia_extension.py` 4/4 (mutación con
DEFAULT benigno cae). Dry-run contra la DB real: 0 pendientes.

### Fase 1b (erupciones/tormentas) dejó de aprender — ahora diaria

`tbl_eventos_no_sismicos` terminaba en 2026-10-04 (tormentas) / 2026-08-31
(erupciones) aunque `tbl_clima_espacial_raw` tiene 9 horas con Kp≥6 (máx 7)
desde el 10-05. Dos causas: `entrenar_reconocimiento_no_sismico` solo derivaba
el catálogo **si la tabla estaba vacía**, y la Fase 1b solo corría en el
rebuild completo (el incremental diario es solo sísmico). Arreglo: derivación
siempre (idempotente), parámetro `desde`, y `entrenar_incremental_no_sismico`
(desde el último evento ERUPCION_/TORMENTA_ con firma) llamado por
`barrido_diario` tras `entrenar_incremental`. `tests/test_fase1b_incremental.py`
3/3 (mutación: 2 caen); H11 sigue 9/9. **Primera corrida real: barrido del
2026-12-15 00:45 — verificar firmas nuevas en `tbl_firma_eventos`.**

### Catálogo volcánico NASA en el barrido diario

`tbl_desgasificacion_raw` (2,982 filas, último 2026-11-06) estaba al día con el
último archivo NASA (`MSVOLSO2L4_20261113`), pero solo se bajaba en el backcast
manual. La ingesta (con su registro de conflictos P3) se extrajo a
`backcast.ingerir_desgasificacion` y `barrido_diario` la llama cada noche
(idempotente). Además escribe `tbl_eventos_volcanicos_fuente`: había **26 filas
en raw sin fuente** que una reconstrucción por cambio de topología habría
borrado; repuestas (fuente 2,956 → 2,982, 0 huérfanas). La cascada diaria sigue
en `--solo-recalcular` (`--refetch` purga firmas: no se programa).
`tests/test_ingesta_desgasificacion.py` 4/4 (mutación cae). Respaldo
`~/backups/Sentinel_Omega/volcanico-20261214-*.db`.

### Rayos GOES GLM — nueva fuente; BLUE_JET/SPRITE_ROJO reetiquetados

Decisión del Capitán (2026-12-14): GOES GLM L2 LCFA (buckets públicos NOAA
`noaa-goes19`/`noaa-goes18`, sin llave), **un archivo de 20 s por ciclo por
satélite** (~170 MB/día; muestra ~7 % del tiempo). `infrastructure/api/goes_glm.py`
(h5py, `_Unsigned` de `flash_energy` respetado) agrega por nodo UVG con el mismo
haversine del sistema; solo los nodos dentro del campo de visión (≤52°) llevan
renglón — 0 rayos es medición, fuera de vista es NULL. Tablas nuevas
`tbl_rayos_glm_archivos` (anti doble conteo) y `tbl_rayos_glm_hora`
(`infrastructure/pipeline/rayos_glm.py`). Prueba real: 1.7 s ambos satélites,
65/61 nodos visibles.

Los detectores BLUE_JET y SPRITE_ROJO eran reglas OWM de 4 estaciones sin
calibrar que nunca dispararon. Ahora son **condiciones favorables** (no
observaciones: ningún satélite público ve TLE en tiempo real): Blue Jet = tasa
de rayos del nodo ≥ P99 histórico; sprite = energía óptica máxima ≥ P99. Sin
≥7 días y ≥2,000 horas-nodo no hay umbral y no disparan (regla 8); el log del
ciclo dice cuánto falta. Tests: `test_rayos_glm.py` 7/7 (mutación cae),
`test_precursor.py` reescrito para Blue Jet/sprite (la regla OWM se retiró a
propósito y un test lo fija).

### Candado SQLite colgado en el runner (defecto previo) + interruptor GLM

`test_runner_risk_with_empty_data` tardaba **120 s** (= `ESPERA_CANDADO_S`) ya
con el código anterior — medido en copia aislada con los archivos originales:
con GOES/Trends vacíos `_persist_xray_trends` corría CREATE/ALTER/UPDATE sin
commit y la conexión dejaba la escritura abierta. Arreglo: `repo._commit()` al
final (respeta `defer_commit`); igual en `_rayos_glm`. 120 s → 0.18 s.
`tests/test_persist_sin_candado.py` (mutación cae). Barrido de hermanos en
`layer_runners`: `_persist_clima` ya commitea. Además `SENTINEL_GLM_ENABLED=0`
apaga GLM; el `conftest` lo fija para que un test de runner no salga a la red
(los tests de GLM prueban el módulo directo).

### Tests sin red en `test_pipeline` + respaldo de tuning renovado

- `test_delta_data` y `test_geodynamic_runner` tardaban ~80 s cada uno:
  `fetch_delta_data` salía a la red por Yahoo BTC y `delta_enriched.fetch_all`
  (sin mock). Fixture autouse en `test_pipeline.py` (sin dato / ConnectionError,
  las rutas fail-soft reales): 80 s → 0.4 s, 51/51.
- `respaldos-tuning` (WARN 33 días): nuevo
  `sentinel_omega-despliegue-2026-12-14-sin-env.tar.xz` (los 20 archivos de
  código tocados hoy + CHANGELOG; 0 coincidencias de patrón de token; 201,296 B,
  sha256 `dff8616e…`) registrado en `SHA_RESPALDOS` de
  `mantenimiento_respaldos.sh`. El verificador: todos OK, "más reciente hace 0
  días". Su exit sigue en WARN por diseño (tarballs §19 AUSENTE_EN_DEAMONX:
  viven en Drive, verificación de Mole).

### Apagado a mitad de ciclo

Al bajar el launcher (08:19) no atendió SIGTERM — el hilo principal estaba en
`join(420)` de una pieza mientras el worker colgaba en Copernicus — y systemd
lo mató con SIGKILL. Ahora `esperar_worker` hace el join en rebanadas de 1 s;
con apagado pedido da `SENTINEL_SHUTDOWN_GRACE_S` (5 s) y sale 0 sin commitear
el ciclo a medias (heartbeat `shutdown_mid_cycle`).
`tests/test_launcher_apagado_ciclo.py` 4/4 (mutación cae).

### Otros

- `sentinel-omega-watchdog`: falso positivo "falta nemotron-mini" (la config
  usa el nombre corto; Ollama reporta `:latest`) → `agent_bridge._con_tag()`;
  `test_agent_bridge_tags.py` 4/4; watchdog reiniciado → `OK net+agent+heartbeat`.
- Units del repo desfasadas del vivo: `deploy/sentinel-omega-mantenimiento.timer`
  (repo `daily`, vivo 00:45) y `deploy/sentinel-omega.service` (faltaba
  `SENTINEL_DATA_DIR`) → sincronizadas desde las instaladas.
- Rutas rotas por la reorganización del home (2026-12-14): `scripts/doc_sequence_2026_12.py`
  (P-DOC-01 y H-CL-12 → `_trabajo/paquetes/…`), `tests/test_fix_f1_2.py`
  (f1-2 → `_trabajo/paquetes/UNIFICACION-2026-11-26/…`),
  `sentinel_experto/scripts/mantenimiento_respaldos.sh` (respaldos-tuning →
  `~/backups/Sentinel_Omega/respaldos-tuning`). Este último avisa (real): respaldos
  sin renovar hace 33 días (> 30).

### Tablero Dash 8128: vistas D1–D4 de la auditoría de documentos originales (2026-12-14)

Fuente: `estado/AUDITORIA_DOCS_ORIGINALES_2026-12-14.md` (Doc(6), especificación del dashboard).
Módulo nuevo `infrastructure/dashboard/dash/vistas_auditoria.py`; con él el Dash pasa de 17 a 21 pestañas.

- **📑 REPORTES (D1):** muestra el estado de los reportes comparativo, ejecutivo, semanal y mensual con su fecha. El anual se declara «no se genera (sin dato)». Lector Markdown con lista blanca (path traversal cerrado); las gráficas PNG se nombran, no se sirven.
- **🌀 GALERÍA CIMÁTICA (D2):** top 10 de `tbl_cimatica_patrones` por frecuencia. La figura es un puerto 1:1 de `CimaticaFigura.tsx` (fnv1a + mulberry32), verificado bit a bit contra node.
- **⚖️ CARGA TERRESTRE (D3):** percentil de la energía sísmica liberada en 30 d (Gutenberg-Richter, M≥4.5 homogéneo 1994→hoy) contra 12,007 ventanas históricas. Un hueco de ingesta es NaN, no 0; con menos de 27 días medidos en la ventana, el resultado es «sin dato». Primer valor: percentil 63.7 (≈ Mw 7.58 equivalente). La energía «contenida» se declara no medible.
- **🧭 TRAZABILIDAD (D4):** votos vivos del Juez (`fase='viva'`, `en_vivo=1`) por bot, antes/durante/después de un evento M≥5.5, en ±72 h.
- **Hallazgo:** `TBL_NODOS_TOPOLOGIA.energia_acumulada/saturacion` están **congeladas desde 2026-08-16**: `repository.update_nodo_energy` no tiene llamadores y `tbl_nodo_estado_dinamico` tiene 0 filas. Barrido hermano: la RED UVG del Dash y el ranking de saturación del Streamlit ahora lo dicen con la fecha de la última escritura. Decidir quién la calcula queda para el Capitán.
- **Tests:** `tests/test_dash_vistas_auditoria.py`, 7 tests. Validación por mutación: hueco→0 tumba 2 y quitar la lista blanca tumba 1.

### Decisiones A1–A7 del Capitán (2026-12-14)

Mandato: «deja ese SQLite para A1 … Lo de red de nodos sí necesitamos hacerlo …
integrar las imágenes de A3 … pruébalo … con datos reales. Lo de A4 … hacer lo de
la recomendación. Déjalo así para A6. Y para A7, reorganízalo». A5 no se tocó.

- **A1 — SQLite se queda.** Decisión: no migrar a PostgreSQL mientras funcione.
- **A6 — cadencia del Juez** sin cambio (4 h).
- **A7 — Dash por módulo** (`dash/vistas_por_bot.py`): 29 pestañas en 11 secciones en
  orden Doc(6) (Inicio, Operación, Red VG 3D, SNT, Beta, Alfa, Delta, Padre,
  Reportes, Auditoría, Laboratorio); ninguna pestaña se pierde (las no mapeadas
  van a «Otras»). Pestañas nuevas: operación, red 3D (globo ortográfico con
  estado de nodo, enlaces y ficha), SNT, Beta, Alfa, Delta, Padre (asertividad
  30 d/7 d **con** ganancia de Molchan, consenso, carga, mapa de calor Spearman)
  y Auditoría (línea de tiempo + FP/FALLO con la verdad del Juez). Defecto
  corregido en el camino: un componente Dash sin hijos es *falsy*, así que
  `if graf:` tiraba gráficas en silencio → `is not None` (test de regresión).
  `tests/test_dash_vistas_por_bot.py` 6/6.
- **A2 — red de nodos UVG** (`pipeline/red_uvg.py`, en el barrido diario):
  ficha por nodo (malla ideal RTC-62 con su distancia, relieve ETOPO1 vía
  opentopodata, clase geográfica, estado por actividad contra su propio P25,
  intensidad = percentil mid-rank de la energía de 30 d contra su historia,
  NULL sin historia) y `tbl_enlaces_nodos` (saltos M≥4,5 a 48 h contra el nulo
  marginal, binomial con Bonferroni; «fuerte» exige lift ≥ 2 en LAS DOS mitades).
  **Medido:** los 7 enlaces fuertes son vecinos < 260 km (Chiapas/Guatemala/
  Tehuantepec, Nankai) → réplicas tipo Omori, **cero** transferencia a distancia.
  `repository.upsert_nodo/bulk_upsert_nodos`: `INSERT OR REPLACE` →
  `ON CONFLICT DO UPDATE` (el REPLACE borraba la ficha). La saturación ya no
  está congelada: los avisos del Dash y del Streamlit muestran el último
  recálculo y avisan si pasa de 48 h. `tests/test_red_uvg.py` 9/9.
  - **Nodos 126–129 activados** (ventana controlada, GO «dale, sigue con la
    ventana de activación A2»): Baikal (53,5 N 108,0 E), Clarion-Clipperton
    (11,4543 N −135,76346), polos magnéticos 2025 de NOAA NCEI (N 85,778/138,057;
    S −63,851/135,061; migración 2015→2025 medida 453,3 / 88,6 km). Respaldo
    completo previo: `_trabajo/SENTINEL_OMEGA_PRO.db.pre_a2_20261214`
    (quick_check ok). Cascada `--solo-recalcular` rc=0: 3.861 sismos + 1 volcán
    cambian de nodo; purga respaldada en `*_pre_3ba862b45a4a54ce_20261214_155016`
    (TBL_FIRMAS 52.212, cimática de nodo 180.106, no sísmicos 1.256); 6.336 filas
    vivas del Juez marcadas `pre_…` (la asertividad viva arranca limpia).
    Reentrenamiento completo: ver abajo.
- **Medidos y NO integrados:** el RandomForest de `02_entrenar_uvg_model.py`
  (holdout temporal 80/20) acierta 5,8 % (M≥2,5) y 6,6 % (M≥4,5), PEOR que la
  moda (6,3 / 7,1 %) → sin habilidad. El radar euclidiano v28 da 0 diferencias de
  nodo contra haversine en 222.875 eventos (equivalente), y su `mV = mag×10` es
  sintético.

### A3 — InSAR real (prueba, no integrado) y A4 — histórico de rayos X de Alfa-2

Detalle: `estado/A3_A4_PRUEBA_SATELITAL_2026-12-14.md`.

- **A3:** COMET-LiCSAR (Sentinel-1, espejo `.public`), Campi Flegrei. Pares de
  6 días = ruido troposférico (σ 10,3 mm; cadena de 31 pares no significativa).
  Par anual 2024-06→2025-06: **+124 mm LOS** en Pozzuoli con campana radial
  (+9 mm a 10–15 km): deformación real medida. Rezago LiCSAR ~5 meses → sirve
  como estado lento por nodo volcánico, no como precursor de 72 h. Integración
  pendiente de GO.
- **A4 rayos X:** `pipeline/xray_historico.py` → `tbl_xray_historico`, NOAA NCEI
  XRS L2 avg1m científico GOES-08…19: **278.154 h** 1995-01-03 → 2026-12-13
  (35 archivos, 0 fallos). Validado con llamaradas conocidas (2001-04-15 X14,4 =
  2,07e-3 = X14,4/0,7 exacto: el científico no lleva el factor 0,7 de SWPC;
  2015-05-05 X2,7). `signature_engine._rasgos_xray`: el científico manda hora por
  hora y el vivo cubre lo que falta. Antes, toda firma de Alfa-2 previa a
  2026-12-02 llevaba `xray_*` en NULL. `tests/test_xray_historico.py` 3/3.
- **Defecto corregido — hora parcial del xray vivo:** `_persist_xray_trends`
  hacía `INSERT OR IGNORE`; la hora en curso se quedaba con los minutos del
  primer ciclo. Contra el científico (278 h): 37 h marcadas B que fueron C y 2 M
  perdidas. Fix: columna `n_min` + UPSERT solo con más minutos y misma banda.
  `tests/test_xray_vivo_hora_completa.py` (mutación: cae).
- **A4 térmico (MODIS/FIRMS): bloqueado** — FIRMS exige `MAP_KEY` (gratuita,
  registro del Capitán); no existe en ningún `.env*`. No se inventa.

### Reentrenamiento completo tras A2 (unit `sentinel-omega-entrenar-a2`)

15:50 → 19:06 CST, «Training complete», 0 tracebacks. Las 6 líneas ERROR son el
diagnóstico por diseño «consolidadas y NINGUNA exigible» (alfa1, beta2, delta,
alfa2, omega, loki). Discriminación: 11.479 exigibles de 32.736.

| bot | total | consolidadas | exigibles |
|---|---|---|---|
| padre | 34.765 | 14.598 | 8.125 |
| beta1 | 5.135 | 3.529 | 3.354 |
| beta2 | 2.470 | 1.819 | 0 |
| loki | 2.436 | 1.480 | 0 |
| alfa1 | 1.761 | 1.308 | 0 |
| omega | 1.322 | 983 | 0 |
| delta | 898 | 593 | 0 |
| alfa2 | 74 | 50 | 0 |

`mejora_causal` = None en todos (PRE n = 0, porque la cascada marcó `pre_…`
las filas vivas). beta1 POST: causal 0,975, falsa alarma 0,725.

### Modelos de sombra: siempre arriba, el voto lo gana la ganancia en vivo

GO del Capitán: «no discriminar los modelos … siempre tienen que estar
aprendiendo». La regla de «no reencender» venía de IAs previas, no de él.

- `models/sombra/` (nuevo): `train_onnx_from_db --sombra` reentrena con todo
  el histórico y **escribe siempre**, apruebe o no la compuerta. Los `.onnx`
  de producción no se tocan (md5 verificados antes y después).
- `core/sombra.py`: cada ciclo el modelo de sombra opina y se anota
  `sombra_senal/conf/peso` en la fila del Juez. `medir_sombra` califica
  contra la verdad por fila. Peso del voto = 1 − 1/G si G > 1 con binomial
  p < 0,05; si no, 0. Las guardas de fuga y de rasgo ausente siguen callando
  al modelo (eso corrige el vector, no discrimina).
- AUC de los hijos de sombra (20:29): alfa1 0,466 · beta1 0,753 (nulo por
  nodo 0,866, ganancia −0,112) · beta2 0,471 · delta 0,440 · omega 0,490 ·
  loki 0,465 · alfa2 degenerado (77 muestras, todas calma).

### Meta-modelo del Padre en sombra («patrones dentro de los patrones»)

- `models/train_padre_meta.py`: la entrada es la salida cruda (conf, sig) de
  cada hijo más un indicador de presencia, 18 columnas (`orden_meta()`). alfa2
  queda fuera de la entrada (una sola clase). Para el apilado, las predicciones
  de los hijos salen en cadena hacia adelante (K = 5 tramos temporales): el
  meta nunca ve una predicción hecha sobre datos con que se entrenó el hijo.
- **Medido (5.599 ventanas, corte temporal, 68 positivas en test):** AUC
  **0,670** (inferior 0,559) contra el mejor hijo solo, beta1, con **0,678**
  en el mismo corte, y nulo por nodo **0,860** (ganancia −0,189). **Hoy el
  meta no le gana ni a beta1 solo ni al nulo.** Se escribe en sombra igual;
  el Juez lo califica en vivo.
- En vivo (`core/sombra.senal_padre_meta`, cableado en
  `layer_runners._sombra_padre`): se anota en `consensus.metadata` y en la
  fila del Juez del Padre (`sombra_senal/conf/peso/hijos`). **Vota con lo
  ganado**, porque el Padre ES el Árbitro/Meta-Core según el diseño (Drive:
  «8 pasos», paso 8; «sentinel Omega 2»). Su peso = 1 − 1/G medido en vivo
  (0 hasta que G sea significativa, así que hoy no cambia nada). Con peso > 0
  compite con el consenso de reglas por conf × peso. No pisa un veto del Padre.
  La fila del Juez guarda `sombra_gano` (meta/consenso/veto) y lo que decía
  el consenso.
- Punta a punta, con los modelos reales y 200 vectores vivos reales: los 6
  hijos presentes. Resultado: NEUTRAL 195 / WATCH 5, conf 0,32–0,63
  (sd 0,084, no constante).
- Suite completa tras el cableado y el voto: EXIT 0, **1.781 passed**, 0 fallos, 0
  saltados; la guarda de `models/` pasó y el md5 de producción no cambió.
- Tests: `test_padre_meta.py` 3/3 y `test_padre_meta_vivo.py` 13/13 (+5 del voto;
  4 mutaciones más caen: veto ignorado, voto sin ponderar, voto sin peso
  ganado y fila del Juez sin `sombra_gano`). Por
  mutación caen, cada uno con su prueba:
  - apilado con futuro;
  - hijo callado contado como presente;
  - dimensión no verificada;
  - fuga de claves ajenas a la fila del Juez;
  - rasgos reusados entre ciclos;
  - columnas (conf, sig) invertidas.

### Bandas por rasgo con quórum: implementadas, medidas y APAGADAS

`core/firmas/bandas.py` (`BANDAS_ACTIVAS = False`). La banda se aprende en el
preentrenamiento (Fase 1): Welford por firma en escala transformada; varianza
de dominio DENTRO de la firma; episodios independientes ≥ 336 h; tope en el σ
del dominio. Tiene quórum duro (binomial) y suave (B). Comparación justa
(últimos 29.999 eventos, mismas 250/250 ventanas, criterio A.13), lift por bot:

| bot | relativa | bandas duro | bandas suave |
|---|---|---|---|
| beta1 | **4,56** | 0,93 | 2,01 |
| padre | **4,05** | 1,81 | 1,50 |
| delta | **1,40** | 1,26 | 1,18 |
| alfa1 | 1,13 | 1,13 | 1,11 |
| beta2 | 1,11 | 1,05 | 1,05 |
| loki | 1,10 | 1,22 | 1,17 |
| omega | 1,06 | 1,13 | 1,11 |

Las bandas pierden justo en los bots que discriminan, así que se quedan
apagadas (decisión delegada por el Capitán: «la que quieres que sea más
efectiva»). Con la bandera apagada, el motor es idéntico al anterior.
`test_bandas_firma.py` 18/18; 6 mutaciones caen. Una primera muestra
(1994–2001) dejaba fuera a beta2, loki, delta y alfa2 por no tener datos en
ese rango: error de muestreo, rehecho.

### Incidente de la suite: tests escribiendo en `models/` reales (corregido)

`train_onnx_from_db` fijaba `_DESTINO = MODELS_DIR` al importar, así que el
monkeypatch de los tests ya no lo alcanzaba. Una suite completa sobrescribió
`alfa1_spaceweather_rf.onnx` y `models_meta.json` de producción y dejó 4
archivos en `_archive/`.

- Restaurado desde `_archive` con md5 = git HEAD = copia fiel de la mañana.
  Los 4 sobrantes van a `_trabajo/cuarentena_suite_20261214/` (no se borraron).
- Sin efecto vivo: Sentinel estaba abajo y los ONNX de producción apagados.
- Fix: `_destino()` se resuelve en uso.
- Guarda nueva en `tests/conftest.py`: una foto md5 de `models/` al inicio y
  al final de la sesión; falla nombrando el archivo. Validada por mutación.

### Sentinel ABAJO por decisión del Capitán

«Pues yo diría que no lo levantes, porque al final vamos a volverlo a bajar.»
Están parados `sentinel-omega` y el watchdog, y los timers rutinas,
mantenimiento, onnx-retrain, autofix y autofix-full. Al levantar hay que
rellenar el hueco de USGS, xray NCEI, OMNI y el catálogo volcánico.


## [Unreleased] - 2026-12-13 — Cadena Delta (paquetes 1–6), recuperación sísmica, fix H-FETCH D1–D6 desplegado y vigilancia cumplida

Trabajo del 2026-12-09 al 2026-12-13 ejecutado por la cadena interna
(Programación → Vigía → Datos → Auditor → Capitán), con reportes firmados en
`~/workspace/sentinel-omega/` y `~/workspace/auditoria/` (esta caja). Esta
entrada pone el repo vivo al día para auditoría; los números son medidos, con
fecha. Sin push a GitHub (decisión del Capitán pendiente).

### Paquetes Delta 1–6 (cerrados en cadena el 2026-12-09)

- **Paquete 1 — H07/H08 resync del clon: PASA.** Tres archivos divergentes
  sincronizados vivo → clon en árbol de trabajo, sin commit (`pesos.py`,
  `launcher.py`, `models_meta.json`); H08 resuelto por la sincronización
  (cero `bearish` en el scanner del clon).
- **Paquete 2 — H01+H04+H05: PASA (verificación).** Ya estaban corregidos en
  el vivo; no se modificó código.
- **Paquete 3 — H20 diagnosticado: PASA.** Causa: fórmula recta
  `0.35·geo + 0.40·schu + 0.25·sent` envenenada por NaN; el fix
  (`cross.py`, renormaliza sobre componentes finitos) ya estaba vivo y
  medido desde el 2026-11-26.
- **Paquete 4 — H11 marcado del hueco de psique: PASA en el clon, NO
  desplegado.** El hueco 2026-01-02 → 2026-11-14 (0 filas) hacía que Delta
  perdiera rasgos y el driver descartara ventanas en silencio; el paquete
  marca el hueco, no cambia lo entrenado. **El despliegue de H11 sigue
  pendiente de decisión del Capitán; no está en el vivo.**
- **Paquete 5 — H12 precondiciones del trial: NO-GO / GO CONDICIONAL.**
  NO-GO sobre historial consolidado (precondición 1 sin cumplirse: backfill
  `--todo` nunca aplicado, OWM sin histórico, D-15/D-17/D-12 no construidos);
  GO CONDICIONAL sobre el historial actual con 9 condiciones si el Capitán
  lo acepta. Costo real del trial ~3.35 h (rebuild 2026-10-29), no 36 h.
  **La decisión sobre el historial es del Capitán.**
- **Paquete 6 — H17+H18 trazabilidad/archivo: PASA.** H17 documentado sin
  cambio de comportamiento (`market_signal` es etiqueta de trazabilidad, no
  voto); H18: copias viejas `staging/snt_delta/` archivadas en el clon con
  manifiesto, sin borrar. **El movimiento H18 no se aplicó en el vivo** (el
  staging vivo conserva los 3 archivos).
- **Compuerta H10 (Delta ONNX): sigue negando.** Vector 18 vivo desde el
  2026-11-26; lo ciego era el modelo, no el vector. Última medición
  2026-12-08: **AUC 0.4630, ganancia −0.3807** sobre nulo-por-nodo 0.8438,
  cuarta medición consecutiva que no aprueba (compuerta: AUC ≥ 0.55 y
  ganancia ≥ 0.02). Delta sigue `enabled=false`, sin archivo de modelo en el
  vivo; el fósil archivado (AUC 0.455) **no se restaura**. Nada se reenciende
  por decreto ni con `--sin-compuerta`. H13: `TBL_FIRMAS` 52,179; Delta 954
  firmas, **0 exigibles** (medido 2026-12-10).

### Recuperación de la ingesta sísmica (2026-12-10)

- La ingesta sísmica estaba parada desde el 2026-12-05 01:08 UTC (medido en
  el addendum vivo H12). **Causa raíz:** el puente de memoria solo corría en
  el barrido diario de mantenimiento y su timer estaba deshabilitado.
- **Recuperada el 2026-12-10 ~16:49 CST:** timer
  `sentinel-omega-mantenimiento.timer` habilitado (dispara 00:45 diario),
  barrido de puesta al día con salida 0.
- Números: `tbl_eventos_sismicos_fuente` 222,297 filas (MAX 2026-12-05
  01:08 UTC, medido 2026-12-10) → **222,773 filas, MAX 2026-12-12 12:38 UTC**
  (medido 2026-12-14 00:24 CST); `tbl_historico_sismico_raw` 193,787 → 194,145,
  MAX 2026-12-12 12:00 UTC. La ingesta estaba al día hasta la caída de la
  máquina el 2026-12-12; el barrido del 2026-12-14 00:45 CST es el que debe
  avanzarla tras el reinicio — verificar el MAX después de ese barrido.

### Fix H-FETCH D1–D6: construido, corregido y desplegado (2026-12-10/11)

- **Evidencia (2026-12-10):** cinco filas fixture históricas en
  `tbl_psique_financiera` con la firma VIX 18.0 / FGI 50.0 / spread 0.8 /
  dominancia 0.54 / flags 5/5 y BTC real variable (borradas con GO del
  Capitán el 2026-11-26 y el 2026-12-05). Mecanismo **no identificado con
  evidencia positiva**: hipótesis LOCF, código vivo distinto y otro escritor
  conocido descartadas por evidencia; el escritor real no está en el árbol
  vivo, su historia, copias contemporáneas ni bytecode. La firma es real
  (verificada en el backup del 2026-12-05 09:05 UTC).
- **El fix (dato faltante = NULL en la cadena Delta, nunca default benigno):**
  D1 `delta_confidence` faltante → NULL; D2 `delta_composite_score` faltante
  → NULL; D3 completitud 0.0 es razón medida (0/4 fuentes), se quitó el
  `or 0.0` muerto; D4 el log muestra el valor crudo (None se ve None); D5
  compuesto de backfill sin componentes → NULL (el 0.0 numérico se conserva
  solo para régimen/confianza); D6 `volatilidad_24h` sin `DEFAULT 0.0`
  (INSERT con NULL explícito + DDL sin DEFAULT + migración). D8/D9
  documentados sin cambio. Tests: 16 nuevos 16/16, regresión 57/57,
  fail-without-fix 11/16; suite Kali 1,649/4/3 (4 fallos preexistentes,
  verificados con y sin el fix).
- **Hallazgo grave D-FIX-AUD-1 (Auditor, 2026-12-11):** el artefacto de
  migración D6 original (bundle SQL y función) recreaba
  `tbl_psique_financiera` con **3 columnas**; la tabla viva tiene **8**
  (base + vix/fear_greed/yield_spread/btc_dominance/fetch_flags). Aplicado,
  habría destruido las 5 columnas extra con todo su histórico medido. El
  hueco: los scratch de verificación y el fixture del test modelaban solo
  las 3 columnas base. **Lección registrada: un artefacto de migración se
  verifica contra el esquema que la tabla viva realmente tiene, no contra el
  DDL del repo.** La migración nunca se aplicó en esa forma.
- **Corrección (2026-12-11):** la función reconstruye desde el DDL de
  `sqlite_master` quitando solo el `DEFAULT 0.0` y copia todas las columnas
  (sobrevive incluso una 9ª columna hipotética; aborta sin tocar si el DDL
  no es el esperado); el bundle lista las 8 columnas con guarda CHECK que
  aborta si el esquema no es el esperado; el test modela el esquema vivo de
  8 columnas — **falla con el artefacto anterior y pasa con el corregido**.
  Re-verificado en cadena: Vigía PASA → Datos CONCURRO → Auditor CONCURRO.
  **NO usar el artefacto anterior.**
- **Despliegue (2026-12-11 10:13 CST, ejecutado y firmado por el Vigía):**
  respaldo previo de código y DB en
  `/home/deamon/backups/despliegue-d1d6-2026-12-11/`; código desplegado con
  md5 vivos = md5 del clon (`data_pipeline.py` `b32cc99f…`, `historico.py`
  `5ec7c5ba…`, `backcast.py` `0aa2a311…`, `schema.py` `e5831dbb…`, test
  `d5e29e0d…`); bundle corregido aplicado (md5 `63691370…`): **8 columnas
  preservadas, conteos antes/después idénticos (4,681 filas; vix 3,396 /
  FGI 556 / spread 556 / dominancia 555 / flags 556), `volatilidad_24h` sin
  DEFAULT, firma 0, integrity ok — cero pérdida de datos.** Reporte:
  `VERIFICACION_DESPLIEGUE_D1_D6_HFETCH_2026-12-11.md`.

### Vigilancia de 24 h post-despliegue: cumplida y firmada (2026-12-13)

- Ventana 2026-12-11 10:13 → 2026-12-12 10:13 CST, criterio 0 filas nuevas
  con la firma. Cinco chequeos sanos hasta el 2026-12-12 04:15 CST; la
  máquina cayó después (última escritura en DB ~07:04 CST del 12 dic, abajo
  ~25 h, arranque 2026-12-13 08:24:47 CST). El cierre no se firmó sin
  números: se verificó sobre la DB al volver el túnel.
- **Chequeo final 2026-12-13 ~08:26 CST: firma 0 en toda la tabla** (cubre la
  ventana ciega 04:15–10:13 CST del 12 dic), dflt NULL, psique 4,702,
  integrity ok. Reporte: `CIERRE_VIGILANCIA_D1_D6_HFETCH_2026-12-13.md`.

### Reinicios del servicio 2026-12-13: por diseño

- Dos reinicios (salidas 10:29:50 y 10:37:06 CST, arranques 10:30:02 y
  10:37:17) por la guarda del launcher `CYCLE TIMEOUT: run_cycle() superó
  420s — salida no-cero para reinicio limpio por systemd`, ante red degradada
  (DNS fallando desde 09:10, read timeouts toda la mañana). Apagado ordenado,
  exit 1 por diseño; no crash, no OOM, no watchdog, no bucle. Sin pérdida de
  escritura (filas horarias de psique continuas, firma 0). Reporte:
  `REVISION_VIGIA_REINICIOS_SERVICIO_2026-12-13.md`.
- La máquina reinició de nuevo el 2026-12-13 23:45:08 CST; el servicio
  arrancó al boot (23:45:16 CST). Los reinicios del host/WSL2 son condición
  conocida; el servicio se levanta solo.

### Estado al 2026-12-14 00:24 CST (medido en vivo)

- Servicio `sentinel-omega.service` active/running (unit de usuario; verlo
  con `XDG_RUNTIME_DIR=/run/user/1000 systemctl --user ...`), MainPID 651
  desde el arranque del 2026-12-13 23:45:16 CST, NRestarts 0.
- Psique 4,719 filas, `MAX(timestamp_blk)` 2026-12-14 06:00 UTC; **firma 0**;
  `volatilidad_24h` sin DEFAULT; 8 columnas.
- Timer de mantenimiento active/waiting; próximo barrido 2026-12-14 00:45 CST.
- Decisiones abiertas del Capitán: trial H12 (historial actual con 9
  condiciones vs consolidado), P1 (sutura motor Delta del repo ↔ bot Delta),
  despliegue de H11. Nada a GitHub/main/publicación sin su decisión.

## [Unreleased] - 2026-12-02 — Plan P0–P6: E2E reproducible, archivo 2026-10-28 y NASA

### P0 — Resguardo e inventario

- Respaldo SQLite Online Backup en
  `/home/deamon/backups/Sentinel_Omega/2026-12-02/SENTINEL_OMEGA_PRO.pre_plan_2026-12-02.db`:
  2.461.032.448 bytes, SHA-256
  `133aab6b164aa4844ba1c6f0a7d1f945146a46b4fa4529342c83cb1411495c19`,
  `integrity_check=ok`.
- El inventario encontró 122 archivos modificados y numerosos archivos nuevos
  ajenos a esta tarea. No se hizo un commit indiscriminado: no hay una base
  limpia para separar trabajo ajeno con evidencia.

### P1 — Entrypoint E2E

- Añadido `scripts/e2e_sandbox.py`: copia código/DB, reutiliza sandbox sin
  sobrescribir backups, redirige estado y bloquea SQLite/escrituras de producción.
  Ejecuta launcher, Juez, snapshots Concilio y NASA opcional; informe JSON por
  dominio y códigos 0/2/1 para verified/degraded/failed.
- Cinco contratos unitarios, incluida prueba de fuego anti-producción. Dos
  corridas reales reutilizando el mismo árbol: **verified** (29462 y 29463),
  NASA idempotente en 2.982 claves y cero efectos externos.

### P2 — Recuperación histórica real 2026-10-28

- Cuatro espectrogramas públicos 00:00/06:00/12:00/18:00 descargados y medidos
  con el analizador WPC real: 2.08, 2.20, 2.20 y 2.11. Se importó únicamente el
  corte 00:00 UTC: **2.08 `wpc_tomsk_pct`**, frecuencia `NULL`.
- `dry_run_importer.py` ahora separa `archivo_sha256` (JSON/CSV) de
  `evidencia_sha256` (imagen); 12/12 tests. `apply_schumann_archive.py` aplica
  solo huecos, con doble chequeo transaccional y sin reabrir cuarentena.
- Aplicación primero en copia y después en producción; segunda importación
  rechazada, `quick_check=ok`. Las demás fechas faltantes permanecen NULL.

### P3 — NASA sin descarte silencioso

- 2.986 observaciones fuente = 2.982 claves únicas + 4 duplicados: uno exacto
  y tres con SO₂ distinto (Kliuchevskoi 2/1, Nyamuragira 8/10, Kilauea 11/43).
- `backcast.py` agrupa por PK y conserva todas las observaciones conflictivas en
  `tbl_desgasificacion_conflictos`; la primera medición principal no se pisa.
- Dos backfills en copia y uno en producción: 2.982 claves, 3 conflictos,
  4 ceros legacy conservados, `quick_check=ok`, máxima fecha 2026-11-06.

### P4/P5 — Cobertura y defaults residuales

- Los 12 skips previos se eliminaron: controles ONNX habilitados solo en
  memoria de test; artifact alfa1 negado medido (WATCH 0.608/0.599) sin
  presentarlo como habilidad; parametrización vacía convertida en aserción.
- TEC 70/2/350 retirado. Huracanes conserva `None` para viento/presión/movimiento
  ausentes, distingue fuente caída de cero tormentas y expone `status`.
- YAML alineado: satélite activo, Júpiter retirado, ONNX apagado y sin mocks.

### P6 — Certificación

- Regresión completa en sandbox con producción bloqueada: **1.639 passed,
  0 skipped, 0 failed**. Sintaxis de los entrypoints y `git diff --check` limpios.
- E2E limpia con `scripts/e2e_sandbox.py`: **verified**, ciclo sandbox 29472,
  cuatro dominios + consenso + Juez/snapshots + NASA. Reporte:
  `/tmp/opencode/sentinel-final-e2e/state/e2e_report_1796214942881.json`.

---

## [Unreleased] - 2026-12-02 — Integridad Schumann, GOES y defaults medidos

### Schumann: escala, procedencia y cuarentena

- `schumann_fallback.py` conserva `schumann_index` como `resonanceone_index`;
  retira la conversión 0.07 a WPC sin calibración de solape. `frecuencia_hz`
  sigue `NULL`. `corte_diario` y ambos backfills guardan `escala`,
  `fuente_timestamp` y `atraso_segundos`; un cero devuelto por el fetcher ya no
  se confunde con ausencia para disparar fallback.
- `tbl_schumann_vivo`, `tbl_schumann_diario` y `tbl_eventos_schumann` reciben
  migración forward-only de escala/procedencia/cuarentena. El enriquecimiento
  limita `actividad_h` y el arrastre a las **24 h del evento**; el histórico
  también guarda timestamp/atraso. WPC deja de consumir otras escalas o filas
  cuarentenadas en pipeline y delta_enriched.
- `backfill_schumann_missing.py` rechaza cualquier fecha distinta de hoy antes
  de abrir BD o red; `backfill_schumann_diario.py` mantiene el mismo bloqueo.
  Ninguna lectura viva puede reetiquetarse como historia.
- Añadido `scripts/cuarentena_schumann.py`, dry-run por defecto. Ensayo en copia
  y aplicación posterior en producción: **487 eventos** (`n_lecturas=0`) y el
  corte **2025-11-08** marcados; **29 escalas legacy** etiquetadas; **0 filas
  borradas o reescritas**. Totales conservados: 655 eventos y 39 cortes;
  segunda corrida 0 cambios; `PRAGMA integrity_check=ok`.
- Verificación específica: 52 pruebas de backfill/corte/LOCF/frescura y 2 de
  contrato de cuarentena, todas verdes. 2026-10-28 sigue sin recuperarse por
  falta de archivo histórico real.

### Instrumentos y ausencias honestas

- GOES filtra `energy == "0.1-0.8nm"` en el conector y defensa de alfa2; la
  banda 0.05–0.4 nm se excluye también en firmas, Juez, launcher, alertas,
  reportes y dashboard. `trends_mean` solo consume Google Trends 0–100, no
  pageviews Wikipedia. 61 pruebas relacionadas pasan.
- Retirado el proxy OWM μg/m³ → `so2_kt_*`/erupciones y su duplicado `90d`:
  no equivalen a NASA MSVOLSO2L4. `backcast.py` y `topologia_cascada.py`
  conservan SO₂ ausente como `NULL` (2 pruebas de regresión).
- Alfa1 devuelve `NO_SIGNAL` con Bz completamente NaN. Sin `ephem`, Luna es
  `NULL`/NaN; beta1/launcher no fabrican sicigia o LOD nominal, y beta2 no
  compara SO₂ contra baseline cero ausente.
- Contrato Delta ONNX corregido sin fabricar modelos: artifact presente debe
  cuadrar con el vector; ausente exige `enabled=false`, `path=null` y compuerta
  negada. El fósil de 16 entradas queda archivado, el vector vigente tiene 18.
  Los dos tests que fallaban por `delta_financial_lstm.onnx` ausente pasan.
- Aislamiento de suite: `test_item6_api.py` y `test_fase2_api_cierre_d8.py`
  restauran el valor previo de `SENTINEL_DB` en lugar de borrarlo. La fuga
  hacía que `TestOrchestrator` terminara leyendo producción; la secuencia de
  los tres módulos quedó verificada en sandbox.
- Documentación corregida: Omega sí ejecuta en vivo; cwd real
  `/home/deamon/Sentinel_Omega`; añadida la sección de scripts auditados.

### Verificación E2E en copia desechable

- Regresión completa en sandbox, con sockets y escrituras de producción
  bloqueados: **1.610 passed, 12 skipped, 0 failed** (1.622 recolectados).
  Los skips son 7 ONNX apagados por contrato, 4 pruebas legacy condicionadas
  a habilitar el modelo y una parametrización vacía conocida.
- Ciclo real con red y Telegram atrapado: `TBL_CICLOS` **29449**, consenso
  `neutral`, ocho bots en fase viva del Juez. Sin escrituras fuera del sandbox.
- Cobertura medida: clima espacial 09:00; ESA 10:00/rotación 10:43; GOES 10:00
  en banda 0.1–0.8 nm; USGS actualizado; OWM 10:41; finanzas 10:00 con BTC,
  dominancia, FGI, VIX y spread medidos. Las bandas GOES legacy se conservan
  pero no alimentan decisiones.
- Schumann: 21 eventos sin lectura en 24 h quedaron sin dato, no rellenados.
  Tomsk devuelve `Last-Modified` opcional para persistir timestamp/atraso;
  ausencia de header queda `NULL` (55 pruebas Schumann/backfill relacionadas).
- NASA separada del ciclo: 2.986 eventos MSVOLSO2L4 hasta 2026-11-06;
  backfill solo en copia, 2.982 filas por deduplicación PK, cuatro ceros legacy
  preservados sin reinterpretarlos. Juez y snapshots Concilio ejecutados;
  `goes_clase=C` y contratos `ts`/`auditoria` presentes.
- Despliegue: `sentinel-omega` y `sentinel-omega-dashboard-api` reiniciados y
  activos. Producción persistió el ciclo **29455** (2026-12-02 11:05:44 UTC),
  GOES 11:00 en 0.1–0.8 nm, heartbeat `cycle_end`, API `/api/health` OK y
  `PRAGMA quick_check=ok`; sin Traceback/OperationalError/timeout en el journal.

---

## [Unreleased] - 2026-12-02 — Importador histórico Schumann en dry-run

- Añadido `scripts/dry_run_importer.py`: lectura local JSON/CSV, verificación
  obligatoria de SHA-256, URL HTTP(S) y timestamp ISO 8601 con zona horaria.
  La URL se guarda como evidencia y nunca se descarga; no hay conexión ni opción
  de escritura en BD (`escrituras_bd=0`).
- Cada registro conserva `actividad` y `escala` sin calibración, queda etiquetado
  `fuente="archive"` y lleva procedencia propia. Faltantes no se convierten en
  cero, frecuencia queda `NULL`, y campos desconocidos o fechas duplicadas abortan
  en lugar de descartarse/sobrescribirse en silencio.
- Añadidos 10 tests de contrato en `test_dry_run_importer.py`: **10/10 passed**.
  CLI verificada punta a punta con un fixture temporal fuera de producción.
  **No se recuperó 2026-10-28**: todavía no se ha aportado un archivo histórico
  real y verificable; los días faltantes permanecen como estaban.

---

## [Unreleased] - 2026-11-28 — Auditoría total del pipeline (§7) + cola de despliegues

### Lo que se hizo (2026-11-14 → 2026-11-28, verificado contra código/servicios/BD)

**1. Auditoría total del pipeline (26–27 nov, orden de Elán 06:21).**
Ocho bloques (A–H) con 7 dueños, cobertura sin huecos. Reportes finales
verificados en disco: A (launcher/ciclo/pesos/Juez, 211 l. / `ddc94fe8…`,
9 hallazgos, 0 GRAVE); B (bots/Padre/consenso, 519 l. / `b35a8b5b…`,
75 hallazgos: 3G/13M/33B/26I); C (motor Delta/SNT, 614 l. / `bb9ced96…`);
D (entrenamiento/ONNX/retrain/DB, 484 l. / `add6d86b…`); E (API/dashboard/D8,
187 l. / `da73c527…` + consolidado 560 l. / `d0ca207f…`, 96 hallazgos:
3G/33M/36B/24I); F (deploy/ops, 492 l. / `ac5186f2…`); G (Concilio, M2 Capa A ENTREGADO 28 nov ~14:57, 475 l. / `f7d5adc7…`, 148
hallazgos: 2G/42M/56B/48I — GRAVE G-01: literales con formato de token
Telegram en `bench/vivo_ab_referencia.py:38-45`, relayado al Vigía; GRAVE
G-02: la rama de turnos devuelve el blackboard SIN `final_synthesis`; M3
Capa B despachado ~15:00, ETA ~29–30 nov); H (Telegram, 348 l. / `32fc7d38…` + adenda §6 41 l. / `a49cd0c2…`, §6 cerrado 9/9).
Hallazgos GRAVE de seguridad: C-SEC-1 (`fetchers.py` SSL sin verificar),
E-G1 (default retirado `DASH_PASS` en `dash/.env.example`), E-G2 (path
traversal `spa_server.py` + variante D8), E-G3 (`signal.alarm` en worker:
GOES X-ray sin dato). Todos con paquete → PASA del Vigía → despliegue con
GO de Elán → verificación en vivo (ver §4).

**2. Secuencia §7 (26 nov, GO Elán 10:50, "todo se tiene que aplicar").**
1º H07 CERRADO (clon sincronizado al vivo, commit `0e2ca87`); 2º H09 CERRADO
(latente PASA: `peso_voto` == mérito exacto en los 8); 3º motor+ONNX CERRADO
— el gate NO APRUEBA (AUC 0,4604 vs barra 0,8673; delta sigue OFF; fósil
archivado); 4º H20 CERRADO (3 defectos; composite 0,5221, completitud 1,0);
5º seguridad del reentrenamiento CERRADO (gate de respaldo C-M15, 3,35 h
medidas; ventana 01:00–05:00 CST, no domingo); 6º API CERRADO (10/10 tests);
O-ITEM5-8 harness CERRADO (12/12); 7º D8 CERRADO (desplegado 03:52, 14/14,
timer corregido `5748e00b…`); 8º H06 sutura — ESTUDIO COMPLETO (M4 PASA,
ver §5; construcción sin tocar por orden de Elán); 9º 2º pase COMPLETO
(H20-F4 + O-ITEM5-6, PASA; despliegue en la cola, ver §4); 10º proceso.
Retraining completo, ÚLTIMO, con su propio GO.

**3. Seguridad y datos (26–27 nov).**
H-D-7 (GRAVE): `deploy/.env.bak` retirado del árbol vivo. H-1: 17 copias
vivas de `.env` en stagings eliminadas (GO Elán; 8/8 vivas intactas, PASA
en vivo). Unificación pasos 2/3: 7 paquetes → `/home/deamon/paquetes-sentinel/`,
189 únicos rescatados 189/189 (PASA). Total_walls: migración completa
(`TBL_MURO_EVENTOS` 19,459 filas, todas `total_walls=4`). F-B-12: UPDATE
dirigido en `tbl_clima_espacial_raw` (181 derivadas computables aplicadas;
232 quedan NULL honestamente — la derivada gap-aware sería fórmula nueva).
D-FB12-1: 4 filas con derivada 0,0 errónea corregidas (−1,4 / 2,6 / −0,6 /
2,6; 0 ceros erróneos restantes). F1-1 + F1-2 y Opción B Delta (mérito por
episodio) desplegados y verificados PASA. P6: documento de correspondencia
Delta completo (157 l. / `6ee758ea…`, PASA).

**4. Cola de despliegues GO GENERAL (28 nov, GO Elán 11:52, voz).**
Orden: C-SEC-1 → E-G2 → E-G3 → E-G1 → A-02 → D-01 → F P1 → F P2 → F P3 →
2º pase. Desplegados 28 nov con PASA en vivo del Vigía (7/10): C-SEC-1
(11:56, launcher 424301), E-G2 (12:01, SPA 426024 + D8 426023; bind
`0.0.0.0:5173` sin cambio por CAVEATS de Elán), E-G3 (12:04, launcher
426400; GOES X-ray de vuelta: 169 filas nuevas en `tbl_xray_vivo`),
E-G1 (12:06, solo `dash/.env.example` → placeholder; Dash sin cambio),
A-02/A-07 (12:08, launcher 427487; alfa2 térmico + `clear_passes` vivos),
D-01 (12:12, launcher 428484; fail-soft en `layer_runners.py:985`),
F P1 (12:14, sin reinicio; shutdown/reboot según R-SHUTDOWN-1).
**F P2 DIFERIDO por Elán (28 nov ~14:45, "Lo dejamos para después")** —
preflight 19/19 vivos == orig, bloqueado en sudo (la contraseña se pide 2
veces: copia de `journald.conf` + reinicio de `systemd-journald`;
`deamon` no tiene NOPASSWD para `cp`/`systemctl`); nada corrido, nada
tocado; la cola queda pausada en F P2. F P3 y 2º pase pendientes.
Secuencia watchdog-primero en cada reinicio de launcher; Datos re-mide.
**PASO 2 (archivos sueltos en el home de la Kali) CERRADO 28 nov ~14:49:**
manifiesto 182 archivos (127 SIRVE / 55 ELIMINAR) + veredicto del Consejero
(7 archivos: 6 en raíz sin acción + `payload.json` → `datos/general/`):
**189/189** — movidos 126 + borrados 55 (respaldo
`respaldo-eliminar-paso2.tar`, 58 entradas, md5 `6d9bfef7…`) +
`payload.json` movido (md5 `ebf9790b…` antes y después) + 6 en raíz sin
acción; `.env.deamon` y `requirements_unified.txt` intactos; launcher
intacto (428484, NRestarts 0). `tmp-comprimido/` NO se tocó (únicas copias
comprimidas de 14 .kmb + als_search; tratamiento M3).

**5. H06 — estudio de saturación (M4, 280 l. / `dfbd0561…`, PASA del Vigía).**
Ninguna opción discrimina los ciclos hoy (A satura por nivel; B cambio de
régimen sin τ* calibrable; C-i = 0 por construcción; C-ii dispara inverso).
Composite INVERSO al miedo Delta (Spearman −0,7200). El salto de las 11:00
fue CÓDIGO (despliegue motor+ONNX), no mercado. Separador real: segundo
WATCH 372/372 — segundo votante identificado: **beta2** (389/391 ciclos,
99,5%, WATCH @ 0,40; loki se suma desde el 28 nov, 17/19 ciclos).
Seguimientos: (1) τ_C interino entregado 28 nov (≤0,45 → 100%, 0,50 →
97,1%, ≥0,55 → 0%; CONFIRMA M2; completa ~3 dic); (2) re-medición
interina ~29 nov, completa ~3 dic; (3) persistencia SPY/trends_stress
(spec 45 l. / `446b504a…`; paquete H06-3 ENTREGADO al Vigía 28 nov ~15:00,
antes de la ETA — reporte `e092bc07…`, 3 parches, test 7/7, aplicador T1–T3
verde; PASA pendiente; despliegue con GO de Elán tras el PASA);
(4) fuentes del hueco psique investigadas (4 de 5 en las fuentes vivas;
backfill 11 filas diarias ~30 nov); (5) segundo votante (ver arriba).
La sutura NO se construye todavía (el patrón cambió con el código); la
opción sale de la medición, no de una elección previa (dirección de Elán
28 nov 11:52).

**6. Eskdalemuir — decisión de Elán (28 nov 09:22): SE QUEDA COMO ESTÁ.**
No se retiran las 3 units, no se borra nada, no se re-habilita el timer.
No hace falta hoy (regla Schumann DESHABILITADA en `scanner.py`;
beta1 va por el espectro Kp; entrenamiento/ONNX lleva Schumann en 0,0
constante; la DB principal tiene 0 filas Eskdalemuir). Las DBs existen y
están íntegras (`eskdalemuir.db` 7,4 MB, 52,490 filas / 220 días,
`integrity_check` OK; reproceso 7,42 MB, mismos 220 días; 145 días
faltantes = hueco BGS). El servicio de descarga sigue ENABLED y re-baja el
zip de 21 GB en cada arranque (pendiente aparte).

**7. Hueco de bitácora (H-CL-09).**
No existe `BITACORA_2026-11-12.md` en `estado/` (19 bitácoras,
2026-09-20 → 2026-11-13). El trabajo del 10–12 nov (P0–P3/D1–D11/H1–H3/J-3,
rama `local/drift-2026-11-12`) solo está en la entrada del 13 nov de este
CHANGELOG ("Recuperado de commits (nov 10-12)… se listan por commit como
referencia") y en la bitácora 11-13 §9. Hueco de registro, no de trabajo.
La reconstrucción de la bitácora desde los commits es decisión de Elán
(pendiente; no entra en este cambio).

**8. Entorno (27 nov).**
Windows reinició 13× (MoUsoCoreWorker, service-pack planeado). Fix
`.wslconfig` con GO de Elán (memory=6GB + `autoMemoryReclaim=gradual`,
respaldo `.wslconfig.bak-2026-11-27`): el reinicio de WSL mató la Kali
~1h39m (de vuelta 14:06:14, boot `385be4c6`); RAM libre de Windows
196 MB → ~1,96 GB; vmmemWSL ~5,97 GiB bajo el tope de 6 GB. La Kali ya no
auto-arranca al pararse (solo `wsl -d kali-linux` manual). Túnel
Tailscale con flaps (falla del snapshot P2 07:00 UTC del 28 nov: hueco
NULL por diseño, DB viva intacta).

## [Unreleased] - 2026-11-30 — H06: saturación de las opciones A/B/C (estudio M4 + sutura)

### H06 — el estudio mide A, B y C; ninguna discrimina ciclos hoy

**Pregunta (Elán, 2026-11-26 13:55):** medir las opciones A, B y C de la
sutura enriquecido→voto y encontrar cuál se satura; la opción de despliegue
sale de la medición. **Estudio completo:** `docs/ESTUDIO_SATURA_H06_2026-11-26.md`
(280 l. / md5 `dfbd0561…`, M4 2026-11-26 ~16:47, revisión final del Vigía
PASA, 72 l. / md5 `d918dc93…`). Base: M1 (definiciones + fórmulas del vivo),
M2 (6,028 ciclos, 23 días, inversión exacta de la anomalía), M3 (6,033
ciclos + panel diario 24 días).

**Veredicto (M4): NINGUNA opción discrimina ciclos hoy.**

- **A** (composite modula la confianza del WATCH, voto y techo intactos):
  satura POR NIVEL — SAT-A1 = 100% (6,028/6,028), media |Δ| = 0.4051; en el
  régimen actual 0.48 → ~0.25 cada ciclo. SAT-A2 = 0 y SAT-A3 = 0 por
  construcción (la fuerza depende solo de `combined`; la rama depende de
  conteos, no de confianzas). MW AUC 0.552 (dw) y **0.406 INVERTIDA**
  (consenso WATCH vs NEUTRAL, p=1.9e-11): no hay umbral (Youden ≤ 0 en
  todos los τ).
- **B** (enriquecido como 4ª fuente de fear_score): satura POR ARRIBA con
  el código actual — la anomalía es ~0.96–1.00 en el régimen nuevo (τ ≤ 0.9
  dispara 100%) y fue ~0.008 durante 7 días con el código viejo; **τ* NO
  es identificable** (bimodal por versión de código, no por mercado). El
  parámetro que discrimina es w, no τ: w = 0.1 → nada; w ≥ 0.2 →
  WATCH-fuerte permanente (100%).
- **C-i** (composite como señal del Padre, misma familia): **0 por
  construcción** (active_families no cambia).
- **C-ii** (composite como señal propia del Padre, familia nueva):
  dispara AL REVÉS — 100% en el régimen actual (τ_C ≤ 0.40) y ~1.4–1.7%
  en 23 días (τ_C ≤ 0.40 → 1.73%; 0.45 → 1.41%; 0.50 → 1.38%;
  ≥ 0.55 → 0%). Ningún τ_C separa WATCH de NEUTRAL en la dirección útil
  (relación invertida, AUC 0.406).

**El composite y el miedo de Delta se mueven al revés:** comp↔comb
Spearman −0.7200 (Pearson −0.2035); lead/lag ±12 ciclos plano
(−0.720 → −0.724): la relación es de NIVEL/régimen, no temporal.
**El composite alto ⟺ NEUTRAL, no WATCH:** consenso WATCH vs NEUTRAL,
composite medio 0.0436 vs 0.0684; después del 3 nov, CERO ciclos con
consenso WATCH tienen composite ≥ 0.05 (0/452) frente a 987 neutrales
(post-3 nov; 1,155 en la ventana completa). El consenso NUNCA llegó a
ALERT en 23 días (neutral 79.0%, no_signal 13.2%, watch 7.8%, alert 0%).
**El salto de las 11:00 fue CÓDIGO, no mercado:** despliegue motor+ONNX
(2026-11-26 05:28–05:29 CST, cambio H01); último ciclo viejo 05:25:17 CST
composite 0.0347, primer ciclo nuevo 05:29:55 CST composite 0.423.
Régimen (c): media 0.4965, mediana 0.5129 (12 valores; la fila 22:00 UTC
es 0.5127, no 0.5128).

**El separador real es el segundo WATCH, no el composite:** con Delta en
WATCH, consenso WATCH ⟺ exactamente 1 otro WATCH de otro bot: 372/372
ciclos (media de otros = 1.000 exacta). **Segundo votante identificado
(seguimiento 5, 2026-11-28): beta2 en 389/391 ciclos (99.5%), WATCH @
0.40; loki se suma desde el 28 nov (17 ciclos, siempre junto a beta2).**
La sutura NO se construye todavía: el patrón cambió con el código nuevo
— en los 19 ciclos nuevos del 28 nov el "exactamente 1 otro votante" ya
no se cumple (loki acompaña a beta2).

**Dirección (Elán, 2026-11-28 11:52): la opción NO se elige — sale de la
medición.** El widget A/B/C quedó anulado; no se pregunta por A, B o C.
La sutura se construye cuando la medición diga qué opción discrimina
(ver seguimientos abajo). El composite no puede apoyarla sin
recalibración previa con código estable y más historia del régimen nuevo.

**Seguimientos H06 (estado 2026-11-30):** (1) τ_C interino entregado
2026-11-28 (51 l. / md5 `41d6fb82…`): τ_C ≤ 0.45 → 100% (34/34),
0.50 → 97.1% (33/34), ≥ 0.55 → 0%; CONFIRMA M2; completo ~3 dic.
(2) Re-medición interina y completa: en espera de la Kali (regla del
Capitán 2026-11-30: trabajos pesados uno por uno; primero el fine-tune
CASMI). (3) Persistencia SPY/trends_stress: spec entregada 2026-11-28
(45 l. / md5 `446b504a…`); construcción en Programación; Datos re-mide
tras el despliegue. (4) Fuentes del hueco psique: investigación
entregada 2026-11-28 (30 l. / md5 `1b0ccbfd…`); backfill de 11 filas
diarias (3–13 nov, btc_dominance NULL) en espera de la Kali. (5)
Segundo votante: entregado 2026-11-28 (52 l. / md5 `f4beedb7…`);
beta2 389/391 (99.5%); 19 ciclos nuevos del 28 nov incluidos.

**P4 (cadena solar→pánico→composite→WATCH): NO se sostiene en 23 días**
(48 tests, Bonferroni 0.00104, p mínima 0.029, ninguna sobrevive; el
pánico NO mueve el composite, todos los lags p>0.44; SPY y trends_stress
p95 NO MEDIBLES; psique solo cubre 14–26 nov).

**Precisiones del Vigía aplicadas en esta entrada (revisión final M4):**
(a) media del régimen (c) 0.4965, no 0.4966; (b) la descomposición de la
firma Delta es 758, no 753 (723 fuerte + 30 moderados sin señal en
ventana + 5 ciclos sin líneas Signal); (c) "1,155 neutrales" es la
ventana completa — post-3 nov son 987; (d) dw sin consenso, otros = 0
en 2,967 ciclos (recuento del Vigía) frente a 2,966 del reporte.

## [Unreleased] - 2026-11-13 — Auditoría doc↔código + cierre de deuda de documentación

### Lo que se hizo hoy (auditoría, todo verificado contra código/servicios/BD)

**1. Seguridad — credenciales del dashboard Dash (8128).** `dash/app.py` tenía
`DASH_USER`/`DASH_PASS` con **defaults hardcodeados** (`capitan`/`omega2026`) y
servía en `0.0.0.0:8128` con `/home/deamon/.env.deamon` sin definir esas
variables: producción corría con credenciales de libro (regla 1 rota). Fix:
sin entorno → el proceso **no arranca** (`sys.exit(3)`, systemd lo muestra
`failed`); única excepción `ASISTENCIA_ENTORNO=LAB` con aviso ruidoso.
Verificado en vivo: sin creds → 401; default viejo → 401; credenciales nuevas
(definidas en `.env.deamon`) → 200.

**2. Timeout del ciclo — la doc decía SIGALRM, el código NO.** AGENTS.md §2
documentaba `signal.alarm(60)` + `Alfa2Timeout`; eso salió el 2026-11-09. El
estado real, verificado contra `launcher.py` y `layer_runners.py`:
Alfa-2 thread con `join(180s)`; el ciclo entero corre en un **worker daemon**
cortado por el hilo principal con `join(CYCLE_TIMEOUT_S)` (`SENTINEL_CYCLE_TIMEOUT_S`,
default 420) → heartbeat `phase: cycle_timeout` + `sys.exit(1)` para que
systemd reinicie limpio. Medido: 0 `Cycle failed|CYCLE TIMEOUT` desde el
reinicio 03:15, ~285 ciclos/24h. AGENTS.md reescrito con el mecanismo vigente
y su historia (fix A1/P0-C del 2026-11-12).

**3. Documentación puesta al día con lo medido:**
- Rama viva: `local/recuperacion-datos-2026-09` → **`local/drift-2026-11-12`** (AGENTS.md, CLAUDE.md).
- Servicios: faltaban `sentinel-experto`, `sentinel-experto-web` (:8003), `vigia.service`, la familia de timers `mantenimiento-*` (12) + `chequeo-experto`; `vigia-sentinel` figuraba "inactivo" y está **activo**; los tres dashboards (8128/5173/8510) están **enabled y running**, no "comentados".
- `EnvironmentFile`: todos los servicios cargan `/home/deamon/.env.deamon` — el `deploy/.env` con `WATCHDOG_STREAMLIT_CHECK=0` **no aplica** (el chequeo de puerto del Streamlit sigue activo en vivo).
- Conteo de tests: las cifras "1.309 tests; 2 fallan (rojos deliberados de alfa1)" eran del 2026-10-11 sin reverificar. Resultado real de la suite completa del 2026-11-13: **VER BITÁCORA**.
- `SENTINEL_CYCLE_SECONDS` en `.env.deamon` no lo lee nadie (variable muerta); la real es `SENTINEL_CYCLE_TIMEOUT_S`.

**4. Bug real arreglado — la migración forward-only NO corría en DBs a versión
vigente.** La suite completa (**1.375 tests recogidos**, corrida ~9 min) dio
**1 falla**: `test_fase2_d1_escala_version.py::test_migracion_anade_la_columna_a_db_vieja`.
Causa medida: `init_database()` corta-circuito por `SCHEMA_VERSION` devolvía la
conexión sin ejecutar el DDL expandido, así que `_migrate_add_missing_columns`
(nueva, D1 del 2026-11-12) **nunca corría** en una DB ya en v11 — la columna
`escala_version` añadida sin bump de versión no migraba jamás. La DB viva la
tiene solo porque el bundle se aplicó a mano. Fix: el corto-circuito corre
siempre la parte barata (migración de columnas + `_asegurar_vistas_escala` +
commit); el no-op queda para el DDL pesado. Verificado: 4/4 en el archivo,
EXIT 0 en tests de DB relacionados, launcher reiniciado con ciclo persistido
(25151) y 0 errores. **El test que fallaba hizo su trabajo: estaba escrito y
nadie lo había corrido desde el commit del 2026-11-12.**

**5. Muro de 4 frentes consolidado (documentado aquí porque no tenía entrada).**
El muro financiero se midió MUERTO (0/7.830 desde el 2026-10-04,
`estado/MURO_FINANCIERO_2026-10-04.md`) y el 2026-11-12 se retiró de
`WALL_MEMBERS`: ahora son 4 frentes (geofísico, atmosférico, oceánico,
solar/geomagnético) y el umbral de breach sigue en ≥3/4. La columna
`wall_financiero` de `TBL_MURO_EVENTOS` se CONSERVA (esquema forward-only).
Consistente verificado: código → `REPORTE.md` ("Muro de los 4 frentes") →
digesto de Telegram ("0/4 activos").

**6. Recuperado de commits (nov 10-12, rama `local/drift-2026-11-12`)** — no
tenían entrada de CHANGELOG; se listan por commit como referencia:
`218c065` drift 2026-11-10/12 (tuning P0-P3, fix A+B, fase 1: D9/D11/C, .gitignore)
· `0403bab` d5: unidades autofix/dash, backfills, tests nuevos
· `66ca676` fase2: D1 escala motor + D8 cierre API + D4 H1/H3 + 19 umbrales Schumann
· `77e6eff` fase2: J-3 rama ALERT muerta por diseño (`padre/agent.py`)

**7. Higiene:** los units nuevos (`mantenimiento-*`, `chequeo-experto`,
`sentinel-experto*`, `vigia×2`) se copiaron a `deploy/` (commit de hoy) para
provisionamiento desde repo; se quitó el `.gitignore.2026-11-12-d5` suelto y la
variable muerta `SENTINEL_CYCLE_SECONDS` de `.env.deamon` (nadie la lee; la
real es `SENTINEL_CYCLE_TIMEOUT_S`).

### Despliegues en vivo 2026-11-13 (sin commit; rama `local/drift-2026-11-12`, HEAD `1a48fe3`)

**Mantenimiento experto MNT (~00:11).** 13 scripts + 26 units, 13 timers,
dry-run previo. Retención 30 días (MNT-03); MNT-05 dom 02:00; espejo Drive
verificado byte-idéntico. Log: `logs/DESPLIEGUE_MNT_2026-11-13.md`.

**Paquete de fixes 27/28 (~01:40; launcher reiniciado 01:44:20, PID 4033874).**
27 parches aplicados en vivo en el orden del README; 06 en HOLD (Eskdalemuir).
Reportes: `REPORTE_FINAL_DESPLIEGUE_FIXES_2026-11-13.md`.

**Cimática V1 por Telegram (~02:23).** Lógica de `_generar_imagen_cimatica`
extraída a la versión nueva (orden de Elán ~02:01). `charts.py` md5
`40d7500c…`; 14 tests nuevos; repro sha256 `b12a9146…`.

**Reinicio API (~02:48, PID 4049227).** H-API-AUTH activa: POST sin header →
503; GET /api/overview → 200 con `total_walls: 4`.

**Reboot de la máquina (~03:15:33, causa externa, no el despliegue).**
Servicios reiniciados 03:15:39, NRestarts=0. H-STREAMLIT en vivo desde
entonces; URLs de túnel rotadas.

**MNT-07 falso positivo + generar_reporte "Muro de los 5" (~04:11).**
MNT-07: patrón grep sin esquema (parche `02278f17…`).
generar_reporte: el dict `muro_walls` tenía 5 entradas incl. FINANCIERO;
se retiró la entrada (parche `7ae77bdf…`); en vivo (generación 04:00)
"Muro de los 4" ×5 / "Muro de los 5" ×0; pytest 32 passed.

**F-DELTA + P-CV-1 (~21:29; launcher reiniciado 21:40:05, PID 2667317).**
5 parches: F-DELTA-1 (`_persist_delta` escribe `tbl_psique_financiera` +
`btc_precio_usd`/`btc_vol_24h` en el fetch), F-DELTA-3 (market_signal fuera
del conteo ≥2; confianza máx 0.9→0.8), F-DELTA-4 (FGI>80 +0.4; WATCH fuerte
`>= 0.6`), P-CV-1 (glosario "Muro de los 4"). 15 tests nuevos 15/15 en vivo
(1.81 s); regresión 233 puntos, 0 F/E. Incidente: la corrida de tests en vivo
escribió 1 fila fixture en psique (bloque 03:00 UTC, FGI 50.0 / VIX 18.0).
Log: `logs/DESPLIEGUE_FIXES_F_DELTA_2026-11-13.log` (92 l. / `b53122f7…`).

**H-DBA1 opción A (~22:29; launcher reiniciado 22:33:01, PID 2807593).**
Causa: el propio launcher retenía el lock (transacción diferida Turno 2);
`_persist_delta` abría una segunda conexión de 120 s. Fix: el persist escribe
por la misma conexión del ciclo (sin commit ni close a mitad; fallback a lote
sin repo). 6 tests nuevos 6/6 en vivo (2.04 s); post-aplicación
`28b29599…` / `8a9e79cf…` / `fa618f97…`. **Primera fila psique genuina
2026-11-14 04:00 UTC** (FGI 13.0 real, VIX 19.3, fetch 5/5) + delta_cross 7
del mismo bloque; cero "Delta persist failed" desde el reinicio; **el reloj
de 30 días de F-DELTA-2 arranca en el bloque 04:00 UTC**. La fila fixture
03:00 NO se autocura (la hora ya rodó): queda marcada como fixture; borrarla
es decisión de Elán. Log: `logs/DESPLIEGUE_FIXES_H_DBA1_2026-11-13.log`
(139 l. / `c92860d0…`); verificación en vivo:
`VERIFICACION_VIVO_F_DELTA_1_POST_H_DBA1_2026-11-13.md` (51 l. / `b9851e1d…`).

---

## [Unreleased] - 2026-11-07 — Experimento Dirigido P0 + Fixes Pipeline + Dashboard Unificado

### Experimento Dirigido (P0) — Testing precursores alternativos (siguiendo `docs/EXPERIMENTO_DIRIGIDO.md`)

**Objetivo**: Mejorar Molchan Gain de 0.799x → >1.0 probando precursores con física más plausible que Schumann.

**Protocolo**: 4 reglas — hipótesis declarada ANTES, modelo nulo emparejado por época (±15d estacional), 11 semillas distintas, control más barato primero.

| Precursor | Fuente BD | Historia | 11 Semillas | Resultado | σ max |
|-----------|-----------|----------|-------------|-----------|-------|
| **Migración enjambres (Omori difuso)** | `tbl_eventos_sismicos_fuente` (220k hipocentros 1994-2026) | 32 años | ✅ 11/11 | ❌ **NEGATIVO** | 0.4σ |
| **Radón (proxy SO₂ volcánico)** | `tbl_desgasificacion_raw` (2,956 reg, 1978-2026) | 48 años | ❌ Insuficientes | ⚠️ **NO TESTABLE** (datos esparcidos 30-800d) | — |
| **Clima espacial (Kp, Bz, viento, p+)** | `tbl_clima_espacial_raw` (287k/h, 1994-2026) | 32 años | ✅ 8/11 | ❌ **NEGATIVO** | 1.7σ |
| **Resistividad / Vp/Vs / Infrasonido** | — | — | — | ❌ **SIN DATOS EN BD** | — |
| **GOES X-ray / Térmico / Financiero** | `tbl_xray_vivo` / `tbl_delta_cross` / `tbl_trends_vivo` | 2-5 meses | ❌ Historia corta | ⚠️ **INSUFICIENTE** | — |
| **Loki (rotación solar 26-29d → Kp≥5)** | `tbl_clima_espacial_raw` | 32 años | ✅ Validado | ✅ **POSITIVO 3.96×** | — |

**Veredicto**: No existe precursor individual con Gain > 1.0 sobre modelo nulo (tasa base por nodo = 0.867 AUC). La habilidad 1.026x para M≥5.5 emerge **solo del consenso multi-bot** (Padre + 8 bots + Juez), no de precursores individuales.

**Scripts creados**: `deploy/medir_enjambre_migracion.py`, `deploy/medir_so2_precursor.py`, `deploy/medir_clima_espacial_precursor.py`

### Re-entrenamiento ONNX (7 bots, compuerta de habilidad — `train_onnx_from_db.py`)

Fuente: `ventanas` (7,000 ventanas etiquetadas por desenlace M≥5.5, horizonte 190h, tasa base 4.7%).

| Bot | Muestras | AUC Test | AUC Nulo (nodo) | Ganancia | Origen | Veredicto |
|-----|----------|----------|-----------------|----------|--------|-----------|
| alfa1 | 7,000 | 0.478 | 0.867 | -0.390 | rasgos_propios | ❌ RECHAZADO (<0.55) |
| beta1 | 7,000 | 0.758 | 0.867 | -0.110 | **agrupamiento_omori** | ❌ RECHAZADO (ganancia <0.02) |
| beta2 | 7,000 | 0.476 | 0.867 | -0.391 | rasgos_propios | ❌ RECHAZADO (<0.55) |
| delta | 2,409 | 0.527 | 0.867 | -0.340 | rasgos_propios | ❌ RECHAZADO (<0.55) |
| omega | 7,000 | 0.462 | 0.867 | -0.405 | rasgos_propios | ❌ RECHAZADO (<0.55) |
| loki | 7,000 | 0.467 | 0.867 | -0.400 | rasgos_propios | ❌ RECHAZADO (<0.55) |
| alfa2 | 59 | — | — | — | solo calma | ❌ RECHAZADO (degenerado) |

**Hallazgo clave**: `beta1` AUC 0.758 es 100% features `sismo_*` (Omori/replicas). Sin ellos: AUC 0.485. **No es precursor**.

`models_meta.json` actualizado con razones detalladas por bot (compuerta activa: `AUC_MINIMA=0.55`, `GANANCIA_MINIMA=0.02`, `AUC_MAXIMA_CREIBLE=0.95`).

### Fixes Pipeline Críticos (ciclos no persistían en BD)

| Problema | Archivo | Fix | Verificado |
|----------|---------|-----|------------|
| **NEO API timeout** (colgaba ciclo en `fetch_neo_hazard_summary`) | `sentinel_omega/infrastructure/api/nasa_neo.py` | `signal.alarm(8)` + excepción `NeoTimeout` + handler | ✅ Ciclo continúa tras 8s |
| **GOES X-ray timeout** (colgaba ciclo en `fetch_goes_xray`) | `sentinel_omega/infrastructure/api/noaa.py` | `signal.alarm(8)` en `fetch_goes_xray()` | ✅ Ciclo continúa tras 8s |
| **Beta-1 fetch propagaba excepción** (rompía persistencia) | `sentinel_omega/infrastructure/pipeline/layer_runners.py:851` | `try/except` + `beta1_data = {}` | ✅ Ciclos persistiendo (23602+) |
| **Ciclos no persistían en BD** | Consecuencia del anterior | Fix anterior resuelve flujo completo | ✅ 23602 @ 16:58 persistido |

### Mantenimiento Diario (disciplina + barrido)
- Correlaciones Padre actualizadas: 21,269 eventos, 18,885 rutas, 651 recurrentes, 439 globales
- Secuencias nodos: 65+ rutas recurrentes (nodo26→nodo84→nodo96: 9x, nodo83→nodo96→nodo26: 9x)
- Cimática: 0 patrones podados (biblioteca sana)
- WAL: 4.0 MB → 0.0 MB (TRUNCATE)
- Eventos vivos: 24 nuevos, 23 bloques refrescados

### Dashboard Unificado — Principal: 8128 (Dash/Plotly, login + 17 tabs)
- **8128** (`sentinel-omega-dashboard-dash.service`) → habilitado, activo, 200 OK
- **5173** React/Vite → comentado, deshabilitado (legacy)
- **8510** Streamlit → comentado, deshabilitado (legacy)
- `README.md` actualizado: 8128 como principal

### Unificación de Pestañas Dashboard React (2026-11-07)
- **Eliminado duplicado**: `SeñalesTab.tsx` (duplicado de `SenalesTab.tsx` con acento)
- **Montadas 5 pestañas funcionales** que existían pero no se montaban:
  - `/cimatica` → `CimaticaTab` (figura determinista, tono, patrones)
  - `/loki` → `LokiTab` (KPI resonancia Carrington 3.4×, razón viva)
  - `/padre-juez` → `PadreJuezTab` (4 KPI nulo lag + veredictos Juez viva)
  - `/espacio-firmas` → `EspacioFirmasTab` (PCA 2D firmas, exigible, cobertura)
  - `/sintesis` → `SintesisTab` (resumen ejecutivo consenso, KPIs, veredictos)
- **Unificada primitiva `CimaticaFigura`**: usada en `PrincipalTab` (vía `CimaticaLive`) y `CimaticaTab` — misma lógica determinista FNV-1a → PRNG → SVG Chladni
- **Sidebar actualizada** (`BarraLateral.tsx`): chips por tipo (atención/veredicto), grupos Leading/Lagging
- **Total pestañas montadas**: 12 (7 originales + 5 nuevas - 1 duplicado)
- `README.md` (dashboard) y `CHANGELOG.md` actualizados

### Estado Final Verificado
- **10/10 servicios systemd**: ACTIVE
- **Health API**: `status: ok`, `ciclos: 6547`, `last_cycle: < 1 min`
- **Molchan Gain**: Global 0.799x | M≥5.5 **1.026x** (consenso)
- **Pipeline auditado end-to-end**: 8 fetches → persist → risk → detections → muro → 7 agents + 3 condicionales → modelos ONNX → consenso Padre

---

## [Unreleased] - 2026-11-06 — Limpieza de espacio: 22 GiB → 6.4 GiB (recuperados ~15.6 GiB)

## [Unreleased] - 2026-11-06 — Limpieza de espacio: 22 GiB → 6.4 GiB (recuperados ~15.6 GiB)

### Cleanup — Espacio recuperado sin afectar operación
- **`sentinel_omega/infrastructure/dashboard/web/node_modules`** (525 MiB): `rm -rf` — regenerable con `npm install`
- **Cache FRP >7 días** (~200 MiB): `find -mtime +7 -delete` — política de retención aplicada
- **`.venv` huérfano `sentinel_omega/.venv`** (1.1 GiB): `rm -rf` — confirmado huérfano 2026-10-08 (servicio usa `/home/deamon/Sentinel_Omega/.venv`)
- **Backup BD pre-rebuild 2026-10-18** (2.8 GiB): movido a `/home/deamon/backups/` — rebuild validado OK 2026-09-27
- **`schumann_eskdalemuir/2025.zip`** (11 GiB, 365 PNGs espectrogramas + metadata): movido a `/home/deamon/backups/` — datos ya ingeridos en BD (ninguna tabla `eskdalemuir` en DB; espectrogramas son fuente raw, no datos operativos)
- **`.venv` raíz** (1.3 GiB): **MANTENIDO** — servicio `sentinel-omega.service` usa `ExecStart=/home/deamon/Sentinel_Omega/.venv/bin/python`

**Resultado**: 22 GiB → 6.4 GiB (~71% recuperación). Servicios systemd activos y operativos tras limpieza. Cold storage en `/home/deamon/backups/`.

## [Unreleased] - 2026-10-27 — Watchdog revisado: levanta dashboard-web, no puede tocar Streamlit (sistema) sin sudo

### Fixed — dashboard React (5173) no arrancaba: `ERR_CONNECTION_REFUSED`
- `sentinel-omega-dashboard-web.service` usaba `ExecStart=/usr/bin/npm run dev`, pero `/usr/bin/npm` **no existe en Linux** (npm vive en un disco montado de Windows). El servicio fallaba con `status=203/EXEC` y el front no subía.
- Arreglo: se añadió `Environment=PATH=/usr/bin:/bin:/mnt/c/.../node` y un wrapper `bash -c` que antepone el PATH de npm de Windows antes de `npm run dev`. Tras `daemon-reload` + `restart`, el front responde 200 en :5173.
- La API (:8787) nunca se cayó; respondía 200 todo el tiempo.


Revisado `sentinel_omega/infrastructure/watchdog/network_watchdog.py` contra
`deploy/DEPLOY.md`, `AGENTS.md` y bitácoras (09-27, 10-08, 10-18, 10-25).

### Estado vigente (verificado en vivo)

- `sentinel-omega-watchdog.service` (unidad de USUARIO): **active running**, PID 986852, chequea cada 60 s.
  - Red: OK (8.8.8.8/1.1.1.1 + http fallback).
  - Agente: OK (ollama `GET /api/tags` 200 + DB readable).
  - Restaura cada ciclo sano: `sentinel-omega`, `sentinel-omega-dashboard-api`, `sentinel-omega-dashboard-web` (valor por defecto de `WATCHDOG_RESTORE_UNITS`).
- `sentinel-omega-dashboard-web` (React, :5173 → API 8787): unidad de usuario, el watchdog **la re-levanta correctamente** cada vez que cae (medido: `tras restart: activa`).
- Streamlit (8510): unidad de SISTEMA (root). El watchdog **solo detecta y avisa**; `sudo -n systemctl restart` falla con `sudo: a password is required` (no hay passwordless sudo). Por diseño (`deploy/DEPLOY.md` §2026-09-27): las units de sistema quedan enmascaradas, el watchdog de usuario no las toca.

### Cómo levantar el watchdog

```
# Instalar (una sola vez, sin sudo):
bash deploy/install.sh --no-start

# Arrancar 24/7:
systemctl --user enable --now sentinel-omega sentinel-omega-watchdog
sudo loginctl enable-linger $USER   # una vez, para sobrevivir cierres de sesión

# Comandos diarios:
systemctl --user status sentinel-omega-watchdog
journalctl --user -u sentinel-omega-watchdog -f
systemctl --user stop sentinel-omega-watchdog   # detener ANTES de mantenimiento (evita re-levantar)
```

### Reglas operativas del watchdog (no romper)

- **Unidades de sistema (`/etc/systemd/system/sentinel-omega{,-watchdog}.service`)**: **masked** a propósito. El watchdog de usuario nunca las levanta.
- **`WATCHDOG_RESTORE_UNITS`** en `deploy/.env`: lista de unidades de usuario a restaurar cada ciclo sano. Por defecto: `sentinel-omega,sentinel-omega-dashboard-api,sentinel-omega-dashboard-web`. Streamlit está fuera a propósito (se vigila por puerto, no se reinicia desde usuario).
- **Si detienes una unidad a propósito (mantenimiento):** para primero el watchdog (`systemctl --user stop sentinel-omega-watchdog`) o quítala de `WATCHDOG_RESTORE_UNITS`, de lo contrario la re-levantará en ≤60 s.
- **Notificación:** via `AlertService` (Telegram/Log) solo en la transición activa→caída (no spamea cada ciclo).


Dos rebuilds completos en el día (180 y 177 min, ambos exit 0): el primero
restituyó la memoria amnésica (**11.375 exigibles**, 0 desde el 10-09) y
confirmó que la muerte silenciosa de las tres corridas anteriores era la
**sesión que los lanzaba** (`nohup` no sobrevive al shell); la receta
`systemd-run --user` de la bitácora 10-09 §3 quedó probada punta a punta.
El segundo reconstruyó la memoria con el reparto nuevo de features.

- **`jupiter` RETIRADO** (operador, sobre medición): 0 alertas en 168 ciclos
  vivos (11 watch, todos por Kp≥5 — redundantes con alfa1/beta1/scanner),
  0 exigibles de 27 consolidadas, AUC no medible (53 muestras), 3 de 6
  rasgos duplicando el dominio de alfa1. Peso y firmas borrados de la DB;
  juez fase viva conservada (append-only). 20+ archivos y 55 referencias
  de tests limpiados.
- **xray → alfa2**: GOES es un satélite; el bot satelital decide con
  umbrales físicos NOAA (M ≥1e-5 W/m² → WATCH; X ≥1e-4 → ALERT). 37 de 43
  firmas nuevas llevan `xray_mean`/`xray_max` (las 6 sin xray son eventos
  previos al nacimiento de `tbl_xray_vivo` — NULL, regla 2).
- **trends → delta**: su dominio documentado («Bolsa + cripto + tendencias»)
  por fin lleva `trends_mean` en `BOT_FEATURES`. Aún 0/718 firmas lo traen
  (el fuente de eventos del backcast termina 2026-01-13; trends nace
  2026-06-24) — materializará con eventos vivos.
- **El ALERT perpetuo de alfa2 (168/168 ciclos) murió**: baseline JSON de
  septiembre con `thermal_std=0` sombreando el cálculo fresco de la DB +
  centinela `_z` de exactamente 3.0 (el umbral de ALERT) + z-score sobre
  distribución inflada en ceros dando "3σ" a la p99 rutinaria de la propia
  zona. Ahora el térmico es **PRECEDENTE por zona** (valor > su propio máx
  histórico: ≥1 → WATCH, ≥3 simultáneas → ALERT). Replay de las horas
  vivas: 13 NEUTRAL / 1 WATCH / 1 ALERT (antes: 15/15 ALERT).
- **rebuild-watch**: tres bugs corregidos (auto-empareje que quemaba el tope
  de 4 h en cada disparo esperándose a sí mismo; glob de logs rancio; elif
  que probaba el exit de TAIL y llamaba "FALLO" a las 935 líneas rutinarias
  `JUEZ: FALLO` del entrenamiento). Verificado E2E con rebuild falso
  (`systemd-run sleep`): detecta, vigila, recupera. Sin rebuild: 1 s (antes 4 h).
- **El vigía (sidecar Elixir) pasó su primera prueba real**: activo durante
  las 8.3 h de launcher parado que duró el rebuild #2, alertando por
  Telegram, y detectó la recuperación en el primer chequeo tras el arranque.
- Validación: suite **1.333 · 2 rojos deliberados · 7 saltos**; bitácora
  `estado/BITACORA_2026-10-18.md` con las nueve secciones del día.

## [Unreleased] - 2026-10-13 (mañana) — Migración a python 3.14 ejecutada

La actualización de Windows movió el python del sistema 3.13→3.14 y
demostró que el symlink genérico rompería los venv otra vez: migrado el
venv del servicio a 3.14 con el método seguro (construcción paralela →
suite de validación → ventana de 15 min → verificación en vivo).

- **Fijado `onnx==1.22.0`**: la 1.23.2 escribe IR 14 que ni su propio
  onnxruntime 1.31 carga (los mocks de test reventaban; los modelos reales
  cargaban). La 1.22 es la versión medida del stack probado.
- **Dos dependencias no declaradas, cazadas y declaradas**: `pytest`
  (la suite corre con el venv del servicio) y `opencv-python-headless`
  (el conteo de píxeles del espectrograma de Schumann lo usa cada ciclo y
  vivía instalado a mano — la mañana en 3.14 arrancó sin Schumann).
- Shebangs de `.venv/bin` repuntados tras el `mv` (streamlit 203/EXEC).
- Validación: suite **1.348 · 2 rojos deliberados** idéntica al baseline
  3.13; launcher con 0 errores, Schumann midiendo, dashboards 200.
  `.venv313` queda de respaldo reversible.

## [Unreleased] - 2026-10-13 — JSONB: propuesto, medido, rechazado

Del full-upgrade (SQLite 3.53) salió la hipótesis de acelerar las
auditorías del Juez con JSONB. Medida contra la DB real (1,03 M filas /
124,5 MB de `detalles_json`): `json_extract` GANA en todos los patrones
(1,21–1,25× más rápido, incluso contra el jsonb materializado una vez por
fila). **Integración rechazada por medición**; `deploy/bench_jsonb.py`
queda como instrumento para no re-persuadirla. La migración de venvs a
python 3.14 sigue pendiente de ventana de rebuild (nunca en caliente).

## [Unreleased] - 2026-10-12 (madrugada del 13) — Auditoría del tablero: las superficies invisibles montadas por fin

**La trampa del 25-sep, cazada de nuevo:** `App.tsx` montaba 7 pestañas
mientras 6 archivos de tabs vivían sin montar. Lo grave medido: los **4 KPI
del nulo del lag** (10-08) se escribieron en `PadreJuezTab`… que nadie
montaba — superficie invisible. Y `ConsensoTab`/`SistemaTab` referenciaban
`api.system`, un namespace que **nunca existió** (compilaban porque tsc no
llega a archivos fuera del grafo de importación).

- **LokiTab reescrita y MONTADA**: identidad nueva (Resonancia del Ciclo
  Mayor), KPIs medidos (resonancia con días, P(tormenta hoy) con base al
  lado, última tormenta, rotación de Carrington como constante declarada),
  Schumann como **actividad** (Hz SIN MEDIR), y el **reasoning vivo** de la
  última predicción del Juez. `/api/unificado` sirve el bloque `loki`
  completo: resonancia calculada con la MISMA función del runner
  (`estado_resonancia` extraída a módulo para que la regla viva una sola
  vez), posteriores medidos y último veredicto con su explicación.
- **PadreJuezTab montada** — los 4 KPI del nulo del lag y los veredictos
  del Juez fase viva por fin visibles.
- **Borradas** `ConsensoTab`/`SistemaTab` (muertas + rotas). FamiliasTab y
  OmegaTab quedan sin montar, documentadas en el README del dashboard.
- **Telegram**: rama solar en `describe_values` (grieta Bz mín / Kp máx /
  viento máx) — no existía porque `TORMENTA_SOLAR` no había disparado ni
  una vez en toda la historia; hoy dispara y sus valores son los extremos.
- Auditoría de pipeline: los consumidores de `values_json` son genéricos
  (safe con las claves nuevas); `juez_cycle_register` copia sólo sus 5
  claves — la resonancia no engorda `detalles_json`.
- Build verde (tsc + 366 KB), Vite sirviendo ambas pestañas nuevas en 200,
  API devuelta verificada con curl (resonancia medida: última tormenta
  hace 3 d, inactiva — correcto). Suite: 1.348 · 2 rojos deliberados.

## [Unreleased] - 2026-10-12 (noche) — Loki rediseñado: la teoría del operador, medida y viva

**«TEORÍA DEL CAMPO UNIFICADO FRACTAL» (operador, 2026-09-16), operacionalizada
con `deploy/medir_loki_teoria.py` contra 11.688 días (1994-2025).** El
pipeline SVD→FFT→φ de una fila (muerto por ~112 órdenes de magnitud, medido
el 10-09) salió; entra la señal que los datos aprueban: **la resonancia de
la rotación solar** — el sistema menor (tormentas) resonando con el ciclo
mayor (Carrington, 27,275 d), tal como pide la teoría.

| Paso de la teoría | Medido | Veredicto |
|---|---|---|
| Fourier (resonancia con el ciclo mayor) | picos vs nulo de ruido rojo: 27,3 d en viento (×1,19) y Bz (×1,53); armónicos 13,5/9,1 d | **VIVE** |
| Bayes (la recurrencia como regla) | P(tormenta) 0,94 % → **3,19 %** con antecedente hace 26–29 d (ganancia 3,4×; control sin antecedente 0,88 %; dispara 3,2 % de los días) | **VIVE** |
| Colapso (resonancia ∧ grieta) | P=23 %, n=13 días en 32 años — frágil, reportado con su n; la conjunción no supera a la grieta sola (34 %) | el aporte de loki es el eje del TIEMPO, no la conjunción |
| Gauss-Jordan (matriz limpia) | rango 4,00 exacto en calma y tormenta: las 7 columnas son colineales SIEMPRE | **LIMPIEZA** (preprocesado), no señal — y con ello muere el SVD de una fila |

- **WATCH de resonancia** (conf 0,55): tormenta Kp≥5 hace 26–29 d → el
  posterior medido va EN el reasoning («P(tormenta hoy) 3,19 % contra base
  0,94 % — ganancia 3,4× medida 1994-2025»).
- **Confirmación** (conf 0,70): grieta viva (Bz≤−5) dentro de la ventana →
  «COLAPSO RECURRENTE… Loki CONFIRMA, no alerta solo» — su rol de consenso
  del 10-10 intacto, y la fragilidad (n=13) declarada en el propio texto.
- `bayesian_posterior` del signal sigue existiendo para el tablero — ahora
  con la probabilidad REAL condicional, no un φ-alignment.
- El runner mide el antecedente contra `tbl_clima_espacial_raw` (read-only,
  reloj UTC alineado con la tabla — off-by-one cazado por el test).
- La Espiral Dorada de la teoría sobrevive como el CICLO EN EL TIEMPO
  (27,275 d), no como la norma de un vector contra 1,618.
- **Predicción concreta**: la tormenta del 10-oct activa la ventana de
  resonancia ~**5–8 de noviembre** — si su fuente fue un agujero coronal
  recurrente, loki pre-avisará.

Tests: 6 nuevos (resonancia activa/colapso/inactiva/ausente/grieta sin
resonancia + el runner contra DB temporal); mutación (ramas en `if False`)
mata exactamente a los tres que vigilan la decisión. Suite: **1.348 · 2
rojos deliberados de alfa1 · 7 saltos**. Launcher reiniciado: primer ciclo
vivo `resonancia=medida, inactiva → neutral`, cero errores.

## [Unreleased] - 2026-10-12 — La tormenta que el sistema no vio: la cadena solar recalibrada a extremos

**La tormenta Kp=7 del 10-oct (Bz_min −28,9 nT durante 2 h, viento 841 km/s)
pasó sin UNA detección solar, sin UN GRIETA y con el consenso en `neutral`.**
Corrección al propio CHANGELOG: la entrada del 10-11 decía
«`_scan_tormenta_solar` ✓ · GRIETA en alertas ✓» — las rutas existían, pero
medidas contra producción **disparaban 0 veces en 1.770 h vivas** y 0 en toda
la historia de `TBL_DETECCIONES`. `TORMENTA_SOLAR` nunca había disparado.

### La causa: toda la cadena solar leía la MEDIA de 24 h

`layer_runners._compute_precursor_risk` reducía el feed 1-min a
`bz = mean(omni_df.bz_gsm)`, y ese escalar era el que llegaba al scanner
(`bz ≤ −10 ∧ kp ≥ 5`) y a la alerta GRIETA (`bz ≤ −5`). Una grieta de 2 h a
−12/−28,9 se diluye a ~−3 en la media diaria: la compuerta vieja sólo se
cruzaba en las tormentas del siglo (**187 h en 30 años**, 2003-11/1998-11).
Regla 8 en estado puro.

### El arreglo: quien decide "AHORA" lee el EXTREMO

- `components` gana claves (forward-only, sin tocar DB): `bz_min`, `bz_max`,
  `bz_inst`, `viento_max`, `viento_inst`, `kp_max`. `bz_nT`/`wind_kms` siguen
  siendo la MEDIA — el fantasma conserva su comparabilidad con sus 3.261
  ciclos y con el backcast.
- `_scan_tormenta_solar`: `bz_min(24 h) ≤ −10 ∧ kp_max(6 h) ≥ 5` — tasa
  medida sobre 287.178 h: **1,99 %** (5.701 h); en el periodo vivo habría
  disparado **57 de 1.770 h** (toda la tormenta del 10-oct incluida).
- `_scan_perturbacion_geomagnetica`: mismos extremos (`bz_min ≤ −5 ∧
  kp_max ≥ 3`, callando si cumple la de tormenta). Tasa: 15,4 % — al borde
  de lo hablador; vigilar en producción y apretar a `kp_max ≥ 4` si ruido.
- GRIETA/TORMENTA inmediatos (Centinela): leen el Bz/viento
  **instantáneo** (última lectura 1-min) con respaldo a la media.
- Sin dato en la serie → `None`, no dispara: ausencia no es cero (regla 7).

Verificado: replay de la tormenta real (desde `tbl_clima_espacial_raw`) a
través del `scan()` nuevo — pico 17:00 UTC → `TORMENTA_SOLAR 0,85` con
`bz_min −28,89 / kp_max 7,0`; calma → nada. Mutación: vuelta a medias →
el test de la tormenta cae. Suite: 1.337 pasan · 2 rojos deliberados de
alfa1. Con esto el muro SOLAR se enciende en tormentas: la base del
«modo tormenta activa» (Kp≥5 → reportes más frecuentes).

### Modo TORMENTA ACTIVA: el digesto acelera con Kp≥5 (mismo día, GO)

Con tormenta geomagnética (Kp≥5, definición G1 de NOAA) el digesto pasa de
cada 60 min a **cada 15 min** — la cadencia del oneshot de rutinas, tormenta
en tiempo casi real. La señal es `MAX(kp_max)` de las últimas **3 h** de
`tbl_clima_espacial_raw` (read-only), el mismo umbral medido del scanner.
Medido: la tormenta del 10-oct habría mantenido el modo activo **12 h**
(15:00 → 02:00) — ~48 digestos en vez de 12.

- `TG_DIGEST_MINUTES_TORMENTA` (default 15) y `TG_TORMENTA_KP_MIN`
  (default 5.0) por entorno. La marca compartida del digesto sigue siendo
  la única fuente de verdad; sólo cambia cada cuánto se considera vencida.
- Banner «🌀 MODO TORMENTA ACTIVA» con el Kp medido al tope del digesto, y
  `· TORMENTA` en el subject.
- **Por qué 3 h a piso de hora** (regla 0, cazado en vivo): el bloque de la
  hora H no aparece hasta que H cierra (~1-1,5 h de retraso medido) y una
  ventana de 2 h con segundos excluía la fila límite — la primera versión
  devolvía `None` con la tabla llena. Sin dato → sin modo tormenta (regla 7).
- La suite se aísla de la DB de producción (`conftest` apunta `SENTINEL_DB`
  a un temporal): una corrida DURANTE una tormenta real no puede cambiar la
  cadencia de los tests.

## [Unreleased] - 2026-10-11 — El pivote, la auto-reparación y la miniapp del pipeline

**El proyecto se convierte en lo que ya era.** El operador dio el GO:
«B y C en paralelo, A como experimento dirigido». El pivote de
«predecir sismos vía Schumann» a **plataforma multi-dominio de detección
de anomalías naturales**.

### La Opción B: la plataforma que ya existe (medida contra 30 años)

| Dominio | Señal | En la DB | Firmas | Scanner |
|---|---|---|---|---|
| Espacio | Tormentas Kp≥5 | **8.439** horas | 429 Kp6 | `_scan_tormenta_solar` ✓ |
| Espacio | Grietas Bz≤−10 | **1.738** horas | — | GRIETA en alertas ✓ |
| Espacio | Kp≥8 extremas | **258** horas | — | ✓ |
| Volcánico | Erupciones VEI≥3 | — | **756** | SO2 + air_quality ✓ |
| Sísmico | Enjambres activos | **2 ahora** | 20.130+ | `_scan_seismic_cluster` ✓ |

**Hubo una tormenta Kp=9 AYER** y el sistema la vio.

### La Opción C: el 46 % de exigibles, descompuesto

Los 11.271 exigibles del padre son **100 % Omori** (`sismo_*_win`):
cero sin rasgo sísmico. Es un mapa de peligrosidad, no detección de
precursores. Sin el padre: **2.399 exigibles reales** (beta1 2.394 +
mínimos). El reparto concuerda con la compuerta ONNX (medición
independiente).

### La Opción A: plantilla del experimento dirigido

`docs/EXPERIMENTO_DIRIGIDO.md` — las cuatro reglas (declarar antes de
medir, nulo al lado, once semillas, control más barato primero), cinco
candidatos con física más plausible que Schumann (radón, resistividad,
migración de enjambres, Vp/Vs, infrasonido), y el paso a paso.

### Auto-reparación: tres capas vivas

| Capa | Qué hace | Cómo |
|---|---|---|
| 1. Detección | Tests, journal, servicios, DB | Timer cada 4 h |
| 2. Fix determinístico | WAL→checkpoint, launcher→restart, timer→reanclar | Instantáneo |
| 3. Fix vía Concilio | codegemma escribe, verificador ejecuta | Esqueleto, GO pendiente |

Más el **vigilante de rebuild** (cada 15 min): detecta que terminó,
verifica log, sube servicios, reancla timers, corre verificación —
TODO sin intervención.

### Rebuild con el código nuevo (post-pivote)

40.726 firmas, 23.266 consolidadas, 13.972 exigibles, **cero rasgos de
Schumann fabricados** (verificado), 348.588 patrones cimáticos,
3h 20min, log verificado sin fallos.

### Mensajes y saneador, verificados punta a punta

El saneador de HTML para Telegram: `<b>`, `<i>`, `<code>`, `<pre>` pasan
tal cual; `<br>` se convierte a salto de línea; `<` y `&` sueltos se
escapan (el caso `(<50)` que mató 16 digestos). Plantilla huérfana
corregida. Dos interpolaciones sin `html.escape()` en el bot del
Concilio arregladas.

### Miniapp rediseñada: pipeline de Sentinel como protagonista

`/api/mini/sentinel` — nuevo endpoint que lee la DB de producción.
6 cards: estado del ciclo, telemetría, muro visual, sismicidad (M4.5+ +
enjambres), clima espacial (tormentas), memoria del sistema. El Concilio
relegado a card secundaria. Verificado contra producción.

### El residuo de Eskdalemuir, muerto a ±7 días

El efecto aparente de `sr3_hz` (+0,64 con ±180 días) se desplomó al
estrechar el empareje estacional: ±30 días +0,27 → **±7 días +0,057 ±
0,078 (cero)**. El 100 % era calendario (tormentas globales moviendo
SR3 en 0,3-0,6 Hz entre meses, filtrado por el hueco may-oct del
dataset). La explicación de Omori que propuse para el residuo quedó
DESCARTADA por medición — la lección: el siguiente control más BARATO
antes que la explicación elaborada. Costo: seis corridas de un minuto.

### Git limpiado para push

2,6 GB de blobs muertos en la historia (915 MB DB, 733 MB ×2 WAL, 255
MB log) removidos con filter-branch por rango. Chat-id personal
redactado (repo público). Cero secretos en el rango. CLAUDE.md y
CHANGELOG actualizados con lo medido. 218 commits limpios.

## [Unreleased] - 2026-10-10/11 - Eskdalemuir: la réplica medida — y la hipótesis central cerrada en DOS estaciones

Lo que siguió a la medición de Granada: tres pasadas más del retiro del Hz
(porque estaba a medias y la primera mató la serie de actividad), la
auditoría de TODO el pipeline por el cambio, el consenso arreglado, y el
GO del operador para la réplica en estación independiente. Que resultó
estar descargable, abierta y cruda — y que CONFIRMÓ el nulo, con el
confound rastreado hasta el mecanismo.

### El retiro del Hz, terminado de verdad (tres pasadas)

- **Pasada 1**: el fetcher medía actividad real y la tiraba como
  «placeholder» (`is_baseline_placeholder` trataba `hz=None` como el
  fallback viejo); el LOCF arrastraba el 7,92 fabricado como «último valor
  real» para siempre; `launcher.schumann_mean` y las puertas de frescura
  tenían `float(None)` latentes. La ACTIVIDAD es la señal en toda la
  cadena; el hz viaja NULL.
- **Pasada 2**: el digesto llevaba SIN telemetría de precursores por una
  query con columna muerta (`ts`); el Kp salía con 15 decimales; el
  `delta_enrichd` reventaba por ciclo en `float(AVG(NULL))`; el
  `DEFAULT 7.83` del DDL era una máquina de fabricación en potencia;
  la historia fabricada NULL-eada con respaldos (740 precursores + 883
  enjambre + 25 vivo).
- **Pasada 3 (auditoría del pipeline completo, con el reentreno ONNX como
  fecha límite)**: el volcado al enjambre TIRABA la actividad (columna
  añadida forward-only + backfill de 117 filas desde precursores, donde la
  actividad siempre fue real); `.get(..., 0.0)` (regla 7) en el scanner; las
  dos rutas muertas del scanner declaradas en el código. Verificados
  seguros: rasgos del Juez, ONNX (el reentreno realinea ambos lados),
  consenso, omega, loki, jupiter.

### El consenso: la «correlación Schumann» era «beta1 activo» disfrazado

Medido: **0 ALERTs en 4.566 ciclos de producción**. La compuerta nunca leyó
un dato de Schumann; exigía beta1 específicamente (ruta viva al 0,02 %).
Opción B del operador: **corroboración por FAMILIA** — beta1 O beta2
(~7 % vía niebla/estrés, medido) dan la segunda voz; Loki pasa a solo
subir confianza (sus ramas de decisión están muertas por construcción,
posterior ~1e-112); el veto huérfano y las dos ramas muertas retirados.
Sin la familia activa, dos alertas de dos familias siguen en WATCH (test
que lo ancla).

### Regla 8 sobre los abiertos: delta, beta1 y loki medidos

- **Delta**: sus dos «bonos de topología» disparaban en 2.674/2.674 ciclos
  — uno estructural (b=−4,85 contra umbral −0,2) y uno comparando DÓLARES
  contra 0,7. Retirados; `combined = fear_score` medido y verificado en
  vivo (0,000 en calma).
- **beta1** (`deploy/medir_reglas_beta1.py`): única ruta viva = espectro Kp
  (0,02 % de 95.652 ventanas); las tres rutas de Schumann muertas con la
  escala real de actividad.
- **loki**: todas sus rutas no neutrales muertas por construcción (SVD de
  una fila → FFT plana → dim fractal clavada en 2,0; la norma del vector
  contra φ=1,618 da posterior ~1e-112). Documentado, no tocado —
  rediseñarlo es decisión del operador.
- `sos70-descarga.timer` resucitado: la cirugía systemd del 8-oct lo dejó
  disabled sin registro (archivaba Tomsk desde el 27-sep; se detuvo ese
  día). Documentado en AGENTS.

### Eskdalemuir: abierto, crudo y con el método del propio BGS

- **Acceso ABIERTO**: el item 192216 del NGDC es unrestricted, licencia
  Open Government Licence («Contains data supplied by UKRI»). El blurb de
  copyright NERC en data.gov.uk era el texto genérico. 2025.zip:
  21,3 GB, descarga reanudable, montada como servicio que sobrevive
  reinicios (~29 h reales).
- **La documentación legacy estaba DENTRO del zip**: lector oficial de
  BGS, las DOS tablas de calibración de las bobinas GFZ MFS-05 (calibradas
  en Niemegk 2024) y el docx de Ciaran Beggan. El `.ssc` es ASCII de
  espacios a 128 Hz; el espectro sale calibrado en nT/√Hz. El «conteo de
  píxeles» sobre los PNG quedó descartado: con el crudo, el lorentziano
  es estrictamente más información.
- **La física salió el primer día**: SR1 ≈ 7,9-8,0 Hz, SR2 ≈ 14,1, SR3 ≈
  20,0-20,6, con variación intradía de ~0,6 Hz — la misma escala que
  Granada. Lector endurecido con alineación por `%hh` REAL (los huecos del
  digitizador no corren los bloques; el digitizador escribe «NAN» literal
  y el parser C de pandas revienta ahí — corregido). 220 días, 52.490
  intervalos, procesado incremental mientras bajaba.

### La réplica: el efecto que sobrevivió once semillas… y era el calendario

El barrido pareció dar OTRA cosa: sr3_hz a +0,53 (24 h) y +0,78 (72 h),
**estable a once semillas** (+0,64 ± 0,11 — a diferencia del +0,19 de
Granada, que murió al primer barrido). El playbook mandó desconfiar, y la
descomposición escalón a escalón del empareje estacional lo cerró:

| empareje | sr3_hz (24 h) |
|---|---|
| ±180 días | +0,64 ± 0,11 |
| ±30 días | +0,27 ± 0,08 |
| **±7 días** | **+0,057 ± 0,078 — nada** |

**El 100 % era fuga estacional**: la base mensual de SR3 oscila 1,35 Hz
(feb 21,30 vs dic 19,95) y el hueco may-oct del dataset la filtraba. La
explicación de Omori que se propuso para el residuo quedó DESCARTADA por
medición — la lección (dicha en la bitácora): el siguiente control más
BARATO antes que la explicación elaborada. **El nulo queda confirmado en
DOS estaciones independientes** (España 2013-2017, Escocia 2025), dos
instrumentos, el mismo medidor y protocolo.

### La historia de git, limpiada para poder empujar

Los 217 commits sin push llevaban dentro blobs de **915 MB (copia de la
DB), 733 MB ×2 (WAL) y 255 MB (log)** — GitHub los habría rechazado. La
primera herramienta (git-filter-repo) reescribió toda la historia al
quitar la firma GPG del commit raíz (perdió el merge-base); corregido con
filter-branch por RANGO: ancestros intactos, 217 commits, cero blobs
>10 MB, árbol final idéntico, sin secretos en el diff (escaneado por
patrones de token).

## [Unreleased] - 2026-10-09 - El latido medido por fin: la hipótesis central, en negativo

El eje del proyecto nunca había sido medido: `schumann_hz` era una recta sobre
un conteo de píxeles (retirada el 2026-10-09). Hoy se bajó el **procesado
completo de Sierra Nevada (UGR)** — 4 años, 96 `.npz`, 405.276 intervalos de
10 min, ajuste lorentziano calibrado — y con él se contestó la pregunta que
el sistema fue diseñado para hacer.

**No hay señal precursora.** 26.458 sismos M4.5+, ventanas de evento contra
calma **emparejada por época**, nivel y forma, escalas de 24 h a 336 h:

- **NIVEL**: el único asomo (`sr3_hz` a 24 h, +0,191 en la primera lectura)
  no sobrevive el barrido de once semillas: media **+0,063 ± 0,073**, y ningún
  canal llega a 1 σ de su propio ruido de muestreo. El +0,191 era el sorteo
  optimista, 3× la media.
- **FORMA**: la curva z-normalizada no se parece más entre eventos que contra
  calma en ninguna escala (ev-ev menos ev-calma entre −0,0007 y −0,0028; lift
  0,96-1,01×).

Lo que los días previos decían («no hay señal precursora») era correcto; lo que
faltaba era haberlo medido con el sensor principal, y ahora está medido. No se
integra al backcast un canal medido en nulo — lo contrario del vicio que esta
bitácora persigue. Detalle y reproducibles:
`estado/BITACORA_2026-10-09.md` · `deploy/medir_schumann_precursor.py` ·
`deploy/bajar_schumann_ugr.sh` · `docs/SCHUMANN_FUENTES.md`.

De adquisición: el «HTTP 403» del repositorio UGR era **bloqueo de bots** (con
`User-Agent` propio entra); y la primera descarga se truncó al 30 % saliendo
con `curl` exit 0 y HTTP 200 — el servidor cerró la conexión y el código de
salida no lo delató. El reanudador verifica el **tamaño**, no el exit code.

### El rebuild de la mañana murió a medias — 9 h con cero memoria exigible

El rebuild de las 07:20 se cortó a las 07:40 (80.000/191.482 eventos, la sesión
que lo lanzó murió y se lo llevó puesto) y dejó `TBL_FIRMAS` a medias con
**cero exigibles**: el Padre sin memoria que exigir, y el sistema mandando
digestos «normal» durante 9 h. Dos trampas medidas: `parar_launcher` mata el
PID pero systemd (`Restart=always`) lo resucita en 10 s — el rebuild corrió
17 min con el launcher escribiendo encima — y el `verificar_post_rebuild.py`
escrito a las 07:23 nunca se corrió. Receta corregida y aplicada: launcher y
watchdog bajados **a nivel systemd**, rebuild como **unit transitoria**
(`systemd-run --user`) que sobrevive a la sesión. Verificación sobre
poblaciones completas con `deploy/verificar_post_rebuild.py`.

## [Unreleased] - 2026-10-09 - El notificador: rescatado, y un rebuild que NO se hizo

Abierto por una pregunta del operador que el criterio no aguantaba: **«estás
matando al notificador»**. El padre es quien ve y quien avisa, y tenía 29.148
firmas ---el 72 % de la memoria del sistema--- con **cero exigibles**.

### El criterio de `exigible` era absoluto y lo excluía por aritmética

| bot | pe | pc | pe/pc | exigibles (viejo) |
|---|---|---|---|---|
| `padre` | 0,0040 | 0,0015 | **2,67×** | **0** |
| `beta1` | 0,0391 | 0,0138 | 2,83× | 816 |
| `alfa1` | 0,1610 | 0,1477 | **1,09×** | **131** |

Con `pe - pc >= 0,05` y un `pe` de 0,0040, la diferencia máxima POSIBLE del
padre era 0,0040: **no podía pasar el umbral ni siendo perfecto**. Y al revés
premiaba a alfa1 por disparar mucho, no por distinguir.

Ahora decide el **lift** suavizado `>= 2,0` más un suelo de 20 aciertos, con la
muestra de 300 a 1.200 ventanas. Padre **0 → 895**, beta2 0 → 15, beta1 816 →
1.812; alfa1, omega y loki a 0. Y la compuerta de habilidad ---medición
independiente--- les había dado AUC 0,490/0,493/0,494 contra 0,800 de beta1:
**las dos mediciones concuerdan ahora; antes se contradecían.**

El padre ya tiene asertividad histórica: `causal 0,449`, `falsa_alarma 0,273`,
**ganancia 0,176**.

`tbl_sesgo_aprendizaje.consolidadas_sin_exigir` separa «no tiene memoria» de
«tiene memoria y ninguna discrimina» ---el peor estado, y además deja al bot
inmune al castigo---. Va en la misma pasada a propósito: dejar caer a tres bots
sin esto habría trasladado el descarte silencioso.

### Y el rebuild de los rasgos del padre NO se hizo, con el GO dado

El operador autorizó rediseñar su conjunto de rasgos **aunque tocara rebuild**,
pidiendo documentar antes de empezar. Documentar es lo que lo salvó.

Con 21 dimensiones el lift del padre sería 5,26× contra 1,77×. Pero al diseñar
el conjunto por medición, los cuatro rasgos que lo encabezan son `sismo_*_win`
---la sismicidad PREVIA del propio nodo, **30-75×** más en una ventana de
evento--- y **quitando esa familia el lift cae a 1,04-1,09×** en todos los
tamaños. O sea que el 5,26× venía entero del historial sísmico del nodo.

No es fuga de etiqueta (la ventana es `timestamp_blk < ts_evento`, estricta):
es **agrupamiento de Omori**, lo mismo que la compuerta rechaza con
`origen == "agrupamiento_omori"`. Darle una lista habría cocido un mapa de
peligrosidad con cara de precursor en la memoria del que avisa, y es la tercera
vez que la misma señal se disfraza en este proyecto. Reproducible:
`deploy/disenar_rasgos_padre.py` y `deploy/sin_omori.py`.

## [Unreleased] - 2026-10-08 - El modelo nulo, en todas las capas

Sin push. Branch `local/recuperacion-datos-2026-09`, 14 commits.

El día entero gira sobre una sola idea: **un número medido solo sobre eventos no
mide nada**, porque la calma es el ~97 % del tiempo. Apareció en cuatro capas
distintas y en las cuatro el arreglo fue el mismo —poner el modelo nulo al
lado—, así que quedó como **regla dura 11** en `AGENTS.md`.

| Capa | El número viejo | Su nulo | Resultado medido |
|---|---|---|---|
| Juez | asertividad 35,3 % | callarse siempre: **97,1 %** | ganancia 1,17× |
| Firmas | 23.248 consolidadas | ventanas de calma | **982 exigibles** (4,2 %) |
| Lag | 978 firmas «anticipan» | calma **del mismo nodo** | **315** (32 %) |
| ONNX | AUC contra 0,5 | tasa base **por nodo** (0,899) | **0 de 7 aprueban** |

### La compuerta de habilidad de los ONNX: niega a los siete

Primera corrida con la compuerta activa. No se escribió un solo `.onnx` —los de
octubre siguen en disco intactos, que es lo que promete— y el reparto dice todo:

```
alfa1  AUC 0,490   ganancia -0,409      beta1  AUC 0,800   ganancia -0,099
beta2  AUC 0,502   ganancia -0,398      delta  AUC 0,551   ganancia -0,350
omega  AUC 0,493   ganancia -0,406      loki   AUC 0,494   ganancia -0,405
alfa2  38 muestras (<50)                jupiter  53 muestras (<60)
```

El caso de `beta1` es el que hay que entender: **AUC 0,800 negado** porque la
tasa base del propio nodo da 0,899. En palabras del motivo, *«el modelo dice QUÉ
nodo, no CUÁNDO — eso es un mapa de peligrosidad, no detección de
precursores»*. Y confirma por otra vía el diagnóstico que lleva escrito
`test_fantasma_alfa1_kp_cero` sobre el `.onnx` del 4-oct.

### El lag: el tiempo no se perdía al calcularse, se perdía sin calcularse

El operador preguntó dónde se pierde el tiempo de anticipación. La huella estaba
en los datos y era del revés de lo que haría un muestreo: cubos pequeños
completos y grandes vacíos.

```
beta1 SISMO_M4       417 exigibles ->  9 con lag    <- topado
beta1 SISMO_M4_obs    20 exigibles -> 20 con lag    <- cabe entero
```

Dos defectos en el mismo bucle: el tope se contaba en **sondeos de evento** y
cada firma gasta hasta 3, así que «150» eran **50 firmas** por (bot, clase) y el
resto se saltaba con un `continue` **sin log**; y la rejilla **paraba en 24 h**
cuando el emparejamiento no cae al acercarse al evento, sube (33 % a 336 h,
58 % a 24 h, 80 % a 1 h). Cobertura: **159/982 → 978/982**.

Después vino el nulo, y cambió la lectura: solo **315 de 978 (32 %)** no
emparejan en ventanas de calma **del mismo nodo**. El nodo es la clave —con un
nodo al azar daba 69 %, porque medía «otro nodo» y no «no antes del evento»— y
encaja con la compuerta: la firma codifica sobre todo QUÉ nodo, no CUÁNDO.

### Los avisos: el ✅ era «el archivo existe»

El digesto horario cerraba con `✅ ALFA1 (791KB)` y la única comprobación era
`os.path.exists`. Los ocho `.onnx` en disco no habían pasado nunca por la
compuerta. Ahora enseña la habilidad **medida** en tres estados —aprobado,
negado con su motivo, y **sin medir**— y lleva la vara del Juez, que era la
última superficie donde no aparecía ninguna de las dos cifras.

### Todo con `--user`

Las dos unidades de sistema que quedaban se migraron (abajo el detalle). En
`/etc` solo quedan launcher y watchdog **enmascarados a propósito**.

### Reportes y tablero

Las cuatro superficies que pintan el lag por clase se actualizaron, porque
`tbl_lag_anticipacion` **cambió de significado** sin cambiar de nombre
(`SISMO_M4` 8,8 d n=1.402 → 8,4 d n=448) y ninguna lo decía. Quedó como regla
de dato 5 del tablero. Panel nuevo «Compuerta de habilidad» en MODELOS y los
cuatro KPI del nulo en PADRE+JUEZ.

### Dos lecciones de proceso

**Cinco tests se pusieron rojos DOS VECES sin que el comportamiento cambiara**,
por estar anclados a cadenas literales del código fuente —una ventana fija
`fuente[i-600:i+2000]` y un `SELECT` que se partió en líneas al añadirle
columnas—. Es buena parte de la sensación de «arreglo algo y se descompone otra
cosa»: no era el código, era el instrumento. Regla dura 12.

**Y un `(x or 0) > 0` que escribí yo** metía el `NULL` de «no se midió el nulo»
en el saco de «específico», justo en la línea que le dice al operador cuánto
tiempo tiene. La regla 7 muerde también al que la escribió.

### (Noche) El digesto no llegaba: 16 avisos rechazados por un `(<50)`

El log del Concilio —que es quien despacha la cola— llevaba desde las **13:49**
repitiendo `Can't parse entities: unsupported start tag "50)"` y, tras cinco
reintentos, `aviso descartado`. **16 mensajes del Sentinel perdidos** hasta las
18:25, digesto horario incluido. La causa se escribió hoy mismo: el entrenador
pone `NO se reentrena: 38 muestras reales (<50) y sin prior` en
`models_meta.json` y `get_model_status` lo interpolaba en HTML sin escapar, así
que Telegram leía `<50)` como etiqueta y devolvía 400 sobre el mensaje
**completo**. No llegaba mal formateado: no llegaba.

Y había un test con ese texto exacto (`test_aviso_habilidad_modelos`, línea 138)
que pasaba, porque comprobaba que el motivo apareciera y nunca que la salida se
pudiera parsear. Regla 12 en la superficie que más se lee.

- **`sanear_html_telegram()`** en `infrastructure/api/telegram.py`, el único
  punto de salida del repo: deja intactas las etiquetas que el Bot API admite,
  traduce `<br>` a salto de línea —`br` **no** está entre ellas— y escapa
  cualquier otro `<` o `&` suelto. Lo que entra sano sale idéntico.
- **`_esc()` en el origen**: `motivo`, `source` y el texto de la excepción en
  `consenso_vigilante`. La puerta es la red, no la excusa.
- **Barrido de hermanas**: `cimatica_consistente` usaba `<br>` ×4, que habría
  muerto igual, y `event_class`/`clave`/`ambito`/`bot_name` entraban sin escapar
  en cuatro plantillas. `_strip_tags` deshace las entidades, porque `plain`
  significa «sin marcado».
- **El recorte iba después del saneo** y podía partir un `<b` por la mitad:
  ahora recorta primero y sanea al final. Y cubría solo la rama legada, cuando
  por la cola va todo: un mensaje de más de 4.096 lo rechaza Telegram con el
  mismo final que el `(<50)`.
- 14 tests nuevos (`test_html_telegram_parseable.py`) con un validador que
  aplica la regla del parser, no la ortografía. 4 mutaciones, 4 pruebas caídas.

Verificado de punta a punta: el digesto muerto de las 18:25, pasado por el
saneador y enviado por `send_alert`, lo registró el bot como `Alert sent` a las
**18:40:21**. El despacho es un `Type=oneshot`, así que el arreglo quedó vivo sin
reiniciar nada.

### (Noche) El FRP no es la contraseña, es el reloj --- y dos venv que me engañaron

`The token is not yet valid (iat)` llevaba dando por caída la anomalía térmica
con el rótulo «fallo de autenticación». Medido entero: el texto sale de **PyJWT**
(`jwt/api_jwt.py:481`), o sea validación **local** dentro de eodag; el `iat` del
vale nace **+4,9 s en nuestro futuro** y este reloj va ~5 s por detrás de
Copernicus y de Cloudflare (contra su cabecera `Date`); y el servidor **sí**
acepta ese vale --- una petición directa con `Bearer` llega hasta devolver 416
por la cabecera `Range`. PyJWT compara `iat` con el reloj local sin margen, así
que con 5 s de atraso todo vale recién emitido nace en el futuro. **El arreglo
de fondo era sincronizar el reloj, y **no con `hwclock -s`** (esto es WSL2: no hay
RTC propio, la hora la pone el host y es el atrasado; además `hwclock` no existe en
esta instalación). **RESUELTO a las 20:34**: el servicio de hora de Windows estaba
`Stopped`/`Manual` --- de ahí que `w32tm /resync` devolviera `0x80070426` ---, se
arrancó y se dejó en `Automatic`, y WSL recogió la hora del host solo. Desfase
**−6/−7 s → 0/−1 s**, y el FRP pasó a leer **11 productos de 3 zonas sin un solo
rechazo** (20:34:22), contra 6 productos y 5 rechazos en el ciclo anterior.
Detalle en la bitácora §10.1.

Aquí se quitó el daño colateral: eodag lo envuelve en `AuthenticationError`,
`_es_fatal` lo daba por fatal y eso **cortaba las descargas del ciclo entero**
por un producto. Ya no. Verificado en vivo tras el reinicio: `se cortan las
descargas` desapareció del journal. **Sin reintento**: probado con 3 s y 10 s, no
recupera, y pedir vales seguidos hizo que Copernicus devolviera **403** en el
endpoint de tokens. 10 tests, 1 mutación.

**Y una corrección a mí mismo, que es la parte instructiva.** Corrí la suite con
`sentinel_omega/.venv` creyendo que era el entorno del proyecto, y «encontré»
cuatro fallos más. Hay **dos venv** y el servicio usa `workspaces/.venv` (lo dice
su `ExecStart`): el otro es un resto huérfano que nadie referencia y al que le
faltan eodag y pytrends. Con el bueno fallan **2**, las de `alfa1`, rojas a
propósito --- la cifra que la bitácora decía desde el principio. Lo que afirmé y
retiro: que `pytrends` y `h5py` no estuvieran instalados (lo están), y sobre todo
que **«la fuga de la marea sigue roja después del rebuild»** --- es falso, esos
dos tests pasan con el venv bueno. Queda en pie que `h5py` estaba **sin
declarar** en `requirements.txt` aunque el código vivo lo importa, y ahí queda
escrita la trampa de los dos venv. Regla 12 un piso más abajo: ancla el
instrumento antes de anclar el test.

**El recuento de tests de esta entrada era correcto** (2 rojos); lo que estaba mal
era mi medición. **La invocación decide**, y las cifras intermedias de esta
entrada (6 y 15) eran de un árbol a medio arreglar. Vuelto a medir al cierre
del día, con el árbol limpio en `a7f6c1b`:

```
cd /home/deamon/workspaces && .venv/bin/python -m pytest sentinel_omega/tests/ -q
  -> 1.309 recolectados, 2 rojos          <- LA BUENA (el venv del servicio)

cd sentinel_omega && PYTHONPATH=. ../.venv/bin/python -m pytest tests/ -q
  -> 11 rojos                             <- nueve fantasmas de rutas relativas
```

El `AGENTS.md` del home prescribía la segunda y daba por roto lo que no lo
estaba. Corregido ahí, en `workspaces/AGENTS.md` y en `CLAUDE.md`. La lección
dura es la del instrumento (regla 12) y no el número: **si un test cae con
`ModuleNotFoundError`, mira el intérprete antes que el código.**

---

## [Unreleased] - 2026-10-08 - Todo con `--user`: se retiran las últimas unidades de sistema

Sin push. Branch `local/recuperacion-datos-2026-09`.

Quedaban **dos** unidades de sistema vivas en `/etc/systemd/system`, y no por
necesidad técnica: ninguna de las dos pide privilegios. Medido:

| Unidad en `/etc` | Estado | Por qué estaba ahí |
|---|---|---|
| `sentinel-omega-dashboard.service` | `enabled`, **corriendo** (PID 541) | Streamlit en el 8510, un puerto alto. Antigüedad, nada más. |
| `sentinel-omega-onnx-retrain.timer` | `enabled`, esperando (dom. 03:00) | `install.sh` **imprimía** la línea `sudo install … /etc/systemd/system/`. |

Esa línea de `install.sh` era el único sitio donde el root se reintroducía solo
tras cada instalación. El `onnx-retrain` cargaba además tres líneas de andamio
que solo existían por ser unit de sistema --- `User=`, `XDG_RUNTIME_DIR` y
`DBUS_SESSION_BUS_ADDRESS`, para que su `ExecStartPost` encontrara el bus del
gestor de usuario. Como unit de usuario las tres sobran, y **`User=` es
inválido** en el gestor de usuario.

### La copia de usuario del dashboard estaba rancia y no podía arrancar

Había ya un `sentinel-omega-dashboard.service` a nivel usuario, y dos defectos:

1. `WantedBy=multi-user.target`. **Un gestor de usuario nunca alcanza los
   objetivos de sistema**, así que el enlace caía en
   `~/.config/systemd/user/multi-user.target.wants/` y la unidad figuraba como
   `enabled` sin poder arrancar jamás en boot. El propio
   `sentinel-omega-rutinas.timer` lo advierte en un comentario; esta copia era
   la que no se había corregido. El directorio ya no existe.
2. Apuntaba al puerto **8501**, que hoy ocupa un **contenedor Docker** ajeno a
   Sentinel. Arrancarla habría chocado. Ahora es el 8510 del repo, que es el
   que documenta `CLAUDE.md` y el que de verdad corre.

### La discrepancia del `0.0.0.0`, resuelta

Al medir salió que el archivo de `/etc` decía `--server.address 0.0.0.0` pero
el proceso vivo escuchaba en `127.0.0.1`. No era un archivo rancio: había un
**drop-in de endurecimiento deliberado**,
`/etc/systemd/system/sentinel-omega-dashboard.service.d/localhost.conf`
(14-sep), que anulaba el `ExecStart` entero —

> `# Harden: bind Streamlit to loopback only (was 0.0.0.0)`
> `# Remote access: SSH tunnel or existing cloudflared — not open LAN bind`

— así que el `127.0.0.1` que conserva la unit de usuario no es una elección
nueva: es esa decisión, ya tomada, y el repo la tenía bien desde entonces. El
directorio `.d` queda huérfano (su unidad vive ahora en el nivel de usuario) y
es redundante, porque el `127.0.0.1` va escrito en la unit.

### Tres restos que salieron al retirar las dos primeras

`rutinas.timer`, `rutinas.service` y `scheduler.service` siguen en `/etc`.
Están `disabled`, así que hoy no duplican nada, **pero el preset de
`rutinas.timer` es `enabled`**: un `systemctl preset-all` lo encendería y
volverían las rutinas corriendo dos veces —root y usuario—, que es el bicho de
los cuatro digestos por hora del 7-oct entrando por otra puerta. Un archivo
inerte con el preset a favor no es un archivo inofensivo. El guardia de
`install.sh` ya los nombra.

### Y el guardia, para que no vuelva

`install.sh` ya tenía el patrón: así se migró `mantenimiento` el 30-sep. Ahora
instala y habilita `onnx-retrain` y el Streamlit como unidades de usuario, y
avisa de cualquier gemela que siga en `/etc` preguntando por el **archivo**
--- no por `is-enabled`, que para estos nombres ya responde por la unidad de
usuario. También se corrigió `WantedBy` en `barrido`, `disciplina` y
`scheduler`, que habrían repetido el mismo enlace muerto.

Las nueve unidades se suben y bajan con `systemctl --user`. Las de sistema que
quedan en `/etc` son las dos **enmascaradas a propósito** (launcher y watchdog,
para que no haya un segundo Sentinel como root).

## [Unreleased] - 2026-10-07 - La causa de los falsos positivos, la cadencia del digesto, y una revisión de las pruebas

Sin push. Branch `local/recuperacion-datos-2026-09`, 6 commits.
Bitácora completa con las mediciones y la forma de reproducirlas:
**`estado/BITACORA_2026-10-07.md`**.

Resumen de lo que cambió de criterio, porque es lo que más importa de este día:
el fantasma de `alfa1` **no** había vuelto (la asimetría es 1,016×, no >2×), el
§20.2 de la bitácora del 26-sep que se citó como vigente es **historia**, y los
159 falsos positivos tienen **una sola causa común** a los nueve bots --- el
objetivo del entrenamiento, no los umbrales.

### El timer de rutinas está ENCENDIDO (corrección de documentación)

Las notas del 4-oct dicen «timer de rutinas apagado». Era cierto entonces: se
apagó mientras se trabajaba y **se volvió a levantar al terminar los cambios**
(operador, 7-oct). Lo que seguía desactualizado era el documento, no el
servicio. `systemctl --user list-timers` lo da `active`, disparando cada 15 min.

### Despachaba 4 digestos por hora con `TG_DIGEST_MINUTES=60` declarado

Medido en el journal del 7-oct: **54 digestos en un día, 4 por hora exactas**.
La cadena necesita sus cuatro eslabones:

1. `sentinel-omega-rutinas.timer` corre cada 15 min (`OnUnitActiveSec=15min`).
2. `deploy/rutinas_locales.sh` pone compuerta de minuto a todos sus bloques
   **menos al último**, que es `enviar_correos.py`.
3. Ese llamaba `flush_digest(force=True)`, y `force` salta el temporizador ---
   lo dice su propio docstring: «force ignores the timer».
4. Y debajo, el eslabón que hacía inútil arreglar solo el 3: `last_digest_ts`
   nacía en `0.0` y **no se guardaba en ninguna parte**. El servicio es
   `Type=oneshot`, o sea un proceso nuevo cada corrida, así que la compuerta de
   `maybe_flush` no podía cerrarse nunca.

`launcher.py` no sufría el bicho: es un proceso largo con un único
`get_vigilante()`, y ahí la marca en memoria sí funcionaba. Por eso el defecto
solo se veía en el teléfono del operador, nunca en el código.

Tercera aparición de la misma familia, tras el `days` de `fetch_kp_index` y el
`confidence_threshold` de los ocho ONNX. La variante de aquí es más fina: el
mando **sí** se leía, pero el estado contra el que se comparaba moría con el
proceso, que para el caso es lo mismo.

### Arreglo

- `consenso_vigilante.py`: la marca se persiste en `data/estado_digesto.json`
  (escritura atómica), se lee en el `__init__`, y solo avanza **si el digesto
  salió de verdad** --- si Telegram falla, la corrida de los 15 min siguientes
  reintenta en vez de callarse una hora. Guardas medidas: marca en el futuro
  (reloj que salta) y marca ilegible mandan digesto y lo **dicen** en el log.
  No va en la base: esta clase la abre `mode=ro` en todas sus rutas y
  producción tiene un escritor vivo 24/7.
- `deploy/enviar_correos.py`: `force=False`. Quien decide la cadencia es
  `maybe_flush` contra la marca, no el llamador. `rutinas_locales.sh` **no se
  tocó**: una sola fuente de verdad, y es `TG_DIGEST_MINUTES`.
- `deploy/enviar_correos.py`: el heartbeat imprimía `ok` cuando se quedaba en
  el buffer --- y en un `oneshot` el buffer muere con el proceso, así que NO
  llegaba a Telegram. `dispatch` cuenta «buffered» como éxito
  (`alert_service.py:359`). Ahora dice cuál de las dos cosas pasó.

### El arreglo casi se convierte en un silencio nuevo

Al persistir la marca, **la suite empezó a escribir la de producción**. Medido:
se movió el archivo a un lado, se corrió la suite y reapareció con el sello de
la corrida. Ningún mensaje real salió (el transporte estaba sustituido), pero
el estado sí se tocaba: una corrida de tests podía dejar al operador una hora
sin reporte. El guardarraíl de `dry_run` no basta y no puede bastar --- un test
tiene derecho a usar `dry_run=False` con el transporte sustituido.

Cerrado con `sentinel_omega/tests/conftest.py` (primer conftest del proyecto):
fixture de sesión que apunta `TG_DIGEST_STATE` a un temporal. Se descartó que
el código de producción mirara `PYTEST_CURRENT_TEST`: no debe cambiar de
comportamiento según quién lo corre. Quien se aísla es el instrumento.

### Verificado de punta a punta (regla 0)

En el despachador real, en procesos separados, sin mandar nada:

```
marca de hace  5 min → «digesto aún no toca: faltan 55 min de los 60 declarados»
marca de hace 61 min → «DIGESTO_HORARIO enviado»
```

Suite: 1.181 pasan, 8 se saltan, 3 fallan --- los tres de antes
(`test_producto_en_cache_no_se_vuelve_a_bajar` y los dos de
`test_fantasma_alfa1_kp_cero`), ninguno nuevo. 23 pruebas nuevas.

### Pendiente anotado, no tocado

`send_alert` devuelve `True` por la rama de `alert_queue` sin comprobar
credenciales: «enviado» significa **encolado** en la cola del Concilio
(`~/consensus-expert-agent/alert_queue.py`), que drena su `telegram_bot.py`. Si
ese bot está caído, Sentinel sigue creyendo que mandó. Es del proyecto
compartido, no de aquí.

### La causa de los 159 falsos positivos: el objetivo del entrenamiento

Bitácora: `estado/BITACORA_2026-10-07.md` §2. No está en los umbrales ni en el
consenso, sino en `models/train_onnx_from_db.py`: `y_conf` sale de
`EVENT_CLASS_LABEL[clase] + ESTADO_BOOST[estado]`, o sea **no es función de
`X`**. Con el 94 % de las firmas en M4/M5 el objetivo vive en 0,60-0,75 y el
bosque devuelve la media. Seis de ocho bots salen con el 96-100 % de sus
muestras etiquetadas como alarma.

**B1 (negativos reales) es viable y no da habilidad.** Hay material --- el
72,8 % de los pares (hora, nodo real) al azar son calma y el 100 % da vector
extraíble --- pero con corte **temporal** 70/30 y objetivo real:

| objetivo | alfa1 | beta1 | beta2 | delta | loki | omega |
|---|---:|---:|---:|---:|---:|---:|
| por nodo, M≥4.5 en 190 h | 0,467 | 0,470\* | 0,515 | 0,504 | 0,465 | 0,470 |
| global, M≥6.0 en 24 h | 0,511 | 0,482 | 0,498 | 0,512 | 0,513 | 0,510 |

\* sin sus `sismo_*`. Con ellos, 0,814 --- y **un solo rasgo**,
`sismo_count_win`, da los mismos 0,814: es agrupamiento de Omori, no un
precursor, y comparte catálogo y nodo con el objetivo. `alfa2` y `jupiter` no
tienen cobertura antes de ago-2026, así que B1 no les aplica; `delta` solo desde
2014.

Tasas base medidas, para no volver a usar una vara degenerada: M≥4.5/72 h
global = **100,0 %** (inservible), M≥6.0/24 h = 30,6 %, M≥6.5/72 h = 28,8 %,
M≥7.0/168 h = 23,0 %.

### `alfa1`: el fantasma NO volvió --- corrección de diagnóstico

Se estuvo a punto de apagar su modelo por un motivo inexistente. El fantasma es
**asimetría**, no «alarmar» (bitácora del 26-sep §22.2): antes 2,3×, después
1,06×, y medido hoy con el modelo del 4-oct **1,016×** con los huecos de
densidad de ese ciclo y **1,002×** con densidad real. La fuga de procedencia
sigue cerrada en los nueve bots y `test_la_asimetria_del_fantasma_desaparecio`
está en verde.

Lo que sí pasa es nivel: 19 `WATCH` de 28 ciclos vivos, su regla `neutral`
28/28, y el Juez da **18 falsos positivos contra 1 acierto**. El tramo de más
confianza (0,70-0,75) es **8 de 8 falsos**, así que ningún corte sobre la
confianza ayuda --- queda retirada la propuesta de subir el umbral (regla dura
8: un umbral que deja pasar ~0 % no discrimina). Y no es solo de `alfa1`: en la
misma ventana `alfa2` 27 FP, `beta1` 24, `delta` 26, `loki` 26, `omega` 27,
`padre` 26, todos con 1 acierto.

**Corrección a la bitácora del 26-sep §20.2**, que se citó como vigente y es
historia: `_aplicar_modelos` **ya no** sustituye sin condición. Verificado
contra el código: `gana_el_modelo = float(conf) >= regla_conf`, puesto el 27-sep
por decisión del operador. Para `alfa1` da igual, porque su regla emite
**0,3000 constante** y el modelo gana 29/29 por definición.

### Revisión de las pruebas que gobiernan los modelos

Cinco defectos (bitácora §4). Los dos que más costaron: el mensaje de
`test_fantasma_alfa1_kp_cero` mandaba a buscar una fuga inexistente, y
`test_al_bot_callado_no_se_le_pregunta` **se saltaba** desde que
`RASGOS_CON_FUGA` quedó vacío, dejando a oscuras la rama de silenciado ---
nadie vigilaba que el tapón desapareciera. Más una **tautología** propia
(`test_el_corte_cae_en_el_hueco...` comparaba literales del mismo archivo) y
`_rasgo_requerido_ausente` sin ninguna prueba, estando viva para `beta2`. Y
`test_producto_en_cache_no_se_vuelve_a_bajar` llevaba once días en rojo por
**fecha de caducidad**: `copytree` conserva la mtime y `_podar_cache(7)` se
llevaba la caché que la prueba acababa de montar.

### Higiene de git

`sentinel_omega/data/` **no** está ignorada como carpeta, aunque la regla 3 de
`AGENTS.md` lo diga: solo `*.db`, `*.pid`, `cache/` y `backups/`. Se ignoran
`estado_digesto.json` (estado por máquina que crea el arreglo de la cadencia;
commitearlo silenciaría el digesto una hora en un checkout nuevo),
`schumann_sos70/`, `reporte_padre_*.txt` y `*.bak_*`. Y `egg-info` sale del
índice: `*.egg-info/` estaba en `.gitignore` desde el 27-sep pero los archivos
seguían rastreados de antes de la regla --- existía y nunca se había aplicado.

Entran al repo tres notas que llevaban días fuera, escaneadas por secretos:
`CANAL_CLAUDE.md`, `PROPUESTA_LEGACY_2026-09-27.md` y
`estado/MURO_FINANCIERO_2026-10-04.md` (al que el `CHANGELOG` ya hacía
referencia estando sin rastrear).

### El muro, medido

`FINANCIERO` **0 de 7.830 registros**; los **5 muros nunca simultáneos** (4
ocurre el 0,3 %); breach del 29 % histórico al **3,8 %** esta semana, efecto
medible de apagar los seis ONNX. De 712 detecciones, 490 son `SEISMIC_CLUSTER`
(246) y `SILENT_TRIGGER` (244). Trampa que volvió a morder:
`TBL_MURO_EVENTOS.timestamp` y `TBL_JUEZ_AUDITORIA.timestamp` son **epoch
REAL**, así que un `datetime('now','-7 days')` devuelve cero filas sin error.

### Ramas y worktrees: nada pendiente fuera de la rama viva

`/home/deamon/workspaces-dev` **no es un worktree**: es otro repositorio parado
en `2d7e246` (**2026-08-22**), que **es ancestro** de la rama viva --- 245
commits por detrás. Sus ~86 entradas «sin commitear» son un árbol de septiembre:
`layer_runners.py` con 282 líneas y **sin `_aplicar_modelos`**, `onnx_config.py`
sin una mención de `jupiter`. Commitearlo habría sido una regresión de 245
commits disfrazada de recuperación. `local/recuperacion-datos-2026-10` es una
copia paralela que va detrás, y el cambio suelto del worktree de julio ya está
superado. El registro de worktree de `dev` está roto (`git worktree prune`).

## [Unreleased] - 2026-10-04/05 - Cortes, rebuild, muro vivo, CSV USGS

Sin push. Nota: `estado/CORTES_2026-10-04.md`. Branch `local/recuperacion-datos-2026-09`.

### Data / base

- USGS geojson (`usgs_catalogo`): upsert M≥4.5 → `tbl_eventos_sismicos_fuente` con `depth_km`, segmento, tipos, tsunami/alert/mmi/cdi/felt/sig. 215 769 filas; 1994–2025 con profundidad.
- Rebuild desde cero 4-oct (PID 597333) cerrado a las 17:55 CST: ~40 361 firmas, cimática ~189 933.

### Cortes y firma

- Observación desde M2.5; predicción/castigo desde M4.5; alerta sísmica M6/M7. Trasfondo USGS menor sigue en 3.3.
- Ventana previa en la firma (sin el sismo predicho). Claves ausentes no se inventan.

### Detector / reporte

- Tsunami/profundidad en precursor (scanner + pipeline).
- Blanco de reportes nuevos: M≥6 en 24 h. Contadores = ventana guardada. Nadie llama `es_blanco_del_reporte`.

### Muro por magnitud

- `entrenar_umbral_por_magnitud` + `calcular_umbral_muro` → `tbl_muro_umbral_magnitud`.
- Tabla (cálculo 4-oct 20:50): M4=2 (278), M5=1 (143), M6/M7 vacíos (13/3).
- Vivo: relee SISMO_M6 cada ciclo en solo lectura; vacío → corte **3**. PID launcher 2815744 desde 5-oct 08:17. Watchdog intacto. Timer de rutinas apagado.

### CSV backcast / topología

- Conserva `depth`/`type`/… del CSV FDSN. Topología mapea a `depth_km`/`event_type` dentro de `if not dry_run`.
- CSV no trae alert/mmi/…; eso sigue en geojson. Sin `--refetch` en este hilo.

### Tests

- `test_cortes_firma`, `test_muro_por_magnitud`, `test_tsunami_profundidad`, `test_reporte_blanco`, `test_csv_usgs_columnas`, `test_usgs_catalogo`.

### Explicitamente fuera

- ONNX, dashboard/mapas, SSN loader, push a remoto.


## [Unreleased] - 2026-09-28 - Dashboard v3: rediseño + seis datos que mentían

Sin commit, sin push. Trabajo sobre el dashboard React (`:5173` → API `:8787`).
Verificado de punta a punta contra la DB de producción en modo lectura y en
navegador real (Comet vía CDP): 7/7 pestañas, consola sin errores, sin overflow
horizontal en 1920/1280/768/390.

### Fixed — datos incorrectos que el tablero presentaba como buenos

Seis hallazgos. Los cuatro primeros son la misma familia: **el default benigno
convirtiendo "no tengo el dato" en un número plausible** (regla dura 8).

- **`/api/health/apis` descartaba 5 de 6 fuentes en silencio.**
  `tbl_locf_cache.updated_at` es `REAL` (epoch), pero el endpoint le aplicaba
  `strptime` (espera `str`) dentro de un `try/except: pass`. Resultado:
  `TypeError` para alfa1/alfa2/beta1/beta2/delta y el strip del encabezado
  mostraba **dos** chips (usgs, beta1) como si ése fuera el inventario
  completo. Nuevo helper `_edad_horas` acepta epoch y texto; lo ilegible sale
  como `DESCONOCIDO`, nunca omitido. Verificado: de 2 chips a 6.
- **Schumann congelado se reportaba `LIVE`.** `tbl_schumann_vivo` tiene **25
  filas con un solo valor distinto** (8.26 Hz / 21.46) desde el 25-sep: Tomsk
  sirve una imagen estática y el registro se reescribe cada hora, así que por
  frescura parecía vivo. Nuevo estado **`CONGELADO`** cuando la serie no varía
  en la ventana, con la nota explicando que la fuente "se refresca pero no
  mide". Frescura ≠ validez.
- **`viva_real` contaminada con 603 veredictos duplicados.** La vista sólo
  filtra `fase='viva'`; no excluye los `en_vivo=0` marcados el 27-sep (los dos
  Sentinel escribiendo a la vez). Añadido `COALESCE(en_vivo,1)=1` a las **5**
  consultas de asertividad (`aciertos`, `counts`, Molchan de `/api/aciertos` y
  `/api/bots`, y las series diarias de `/api/aprendizaje`).
- **`biblioteca_n: 0` con la tabla ausente.** Ausente y vacía se veían igual:
  el tablero pintaba «BIBLIOTECA 0» junto a «PATRONES 296.818», que se lee como
  una biblioteca vaciada. Ahora `biblioteca_n` es `None` y va acompañado de
  `biblioteca_presente`; el front dice "tabla ausente, no es una biblioteca
  vacía".
- **Barra de veredictos mezclaba dos universos.** `aciertos_total` (138.068) es
  la suma **por bot** de `TBL_PESOS_BOTS` —cada ventana contada una vez por
  cada bot que opinó— mientras que los falsos positivos (1.651) son del
  sistema. Dibujar la proporción con ambos daba **0 % de falsas alarmas**.
  Nuevo `veredictos_sistema` con los tres del mismo universo (`viva_real`,
  `en_vivo=1`): 21.400 / 1.651 / 313, que coincide exactamente con la DB.
- **El tab Reportes pintaba el correo en verde y "activo".** Es falso desde el
  2026-09-15: `correo.py` se borró, las SMTP están comentadas y **cero código
  lee `tbl_correo_salida`** (verificado por grep). `enviar_correos.py` despacha
  por Telegram pese al nombre. Ahora aparece tachado como "retirado" con la
  explicación. Un canal muerto en verde es peor que no mencionarlo.

### Changed — rediseño del tablero

Sistema nuevo en `web/src/index.css` + `web/src/components/ui/data.tsx`.
Documentado en `infrastructure/dashboard/README.md`.

- **El color saturado significa riesgo, y nada más.** Rampa de riesgo en oklch
  con luminancia pareja (~0.72 L) para que ninguno grite más por accidente; el
  cromo en neutros fríos; las series de gráfica en azules/teales desaturados
  para que una línea de datos no se confunda con un estado. El indigo genérico
  deja de ser decoración y queda sólo como acento de interfaz (foco, tab
  activo).
- **Superficie antes que composición.** Cada pestaña se diseñó contra una:
  Principal/Predicciones/Señales = **Monitor**, Modelos = **Compare**,
  Mapas/Reportes = **Explore**, Presentación = **Decide/Learn** (la única donde
  un hero es correcto). Principal pierde el hero y la rejilla de 7 KPIs
  equivalentes; gana una franja de estado (Fantasma sobre su escala real con
  los umbrales dibujados, Muro como 5 segmentos, telemetría) que se lee de
  reojo.
- **La asertividad ya no se puede leer sola.** Va en el mismo panel que la
  ganancia de Molchan y la barra de veredictos, con una nota que explica la
  contradicción aparente: 97,7 % junto a 0,84× significa "acierta casi siempre
  porque casi siempre está en calma, y sus alarmas todavía no superan a alertar
  a ciegas".
- **Gráficas con escala.** `LineSpark`/`SimpleBars` ahora rotulan eje Y,
  aceptan líneas de referencia (15/30 del Fantasma, 7.83 Hz de Schumann, 0.6 de
  delta) y manejan el caso de serie constante — antes el Schumann plano rotulaba
  "8.0 / 8.0 / 7.0" por colapso del dominio.
- **Tipografía elegida, no heredada.** IBM Plex Sans/Mono por su `0` rebanado y
  `1` con base: a 11px distinguen un `0.01` de un `0.07`. Cifras comparables en
  `tabular-nums`; `DataTable` alinea a la derecha las columnas numéricas.
- Primitivas nuevas: `Panel`, `Metrica`, `Cifra`, `EscalaRiesgo`,
  `SegmentosMuro`, `BarraVeredictos`, `ChipFuente`, `SinDatos`, `BannerError`.
  `<Cifra>` distingue sola "sin lectura" de "midió cero" con `.dato-ausente`.
- `MapasTab`: `Number(sat ?? 0)` marcaba como 0.00 los nodos **sin medición**,
  indistinguibles de los medidos en reposo. Ahora se separan (88 de 125 estaban
  en cero) y los no medidos quedan fuera del ranking.
- `SenalesTab`: las series filtran nulos en vez de dibujarlos como cero, y
  reportan cuántas lecturas faltaron.
- Accesibilidad: skip-link, `:focus-visible` real, 44px de objetivo táctil en
  punteros gruesos, `prefers-reduced-motion` respetado.

### Verified

- `npx tsc -b` limpio · `npm run build` 67 módulos, 333 KB / 102 KB gzip.
- Navegador real (Comet/CDP, 1600×1000): 7/7 pestañas renderizan, **0 errores
  de consola**, sin `NaN`/`undefined`/`Infinity` en el texto de ningún panel.
- Responsive sin overflow horizontal: 1920×1080, 1280×800, 768×1024, 390×844.
- `/api/health/apis` → 6 fuentes (antes 2), `beta1: CONGELADO` con nota.
- `/api/bots` → `veredictos_sistema` = 21.400 / 1.651 / 313, contrastado contra
  `SELECT resultado, COUNT(*) FROM viva_real WHERE COALESCE(en_vivo,1)=1`.
- `PRAGMA integrity_check` = `ok`; `TBL_CICLOS` = 3.660 al inicio de la sesión.

### Pendiente

- La DB no tiene tabla de métricas ONNX; el tab lo dice en vez de inventar
  curvas.
- `tbl_schumann_vivo` seguirá `CONGELADO` hasta que se arregle la ingesta de
  Tomsk. El tablero ya lo avisa; el dato sigue entrando como NULL al Fantasma.


### Mapas — el globo mentía y los hex violaban el sistema (2026-09-28, tarde)

Sin commit, sin push. Rediseño de Map2D/Globe3D (`components/maps/`), verificado
en navegador real (Chromium headless + CDP, eventos de puntero): 0 errores de
consola, fichas de hover funcionando, aro de focus desde el ranking, Principal
sin regresión.

- **El globo prometía lo que no dibujaba.** El caption decía «el tamaño y color
  de cada nodo reflejan su saturación» y `Globe3D` ignoraba `sat`/`medido` por
  completo: puntos fijos por tipo. Ahora el radio crece con la saturación, el
  aro va en la rampa de riesgo y un nodo sin lectura se dibuja hueco y neutro.
- **Hex sueltos fuera del sistema de diseño.** `#5e6ad2` (indigo decorativo)
  para nodos y `#ff1744` para TODOS los sismos violaban «el color saturado
  significa riesgo y nada más». Ahora: tipo = categoría en `--color-serie-*`,
  carga = rampa calma→atención→aviso, sismo = magnitud (M≥5 aviso, M≥6
  crítico) con opacidad por recencia (0.95 recién, 0.35 a los 60 días).
- **Datos que la API daba y el mapa tiraba:** `depth_km` y `timestamp` de cada
  sismo viajan a la ficha de hover («M4.9 · 71 km de profundidad · 2 km SW of
  Sakai, Japan · hace 2 h»); cada nodo muestra región y fecha de lectura. Meta
  honesta: «últimos 60 de 1.975 sismos M≥4.5» en vez de insinuar que lo
  visible es todo el catálogo.
- **`Number(nd.lat)` con `null` es `0`, no `NaN`:** un nodo sin coordenadas
  pasaría el filtro `Number.isFinite` y caería en (0,0). Guard explícito
  `nd.lat == null ? NaN : Number(nd.lat)` (hoy 0 nodos lo sufren, pero el pozo
  estaba abierto).
- Mundo compartido (`maps/shared.tsx`): costas reconocibles + islas (Japón, GB,
  Madagascar, NZ, Indonesia, Filipinas…) en vez de 6 manchas de 15 vértices;
  leyenda única para ambos mapas con cada codificación explicada.
- Globo: canvas nítido (devicePixelRatio + ResizeObserver), auto-rotación en
  reposo que se pausa al arrastrar o hacer hover y respeta
  `prefers-reduced-motion`; tooltip con hit-test al pasar el cursor.
- Mapas 2D: graticule con etiquetas de latitud, ficha bajo el mapa al hacer
  hover (altura fija, sin salto de layout); hover en el ranking «Nodos con más
  tensión» marca el nodo con aro punteado en 2D y 3D.
- Retrocompatible: Principal/Loki no pasan `sat`/`medido` y siguen viendo
  puntos por tipo como antes.

### Verified (mapas)

- `npx tsc -b` limpio · `npm run build` 344 KB / 107 KB gzip.
- Chromium headless + CDP con `Input.dispatchMouseEvent` (Radix Tabs exige
  eventos reales): Mapas renderiza 284 círculos SVG (125 nodos + 37 aros de
  carga + 120 de sismos + Tlaxcala) y canvas del globo; leyendas y fichas
  presentes; meta «últimos 60 de 1.975»; **0 errores de consola**; Principal
  sin regresión (207 círculos). El aro de focus se probó tras
  `scrollIntoView` — el primer intento falló porque el ranking quedaba bajo el
  pliegue del viewport: era el harness, no el código.

## [Unreleased] - 2026-09-27 - Una sola instancia (usuario), Schumann WPC, ONNX solo en_vivo, túnel cerrado

Sin commit, sin push. Detalle: `estado/BITACORA_2026-09-26.md`, `estado/OPERACIONES_2026-09-27.md` (C),
`estado/TELEGRAM_2026-09-27.md` (T), `bridge/TERMUX.md` (A), `deploy/DEPLOY.md`, `CANAL_CLAUDE.md`.

### Fixed
- **Dos Sentinel escribiendo a la vez** (usuario + sistema/root). Unidades de sistema `sentinel-omega` y
  `sentinel-omega-watchdog` en `masked` (~20:05); decisión del Capitán 20:37: corre la unidad de **usuario**.
  594 veredictos del proceso viejo/duplicados marcados `en_vivo=0` (20:14:43, con respaldo).
- **Schumann WPC**: `shm.jpg` de Tomsk era imagen estática (1-sep-2025, 8.26 Hz / 25.0). Revisión por
  `Last-Modified` + valor repetido; PREC queda NULL/NULL sin lectura viva (C, aprobado T, 77/77 tests).
- **`train_onnx_from_db.py`**: etiquetas del Juez filtran `COALESCE(en_vivo,1)=1` (antes solo `fase='viva'`);
  esperado 23 283 etiquetas en vez de 23 670 (C, aprobado T, 64/64).
- **Token de Telegram**: `deploy/.env` tenia el token viejo de SismoBio_Bot (401); cambiado al valido a las 19:42, permisos `600` y respaldo (detalle en `estado/TELEGRAM_2026-09-27.md`, T).

### Changed
- `deploy/install.sh` y `.service`: unidades de usuario (`%h/workspaces`, `default.target`, linger),
  marcadores `__REPO_DIR__`/`__RUN_USER__`/`__RUN_UID__`; `mantenimiento` y `onnx-retrain` con `User=`;
  `dashboard-web` fuera de `USER_UNITS`. `network_watchdog.py` usa `systemctl --user`.
- SSH: solo llave; `authorized_keys` con `restrict,port-forwarding,permitopen="127.0.0.1:11434"`;
  `AllowTcpForwarding local` (21:00). Prueba `-R` rechazada y "Nodo OK" (21:09).
- `chown` de `sentinel_omega/` a deamon (353 archivos de root); timer de mantenimiento parado esta noche.

### Pendiente
- Rebuild + ONNX de Claude en curso (desde 20:27:55); arranque `--user`, marcado Schumann 534/541 y PREC.
- Con sudo: reinstalar `mantenimiento`/`onnx-retrain` antes del 4-oct; unidad `rutinas` como root.
- Regla (e) de subir/bajar alarmas: decisión del Capitán.


## [Unreleased] - 2026-09-03 - Consenso Telegram: digest horario + solo sin precedentes

### Added
- `infrastructure/messaging/consenso_vigilante.py` — el Padre (bot de consenso) agrupa avisos de los demás bots.
  - **Reporte horario SIEMPRE** (`TG_DIGEST_MINUTES=60`): Fantasma+nivel, muro n/5, telemetría one-liners, top precursores, loop vivo/muerto, botón Mini App. No se salta la hora aunque esté calma. No es un montón de pings "precursores revisar".
  - **Telegram inmediato SOLO si `is_unprecedented`**: sin registro previo en el sistema. Califica: cimática NUEVO (`tbl_cimatica_patrones.frecuencia==1`), firma nunca vista (`TBL_FIRMAS` estado=`nueva` / recurrencia≤1), tipo de muro breach nuevo, `SYSTEM_DEAD` (loop muerto). Firmas recurrentes y precursores de siempre → solo el reporte horario. El cooldown `send_alert_gated` (1800s) se conserva en el path inmediato para no spamear el mismo tipo.
  - Mini App: `infrastructure/dashboard/static/mini.html` servida por FastAPI en `/mini`. Botón `web_app` si `TELEGRAM_WEBAPP_URL` es HTTPS público. No se fabrica túnel.
- Templates nuevos/enriquecidos (español, captions de qué significa el número, sin claims de lotería): `cimatica_nuevo`, `firma_nueva`, `muro_breach`, `sin_precedente`.
- Tests: `tests/test_consenso_vigilante.py` (buffer vs immediate, digest vacío, cooldown, DB firmas/cimática, dry_run, cero red).

### Changed
- `AlertService.dispatch` canal Telegram pasa por el vigilante; correo y log siguen igual.
- `orchestrator.py` ya no dispara `send_alert_gated`/`send_photo` por cada precursor ≥0.5; ingesta al vigilante y `maybe_flush` al cierre de ciclo.
- `dispatch_cycle_alerts` y cimática consistente dejan de pagear; cimática NUEVO sí (sin precedentes).
- Env: `TG_DIGEST_MINUTES` (default 60), `TELEGRAM_WEBAPP_URL` (HTTPS), `SENTINEL_DRY_RUN`.

### Policy (Elán)
Digest horario siempre. Immediate = solo lo que no tiene registro. No hay page por rojo/naranja rutinario.

---
All notable changes to the Sentinel Omega precursor detection system are
documented here. Follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
conventions. Dates are UTC-6 (local time of the author).

---
## [Unreleased] - 2026-09-01 - Fixes operativos + corrección 125 nodos UVG

### Fixed
- `sentinel_omega/launcher_hex/h00..h11.hex`: `_check_already_running` ahora captura `PermissionError` (pid de root visto desde deamon) → `return True` en vez de traceback; `_clear_pid` resiliente a `OSError`. Backup en `launcher_hex_backup_1788196565/`. Verificado: `launcher.py --once` con pid root ahora responde `ERROR already running` limpio.
- `sentinel_omega/shutdown.py`: `_process_alive` captura `PermissionError` → `True`; `shutdown()` detecta pid de otro usuario y sugiere `sudo kill -TERM <pid> && sudo rm data/sentinel_omega.pid` en vez de colgarse 30s.
- `deploy/generar_reporte.py`: detecciones deduplicadas por `GROUP BY tipo` con `MAX(id)` + rehidratación → 6 tipos distintos en lugar de 8 filas duplicadas (SEISMIC_CLUSTER/SILENT_TRIGGER x4); texto Molchan corregido `50 nodos reales` → `125 nodos UVG (75 reales + 50 Ghost)` con dispersión global nodal. Reporte regenerado `2026-09-01_09-00_MX.md`.

### Verified
- `python sentinel_omega/launcher.py --once` con pid root → exit 1 controlado
- `python sentinel_omega/shutdown.py` con pid root → mensaje sudo claro
- `python deploy/generar_reporte.py` → REPORTE.md con 6 precursores distintos y texto 125 nodos
- `pytest test_precursor / test_schumann_filter` → PASS

## [Unreleased] - 2026-08-29 - Alertas enriquecidas Telegram (v2.5.3 - graficas, tablas, cimatica)

### Added
- `infrastructure/api/telegram.py`: `send_photo(path, caption)` y `send_document(path)` - envio de PNG/PDF a Telegram (caption HTML 1000 chars, timeout 20s, usa TELEGRAM_BOT_TOKEN/CHAT_ID).
- `infrastructure/messaging/charts.py` (95 lineas, nuevo): generador de graficas con `matplotlib Agg` (sin display) en `/tmp/sentinel_charts/` (env `SENTINEL_CHARTS_DIR`):
  - `fantasma_timeline(valores, labels, titulo)` - linea Fantasma con bandas AMARILLO 15 / ROJO 30, punto final rojo si activo, 36K PNG verificado.
  - `cimatica_bars(patrones, titulo)` - barras frecuencia por patron_id (verde si tiene event_class).
  - `precursores_tabla_png(filas, titulo)` - tabla precursores como imagen.
- `infrastructure/messaging/alert_service.py`: nuevos templates `AlertTemplates.cimatica_consistente()` (patron 3x, tabla + que significa) y `AlertTemplates.reporte_resumen()` (tabla 5 precursores + Fantasma/Muro/Consenso).
- `core/firmas/cimatica.py`: al alcanzar `frecuencia==3` dispara `AlertService.dispatch(telegram+log)` + envia `cimatica_bars` (top-5 `frecuencia>=2`) como foto via `send_photo` (no bloqueante, fail silencioso).
- `orchestrator.py`: enriquecimiento de alertas precursor - descripcion por tipo (schumann/sismo_cluster/solar/volcanic/cosmic/silent_trigger), tabla de todos los activos, cimatica top-3 (`tbl_cimatica_patrones WHERE frecuencia>=2`). Si `fantasma>5` genera `fantasma_timeline` (ultimos 10 de `tbl_salud_sistema`) y envia como foto con caption `Fantasma X | display_name`.

### Changed
- `orchestrator.py`: umbral precursor `0.7 -> 0.5` (mas cobertura, antes se perdian debiles).
- `sentinel_omega/README.md`: seccion `## Observabilidad y Resilience (v2.5.3)` con subseccion `### Alertas enriquecidas Telegram (v2.5.3)` documentando fotos, charts, templates y wire cimatica.

### Dashboard (v2.5.3)
- `infrastructure/database/repository.py`: `cimatica_top_patrones(limit=20)`, `cimatica_stats()`, `fantasma_timeline(limit=50)` - queries `tbl_cimatica_patrones` / `tbl_salud_sistema`.
- `infrastructure/dashboard/app.py` (11 tabs, +96 lineas): nueva pestaña 10 `Cimatica` con `render_cimatica()` (metricas, barras plotly, tabla 20, pie por clase, PNG Telegram) + pestaña 1 enriquecida con `Timeline Fantasma 50 ciclos` (bandas 15/30, scatter + hline) + vista previa Telegram.
- `sentinel_omega/README.md`: seccion Dashboard 9->11 tabs con tabla actualizada y bloque "Novedades v2.5.3".

### Verified
- `registrar_snapshot` x3 -> frecuencia 3 dispara Telegram OK (log "CIMATICA CONSISTENTE").
- `fantasma_timeline([3,5,8,12])` -> 36K PNG en `/tmp/sentinel_charts/fantasma.png` OK.
- `AlertTemplates.cimatica_consistente(1, "bz:-2|wind:4", 3, "SISMO_M5")` -> `CIMATICA` OK.
- `pytest sentinel_omega/tests/test_cimatica_correo.py` 23 passed; suite completa 389 passed (--ignore=test_pipeline.py).

## [Unreleased] - 2026-08-29 - Mejoras Estructurales (Observabilidad + Resilience + Config)

### Added
- **Config declarativa YAML** (config/sentinel.yaml, 60 lineas): defaults versionados (app, database, logging, api, telegram, pipeline, models, precursor, consensus, scheduler). config/sentinel_config.py con load_config(yaml_path) que mergea YAML + env vars (env gana), HAS_YAML fallback, seccion circuit_breaker en api.
- **Logging estructurado JSON** (infrastructure/logging/formatter.py, 50 lineas + __init__.py): JSONFormatter (timestamp UTC ISO, level, logger, module/func/line, extras, exception), setup_logging(level, log_file, fmt, max_bytes, backup_count) con RotatingFileHandler (10MB x 5) + console. Silencia urllib3/requests/httpx. Configurable json/text via sentinel.yaml (logging.format).
- **Health checks** (infrastructure/health/checks.py, 95 lineas + __init__.py): HealthChecker con 4 checks - database (SELECT name FROM sqlite_master, 5 tablas), disk (shutil.disk_usage, free_gb), apis (NOAA SWPC 200, latency_ms), pipeline (MAX(ts) en tbl_salud_sistema, age_hours; ok<2h/warn<6h/fail>6h). get_health() dict, CLI python -m sentinel_omega.infrastructure.health.checks. Estado: DB ok, disk 7% (949GB free), APIs ok (200ms), pipeline FAIL (294h sin ciclo).
- **Circuit breaker** (infrastructure/api/circuit_breaker.py, 95 lineas): CircuitConfig (failure_threshold=5, recovery_timeout=60, half_open_max_calls=3, success_threshold=2), CircuitBreaker thread-safe (CLOSED->OPEN->HALF_OPEN->CLOSED), registry global, decorador @circuit(name). Wireado a noaa.py (5 fetches), usgs.py, nasa_neo.py.
- **Resilience HTTP** (infrastructure/api/_http.py +10 lineas): tenacity (retry_api: 3 intentos, wait_exponential 1->10s, retry_if_exception_type(ConnectionError,Timeout), before_sleep_log) + fetch_with_retry(fn) ademas del urllib3 Retry (429/500/502/503/504, backoff 1s->4s).
- **Tooling centralizado** (pyproject.toml +24 lineas): dependencies +pyyaml, +tenacity, +python-dotenv; [tool.pytest] (testpaths, strict-markers, slow), [tool.ruff] (line-length 100, py310), [tool.mypy] (py310, ignore_missing_imports).
- **requirements.txt** +3 deps: tenacity>=8.2, pyyaml>=6.0, python-dotenv>=1.0; .gitignore +.env+logs/.

### Changed
- infrastructure/api/_http.py: import logging + tenacity, logger centralizado, wrapper fetch_with_retry.
- config/sentinel_config.py: +41 lineas (Path, yaml, load_config()), config = load_config() lazy YAML.
- sentinel_omega/.env.example: +NASA_API_KEY, LOG_LEVEL/FORMAT, CB_*.

### Fixed
- infrastructure/health/checks.py: WHERE type=table -> type=single-quoted table (syntax error), MAX(timestamp) -> MAX(ts) (columna real tbl_salud_sistema.ts), f-string join fix.
- infrastructure/api/_http.py: orden de imports (logging antes de requests, logger antes de retry_api).

### Verified
- pytest sentinel_omega/tests/ --ignore=test_pipeline.py: 389 tests OK. health, logging, circuit_breaker, _http, sentinel_config.load_config() imports OK desde workspaces.



## [Unreleased] — 2026-08-22

### Added
- **AlertService unificado** (sentinel_omega/infrastructure/messaging/alert_service.py, 137 lineas): centraliza reportes/alertas/mensajes Telegram/Correo/Log. Severity tipado ROJO/AMARILLO/VERDE/AZUL, FormattedMessage, AlertTemplates 7 templates puros (centinela_critico/grieta/tormenta/advertencia, precursor, consenso, sistema_online/dead, heartbeat) y AlertService.dispatch multi-canal con dry_run, gate anti-spam y outbox tbl_correo_salida fail-soft. Reemplaza 6 origenes dispersos; telegram.py/correo.py quedan como adapters intactos.
- **ReportEngine unificado** (sentinel_omega/infrastructure/pipeline/reporte_engine.py, 120 lineas): ReportEngine con render(tipo,filtros) y render_to_file versionando en estado/historial/AAAA/MM/ + actualizando estado/REPORTE.md. Delega a reporte_sentinel.py existente (871 lineas intactas), mantiene wrappers para scheduler_reportes.py sin cambios.
- **Dashboard pestana Agente** (sentinel_omega/infrastructure/messaging/agent_bridge.py 87 lineas + sentinel_omega/infrastructure/dashboard/agent_tab.py 100 lineas): agent_health lee config.yaml + data/shared_memory.db + ollama sin bloquear; agent_run_audit/agent_run_task via subprocess. render_agent_tab muestra metricas Root/DB/Ollama/Umbral 85, modelos, ultimos consensos e historial. Patch dashboard/app.py: 10a pestana Agente.
- **consensus-expert-agent fix contexto y consenso** (/home/deamon/consensus-expert-agent): repository_context prioriza estado/HANDOFF.md+INFORME_CORRECCIONES.md, shared_context.research_context, orchestrator loop while true hasta umbral 85, threshold 85 max_refinement_rounds 0, flags --audit/--focus/--check/--web. Validado qwen2.5:1.5b 95-100/100.

### Changed
- infrastructure/messaging nuevo paquete; infrastructure/pipeline/reporte_engine.py nueva capa DRY; infrastructure/dashboard/app.py 9 a 10 pestanas.
- **Autostart + Watchdog** (deploy/sentinel-omega-watchdog.service + sentinel_omega/infrastructure/watchdog/network_watchdog.py, 124 lineas): servicio systemd Restart=always con StartLimitInterval 300s, chequea red cada 60s (socket 8.8.8.8/1.1.1.1 + http fallback) y health del agente via agent_bridge; si falla 3 veces seguidas y hay red pero agente mal => systemctl restart sentinel-omega/scheduler; si vuelve red => notifica via AlertService y re-levanta servicios caidos. sentinel-omega.service ahora RestartSec 10 + StartLimit. install.sh instala y habilita watchdog.

### Fixed
- Dispersion de formatos de alerta (6 origenes) y duplicacion de severidad/cooldown; single source of truth testeable.

## [Unreleased] — 2026-08-19

> **Detalle completo:** [`CHANGELOG_2026-08-19.md`](CHANGELOG_2026-08-19.md)

Sesión de cableado end-to-end hacia pipeline 100% operativo.

### Added (resumen)
- **Schema v11** — `tbl_locf_cache`, `tbl_eventos_catalogo`, DDL self-expanding (`schema_parts/`)
- **LOCF persistente** — último valor real en DB si falla la API (`locf_store` + patch pipeline)
- **ONNX multi-agente** — mixin + train bootstrap/DB para alfa1/2, beta1/2, delta, omega
- **Juez 2h + agent_signals** — `register_cycle_predictions`: Padre + cada bot; `ventana_h` adaptativa
- **Launcher self-expanding** — `launcher_hex/h00..h11.hex` + cableado a `juez_cycle_register`
- **Omega dual-ask** — referencia por asertividad en el Padre
- **Telegram Centinela V2** — gate 30 min, credenciales solo por env
- **Volcado 24h** — telemetría viva → histórico en cascada
- **Dashboard** — pestañas Alfas / Betas / Omega / Padre / Juez / Eventos

### Changed / Fixed (resumen)
- Castigo/refuerzo del Juez a **todos** los bots (antes solo Padre)
- `ventana_h` ya no fija en 72 h (piso 2 h → lag empírico → tope 90 d)
- Cero sintéticos: NULL + LOCF en fallos de API
- Patrón self-expanding para archivos grandes (schema + launcher)

---

## [Unreleased]

### Fixed

- **`eodag` pin alineado a `>=4.0`.** `sentinel_omega/requirements.txt` pedía
  `eodag>=2.10` mientras que `pyproject.toml` pedía `>=4.0`; el mismatch podía
  instalar la API vieja (2.x: `search()` devolvía tupla `(results, count)` y
  usaba `productType=`). El código de `esa_sentinel.py` está escrito contra la
  API 4.x (`dag.search(collection="S2_MSI_L2A", …)`, resultado iterable), así
  que se sube el pin de `requirements.txt` a `>=4.0` para que coincida con
  `pyproject` y con el código. Verificado contra eodag 4.5: `search()` acepta
  `collection` vía kwargs y ya no expone `productType` — el uso de `collection=`
  es correcto.

- **Alfa-2 (y Júpiter) ahora aparecen en los reportes.** Los reportes armaban la
  tabla de bots desde `TBL_FIRMAS`, donde alfa2 no tiene filas (es live-only: sin
  backcast histórico, acumula desde `tbl_cobertura_satelital`) — por eso
  "desaparecía". `generar_reporte.py` ahora muestra a alfa2 y jupiter con su
  estado operativo aunque no tengan firmas; la fila de alfa2 **indica cuando
  falta el feed satelital** (0 pases → "instalar eodag + credenciales
  Copernicus"), señalando el pendiente de deployment. `reporte_sentinel.py`
  añade `jupiter` a `bots_order`; la prosa pasa de "6 bots" a "7 bots".

### Added

- **Júpiter como 7º agente del consenso** (`layers/geodynamic/jupiter/agent.py`):
  corroborador de atención colectiva. Emite WATCH/ALERT cuando hay tormenta
  geomagnética activa (Kp≥5) y/o el interés de búsqueda se dispara (≥2σ) con una
  correlación atención↔tormenta significativa. Registrado en el Padre en la
  familia `space_weather` (corrobora a Alfa-1/2 sin cambiar el conteo de familias
  del consenso), fuera de los pares senior/junior. Cableado no-bloqueante en el
  `layer_runner`; `fetch_jupiter_data` cachea Google Trends 6 h para no pegar el
  rate-limit en el loop en vivo.
- **Júpiter · Schumann + vocabulario ES/geo**: `schumann_series_from_trend()`
  alimenta la serie Schumann acumulada en la DB (`repository.schumann_trend`) a
  la correlación; el conector de Trends elige vocabulario español para
  `geo="MX"/"ES"` (`tormenta solar`, `aurora boreal`, …).
- **Júpiter — motor de correlación de tormentas solares** (`core/precursor/jupiter.py`):
  correlaciona **tormentas solares** (NOAA/GFZ Kp + GOES X-ray) contra la
  **atención colectiva** (Google Trends) y la **resonancia Schumann**. Reporta
  Spearman ρ + cross-correlation con lags (¿el interés de búsqueda sigue a la
  tormenta, y con cuántos días?). Solo tormentas solares.
  - Conector **Google Trends** (`infrastructure/api/google_trends.py`, `pytrends`):
    interés diario de vocabulario solar; degrada limpio ante rate-limit.
  - Conector **GFZ Potsdam Kp** (`infrastructure/api/gfz_kp.py`): Kp histórico
    largo (NOAA SWPC solo sirve ~7 días); CC BY 4.0.
  - Script `deploy/jupiter_correlaciones.py` → `estado/jupiter_correlaciones.json`.
  - Primer hallazgo real (ventana 90d): kp~xray ρ=+0.93 (p=0.003, físico);
    kp~Google-Trends ρ≈0 (sin correlación en la ventana). (+8 tests → 420.)

### Changed

- **Alfa-2 aprende su propio baseline por zona** (`alfa2/agent.py`): supera la
  limitación proxy-of-proxy documentada en v2.5.1. En vez de contar pases de
  satélite, mantiene una media/σ online por zona (Welford, persistible a
  `SNT_STATE_DIR`) sobre un índice térmico y puntúa cada ciclo como desviación Z
  sobre lo aprendido: |Z|≥2.5 → ALERT, ≥1.5 → WATCH. Alfa-2 deja de ser "ojo
  muerto" en el consenso de 6 agentes. Retrocompatible (thermal_anomaly_count
  sigue forzando ALERT; entrada vacía → NO_SIGNAL).

### Fixed

- **`esa_sentinel.py`**: `_get_dag()` ahora dentro del `try` de las búsquedas —
  un `eodag` ausente o credenciales inválidas degradan a resultado vacío en vez
  de propagar una excepción. (+3 tests de aprendizaje; suite 412.)

---

## [v2.5.0-complete] — 2026-07-15

Pipeline completado: delta_enriched integrado de punta a punta + rebuild_completo.py listo.

### Added

- **delta_enriched feature extraction** (`sentinel_omega/launcher.py`): `delta_cross_coupling`, `delta_geo_coupling`, `delta_schumann_coupling` ahora extraídas desde caché hacia vector de firma
- **Rebuild orchestration script** (`deploy/rebuild_completo.py`): pipeline de 8 pasos (parar → vaciar → migrar v6 → tuning → Fase 1+1b+2 → disciplina → VACUUM → reportes)
- **Complete end-to-end validation**: todas las features (alfa1, alfa2, beta1, beta2, delta, delta_cross) conectadas; reportes generan sin errores

### Fixed

- **Falsos ceros en features delta_cross** (`launcher.py`): si el fetch de
  delta_enriched falla, las features quedan AUSENTES (NaN, excluidas por
  similitud) en vez de escribir 0.0 falso — coherente con "cero datos sintéticos"

### Notes

- Fase 1b (multi-evento: sísmico + volcánico + solar + financiero) operativa
- Omega bot con ritmo cósmico integrado al entrenamiento
- Sistema 100% verificado de punta a punta; listo para producción

---

> **Historial anterior** (2026-07-11, 2026-07-05, 2026-07-04, honestidad total,
> cimática, correo, multi-evento, delta_enriched): conservado en el historial
> de commits de este archivo. Para el detalle de la sesión más reciente ver
> [`CHANGELOG_2026-08-19.md`](CHANGELOG_2026-08-19.md).

## [Unreleased] — 2026-09-15 (Persistencia y Resiliencia)

- **LOCF (Last Observation Carried Forward) Persistente**: Se migró el cache en memoria a la tabla 	bl_locf_cache de SQLite en data_pipeline.py y 
epository.py garantizando la continuidad de los precursores en caso de caída de las APIs de origen o reinicio del sistema.
- **Refetch Automático Diario**: Implementado check_and_refetch_stale_apis en mantenimiento.py para correr de manera automática los scripts de backfill (sismos_refetch_recent.py y clima_gapfill_2026.py) si detectan un lag mayor a 7 días.
- **Salud de APIs (Endpoint /api/health/apis)**: Dashboard enriquecido con una ruta para observar en tiempo real la latencia y el estado (*LIVE*, *LOCF_ACTIVE*, *STALE*) de todas las integraciones subyacentes.
- **Backfill Manual Ejecutado**: Recuperados 2,203 sismos de USGS correspondientes a los últimos 30 días para sincronizar TBL_HISTORICO_SISMICO con la operación en tiempo real.
