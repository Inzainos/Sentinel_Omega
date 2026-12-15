# 🗓️ Reporte mensual — Sentinel Omega
*Generado 2026-12-08 04:06 hora MX — ventana 31 días*

> **Lectura rápida:** el sistema estuvo **inquieto** · Fantasma medio **10.1** (LOW · calma) · Muro con **86 breach(es)** · asertividad viva **78%** con ganancia **0.96×** (no supera al azar).

## Resumen
- Ciclos corridos: **7294**
- Fantasma medio del periodo: **10.1**
- Fantasma máximo: **16.6**
- Breaches del Muro: **86**
- Asertividad viva del periodo: **78%** (n=2776 resueltas)

## 🌤️ GOES X-ray — Fulguración solar (Alfa-2)

> Clase NOAA: **C** (flux máx 1.5e-06 W/m²) a las 2026-12-08 10:00.
> **M-class → WATCH**, **X-class → ALERT** (Alfa-2 vivo desde 2026-10-18).

## 🛰️ Alfa-2 · Anomalías térmicas por precedente de zona

| Zona | Anomalías | Cobertura | Pases limpios / totales |
|---|---:|---:|---:|
| nodo017 | **3** | 0.91 | 18 / 63 |
| nodo033 | **3** | 0.95 | 43 / 78 |
| nodo004 | **3** | 0.94 | 27 / 50 |
| nodo018 | **1** | 0.94 | 41 / 88 |
| nodo034 | **1** | 0.88 | 32 / 95 |
| nodo005 | **1** | 0.89 | 33 / 61 |

## Cimática
- Patrones `general`: 172024 (frecuencia máx 82)
- Patrones `nodo`: 179882 (frecuencia máx 164)

| Patrón | Ámbito | Evento asociado | Frecuencia |
|---|---|---|---:|
| 5874815 | nodo 62 | SISMO_M5_low | 164 |
| 5874789 | nodo 62 | SISMO_M5_low | 96 |
| 5874814 | general | SISMO_M5_low | 82 |
| 5874816 | nodo 40 | SISMO_M4 | 82 |
| 5874772 | nodo 62 | SISMO_M5_low | 80 |
| 5874761 | nodo 97 | SISMO_M5_low | 52 |
| 5874723 | nodo 28 | SISMO_M4 | 48 |
| 5874749 | nodo 97 | SISMO_M5_low | 48 |
| 5874788 | general | SISMO_M5_low | 48 |
| 5874833 | general | SISMO_M5_low | 47 |

## ✅ Aciertos — Últimos 31 días

| Métrica | Valor |
|---------|-------|
| **Aciertos** | 2158 |
| **Fallos** | 19 |
| **Falsos positivos** | 599 |
| **Tasa de acierto** | 77.5% `▓▓▓▓▓▓▓▓▓░░░` |
| **Total predicciones** | 2784 |

![Distribución de veredictos](graficas/aciertos_31d_pastel.png)

### 🤖 Desempeño por Bot

| Bot | Aciertos | Tasa | Confianza | Anticipación |
|-----|----------|------|-----------|---------------|
| beta1 | 344/347 | 99% `▓▓▓▓▓▓▓▓` | 0.27 | 0.1d |
| omega | 344/347 | 99% `▓▓▓▓▓▓▓▓` | 0.40 | 0.1d |
| beta2 | 327/347 | 94% `▓▓▓▓▓▓▓▓` | 0.21 | 0.1d |
| alfa1 | 302/347 | 87% `▓▓▓▓▓▓▓░` | 0.36 | 0.1d |
| padre | 263/347 | 76% `▓▓▓▓▓▓░░` | 0.19 | 0.1d |
| loki | 260/347 | 75% `▓▓▓▓▓▓░░` | 0.28 | 0.1d |
| alfa2 | 244/347 | 70% `▓▓▓▓▓▓░░` | 0.28 | 0.1d |
| delta | 74/347 | 21% `▓▓░░░░░░` | 0.46 | 0.1d |

![Desempeño por bot](graficas/aciertos_31d_barras.png)

![Fantasma medio diario](graficas/mensual_fantasma.png)
![Alertas por día](graficas/mensual_alertas.png)
![Breaches del Muro por día](graficas/mensual_breaches.png)

## 📻 Cobertura Schumann — días con dato vs NULL (D4)

Corte diario (`tbl_schumann_diario`): **45 días** registrados, **36 con dato** / **9 NULL**.
Último día con dato: **2026-12-08** (1.92 %, fuente `tomsk_wpc_corte_diario`) — 🟢 LIVE — el corte es de hoy.
Último corte registrado: **2026-12-08** (fuente `tomsk_wpc_corte_diario`, actividad 1.92 %).
`schumann_hz` en `TBL_PRECURSORES_COSMICOS`: **0 no-nulos de 4089** — la regla Schumann sigue deshabilitada (ítem 19) mientras no haya Hz calibrada.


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
