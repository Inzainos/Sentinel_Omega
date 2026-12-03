# ESTUDIO H06 — Saturación de las opciones A/B/C (sutura enriquecido→voto)

**Fecha:** 2026-11-26 · **Orden:** Elán 13:55 ("el estudio mide las tres y busca cuál se satura") · **Despacho:** Coordinador 13:56.
**Método:** medición, solo lectura sobre el vivo. Nada en vivo, nada se construye, nada se entrena. Regla 0: cada número de un comando ejecutado o un archivo leído; lo no verificado va marcado explícitamente.
**Estado:** M1 COMPLETO (~14:03, verificado). **M2 CERRADO (~16:30, este reporte §2.9):** los 4 pendientes de §2.8 se midieron con el script duradero `h06-m2-measure_m2.py` (corrida 3, 16:11–16:14, boot #20) + la inversión exacta `h06-m2-invert_b.py` (16:21, boot #21). El túnel cayó 2 veces durante el cierre y la Kali reinició (#20→#21, 16:19:29–16:20:22); /tmp sobrevivió (en la Kali es disco, no tmpfs) y nada se perdió. Correcciones del cierre: la mediana del régimen (c) del parcial (0.5128) era el 5º valor ordenado; la correcta sobre sus 11 valores es **0.5134** (y 0.5129 con la fila 22:00 UTC). La hipótesis del parcial "pares sin flujo" en el régimen (b) era INCORRECTA: los pares sí fluían, con anomalía ≈ 0. **M3 CERRADO (~16:44, §4):** correlaciones + patrones sobre 6,033 ciclos (boot #22). **M4 — REPORTE FINAL AL VIGÍA (~16:47, §5):** veredicto medido — NINGUNA opción discrimina ciclos hoy. El Vigía dio PASA al M2 (revisión 83 l.); este reporte completo queda para su revisión final.

## §1 — M1: base leída + saturación definida por opción (~14:03)

**Base verificada (7 documentos, md5 congelados):** propuesta `1b979e13…`, auditoría `2110aa3e…`, correspondencia `6ee758ea…`, línea base `3b3848bc…`, análisis datos `9d08524c…`, re-medición H20 `fa7dc844…`, addendum `aee9a6e2…`. R-AUD-1..7 localizadas, aplicadas y re-verificadas PASA.

**Hallazgo: el clon está DESACTUALIZADO frente al vivo en el motor** (delta_engine vivo `9dcc998b`, composite `6205405c`, satellization `012290a6`, cross `eb9ae41c`, fetchers `78c0f610`, delta/agent `e6cd22a8` — solo 1 línea de comentario difiere del clon; padre/agent `ccdc38ae` IDÉNTICO). Las fórmulas de saturación se fundan en el código VIVO.

**Fórmulas del vivo:** H01 anomalía `min(1, |b − b_esperado| / b_esperado)`, cripto LOW → 0.60, bolsa MEDIUM → 0.30; H03 leapfrog rolling-b (ventana 3, paso 1, ≥4 valores; media 1ª mitad > 0.1 y 2ª < −0.1); H04 confianza `0.5·max(R²,0) + 0.3·min(anomalía,1) + 0.2·sig` (sig 1.0 si p<0.05 si no 0.5); H05 dirección (leapfrog o b ≤ −0.1 → `shadow_leapfrog`; b > 0.05 → `hub_dominates`; resto `balanced`); H02 b > 1.0 → `UNCLASSIFIED`; H20 cross renormaliza sobre componentes finitos (pesos 0.35 geo / 0.40 schumann / 0.25 sentiment); composite `0.40·media anomalía + 0.30·cross + 0.15·geo + 0.15·trends/100`, confianza = media de `conf_parts` (× factor completitud, por verificar en el llamador); delta/agent: `combined ≥ 0.6` → WATCH fuerte conf `min(0.5+combined×0.3, 0.8)`; `combined > 0.35` → WATCH moderado conf `0.4+combined×0.2`; si no NEUTRAL 0.3 (NO_SIGNAL 0.0 solo si no se midió nada); techo WATCH en `layer_runners.py:563` (`SIN_ALERTA = {"delta"}`); padre: ALERT exige ≥2 familias + ≥2 alertas + corroboración > 0.3; WATCH exige ≥2 familias + (≥1 alerta o ≥2 WATCHes) → conf `avg×0.8`; 1 sola alerta → WATCH reached=False conf 0.35; veto → NO_SIGNAL; si no NEUTRAL conf 0.2; `_aplicar_pesos`: peso < 0.6 + ALERT → degrada a WATCH; conf = `min(conf×peso, 0.95)`. FAMILY_MAP (padre/agent.py:47-55): alfa1/alfa2 `space_weather`, beta1/beta2 `schumann_cymatics`, delta `financial_sentiment` (SOLO), omega `cosmic_correlation`, loki `unified_field`.

**Saturación definida:** A (m = composite_score, conf′ = conf_regla × m): SAT-A1 fracción de ciclos |conf′ − conf| ≥ 0.05; SAT-A2 ciclos donde cambia la fuerza moderado↔fuerte = 0 por construcción; SAT-A3 ciclos donde la conf modulada cambia el consenso del Padre (solo con ≥2 familias). B (combined′ = combined + w·1[anomalía > τ]): SAT-B1 curva de tasa de disparo vs τ (τ* donde la tasa es 50%; saturación donde dispara ≈100% o ≈0%); SAT-B2 fracción de ciclos donde la 4ª fuente cruza 0.35/0.6. C (señal extra "delta_enriquecido", WATCH cuando composite_score > τ_C): (C-i) misma familia → 0 cambios de rama por construcción; (C-ii) familia nueva → SAT-C1 fracción de ciclos NEUTRAL→WATCH (nunca a ALERT); SAT-C2 curva vs τ_C.

**Estado vivo de referencia PRE-reboot:** combined 0.400 (FGI 11, VIX 28.29, spread 0.69) → WATCH moderado conf 0.48 cada ciclo; consenso NEUTRAL (1 familia); composite 0.5221; anomalía por par 0.91–1.00 en los 8 (b ≈ 0).

**DB:** `/home/deamon/Sentinel_Omega/sentinel_omega/data/SENTINEL_OMEGA_PRO.db` (2.45 GB; la ruta del despacho no existe). Conteos M1 (~14:00): TBL_CICLOS 7,058 · tbl_delta_cross 37 · psique 4,408 · tbl_trends_vivo 155 · DETECCIONES 504 · tbl_schumann_diario 33 · tbl_clima_espacial_raw 288,258. Conteos re-medidos ~15:23 (post-reboot, antes de la caída del túnel): TBL_CICLOS 7,074 · tbl_delta_cross 39 · psique 4,410 (el sistema siguió ciclando hasta el reboot; las filas históricas no cambian por el reboot).

## §2 — M2: mediciones (PARCIAL — túnel caído)

### 2.0 Re-verificación post-reboot #15 (MEDIDO, antes de la caída del túnel)

Boot #15 (`b5adc485…`, up 4 min a las 15:23). Último ciclo pre-reboot 15:17:26–27: composite=0.5136, cross=0.2355, combined=0.400 (vix 26.8, spread 0.69). Primer ciclo post-reboot 15:19:55–57: composite=0.5137, cross=0.2358, combined=0.400 (vix 26.8, spread 0.69); 15:21:05 Consensus: neutral (reached=False, conf=0.20, fantasma=7.77, precursors=1, muro=0/4). **Estado de referencia SIN CAMBIO por el reboot** (combined 0.400, composite 0.5136→0.5137, consenso NEUTRAL). La DB es solo lectura para este estudio: las filas históricas están intactas.

### 2.1 Serie del composite (MEDIDO — tbl_delta_cross, 39 filas horarias UTC, 2026-11-25 07:00 → 2026-11-26 21:00)

| Régimen | Horas | composite |
|---|---|---|
| (a) Fórmula vieja (pre-motor) | 2026-11-25 07:00 → 2026-11-26 00:00 (18 filas) | 0.0411–0.0414 |
| (b) Fórmula vieja, anomalía ≈ 0 | 2026-11-26 01:00–10:00 (10 filas: 0.031, 0.031, 0.031, 0.031, 0.0334, 0.035, 0.0347×4) | 0.0310–0.0350 |
| (c) Régimen actual, código nuevo | 2026-11-26 11:00–22:00 (12 filas) | 0.423, 0.423, 0.5229, 0.4846, 0.5125, 0.5135, 0.5128, 0.5135, 0.5134, 0.5136, 0.513, 0.5127 |

Régimen (c): n=12, mín 0.423, máx 0.5229, media 0.4966, mediana 0.5129. Sobre los 11 valores del parcial (11:00–21:00) la mediana correcta es **0.5134** (6º de 11 ordenados; el 0.5128 citado era el 5º — corrección del cierre). La fila 21:00 fue reescrita entre el parcial y el cierre (0.5137 → 0.513, last-write-wins por cubeta horaria). **Precisión del Vigía aplicada en M4 (verificada en el JSON `h06-m2-results.json`, `tbl_delta_cross.rows`): la fila 22:00 trae composite 0.5127, no 0.5128 — corregido en la tabla; media 0.4966 y mediana 0.5129 sin cambio.** Cross NULL hasta las 12:00; desde las 13:00 cross 0.2087–0.2608. Completitud 1.0 en 13:00 y 15:00–22:00; 0.75 en el resto. Nota de método: cada fila horaria es last-write-wins dentro de su cubeta (un ciclo posterior reescribe la fila).

**El salto de las 11:00 (MEDIDO, causa CERRADA — §2.9 ítem 4):** el composite pasa de 0.0347 (10:00) a 0.423 (11:00). **Causa: el despliegue del paquete motor+ONNX (GO de Elán 05:28 CST; launcher nuevo PID 138961 desde las 05:29:00).** Último ciclo con código viejo 05:25:17 CST (PID 600, composite 0.0347); primer ciclo con código nuevo 05:29:55 CST = 11:29:55 UTC (composite 0.423). La fila 11:00 UTC refleja ese primer ciclo (reescribió el 0.0347 del ciclo 11:25:17 UTC en la misma cubeta). Mecanismo exacto (H01): la fórmula vieja era `min(1, |b|/2)` — con b ≈ 0 da ≈ 0.004 (verificado en el clon, `delta_engine.py:96`); la fórmula nueva es `min(1, |b − b_esperado|/b_esperado)`, cripto 0.60 / bolsa 0.30 — con b ≈ 0 da 1.0. La verificación del despliegue del Vigía ya lo registra: "H01/H04 actúan por diseño". La hipótesis del parcial ("pares sin flujo" en (b)) queda REFUTADA: los pares fluían en (b) con snt_conf ≈ 0.34–0.35 y anomalía ≈ 0.00 ± 0.02 (inversión exacta, §2.6); lo que cambió a las 11:00 fue el CÓDIGO, no el flujo de datos. Los regímenes (a) y (b) NO son comparables con (c) para las curvas de disparo (fórmula distinta).

### 2.2 SAT-A1 — la modulación es material en el 100% de la muestra conjunta (MEDIDO, n=10 horas)

Muestra conjunta horaria 2026-11-26 12:00–21:00 UTC (psique ⋈ tbl_delta_cross): combined = 0.400 en las 10 horas (FGI 11.0, VIX 26.7–26.95, spread 0.693) → conf_regla = 0.48 (WATCH moderado). conf′ = 0.48 × composite:

| Hora UTC | composite | conf′ | \|conf′ − conf\| |
|---|---|---|---|
| 12:00 | 0.4497 | 0.216 | 0.264 |
| 13:00 | 0.5229 | 0.251 | 0.229 |
| 14:00 | 0.4846 | 0.233 | 0.247 |
| 15:00 | 0.5125 | 0.246 | 0.234 |
| 16:00 | 0.5135 | 0.246 | 0.234 |
| 17:00 | 0.5128 | 0.246 | 0.234 |
| 18:00 | 0.5135 | 0.246 | 0.234 |
| 19:00 | 0.5134 | 0.246 | 0.234 |
| 20:00 | 0.5136 | 0.247 | 0.233 |
| 21:00 | 0.5137 | 0.247 | 0.233 |

**SAT-A1 = 10/10 = 100%, media |Δ| = 0.238.** La opción A no es un ajuste fino: en el régimen actual el composite ~0.51 PARTE POR LA MITAD la confianza del WATCH (0.48 → ~0.25) en cada ciclo. Lectura (M1 lo anticipó): el composite en calma varía poco (0.42→0.52), así que la modulación es un escalado casi constante — saturación por NIVEL, no por discriminación: A movería la confianza siempre en la misma dirección y casi en la misma magnitud, sin distinguir ciclos.

**Serie por ciclo, 23 días (6,028 corridas conjuntas, §2.9): SAT-A1 = 100% (6,028/6,028 con |Δ| ≥ 0.05), media |Δ| = 0.4051, mín 0.2270, máx 0.7128.** Mayor que en la muestra horaria (0.238) porque la mayoría de los ciclos históricos tienen composite ~0.03–0.05 (código viejo) y conf′ ≈ conf × 0.04 ≈ 0.02. A escala completa: A cambia la confianza del WATCH en ≥ 0.23 en TODOS los ciclos.

### 2.3 SAT-A2 — 0 por construcción (MEDIDO en la muestra + código)

La fuerza (moderado/fuerte) depende SOLO de `combined` (umbrales 0.35/0.6, delta/agent.py:181/225); A no toca `combined` → **0 ciclos cambian de fuerza por la modulación, por construcción**. Dato: en la muestra conjunta de 10 horas `combined` fue constante 0.400 (ningún cruce de umbral observado). **Serie por ciclo, 23 días (6,028 corridas conjuntas, §2.9): `combined` cruza 0.35 en 3 transiciones y 0.6 en 4 transiciones — es pegajoso (regímenes largos), no parpadea.** Distribución: WATCH-moderado 55.4% de los ciclos, WATCH-fuerte 12.0%, resto por debajo de 0.35 (media 0.2695, mín 0.0, máx 0.8). Los cruces de fuerza que existen en la historia son de `combined`, no de A.

### 2.4 SAT-A3 — 0 en el régimen actual; 465 ciclos históricos pendientes de atribuir (MEDIDO parcial)

Consenso por ciclo, 23 días (6 logs, 5,986 líneas `Consensus:`, ventana 2026-11-03 02:34 → 2026-11-26 16:09): neutral 4,730 (79.0%), no_signal 791 (13.2%), **watch 465 (7.8%)**, alert 0. En el régimen actual (1 familia: solo Delta emite WATCH cada ciclo; el Padre exige ≥2 familias) la conf modulada NO puede cambiar el consenso: **SAT-A3 = 0 hoy**, verificado por las líneas de consenso post-reboot (neutral, conf 0.20) y por el 92.2% neutral/no_signal en 23 días. Además, por construcción, la RAMA no depende de los valores de confianza (padre/agent.py:297-309: la rama depende de conteos de familias/alertas/WATCHes; solo el valor de conf cambia vía `avg_conf×0.8`): **cambios de rama por A = 0 siempre**. **Atribución medida (§2.9 ítem 3): en los 464 ciclos con consenso WATCH alcanzado, Delta estaba en WATCH en 372 (80.2%).** Delta es el WATCH más frecuente del sistema, pero solo no basta para el consenso (se necesitan ≥2 familias): en 92 de los 464 ciclos el WATCH de consenso se alcanzó SIN Delta.

### 2.5 SAT-C1 / SAT-C2 — curva de disparo del composite (MEDIDO en la muestra horaria)

Sobre el régimen actual (n=11 horas, 11:00–21:00), tasa de disparo (composite > τ_C):

| τ_C | 0.30 | 0.35 | 0.40 | 0.45 | 0.50 | 0.55 | 0.60 |
|---|---|---|---|---|---|---|---|
| Tasa | 100% (11/11) | 100% (11/11) | 100% (11/11) | 81.8% (9/11) | 72.7% (8/11) | 0% | 0% |

**SAT-C2 = la tabla.** El composite actual vive entre 0.42 y 0.52: cualquier τ_C ≤ 0.40 dispara siempre (saturado por arriba), cualquier τ_C ≥ 0.55 no dispara nunca (saturado por abajo). La única zona discriminante es τ_C ∈ (0.40, 0.55), y es estrecha (0.42–0.52).

**SAT-C1 (variante C-ii, familia nueva):** en la muestra conjunta de 10 horas Delta está en WATCH en las 10 (combined 0.400 > 0.35) y el consenso es neutral → **SAT-C1(τ_C) = tasa de disparo de arriba sobre n=10: 100% (τ_C ≤ 0.40), 90% (0.45), 80% (0.50), 0% (≥ 0.55)**. Es decir: con τ_C ≤ 0.40 la señal extra convertiría NEUTRAL→WATCH en el 100% de los ciclos actuales — C-ii en su forma actual no discrimina, enciende el WATCH permanente. **SAT-C1 (variante C-i, misma familia) = 0 por construcción** (active_families no cambia; la señal extra solo subiría `avg_conf` cuando ≥2 familias ya están activas). **Serie por ciclo, 23 días (6,028 corridas, §2.9): la curva cambia radicalmente — τ_C ≤ 0.40 → 1.73% de los ciclos; 0.45 → 1.41%; 0.50 → 1.38%; ≥ 0.55 → 0%.** El 100% del régimen actual es un artefacto de 12 horas con código nuevo: en 23 días el composite vivió en ~0.03–0.05 (media 0.0644, mediana 0.0472, máx 0.527). Sobre los 3,339 ciclos donde Delta está en WATCH (55.4%), el composite supera τ_C en 3.11% (τ_C ≤ 0.40), 2.55% (0.45), 2.49% (0.50), 0% (≥ 0.55). La banda discriminante sigue siendo τ_C ∈ (0.40, 0.55), pero la tasa de disparo histórica es ~1.7%, no 100%: C-ii sería casi siempre silenciosa en la historia y siempre encendida en el régimen actual. Esa bimodalidad es el dato central para M3.

### 2.6 SAT-B1 / SAT-B2 — CERRADO por inversión exacta (§2.9 ítem 2)

**Método.** La serie de la anomalía media por ciclo NO está persistida (tbl_delta_cross no tiene columna de anomalía; el journal solo registra composite/cross/regime/completeness). Se recuperó por inversión EXACTA de la fórmula viva (`composite.py` vivo md5 `6205405c`, l. 292–337; el clon tiene los MISMOS pesos 0.40/0.30/0.15/0.15 y la misma estructura de `conf_parts` — lo que cambió el 26-nov 05:28 CST fue `delta_engine` H01/H04, no el composite):

- composite = 0.40·media_anom + 0.30·cross + 0.15·geo_stress + 0.15·(trends/100)
- geo_stress = 0.5·storm_active + min(kp_mean_7d/9, 0.3) + 0.2·schumann_anomaly; kp_mean_7d = media de kp_max DIARIO últimos 7 días (`tbl_clima_espacial_raw`, 288,260 filas horarias); schumann_anomaly = False siempre (Hz NULL desde el retiro 2026-10-09; `geo_schumann_deviation` NULL en las 40 filas).
- confidence = media(conf_parts) × (0.5 + 0.5·completeness); conf_parts = [snt_conf, cross (si > 0), 0.4 geo (storm/schumann 0 → 0.4), 0.6 trends (si presente)].
- snt_conf (H04, código nuevo) = 0.5·media(max(R²,0)) + 0.3·media_anom + 0.2·media(sig) = K + 0.3·anom, con K estable dentro de un régimen (mismos 8 pares, ventana deslizante lenta).

**Ancla.** Las horas con completitud 0.75 tienen trends AUSENTE (probado en la hora 14:00 UTC: con el 0.6 de trends la snt_conf saldría 0.642, en línea con las horas vecinas de completitud 1.0; con trends presente saldría fuera de serie). En esas horas la anomalía sale DIRECTA de la ecuación del composite y K = snt_conf − 0.3·anom. En las horas con completitud 1.0, anom = (snt_conf − K)/0.3 y trends se despeja. **Validación del método:** kp_max_3d calculado (media de kp_max diario, `tbl_clima_espacial_raw`) coincide con el `geo_kp_max_3d` persistido en 184/190 chequeos; los 6 desajustes son todos filas de `tbl_delta_cross_historico` a las 00:00–02:00 (alineación de frontera de día entre la serie `day_arr` del fetcher y mi agregación por día calendario). K_nuevo (3 horas ancla, régimen c): mediana **0.3399** (0.3399, 0.3392, 0.3545); K_viejo (28 horas): mediana 0.34835 (rango 0.3265–0.3802).

**Anomalía invertida por hora (tbl_delta_cross, 40 filas):**

| Horas | anomalía media | nota |
|---|---|---|
| 2026-11-25 07:00 → 2026-11-26 00:00 (18 filas, código viejo) | 0.0035–0.008 | directa; K 0.3265–0.3729 |
| 2026-11-26 01:00–10:00 (10 filas, código viejo) | −0.0177 a −0.0077 | valores NEGATIVOS = artefacto de la alineación de la ventana Kp (el geo estimado difiere ~0.05); la fórmula vieja no puede dar negativo. Se reporta como **0.00 ± 0.02** |
| 2026-11-26 11:00, 12:00, 14:00 (directa) | 0.9623, 0.9623, 0.9597 | código nuevo |
| 2026-11-26 13:00, 15:00–22:00 (vía K) | 0.9643, 1.009–1.022 | el rebase de 1.0 es ruido de K (±0.015 en K → ±0.05 en anom); la confianza también capa la anomalía en 1.0 (H04). Valor real: **0.96–1.00** |

**trends_stress NO se resolvió como estimación puntual:** los valores despejados son 13.89 (13:00), 1.24, 0.92, −1.01, −1.75, −2.06, −2.2, −3.27, −2.41 — los negativos son imposibles (trends ≥ 0) y confirman que el ruido de K domina el despeje (Δtrends ≈ −267·Δanom). Cota útil: trends_stress ∈ [0, ~14] en el régimen (c), aporta ≤ 0.02 al composite — despreciable para los veredictos de saturación.

**Historico 7 días (código viejo, 150 filas 2026-11-19 → 2026-11-25, completitud 0.75 en las 150 — trends ausente toda la semana por el bug `today N-d` 400, corregido por H20):** anomalía ∈ [−0.0086, 0.0201], media **0.0076**. Bajo el código viejo la anomalía fue ~0.008 durante 7 días: NUNCA disparó.

**SAT-B1 = curva degenerada por versión de código, no por mercado.** Anomalía (código nuevo, 12 horas): 0.96–1.00 en 12/12 → τ ≤ 0.9 dispara 100%; τ = 0.95 dispara 100% (dentro del ruido). **τ* (50%) NO es identificable desde la historia: la anomalía ha tomado exactamente dos valores — ~0.008 (código viejo, 7+ días) y ~0.96 (código nuevo, 12 horas) — separados por el despliegue de las 05:28 CST, no por el mercado.** Cualquier τ ∈ (0.02, 0.95) separa las dos versiones de código, no estados de mercado. La opción B, con el código actual, dispara siempre (saturación por arriba) para cualquier τ ≤ 0.9.

**SAT-B2 = el parámetro que discrimina es w, no τ.** `combined` = 0.400 en las 12 horas del régimen (c) (psique: FGI 11, VIX 26.8, spread 0.69). combined′ = 0.400 + w·1[anom > τ]: cruce de 0.35 ya es 100% SIN B (0.400 > 0.35); cruce de 0.6: w = 0.1 → 0%; **w ≥ 0.2 → 100% (WATCH-fuerte permanente, combined′ = 0.6)** para cualquier τ ≤ 0.9. Con w = 0.1, B no cambia nada; con w ≥ 0.2, B convierte cada ciclo en WATCH fuerte. No hay (τ, w) en el régimen actual que discrimine ciclos: la anomalía es constante ~0.96.

### 2.7 Distribución de señales y consenso, 18 días (MEDIDO — 6 logs)

Señales emitidas por ciclo (42,054 líneas `Signal:`, todos los bots mezclados; ventana 2026-11-03 02:34 → 2026-11-26 16:09): neutral @ 0.20 (15,549), neutral @ 0.30 (13,909), neutral @ 0.40 (5,981), watch @ 0.48 (2,612), watch @ 0.50 (1,112), no_signal @ 0.00 (980), watch @ 0.74 (723), watch @ 0.55 (682), watch @ 0.40 (474), watch @ 0.70 (23), neutral @ 0.23 (4), alert @ 0.70 (4), alert @ 0.80 (1). WATCH totales: 5,626 (13.4%); el `watch @ 0.48` es la firma de Delta (combined 0.400 → conf 0.48): 2,612 líneas = 46.4% de todos los WATCH. **Atribución por ciclo (unión Consensus ↔ DELTA diag más cercano): Delta estaba en WATCH en 372 de los 464 ciclos con consenso WATCH (80.2%).** 5 señales ALERT individuales (4 @ 0.70, 1 @ 0.80) sin que el consenso llegara nunca a ALERT. Consenso: neutral 79.0%, no_signal 13.2%, watch 7.8%, alert 0% (n=5,986). **El consenso NUNCA llegó a ALERT en 23 días.** (Corrección al parcial: eran 5,986 líneas de consenso y 42,054 de Signal, no 5,982/42,019 — el parcial se escribió con los logs de ~15:30; la ventana es 23 días, no 18.)

### 2.9 — CIERRE M2 (MEDIDO 2026-11-26 16:11–16:30, boots #20–#21)

**Corridas.** `measure_m2.py` corrida 3: 16:11–16:14, boot #20 (`ed611f51`), PID 284811, EXIT 0. `invert_b.py`: 16:21, boot #21 (`8aa3ba61`), EXIT 0. Corridas 1 y 2 fallaron (run1: `no such column: timestamp_blk` en `tbl_trends_vivo` — la tabla es DIARIA con columna `fecha`, 155 filas 2026-06-24 → 2026-11-25, serie wiki, NO es el trends_stress del composite; run2: `TypeError` en `json.dump` por claves tupla en `signal_values`). Ambas se corrigieron en el script duradero (md5 `2c800f63…` tras los dos parches; `invert_b.py` md5 `2f4cfafd…`). Resultados en `h06-m2-results.json` (13,132 B, md5 `1f66ce18…`) y `h06-m2-b-results.json` (92,882 B, md5 `bd062d6f…`); logs de corrida en `logs/estudio_h06_m2_run3_2026-11-26.log` y `logs/estudio_h06_m2_invert_b_2026-11-26.log`.

**Estado vivo de referencia al cierre.** Boot #20 terminó 16:19:29; **boot #21 `8aa3ba61` desde 16:20:22** (la Kali reinició durante el cierre; el túnel cayó 2 veces, backoff 60–90 s, /tmp sobrevivió). Launcher PID 607 (Cycle #1 16:20:30). Primer ciclo completo del boot #21: enriquecido 16:21:10 composite=0.5128, cross=0.234, EQUILIBRIUM, completitud 1.0; DELTA diag 16:21:12 combined=0.400, fear=0.400, vix=26.8, spread=0.69. DB: TBL_CICLOS 7,079, tbl_delta_cross 40 (fila nueva 22:00 UTC: composite 0.5128, cross 0.234). **Estado de referencia SIN CAMBIO respecto al boot #20** (composite 0.513, cross 0.237, combined 0.400, consenso neutral).

**Ítem 1 — serie conjunta por ciclo (6,028 corridas, 23 días, 2026-11-03 02:34 → 2026-11-26 16:09).** SAT-A1 = 100% (6,028/6,028), media |Δ| = 0.4051 (mín 0.2270, máx 0.7128). SAT-A2 = 0. SAT-A3 = 0 (rama; Delta en WATCH en 372/464 ciclos con consenso WATCH = 80.2%). SAT-C2: τ_C ≤ 0.40 → 1.73%; 0.45 → 1.41%; 0.50 → 1.38%; ≥ 0.55 → 0%. SAT-C1 (C-ii, sobre 3,339 ciclos Delta-WATCH): 3.11% (τ_C ≤ 0.40), 2.55% (0.45), 2.49% (0.50), 0% (≥ 0.55). Composite (6,028 ciclos): mín 0.0253, máx 0.527, media 0.0644, mediana 0.0472. Consenso (5,986 líneas): neutral 79.0%, no_signal 13.2%, watch 7.8%, alert 0%.

**Ítem 2 — inversión de la anomalía (SAT-B1/B2).** Ver §2.6 (cerrado): anomalía ~0.008 (código viejo, 7 días, 150 filas historico) → ~0.96–1.00 (código nuevo, 12 horas). SAT-B1: τ ≤ 0.9 dispara 100%; τ* NO identificable (bimodal por versión de código). SAT-B2: w ≥ 0.2 → WATCH-fuerte permanente (100%); w = 0.1 → 0%.

**Ítem 3 — cruces + atribución.** `combined` cruza 0.35 en 3 transiciones y 0.6 en 4 transiciones en 6,028 ciclos (pegajoso). Atribución: Delta en WATCH en 372/464 (80.2%) de los ciclos con consenso WATCH; `watch @ 0.48` (firma Delta) = 2,612 de 5,626 WATCHes (46.4%). 5 ALERTs individuales sin consenso ALERT.

**Ítem 4 — causa del salto 11:00.** Ver §2.1 (cerrada): despliegue motor+ONNX 05:28–05:29 CST, cambio de fórmula H01 (`min(1,|b|/2)` → `|b − b_esperado|/b_esperado`), primer ciclo nuevo 05:29:55 CST.

**M2 CERRADO.** Los 4 pendientes del M2 parcial están medidos. Nada queda PENDIENTE en M2. Siguiente: M3 (correlaciones + patrones), con los datos de este cierre como entrada.

## §3 — Lectura de cierre M2 (MEDIDO, 23 días + inversión exacta)

- **A satura por nivel, no por discriminación:** en el régimen actual modula la confianza ~−0.24 en el 100% de las horas (0.48 → ~0.25); en 23 días, media |Δ| = 0.4051 en el 100% de 6,028 ciclos. No distingue ciclos: es un escalado casi constante. Su efecto sobre el consenso hoy es 0 (1 familia), y por construcción nunca cambia la rama.
- **B satura por arriba con el código actual:** la anomalía es ~0.96–1.00 en las 12 horas del régimen nuevo (τ ≤ 0.9 dispara 100%) y fue ~0.008 durante 7 días con el código viejo. τ* no es calibrable desde la historia: la anomalía es bimodal por versión de código, no por mercado. En B2 el parámetro que discrimina es w (w ≥ 0.2 → WATCH-fuerte permanente; w = 0.1 → nada), no τ.
- **C-ii es bimodal en el tiempo:** dispara 100% en el régimen actual (12 horas) pero solo 1.73% en 23 días. Solo τ_C ∈ (0.40, 0.55) discrimina, y la tasa histórica en esa banda es ~1.4–1.7%. C-ii sería casi siempre silenciosa en la historia y siempre encendida hoy: cualquier decisión sobre τ_C que se tome solo con el régimen actual quedará mal calibrada cuando el composite vuelva a ~0.05.
- **C-i es 0 por construcción** (misma familia).
- **El consenso no llega a ALERT en 23 días** y solo llega a WATCH en el 7.8% de los ciclos: el sistema vive en NEUTRAL. Cualquier opción que dependa de ≥2 familias activas (A3, C-i) opera sobre un régimen que casi no ocurre. Delta es el WATCH más frecuente (80.2% de los consensos WATCH, 46.4% de las señales WATCH), pero solo no basta.
- **El salto de las 11:00 fue código, no mercado:** el despliegue motor+ONNX (H01) cambió la anomalía de ~0.004 a ~0.96 con los mismos pares (b ≈ 0). Las tres opciones se miden desde entonces sobre un composite ~0.51 que antes era ~0.03: M3 debe tratar el régimen actual como un régimen NUEVO de 12 horas, no como la continuación de la historia.

## §4 — M3: correlaciones + patrones (MEDIDO, 6,033 ciclos + panel diario 24 días)

### 4.1 Corridas y entrada

**Corrida.** `measure_m3.py` (21,991 B) en la Kali (`/tmp/h06-m2/`), salida en `/tmp/h06-m3/`, 16:32–16:37, boot #22 (`dfce4bab`), EXIT 0, stderr 0 B. Resultados: `m3_results.json` (26,573 B, md5 `74a2351f…`), `m3_cycles.json` (2,016,257 B, md5 `7425b846…`), `m3_stdout.log` (6,020 B). Durables en mi caja: `~/workspace/sentinel-omega/h06-m3-results.json`, `h06-m3-cycles.json`, `measure_m3.py`, `logs/estudio_h06_m3_run_2026-11-26.log`.

**Serie conjunta reconstruida (6 logs + DB).** 6,033 ciclos (M2: 6,028 + 5 ciclos del boot #22 hasta 16:30:06). Con consenso 6,028; con diag 6,033; con señales 6,028. Ventana 2026-11-03 02:34:49 → 2026-11-26 16:30:06. Logs: 6,033 runs, 6,029 diags, 5,989 cons, 42,083 líneas `Signal:`. Gap entre ciclos: mediana 300.0 s, media 337.8 s (n=6,032). Composite (6,033): mín 0.0253, máx 0.527, media 0.0648, mediana 0.0472 (M2: media 0.0644 — los 5 ciclos nuevos a ~0.51 la suben 0.0004).

**Calidad de datos (0.08%, no afecta veredictos).** 5 ciclos sin líneas Signal/Consensus, todos con combined 0.4 (Delta-WATCH): 2026-11-20 00:01:59 + 4 del régimen nuevo (26 nov 08:42:04, 08:57:55, 09:06:12, 15:36:36). 1 ciclo con etiqueta de consenso `watch` pero `reached=False` (2026-11-11 19:59:38, combined 0.0, conf 0.35) — por eso M2/M3 cuentan 464 WATCH con reached y 465 con etiqueta. Verificación independiente mía (rangos manuales sobre `m3_cycles.json`): Spearman comp↔comb −0.7200 y Pearson −0.2035 exactos; régimen viejo −0.7637/−0.5477 exactos; sens/FPR de umbrales exactos; conteos (dw 3,344; cons_watch 464 con reached; Nov 7–10 watch 0; media Nov 26 0.3251) exactos.

### 4.2 Correlaciones: el composite se mueve AL REVÉS que el miedo de Delta

| Par | Todos (n=6,033) | Régimen viejo (n=5,924) | Régimen nuevo (n=109) |
|---|---|---|---|
| composite ↔ combined, Pearson | −0.2035 (p_perm 0.0005) | −0.5477 (p_perm 0.0005) | nulo (combined constante) |
| composite ↔ combined, Spearman | **−0.7200** | **−0.7637** | nulo (combined constante) |
| composite ↔ consenso (ordinal), Pearson / Spearman | −0.0049 (p=0.691) / −0.2193 | −0.0116 (p=0.376) / −0.2263 | −0.0952 (p=0.514) / −0.0089 |
| composite ↔ Delta-WATCH, Pearson | −0.1972 (p_perm 0.0005) | −0.6277 (p_perm 0.0005) | nulo (Delta-WATCH constante) |
| combined ↔ consenso, Pearson | +0.2904 (p_perm 0.0005) | +0.2915 (p_perm 0.0005) | nulo (combined constante) |

p_perm = 0.0005 es el piso (2,000 permutaciones, seed 42): p < 0.0005 se reporta como 0.0005.

**Por qué Spearman ≫ Pearson: `combined` toma exactamente 3 valores** — 0.0 (2,689 ciclos, 44.6%), 0.4 (2,621, 43.4%), 0.8 (723, 12.0%). La relación es monótona en rangos, no lineal: cuando el composite sube, el combined baja (en rangos). El combined correlaciona con el consenso (+0.29) MÁS que el composite, y en positivo.

**Régimen nuevo: no hay varianza que correlacionar.** combined es CONSTANTE 0.4 en 109/109 ciclos; Delta está en WATCH permanente; las correlaciones comp↔comb y comp↔Delta-WATCH son nulas por varianza cero (no por falta de relación), y comp↔cons es −0.095 (p=0.514, NS).

**Lead/lag ±12 ciclos (~±1 h), composite vs combined: PLANO, sin pico.** Spearman −0.720 (lag −12) → −0.724 (lag +12); Pearson deriva −0.201 → −0.221 monótono (tendencia de régimen, no un lead). **El composite NI anticipa NI sigue al combined a escala de ciclo: la relación es de NIVEL/régimen, no temporal.** En el régimen nuevo el lead/lag es nulo entero (combined congelado).

### 4.3 Patrones: el composite NO separa; el segundo WATCH sí

**Delta-WATCH con consenso WATCH (372) vs sin consenso (2,972).** Composite: medianas 0.0413 vs 0.0400; IQR [0.0399, 0.0418] vs [0.0347, 0.0422]; rangos [0.0256, 0.0484] vs [0.0253, 0.527]. Mann-Whitney AUC 0.552, z=3.27, p=0.0011 — significativo por n grande, SIN poder discriminante (las distribuciones se solapan casi por completo). Precursores: media 2.38 vs 1.41. Fantasma: mediana 8.53 vs 8.25.

**Consenso WATCH (464) vs NEUTRAL (4,786).** Composite: medianas 0.0416 vs 0.0426 (casi idénticas); medias 0.0436 vs 0.0684 — **el NEUTRAL tiene composite MEDIO MÁS ALTO** (días de composite alto + régimen nuevo). Mann-Whitney AUC 0.406, z=−6.71, p=1.9e-11 — el composite es significativamente MÁS BAJO en los ciclos WATCH: **relación INVERTIDA**. Precursores separan mejor que el composite (media 2.14 vs 1.07, mediana 2.0 vs 1.0). Consenso WATCH: n_watch_other ≥ 1 en 100%, n_alert ≥ 1 en 0.86% (4 ciclos).

**Umbral del composite: NO EXISTE en la dirección útil.** Youden ≤ 0 en todos los τ probados (0.0 en τ ≥ 0.55; negativo en el resto):

| τ | sens (WATCH) | FPR (NEUTRAL) | Youden |
|---|---|---|---|
| 0.05 | 0.0259 | 0.2413 | −0.2155 |
| 0.10 | 0.0259 | 0.2413 | −0.2155 |
| 0.20–0.40 | 0.0000 | 0.0209 | −0.0209 |
| 0.45–0.50 | 0.0000 | 0.0169 | −0.0169 |
| ≥ 0.55 | 0.0000 | 0.0000 | 0.0000 |

El 2.6% de sensibilidad en τ=0.05 son exactamente 12 ciclos, TODOS del 3 nov, TODOS a composite exactamente 0.1219 (valor congelado de las primeras horas). **Después del 3 nov, CERO ciclos con consenso WATCH tienen composite ≥ 0.05 (0/452) frente a 1,155 ciclos NEUTRAL.** Composite ≥ 0.05 descarta consenso WATCH en muestra (después del 3 nov); composite < 0.05 solo eleva P(WATCH) de 8.8% a 11.1% (452/4,083) — no es un separador usable. (El script usa composite > τ estricto; ningún valor cae exactamente sobre los τ probados, así que > vs ≥ no cambia nada.)

**El separador real (atribución corregida, ver §4.4).** Con Delta en WATCH, consenso WATCH ⟺ exactamente 1 otro WATCH de otro bot: 372/372 ciclos (media de otros = 1.000 exacta); en dw sin consenso, otros = 0 en 2,966/2,972 (la única excepción aparente, 2026-11-13 22:33:43, tiene n_watch048=2 — doble conteo probable de la misma firma Delta en la ventana, no resoluble desde este archivo). Sin Delta (combined 0.0), el consenso WATCH ocurre con 1–3 otros WATCH (65/14/13 ciclos) y 506 ciclos NEUTRAL tienen ≥ 2 otros WATCH — **sin Delta, el conteo NO decide; deciden familia, pesos y fantasma**. La identidad del segundo votante habitual NO está en este archivo (las líneas `Signal:` no llevan nombre de bot; atribuir por orden de emisión dentro del ciclo es seguimiento para M4/Vigía).

### 4.4 Firma Delta — precisión a M2 §2.7

**El acuerdo 87.5% (5,275/6,028) se descompone EXACTO.** Discrepancias (753): 723 = Delta FUERTE (combined 0.8, firma `watch @ 0.74`, solo 2026-11-20 14:24 → 2026-11-23 08:13) + 30 moderados sin señal WATCH en ventana (2026-11-13 18:02 → 2026-11-26 04:30, n_watch=0 en los 30) + 5 ciclos sin líneas Signal (§4.1). `watch @ 0.48` jamás aparece sin Delta-WATCH (0 falsos positivos). **Delta tiene DOS firmas de WATCH (0.48 moderado / 0.74 fuerte); el chequeo solo buscaba 0.48.** Los 30 moderados sin señal + 5 sin líneas = 0.6% de brecha de atribución (ventana/temporización, no falla de Delta: el diag dice WATCH y la línea llega tarde o no llega).

**Delta-WATCH (dw = combined > 0.35): 3,344 ciclos** (M2: 3,339 + 5 del boot #22) = 0.4 en 2,621 + 0.8 en 723. Consenso WATCH por estado de Delta (reached): moderado 277, fuerte 95, apagado 92 (277+95+92=464).

**Caveat de método.** El `n_watch_other` del script mezcla los WATCH de otros bots con la señal fuerte de Delta (0.74 ≠ 0.48); los números de §4.3 usan la atribución corregida (Delta = 0.48, o combined 0.8). La ventana de atribución es [cons−180 s, cons]: en ciclos lentos las primeras señales caen fuera (n_sig mín 3 en los 5 ciclos fuerte sin watch); los conteos por ciclo son aproximados a ±1 señal y las excepciones de 1 ciclo no son resolubles desde este archivo.

### 4.5 P4 — eventos diarios + lags 0–7 d (modelo nulo por permutación)

**Panel: 24 días (3–26 nov).** Kp ≥ 5: 2 días (7–8 nov, kp_max 5.0). Pánico (VIX > 35 o FGI < 20): 13 días (14–26 nov; VIX 19.3→35.9, FGI 10–13) — **PERO la tabla psique solo cubre 14–26 nov (4,411 filas; 13 días con fila): 3–13 nov es SIN DATO, no "sin pánico" medido.** BTC p95 (|logret| ≥ 0.0344): 2 días (18 nov −3.44%, 20 nov −5.27%); retornos solo 15–26 nov (12 retornos; p95 0.0344; rango [−0.0527, +0.0230]). **SPY y trends_stress p95: NO MEDIBLES** (sin tabla ni columna en la DB; trends_stress no persistido en ninguna tabla — M2: `tbl_trends_vivo` es serie wiki diaria, no trends_stress).

**48 tests (3 eventos × 2 outcomes × 8 lags): p mínima 0.029, ninguna sobrevive a Bonferroni (0.05/48 = 0.00104).**

| Evento → outcome | Mejor lag | p_perm | Lectura |
|---|---|---|---|
| pánico → watch_rate | lag 0: diff +0.068 | 0.029 | Comparación entre periodos (psique ausente 3–13 nov): efecto de periodo, no vínculo |
| Kp ≥ 5 → watch_rate | lag 7: diff +0.170 | 0.034 | Mapea 7–8 nov → 14–15 nov, el inicio del periodo de pánico: confundido; n_ev=2 |
| BTC p95 → watch_rate | lag 3: diff +0.121 | 0.081 | n_ev=2, sin potencia |
| Kp ≥ 5 → mean_comp | lag 0–2: diff +0.05–0.06 | 0.079–0.115 | 2 días, sin significancia |
| pánico → mean_comp | todos los lags | > 0.44 | **El pánico NO mueve el composite** |
| BTC p95 → mean_comp | lag 6: diff +0.126 | 0.072 | Artefacto: el lag 6 alinea el evento del 20 nov con el composite del régimen nuevo del 26 nov |

**El dato diario más fuerte NO es un lag.** Los 4 días de composite alto del código viejo (7–10 nov, media 0.10–0.12) tienen watch_rate EXACTAMENTE 0 en 991 ciclos; el 26 nov (régimen nuevo, media 0.325) también 0. El 3 nov (media 0.109) tiene 12 WATCH, todos a composite exactamente 0.1219 en las primeras horas. **Composite alto ⟺ NEUTRAL, no WATCH.**

**P4 operativo: la cadena solar→pánico→composite→WATCH NO se sostiene en 23 días.** El pánico no mueve el composite; Kp ≥ 5 coincide con composite alto el mismo día en 2 días sin significancia; el composite no anticipa el consenso (lead/lag plano) y su relación con el consenso es invertida.

### 4.6 Veredicto operativo por opción (M2+M3)

- **A — satura por nivel y no discrimina.** M2: 100%, |Δ| media 0.4051. M3: AUC 0.55 (dw) y AUC 0.41 invertida (consenso); la relación composite↔consenso es inversa. A es implementable mecánicamente (voto y techo intactos) pero su efecto es un escalado casi constante (~−0.24 en el régimen actual) sobre una confianza que el composite no anticipa. **No calibrable contra el consenso: no hay umbral ni curva.** Su único valor sería amortiguar la confianza de Delta cuando el composite es alto — que es justo cuando el consenso está en NEUTRAL y el WATCH no propaga.
- **B — es un interruptor de régimen, no una modulación por ciclo.** M2: anomalía ~0.008 (código viejo) → ~0.96 (código nuevo); τ* no calibrable (bimodal por código). M3: en el régimen nuevo combined es constante 0.4 (109/109) y Delta está en WATCH permanente — B no tiene varianza que modular; combined′ = 0.4 + w·1[anom > τ] con anom ~0.96 constante. w=0.1 → nada; w ≥ 0.2 → WATCH-fuerte permanente. La anomalía (el insumo real de B) es constante dentro de cada régimen; M3 confirma la consecuencia (correlaciones B nulas en el régimen nuevo).
- **C — C-i es 0 por construcción; C-ii dispara AL REVÉS.** M2: C-ii 1.4–1.7% histórico, 100% en el régimen nuevo (τ_C ∈ (0.40, 0.55)). M3: ningún τ_C separa WATCH de NEUTRAL en la dirección útil — la relación es invertida. C-ii con τ_C en esa banda dispararía 100% hoy y ~1.4% en historia, pero disparar significa "consenso en NEUTRAL": aportaría un voto WATCH de una sola familia justo en los ciclos donde los demás bots NO miran — fabricar consenso WATCH desde una familia, contra la lógica ≥2 familias que el Padre aplica (el análisis dw muestra que el WATCH necesita Delta + 1 otro).
- **Qué necesita Datos antes de decidir.** (1) Recalibrar τ_C sobre una definición ESTABLE del composite — la historia de 23 días mezcla dos fórmulas (pre/post H01); no es una distribución sino dos. (2) Medir la relación composite↔consenso solo con el código nuevo cuando acumule días (109 ciclos = 12 h no bastan). (3) Resolver la persistencia de SPY y trends_stress si P4 se va a probar en serio. (4) El hueco psique 3–13 nov limita cualquier análisis de pánico a 14–26 nov. (5) Identificar el segundo votante habitual (qué bot acompaña a Delta en los 372) — por orden de emisión de las señales, porque las líneas no llevan nombre de bot.
- **Respuesta medida a la dirección de Elán (13:55).** Con M2+M3, **NINGUNA opción discrimina ciclos hoy: A satura por nivel, B es un interruptor de régimen, C-ii dispara al revés.** La sutura NO puede apoyarse en el composite como señal de voto sin recalibración previa con código estable y más historia del régimen nuevo. Lo que SÍ discrimina el consenso WATCH es el segundo WATCH de otro bot (372/372) — si se quiere una sutura con poder discriminante, hay que mirar ahí, no al composite.

### 4.7 Cierre M3

**Estado vivo al cierre (~16:44).** Boot #22 `dfce4bab` vigente (desde 16:29:06). Último ciclo 16:40:36: composite=0.486, cross=0.2133, completitud 0.75; DELTA diag 16:40:37 combined=0.400; consenso 16:41:40 neutral, conf 0.20, fantasma 8.15. DB: TBL_CICLOS 7,083 (+4 vs cierre M2), tbl_delta_cross 40. **Estado de referencia SIN CAMBIO sustancial** (composite ~0.49–0.51, cross ~0.21–0.23, combined 0.400, consenso neutral).

**M3 CERRADO.** Los 3 ítems del encargo están medidos (correlaciones, patrones, veredicto por opción + qué necesita Datos). Siguiente: M4 (reporte final al Vigía) — NO despachado; espera verificación de este cierre por Mole.

## §5 — REPORTE FINAL (M4, 2026-11-26 ~16:47) — respuesta medida a la dirección de Elán (13:55)

**Pregunta del despacho (Coordinador 13:56, dirección de Elán 13:55):** medir las opciones A, B y C y encontrar cuál se satura; la opción de despliegue sale de la medición. **Base:** M1 (definiciones + fórmulas del vivo), M2 (§2.9 + §3, 6,028 ciclos, 23 días, inversión exacta de la anomalía), M3 (§4, 6,033 ciclos + panel diario 24 días). **El Vigía dio PASA al M2** (revisión `REVISION_ESTUDIO_H06_M2_VIGIA_2026-11-26.md`, 83 l.: verificó reporte, JSONs, scripts, 6 md5s del motor vivo == inventario M1, causa del salto 11:00 por journal, mediana re-computada 0.5134/0.5129). Este reporte completo queda para su revisión final; la decisión A/B/C la pide el Coordinador a Elán.

### 5.1 Tabla de veredicto por opción (MEDIDO, M2+M3)

| Opción | ¿Satura? | ¿Discrimina ciclos? | ¿Calibrable? | Mecanismo medido |
|---|---|---|---|---|
| **A** (composite modula conf del WATCH, voto y techo intactos) | **SÍ, por nivel** — SAT-A1 = 100% (6,028/6,028), media \|Δ\| = 0.4051; en el régimen actual 0.48 → ~0.25 cada ciclo | **NO** — MW AUC 0.552 (dw) y **0.406 INVERTIDA** (consenso WATCH vs NEUTRAL, p=1.9e-11); no hay umbral (Youden ≤ 0 en todos los τ) | **NO** — no hay umbral ni curva contra el consenso; el composite no anticipa el consenso (lead/lag plano) | Escalado casi constante (~−0.24 hoy); efecto sobre el consenso hoy = 0 (1 familia); por construcción nunca cambia la rama (SAT-A2 = 0, SAT-A3 = 0) |
| **B** (enriquecido como 4ª fuente de fear_score, combined′ = combined + w·1[anom > τ]) | **SÍ, por arriba** — anomalía ~0.96–1.00 en el régimen nuevo: τ ≤ 0.9 dispara 100%; τ* NO identificable (bimodal por versión de código, ~0.008 viejo vs ~0.96 nuevo) | **NO** — en el régimen nuevo combined es CONSTANTE 0.4 (109/109); B no tiene varianza que modular; w=0.1 → nada, w ≥ 0.2 → WATCH-fuerte permanente (100%) | **NO hoy** — τ no calibra nada (la anomalía es constante dentro de cada régimen); el parámetro que discrimina es w, no τ, y w solo elige entre "nada" y "siempre" | Interruptor de régimen, no modulación por ciclo; el cruce 0.35 ya es 100% SIN B (0.400 > 0.35) |
| **C-i** (composite como señal del Padre, misma familia) | — | — | — | **0 por construcción** (active_families no cambia) |
| **C-ii** (composite como señal propia del Padre, familia nueva) | **SÍ, AL REVÉS** — dispara 100% en el régimen actual (τ_C ≤ 0.40) y ~1.4–1.7% en 23 días (τ_C ≤ 0.40 → 1.73%; 0.45 → 1.41%; 0.50 → 1.38%; ≥ 0.55 → 0%) | **NO, en la dirección contraria** — ningún τ_C separa WATCH de NEUTRAL en la dirección útil; la relación composite↔consenso es invertida (AUC 0.406) | **NO con esta historia** — la historia de 23 días mezcla dos fórmulas (pre/post H01); no es una distribución sino dos | Disparar hoy significa "consenso en NEUTRAL": aportaría un voto WATCH de una sola familia justo en los ciclos donde los demás bots NO miran — fabricar consenso WATCH desde una familia, contra la lógica ≥2 familias del Padre (el WATCH necesita Delta + 1 otro, §5.4) |

### 5.2 Veredicto: NINGUNA opción discrimina ciclos hoy

Con M2+M3, **ninguna de las tres opciones discrimina ciclos: A satura por nivel, B es un interruptor de régimen, C-ii dispara al revés.** La sutura NO puede apoyarse en el composite como señal de voto sin recalibración previa con código estable y más historia del régimen nuevo. Evidencia condensada (toda medida, ver §§2–4):

- **El composite y el miedo de Delta se mueven al revés:** comp↔comb Spearman −0.7200 (Pearson −0.2035); en el régimen viejo −0.7637/−0.5477. `combined` toma exactamente 3 valores (0.0: 2,689; 0.4: 2,621; 0.8: 723). El composite NI anticipa NI sigue al combined (lead/lag ±12 ciclos plano, −0.720 → −0.724): la relación es de NIVEL/régimen, no temporal.
- **El composite alto ⟺ NEUTRAL, no WATCH:** consenso WATCH vs NEUTRAL, composite medio 0.0436 vs 0.0684 (MW AUC 0.406, p=1.9e-11). Después del 3 nov, CERO ciclos con consenso WATCH tienen composite ≥ 0.05 (0/452) frente a 1,155 neutrales. Los 4 días de composite alto del código viejo (7–10 nov) tienen watch_rate EXACTAMENTE 0 en 991 ciclos; el 26 nov (régimen nuevo) también 0.
- **El sistema vive en NEUTRAL:** consenso neutral 79.0%, no_signal 13.2%, watch 7.8%, alert 0% (5,986 líneas, 23 días); el consenso NUNCA llegó a ALERT en 23 días. Delta es el WATCH más frecuente (80.2% de los consensos WATCH, 46.4% de las señales WATCH) pero solo no basta: en 92 de los 464 ciclos el WATCH de consenso se alcanzó SIN Delta.
- **La cadena solar→pánico→composite→WATCH NO se sostiene (P4, 48 tests, Bonferroni 0.00104, p mínima 0.029, ninguna sobrevive):** el pánico NO mueve el composite (todos los lags p>0.44); Kp ≥ 5 coincide con composite alto el mismo día en 2 días sin significancia; SPY y trends_stress p95 NO MEDIBLES; psique solo cubre 14–26 nov (3–13 nov SIN DATO).
- **El salto de las 11:00 fue código, no mercado:** despliegue motor+ONNX 05:28–05:29 CST, cambio H01 (`min(1,|b|/2)` → `|b − b_esperado|/b_esperado`); último ciclo viejo 05:25:17 CST composite 0.0347, primer ciclo nuevo 05:29:55 CST composite 0.423. La hipótesis del parcial "pares sin flujo" queda REFUTADA (los pares fluían con anomalía ≈ 0.00 ± 0.02). El régimen actual es un régimen NUEVO de 12 horas (composite ~0.51 vs ~0.03 antes), no la continuación de la historia.

### 5.3 Qué necesita Datos antes de decidir (para la cadena de fixes)

1. **Recalibrar τ_C sobre una definición ESTABLE del composite** — la historia de 23 días mezcla dos fórmulas (pre/post H01); no es una distribución sino dos. Cualquier τ_C calibrado solo con el régimen actual quedará mal cuando el composite vuelva a ~0.05.
2. **Medir la relación composite↔consenso solo con el código nuevo cuando acumule días** (109 ciclos = 12 h no bastan; el régimen nuevo tiene que acumular historia antes de calibrar nada).
3. **Resolver la persistencia de SPY y trends_stress** si P4 se va a probar en serio (hoy no hay tabla ni columna en la DB; trends_stress no está persistido en ninguna tabla; `tbl_trends_vivo` es serie wiki diaria, no trends_stress).
4. **El hueco psique 3–13 nov** limita cualquier análisis de pánico a 14–26 nov.
5. **Identificar el segundo votante habitual** (qué bot acompaña a Delta en los 372) — por orden de emisión de las señales, porque las líneas `Signal:` no llevan nombre de bot (ver §5.4).

### 5.4 El separador real: el segundo WATCH (372/372) — seguimiento abierto

**Con Delta en WATCH, consenso WATCH ⟺ exactamente 1 otro WATCH de otro bot: 372/372 ciclos (media de otros = 1.000 exacta).** En dw sin consenso, otros = 0 en 2,966/2,972. Sin Delta (combined 0.0), el consenso WATCH ocurre con 1–3 otros WATCH (65/14/13 ciclos) y 506 ciclos NEUTRAL tienen ≥ 2 otros WATCH — sin Delta, el conteo NO decide; deciden familia, pesos y fantasma. **Si se quiere una sutura con poder discriminante, hay que mirar ahí, no al composite:** lo que SÍ discrimina el consenso WATCH es el segundo WATCH de otro bot. Seguimiento abierto (para el Vigía / Datos): (a) identificar el segundo votante habitual por orden de emisión de las señales dentro del ciclo (las líneas `Signal:` no llevan nombre de bot); (b) la ventana de atribución es [cons−180 s, cons] — en ciclos lentos las primeras señales caen fuera (n_sig mín 3); los conteos por ciclo son aproximados a ±1 señal; (c) la única excepción aparente de 1 ciclo (2026-11-13 22:33:43, n_watch048=2) es doble conteo probable de la misma firma Delta en la ventana, no resoluble desde este archivo; (d) Delta tiene DOS firmas de WATCH (0.48 moderado / 0.74 fuerte, solo 20–23 nov) — el chequeo de M2 solo buscaba 0.48; el acuerdo 87.5% (5,275/6,028) se descompone exacto: 723 fuerte + 30 moderados sin señal en ventana + 5 ciclos sin líneas Signal.

### 5.5 Caveats (no afectan los veredictos)

- 5 ciclos sin líneas Signal/Consensus (0.08%): 2026-11-20 00:01:59 + 4 del régimen nuevo (26 nov 08:42:04, 08:57:55, 09:06:12, 15:36:36), todos con combined 0.4 (Delta-WATCH).
- 1 ciclo con etiqueta de consenso `watch` pero `reached=False` (2026-11-11 19:59:38, combined 0.0, conf 0.35) — por eso M2/M3 cuentan 464 WATCH con reached y 465 con etiqueta.
- p_perm = 0.0005 es el piso (2,000 permutaciones, seed 42): p < 0.0005 se reporta como 0.0005.
- La anomalía del régimen (b) se reporta como 0.00 ± 0.02 (los valores invertidos salen negativos por la alineación de la ventana Kp; la fórmula vieja no puede dar negativo).
- trends_stress NO se resolvió como estimación puntual (valores despejados negativos por ruido de K; cota [0, ~14], aporta ≤ 0.02 al composite — despreciable para los veredictos).
- M3 debe tratar el régimen actual como un régimen NUEVO de 12 horas, no como continuación de la historia (ver §5.2).

### 5.6 Precisión del Vigía aplicada en M4 (0.0001, verificada)

La tabla §2.1 listaba 0.5128 para la fila 22:00 UTC; el JSON trae **0.5127** (verificado por mí en `h06-m2-results.json`, `tbl_delta_cross.rows`: `['2026-11-26 22:00:00', 0.2346, 0.5127, …]`). Corregido en la tabla §2.1. La fila se reescribe cada ciclo (last-write-wins por cubeta horaria); **media 0.4966 y mediana 0.5129 (12 valores) y 0.5134 (11 valores del parcial, con 21:00 = 0.5137 antes de su reescritura) sin cambio.**

### 5.7 Estado vivo al cierre M4 (~16:47, verificado por mí)

Boot #22 `dfce4bab` vigente (desde 16:29:06, launcher PID 688, NRestarts 0, :8787 200). Último ciclo 16:45:33: composite=0.486, cross=0.2136, regime=EQUILIBRIUM, completitud 0.75; consenso 16:41:40 neutral, conf 0.20, fantasma 8.15. DB: TBL_CICLOS 7,083, tbl_delta_cross 40 (última fila composite 0.486, cross 0.2135). **Estado de referencia SIN CAMBIO sustancial** (composite ~0.49–0.51, cross ~0.21–0.23, combined 0.400, consenso neutral). Clon limpio al cierre (HEAD `0e2ca87`, `git status` vacío). Nada en vivo, nada construido, nada entrenado.

### 5.8 Entrega

**M4 COMPLETO. Estudio H06 CERRADO para revisión del Vigía.** Entregables: este reporte (M1 §1, M2 §§2–3, M3 §4, M4 §5) + bitácoras `logs/estudio_h06_m2_cierre_2026-11-26.log`, `logs/estudio_h06_m3_2026-11-26.log`, `logs/estudio_h06_m4_2026-11-26.log` + logs de corrida + durables `h06-m2-measure_m2.py` (2c800f63…), `h06-m2-invert_b.py` (2f4cfafd…), `measure_m3.py` (21,991 B), `h06-m2-results.json` (1f66ce18…), `h06-m2-b-results.json` (bd062d6f…), `h06-m3-results.json` (74a2351f…), `h06-m3-cycles.json` (7425b846…). Lo que sigue: revisión del Vigía sobre este reporte completo → el Coordinador pide la decisión A/B/C a Elán → Programación construye → Vigía verifica en vivo → Datos re-mide.
