# Workspaces

Repositorio base para **todos los proyectos** del workspace.  
Actualmente contiene como proyecto principal **Sentinel Omega** y su operación
completa (código, despliegue, reportes y automatizaciones).

## Pivote estratégico (2026-10-11)

El proyecto pasa de "predecir sismos vía Schumann" a **"detectar y
caracterizar anomalías naturales en cuatro dominios: espacio, tierra,
atmósfera y financiero"**. La hipótesis central (Schumann → sismo) fue medida
y cerrada en negativo en DOS estaciones independientes; la plataforma
multi-dominio ya existe y funciona. Ver `sentinel_omega/README.md` para el
detalle.

## Estado medido 2026-10-11 (Pivote estratégico)

- **NO predice sismos M4.5+ vía Schumann**: hipótesis cerrada en negativo en Granada (2013-2017) y Eskdalemuir (2025).
- **NO tiene modelos ONNX aprobados**: compuerta de habilidad negó a los 7 (AUC ~0.5 vs nulo-por-nodo 0.899).
- **NO mide frecuencia Schumann en vivo**: retirada 2026-10-09; solo ACTIVIDAD (intensidad WPC Tomsk).
- **Arquitectura**: 8 bots votantes (alfa1, alfa2, beta1, beta2, delta, omega, loki, padre) + Juez. **jupiter RETIRADO 2026-10-18**.
- **Firmas** (medido 2026-12-22): 48.112 consolidadas, 12.860 exigibles (27 %) — lift relativo ≥2.0 + suelo aciertos.
- **Familias**: space_weather (alfa1/alfa2), schumann_cymatics (beta1/beta2), financial_sentiment (delta). Consenso: ≥2 familias + ≥2 alertas + corroboración schumann_cymatics > 0.3. (3 familias SNT en el cómputo; omega/loki son 2 familias de referencia — `cosmic_correlation` y `unified_field` — fuera del conteo familiar pero con efecto en techo y confianza; B-13.)

## Estado 2026-12-13 — cadena Delta, fix H-FETCH D1–D6 y vigilancia cumplida

- **Paquetes Delta 1–6 cerrados en cadena el 2026-12-09** (Programación →
  Vigía → Datos → Auditor → Capitán): H07/H08 resync del clon PASA;
  H01/H04/H05 ya corregidos en vivo, verificados; H20 diagnosticado (fix vivo
  desde el 2026-11-26); H11 marcado del hueco de psique **desplegado el 2026-12-14**
  (GO del Capitán); H12 trial **NO-GO /
  GO CONDICIONAL** con 9 condiciones (la decisión sobre el historial es del
  Capitán); H17/H18 PASA; **H18 aplicado el 2026-12-14** (`archive/2026-12-09-snt_delta/`).
- **Delta sigue apagado por compuerta**: vector 18 vivo, sin modelo en el
  vivo, última medición 2026-12-08 **AUC 0.4630, ganancia −0.3807** (cuarta
  consecutiva que niega; compuerta AUC ≥ 0.55 y ganancia ≥ 0.02). El fósil
  archivado no se restaura; nada se reenciende por decreto ni con
  `--sin-compuerta`. Delta: 954 firmas, 0 exigibles (2026-12-10).
- **Ingesta sísmica recuperada el 2026-12-10** (~16:49 CST): estaba parada
  desde el 2026-12-05 porque el puente de memoria solo corría en el barrido
  diario y su timer estaba deshabilitado. Timer
  `sentinel-omega-mantenimiento.timer` habilitado, 00:45 diario. Fuente:
  222,773 filas, MAX 2026-12-12 12:38 UTC (medido 2026-12-14 00:24 CST); el
  barrido del 2026-12-14 00:45 CST debe avanzarla tras el reinicio.
