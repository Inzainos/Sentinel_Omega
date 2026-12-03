# 🗓️ Reporte mensual — Sentinel Omega
*Generado 2026-12-01 00:00 hora MX — ventana 31 días*

> **Lectura rápida:** el sistema estuvo **inquieto** · Fantasma medio **10.1** (LOW · calma) · Muro con **267 breach(es)** · asertividad viva **80%** con ganancia **1.16×** (aporta).

## Resumen
- Ciclos corridos: **7486**
- Fantasma medio del periodo: **10.1**
- Fantasma máximo: **19.9**
- Breaches del Muro: **267**
- Asertividad viva del periodo: **80%** (n=2744 resueltas)

## 🌤️ GOES X-ray — Sin fulguración significativa

> Flux máx 24 h: **6.8e-07 W/m²** a las 2026-12-01 05:00 (< clase C).

## 🛰️ Alfa-2 · Anomalías térmicas por precedente de zona

| Zona | Anomalías | Cobertura | Pases limpios / totales |
|---|---:|---:|---:|
| nodo039 | **1** | 0.85 | 26 / 72 |
| nodo040 | **1** | 0.80 | 9 / 46 |
| nodo010 | **1** | 0.93 | 39 / 90 |
| nodo041 | **12** | 0.89 | 28 / 57 |
| nodo042 | **12** | 0.84 | 25 / 76 |
| nodo011 | **12** | 0.89 | 33 / 87 |
| nodo043 | **23** | 0.86 | 29 / 70 |
| nodo044 | **23** | 0.30 | 0 / 0 |
| nodo012 | **23** | 0.88 | 31 / 77 |

## Cimática
- Patrones `general`: 104895 (frecuencia máx 147)
- Patrones `nodo`: 111071 (frecuencia máx 258)

| Patrón | Ámbito | Evento asociado | Frecuencia |
|---|---|---|---:|
| 5170604 | nodo 19 | SISMO_M4_obs | 258 |
| 5170630 | nodo 19 | SISMO_M4_obs | 200 |
| 5170624 | nodo 19 | SISMO_M4_obs | 198 |
| 5170460 | nodo 30 | SISMO_M5_low | 174 |
| 5170548 | nodo 30 | SISMO_M5_low | 156 |
| 5170381 | nodo 30 | SISMO_M5_low | 154 |
| 5170167 | general | SISMO_M3_obs | 147 |
| 5170168 | nodo 19 | SISMO_M3_obs | 147 |
| 5170920 | nodo 30 | SISMO_M4 | 138 |
| 5170314 | general | SISMO_M3_obs | 133 |

## ✅ Aciertos — Últimos 31 días

| Métrica | Valor |
|---------|-------|
| **Aciertos** | 2203 |
| **Fallos** | 44 |
| **Falsos positivos** | 497 |
| **Tasa de acierto** | 80.1% `▓▓▓▓▓▓▓▓▓▓░░` |
| **Total predicciones** | 2752 |

![Distribución de veredictos](graficas/aciertos_31d_pastel.png)

### 🤖 Desempeño por Bot

| Bot | Aciertos | Tasa | Confianza | Anticipación |
|-----|----------|------|-----------|---------------|
| omega | 336/343 | 98% `▓▓▓▓▓▓▓▓` | 0.40 | 0.1d |
| beta1 | 335/343 | 98% `▓▓▓▓▓▓▓▓` | 0.27 | 0.1d |
| beta2 | 312/343 | 91% `▓▓▓▓▓▓▓░` | 0.21 | 0.1d |
| padre | 312/343 | 91% `▓▓▓▓▓▓▓░` | 0.18 | 0.1d |
| alfa2 | 289/343 | 84% `▓▓▓▓▓▓▓░` | 0.24 | 0.1d |
| loki | 244/343 | 71% `▓▓▓▓▓▓░░` | 0.30 | 0.1d |
| alfa1 | 225/343 | 66% `▓▓▓▓▓░░░` | 0.44 | 0.1d |
| delta | 150/343 | 44% `▓▓▓░░░░░` | 0.42 | 0.1d |

![Desempeño por bot](graficas/aciertos_31d_barras.png)

![Fantasma medio diario](graficas/mensual_fantasma.png)
![Alertas por día](graficas/mensual_alertas.png)
![Breaches del Muro por día](graficas/mensual_breaches.png)

## 📻 Cobertura Schumann — días con dato vs NULL (D4)

Corte diario (`tbl_schumann_diario`): **38 días** registrados, **28 con dato** / **10 NULL**.
Último día con dato: **2026-12-01** (4.66 %, fuente `tomsk_wpc_corte_diario`) — 🟢 LIVE — el corte es de hoy.
Último corte registrado: **2026-12-01** (fuente `tomsk_wpc_corte_diario`, actividad 4.66 %).
`schumann_hz` en `TBL_PRECURSORES_COSMICOS`: **0 no-nulos de 3729** — la regla Schumann sigue deshabilitada (ítem 19) mientras no haya Hz calibrada.


## ℹ️ Cómo leer este reporte

- **Fantasma** — índice de *riesgo cósmico* (TITAN V32). **No es un sismo**: mide la
  tensión del sistema combinando campo magnético (Bz), viento solar, resonancia
  Schumann, presión y más. Escala del MOTOR (D1 2026-11-12, percentiles
  50/90/98): **LOW <11.5** (calma) · **MODERATE 11.5–28.6** (atención)
  · **HIGH 28.6–77.7** (avisar) · **CRITICAL ≥77.7** (protocolo).
- **Muro de los 4** — cuatro "paredes" de correlación (geofísica, atmosférica,
  oceánica y solar/geomagnética). Hay *breach* cuando **3 o más** se activan a la vez.
- **Asertividad viva** — de las predicciones ya verificadas contra la realidad (USGS),
  qué porcentaje resultó **ACIERTO**. El conteo impreso conserva la `ventana_h`
  almacenada en cada fila; no es todavía un filtro de **M>=6.0
  dentro de 24 h** ni una relabelización del histórico.
  Ese es el blanco objetivo para reportes nuevos. El umbral del muro no cambia.
  El Juez audita aparte (nunca predice).
- **Cimática** — patrones de telemetría que el sistema ve repetirse; si un patrón
  antecede a un evento real se etiqueta con su clase (SISMO_M4…M7, ERUPCION_VEI…).
  La frecuencia es cuántas veces se ha visto ese patrón.
- **Anticipación** — días de adelanto promedio entre la señal y el evento.
