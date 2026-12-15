# Auditoría: documentación original (`~/info/`, 23 .docx) contra implementación — 2026-12-14

Método: conversión de los 23 `.docx` a texto (zipfile/XML, `python -I`), deduplicación,
triage por tema y `grep` del código/DB por cada requisito. Nada afirmado sin verificar.

## Triage

- Duplicados: Doc(1)==Doc(1)(1), Doc(4)==Doc(4)(1), omega==omega_2, sentinel_Omega_2==3.
- No son de Sentinel: Doc(10) RFC ZKV-HB, Doc(1)(2) carta, Doc(8) conversación, Doc(9) manifiesto,
  «sin título»/MANUSCRITO, ley matroska, Documento (snippet shell), Doc(11).
- De Sentinel: sentinel_Omega_2 (arquitectura), uvg (red de nodos), Doc(1)(1) (conectores/ETL),
  Doc(2) (auditoría PostgreSQL), Doc(3) (Omega sobre PostgreSQL), Doc(4) (blueprint SQL),
  Doc(5)/(6)/(7) (dashboard funcional/visual/Telegram), omega (conversación), reporte 2-6-26.

## ⚠ Hallazgo de seguridad

`~/info/Documento (11).docx` contiene **en claro la llave viva de OpenWeatherMap**. Lo verifiqué
con una comparación booleana: coincide con la de `~/.env.deamon` y con la de `deploy/.env`.
El valor apareció en la salida de herramientas de la sesión durante el triage.
**Recomendación:** rotarla de forma coordinada (AGENTS §3) y sacar ese .docx del árbol o redactarlo.
Decisión del Capitán.

## ✓ Aplicado (coincide con los documentos)

- Bots especializados, firmas por bot, correlaciones del Padre y un Juez separado.
- Entrenamiento en dos fases. Promoción de firmas nueva→consolidada, sin castigar las nuevas.
- Beta-1: cimática visual. Mareas (`core/mareas.py`). Fase y distancia lunar.
- Nodos fantasma y geobatería. Muro (hoy de 4 frentes, retirado el financiero y medido).
- Tablero: presentación, red UVG, globo 3D, predicciones, asertividad (con ganancia Molchan),
  retro-análisis y logs.
- Blue Jets/Sprites/TLE: **hoy** se miden con densidad y energía GOES GLM reales. Se reetiquetaron
  como «condición favorable», con P99 calibrado (estado: calibrando, 7 días).

## ✗ No aplicado — lo puedo corregir sin decisión de arquitectura

| # | Requisito del documento | Estado medido | Corrección propuesta |
|---|---|---|---|
| D1 | Doc(6): pestaña de Reportes (diario/semanal/mensual/anual) | Los reportes existen (`reporte_periodico.py`, `estado/`), pero no hay pestaña en el Dash 8128 | Pestaña de solo lectura que liste `estado/` y los reportes |
| D2 | Doc(6): galería top-N de patrones cimáticos recurrentes | `tbl_cimatica_patrones` tiene la frecuencia, pero no hay galería | Top 10 por `frecuencia` con `CimaticaFigura` |
| D3 | Doc(6): medidor de «carga estimada de la Tierra» en Padre | `tbl_nodo_estado_dinamico.carga_tension_actual` existe, pero no hay medidor | Gauge de la media/P90 de carga, rotulada «estimación comparativa» |
| D4 | Doc(6): trazabilidad por evento (qué dijo cada bot antes/durante/después) | Los datos están en `TBL_JUEZ_AUDITORIA` + `detalles_json`, pero no hay vista | Consulta por evento USGS ± 72 h |

## ✗ No aplicado — requiere decisión del Capitán (arquitectura, AGENTS §14)

| # | Documento | Divergencia medida | Opciones |
|---|---|---|---|
| A1 | Doc(2)/(3)/(4), Doc(1)(1) | Proponen PostgreSQL con capas raw/stg/core/mart/ops, `ops.etl_checkpoint` y deadletter. **Lo implementado es SQLite**, y la palabra «postgres» no aparece en CHANGELOG/AGENTS/README/CLAUDE: la divergencia no está documentada | (a) documentar que SQLite fue la decisión; (b) migrar (proyecto grande) |
| A2 | uvg | El documento habla de ~62–65 nodos; hay 125. Faltan: Baikal, Clarion-Clipperton, polos geomagnéticos, coordenada ideal contra ajustada, estado del nodo (activo/atenuado/desplazado) y la tabla de enlaces hermano fuerte/débil. (El «hermano» que aparece en `mantenimiento.py` es la etiqueta de un barrido de código, H06-3, no un enlace entre nodos.) | Forward-only: columnas nuevas más una tabla `tbl_enlaces_nodos`. Los nodos nuevos cambian el mapeo de toda la historia, así que hay que re-mapear |
| A3 | sentinel_Omega_2 | Beta-2 no tiene memoria visual de Sentinel-1/2: `esa_sentinel.py` solo mide cobertura/térmico, sin deformación InSAR | Integrar productos InSAR (Copernicus/COMET-LiCS) |
| A4 | sentinel_Omega_2 | El documento pide ~16 años de memoria para Alfa-2; solo acumula en vivo desde 2026-07 | Backcast térmico (MODIS/FIRMS) y de rayos X GOES históricos |
| A5 | sentinel_Omega_2 | Bloques temporales mixtos/fragmentados en el entrenamiento: no se encuentran en `entrenamiento.py` | Validación con bloques mezclados (CV por bloques) |
| A6 | Doc(6) | Juez «por hora»: hoy verifica cada 4 h y registra un voto vivo cada ~2 h | Mantener (el ritmo está medido) o acortarlo |
| A7 | Doc(6) | Orden de pestañas Inicio/Operación/Red/SNT/Beta/Alfa/Delta/Padre/Reportes/Auditoría: el Dash tiene 17 pestañas por tipo de dato, no por bot | Reorganizar o documentar la divergencia |

## Avance 2026-12-14 (GO del Capitán)

D1–D4 implementadas y desplegadas en el Dash 8128 (pestañas REPORTES, GALERÍA CIMÁTICA,
CARGA TERRESTRE y TRAZABILIDAD). Detalle en el CHANGELOG.

Hallazgo nuevo: la saturación y la energía de los nodos están congeladas desde 2026-08-16,
porque `update_nodo_energy` no tiene llamadores. Ahora se avisa en ambos tableros.
Definir su cálculo es parte de A2.