- **Fix H-FETCH D1–D6 desplegado el 2026-12-11 10:13 CST** (firmado por el
  Vigía): dato faltante = NULL en la cadena Delta, nunca default benigno;
  `volatilidad_24h` sin `DEFAULT 0.0` en la DB viva. Incluye el hallazgo
  grave D-FIX-AUD-1 corregido en cadena (el artefacto de migración original
  recreaba la tabla con 3 columnas; la viva tiene 8 — **no usar el artefacto
  anterior**). Despliegue con cero pérdida de datos (conteos antes/después
  idénticos, integrity ok).
- **Vigilancia de 24 h cumplida y firmada el 2026-12-13**: 0 filas nuevas con
  la firma fixture (VIX 18.0 / FGI 50.0 / spread 0.8 / dominancia 0.54) en la
  ventana, incluida la ventana ciega por la caída de la máquina
  (2026-12-12 ~07:04 → 2026-12-13 08:24 CST).
- **Reinicios del servicio el 2026-12-13 (10:29 y 10:37 CST): por diseño**
  (guarda `CYCLE TIMEOUT` 420 s del launcher ante red degradada), sin pérdida
  de escritura. La máquina reinició de nuevo el 2026-12-13 23:45 CST y el
  servicio arrancó al boot.
- **Estado medido 2026-12-14 00:24 CST**: servicio active/running (MainPID
  651), psique 4,719 filas, firma 0, timer de mantenimiento activo (próximo
  barrido 00:45 CST). Decisiones abiertas del Capitán: trial H12, P1
  (sutura Delta), despliegue H11. Detalle y números en `CHANGELOG.md`
  (entrada 2026-12-13).

## Estado 2026-12-02 — integridad de datos e instrumentos

- Schumann separa WPC Tomsk de `resonanceone_index`, guarda timestamp/atraso y
  limita el enriquecimiento de eventos a lecturas de 24 h. 487 eventos sin
  lecturas reales y una fila 2025 escrita con fuente viva están en cuarentena;
  655 eventos y 39 cortes se conservan íntegros (`integrity_check=ok`).
- Los backfills Schumann rechazan fechas pasadas con fuente viva. **2026-10-28
  quedó recuperado como 2.08 WPC** desde el espectrograma público 00:00 UTC,
  con hashes de JSON/PNG, URL y timestamp; frecuencia `NULL`. Las demás fechas
  faltantes permanecen `NULL` salvo evidencia equivalente.
- `scripts/e2e_sandbox.py` ejecuta la certificación reproducible en copia;
  `scripts/apply_schumann_archive.py` aplica archivos solo sobre huecos.
  NASA conserva conflictos de duplicados en `tbl_desgasificacion_conflictos`.
- GOES solo usa 0.1–0.8 nm para clases M/X; Wikipedia ya no se mezcla con
  Google Trends; OWM ya no fabrica kilotones NASA/erupciones.
- Delta conserva su ONNX fósil archivado: vector 18, `enabled=false`, `path=null`
  y compuerta negada. No se genera un modelo de relleno.
- E2E real en copia desechable validado en los cuatro dominios + NASA + Juez +
  snapshots Concilio: ciclo 29449, ocho bots registrados, Telegram bloqueado.
- Detalle de scripts y contratos en `sentinel_omega/README.md`; cambios y
  verificación en `CHANGELOG.md`.

## Estado 2026-11-13 (medido en vivo)

- **Rama viva:** `local/drift-2026-11-12`, HEAD `1a48fe3`. Launcher
  `sentinel-omega.service` activo desde 22:33:01 CST, MainPID 2807593.
- **Muro:** 4 frentes (geofísico, atmosférico, oceánico, solar/geomagnético),
  breach ≥3. El muro financiero se retiró el 2026-11-12 (medido muerto);
  el dominio financiero sigue vivo como contexto delta (techo WATCH).
- **Delta financiero:** `_persist_delta` escribe `tbl_psique_financiera`
  cada ciclo desde el bloque 2026-11-14 04:00 UTC (F-DELTA-1 + H-DBA1);
  el reloj de 30 días de F-DELTA-2 (recalibración de umbrales por percentil)
  corre hacia ~14 dic 2026.
