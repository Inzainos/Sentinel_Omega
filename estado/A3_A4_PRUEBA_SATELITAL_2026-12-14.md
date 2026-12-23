# A3 / A4 — prueba con datos reales (2026-12-14)

Mandato del Capitán (2026-12-14): «Hay que integrar las imágenes de A3. Si quieres,
pruébalo y después ya los integramos. Sí tiene que ser con datos reales. Lo de A4.
Sí hay que hacer lo de la recomendación.»

Referencia de diseño: Drive, «Documentación Maestra Sentinel Omega (Alfa2, Beta2,
Delta)»: Alfa-2/Beta-2 = telemetría Sentinel multiespectral, infrarroja y de
deformación cortical. Hoy Alfa-2 solo cuenta pases S1/S2 (metadatos de catálogo
vía EODAG) y FRP de Sentinel-3; no lee píxeles.

## A3 — InSAR real (COMET-LiCSAR, Sentinel-1)

Fuente: `gws-access.jasmin.ac.uk/public/nceo_geohazards/LiCSAR_products.public/`
(pública, sin llave). Frame `124D_04854_171313` (Campi Flegrei / Nápoles),
2.495 interferogramas 2015→2026-07-14. El árbol `LiCSAR_products/` (sin
`.public`) solo trae enlaces rotos: usar el espejo `.public`.

Método: `geo.unw.tif` (fase desenvuelta, rad) + `geo.cc.tif` (coherencia);
píxeles con coherencia < 0,3 → NULL. LOS mm = −fase·λ/4π, λ = 55,466 mm.
Mediana en Pozzuoli (Rione Terra, 40,8217 N 14,1213 E) menos mediana de un
anillo de referencia a 15–25 km. Scripts: `/tmp/a3_scripts/` (cadena y pares
anuales), lectura GeoTIFF con PIL (sin GDAL/rasterio en el venv).

### Resultado 1 — pares cortos (6–12 d): ruido, no señal
Cadena de 31 pares consecutivos 2026-01-02 → 2026-07-14: σ por par = 10,3 mm
(atmósfera), acumulado +40,9 mm con ruido esperado ±57 mm. **No significativo.**
Un par de 6 días no sirve como precursor: la troposfera domina.

### Resultado 2 — par anual: deformación real medida
| Par | Centro 0–0,6 km | 0,6–2 | 2–4 | 4–6 | 6–10 | 10–15 | 25–35 km |
|---|---|---|---|---|---|---|---|
| 2024-06-11 → 2025-06-06 | **+124,1** | +109,6 | +34,6 | +25,4 | +19,2 | +8,6 | −12,8 |

mm LOS, + = hacia el satélite. La campana radial centrada en Pozzuoli es la
firma del levantamiento de la caldera (≈ +160 mm vertical con incidencia ~39°;
mismo orden que el bradisismo reportado 2024–25). Los pares anuales 2023→2024
salen **sin coherencia** en el centro (0 píxeles): NULL, no se rellenan.

### Veredicto A3
- **InSAR real funciona** y mide deformación volcánica de forma creíble a
  escala de meses/año.
- **No es tiempo real:** el último interferograma LiCSAR es de 2026-07-14
  (5 meses de rezago). Como precursor de 72 h no sirve; como **estado lento**
  de deformación por nodo volcánico (rasgo de contexto, igual que
  `estado_nodo` de A2) sí.
- Tiempo real exigiría procesar Sentinel-1 propio (ASF HyP3 on-demand, requiere
  cuenta Earthdata) — decisión del Capitán.
- Propuesta de integración (pendiente de GO): tabla `tbl_deformacion_insar`
  (nodo, frame, par, LOS mm, n píxeles coherentes, fuente) con pares ≥ 300 d,
  solo para nodos volcánicos con frame LiCSAR; refresco semanal; sin entrar al
  vector de los bots hasta medir su skill.

## A4 — histórico de Alfa-2

### Rayos X GOES (hecho)
- `tbl_xray_vivo` existe desde 2026-09-17 y en banda larga solo desde
  2026-12-02 (antes guardaba 0,05–0,4 nm): toda firma de Alfa-2 anterior iba
  con `xray_*` en NULL.
- Nuevo `infrastructure/pipeline/xray_historico.py` → `tbl_xray_historico`:
  NOAA NCEI XRS L2 avg1m **científico**, GOES-08…19, 1995-01-03 → hoy, sin llave.
  Máx/media horarios de XRS-B; minutos malos fuera, saturados dentro (cota
  inferior) y contados; hora sin minuto válido = sin fila.
- Validación contra eventos conocidos: 2001-04-02 21h (X20), 2001-04-15 13h
  (X14,4 → 2,07e-3 = X14,4/0,7 exacto: el científico no lleva el factor 0,7
  de SWPC), 2015-05-05 22h (X2,7).
- `signature_engine._rasgos_xray`: el histórico científico manda hora por
  hora; el vivo solo cubre horas aún sin histórico. `rasgos_juez` y lectores
  de 24 h siguen con el vivo a propósito (reconstruyen lo que el modelo vio).
- Efecto en firmas: **solo en el próximo reentrenamiento** (ventana A2).

### Bug encontrado y corregido: hora parcial del xray vivo
`_persist_xray_trends` hacía `INSERT OR IGNORE` por hora: la hora en curso se
guardaba con los minutos del primer ciclo y nunca se completaba. Contra GOES
científico (278 h en común): 37 h marcadas B que fueron C y 2 llamaradas M
perdidas. Fix: columna `n_min` (forward-only) + UPSERT que reescribe solo con
más minutos y misma banda. Test `test_xray_vivo_hora_completa.py` (mutación:
sin la condición, cae).

### Térmico MODIS/FIRMS (bloqueado por llave)
FIRMS exige `MAP_KEY` (gratuita, registro con correo en
firms.modaps.eosdis.nasa.gov). No existe en `.env*` (verificado booleano).
Sin llave no hay histórico térmico real: no se inventa.