- **Despliegues del día:** ver `CHANGELOG.md` → [Unreleased] 2026-11-13,
  "Despliegues en vivo 2026-11-13".

## Estado reciente (2026-10-08) — el modelo nulo

El sistema **mide ahora contra su comparador**, y lo que sale no es cómodo pero
es lo primero que no está inflado. La idea única: un número medido solo sobre
eventos no mide nada, porque la calma es el ~97 % del tiempo.

| Capa | Número viejo | Su nulo | Medido |
|---|---|---|---|
| Juez | asertividad 35,3 % | callarse siempre: **97,1 %** | ganancia **1,17×** |
| Firmas | 23.248 consolidadas | ventanas de calma | **982 exigibles** (4,2 %) |
| Lag | 978 «anticipan» | calma **del mismo nodo** | **315** (32 %) |
| ONNX | AUC contra 0,5 | tasa base **por nodo** (0,899) | **0 de 7 aprueban** |

Tres consecuencias que conviene saber antes de leer cualquier cifra del sistema:

- **`consolidada` no es `exigible`.** La promoción va por recurrencia; que una
  firma discrimine eventos frente a calma es un hecho **medido** aparte.
- **El lag de una firma puede anticipar o solo persistir.** Dos de cada tres dan
  su número también en ventanas de calma del mismo nodo.
- **Un `.onnx` en disco no es un modelo que acierte.** La compuerta de habilidad
  niega a los siete; `beta1`, con AUC 0,800, porque la tasa base del nodo sola
  da 0,899: el modelo dice *qué* nodo, no *cuándo*.

**Operación: todo con `systemctl --user`**, sin `sudo`. Tableros —
**8128** Dash/Plotly **principal** (login, 17 pestañas; escucha en `0.0.0.0`
para acceso remoto, credenciales por entorno), **8787** su API. Legacy activos:
**5173** React/Vite y **8510** Streamlit (acceso remoto desde Safari/iPad).

Detalle reproducible en [`estado/BITACORA_2026-10-08.md`](estado/BITACORA_2026-10-08.md)
y el resumen en [`CHANGELOG.md`](CHANGELOG.md).

## Estado anterior (2026-09-03)

Sesión de cableado para llevar el pipeline a operación completa:

| Área | Qué quedó |
|------|-----------|
| **Schema v11** | `tbl_locf_cache`, `tbl_eventos_catalogo`, DDL self-expanding (`schema_parts/`) |
| **LOCF** | Último valor real en DB si falla la API (cero sintéticos) |
| **ONNX** | Modelos + mixin para alfa1/2, beta1/2, delta, omega; train desde DB + Juez |
| **Juez 2h** | Ritmo cada 2 h; castigo/refuerzo a **todos** los bots (`juez_cycle_register`) |
| **Launcher** | `launcher.py` (1.902 l.); `ventana_h` adaptativa (no 72 h fijas) |
| **Omega** | Dual-ask + puerta de referencia por asertividad |
| **Telegram** | Centinela V2 con gate 30 min y credenciales solo por env |
| **Volcado 24h** | Telemetría viva → histórico en cascada |
| **Dashboard** | Pestañas Alfas / Betas / Omega / Padre / Juez / Eventos / **Agente** (consenso) |
| **Mensajeria** | **AlertService** unificado (Telegram/Correo/Log) + **ReportEngine** versionado |
| **Agente** | consensus-expert-agent umbral 85/100, contexto inyectado, modo --audit |

Detalle en [`CHANGELOG.md`](CHANGELOG.md) → **[Unreleased] — 2026-08-19**.

## Reglas operativas (AGENTS.md)

Este repositorio usa las reglas de `AGENTS.md` como guía central para agentes y
colaboradores. Puntos clave:

- Secretos solo por variables de entorno (nunca hardcodeados).
- Cero datos sintéticos: faltantes como `NULL` y datos derivados etiquetados.
- `sentinel_omega/data/` no se versiona y puede no existir en entornos limpios.
- Reportes versionados en `estado/historial/` (no sobrescribir historial).
- Migraciones de esquema solo forward-only.
- Antes de commitear cambios de código, los tests deben pasar.

## Recuperación histórica Schumann (dry-run)

`scripts/dry_run_importer.py` inspecciona archivos JSON/CSV de actividad Schumann
sin red ni escrituras en BD. Exige SHA-256, URL pública de procedencia y timestamp
con zona horaria; conserva la escala original y etiqueta las filas como
`fuente="archive"`. El contrato y el comando están en `scripts/README.md`.
Esto no recupera todavía 2026-10-28: falta aportar su archivo histórico real.

## Estructura actual del repositorio

```text
workspaces/
├── AGENTS.md
├── CHANGELOG.md
├── LICENSE
├── README.md
├── .github/
│   └── workflows/
│       ├── bandit.yml
│       ├── codeql.yml
│       ├── copy-delta-to-snt.yml
│       └── roy-vigilante.yml
├── deploy/
│   ├── .env.example
│   ├── ATAJO_IOS.md
│   ├── DEPLOY.md
│   ├── generar_reporte.py
│   ├── install.sh
│   ├── run_windows.bat
│   └── sentinel-omega.service      (las demás units: sentinel_omega/deploy/)
├── estado/
│   ├── REPORTE.md
│   └── historial/
│       └── 2026/
├── sentinel_omega/
│   ├── CLAUDE.md
│   ├── README.md
│   ├── pyproject.toml
│   ├── requirements.txt
│   ├── launcher.py
│   ├── reboot.py
│   ├── shutdown.py
│   ├── orchestrator.py
│   ├── config/
│   ├── core/
│   ├── docs/
│   ├── infrastructure/
│   │   ├── messaging/       # AlertService + agent_bridge (unificado)
│   │   ├── pipeline/        # reporte_sentinel + ReportEngine
│   │   └── dashboard/       # app.py + agent_tab (pestana Agente)
│   ├── layers/
│   ├── models/
│   ├── notebooks/
│   └── tests/
└── sentinel_experto/   (repo git aparte, ignorado por este: despachador de Telegram)
```

## Qué contiene hoy

- Plataforma Sentinel Omega para detección de precursores de eventos naturales.
- Pipeline de adquisición/procesamiento, entrenamiento y consenso multiagente.
- **Entrenamiento multi-evento** (Fase 1b): sísmico + volcánico + solar + financiero.
- **delta_enriched**: acoplamiento geofísico-financiero (cross-correlation crypto/BTC).
- **Omega bot**: memoria del ritmo cósmico (luna, Schumann, correlaciones históricas).
- Scripts de despliegue local/servidor, dashboard y rebuild completo.
- Publicación y versionado de reportes operativos.
- Workflows de seguridad, análisis y ejecución automática en GitHub Actions.

## Rebuild Completo

Para reconstruir la base de datos con entrenamiento de punta a punta:

```bash
# En server con virtualenv activado:
nohup python deploy/rebuild_completo.py > estado/rebuild.log 2>&1 &
```

El script:
1. Para launcher activo
2. Vacía memoria aprendida (conserva backcast + fase viva del Juez)
3. Migración de esquema (v11, `migrate_v11.py`) + índices + vistas
4. Tuning (ANALYZE + PRAGMA optimize)
5. Entrenamiento: Fase 1 + 1b (multi-evento) + Fase 2 + lags + correlaciones
6. Disciplina de trasfondo + barrido diario
7. VACUUM + compactación
8. Genera reportes (REPORTE.md + REPORTE_EJECUTIVO.md)

Reporte final en `estado/REPORTE_REBUILD.md`.

## Observabilidad y Resiliencia (2026-09-15)
- Endpoint /api/health/apis en el Dashboard (monitor en vivo de fuentes vs LOCF vs Stale).
- Persistencia LOCF (Last Observation Carried Forward) directamente en BD.
- Recuperación automática de gaps delegada en el barrido diario (mantenimiento.py).
