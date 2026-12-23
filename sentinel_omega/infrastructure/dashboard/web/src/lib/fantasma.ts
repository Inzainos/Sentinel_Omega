// Serie del Fantasma para FantasmaChart, desde /api/ciclos (TBL_CICLOS).
//
// Hasta el 2026-12-22 Principal armaba el tiempo con performance.now()/1000
// (segundos desde que cargó la página) y FantasmaChart lo leía como
// milisegundos de 1970: todas las etiquetas decían la misma hora. Y un ciclo
// sin Fantasma se pintaba como 0 (calma). Aquí va la hora real del ciclo y el
// ciclo sin dato se omite.
//
// Función pura y sin imports: la prueba la corre con Node
// (tests/test_spa_fantasma_principal.py).

export interface CicloFilaApi {
  timestamp: number; // epoch en segundos
  fantasma?: number | null;
}

export interface FantasmaPunto {
  timestamp: number; // epoch en milisegundos (FantasmaChart usa new Date(timestamp))
  value: number;
}

const esNumero = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);

// /api/ciclos da los ciclos del más nuevo al más viejo; la gráfica va en orden
// cronológico.
export function fantasmaDesdeCiclos(filas: CicloFilaApi[]): FantasmaPunto[] {
  return filas
    .filter((f) => esNumero(f.fantasma) && esNumero(f.timestamp))
    .map((f) => ({ timestamp: f.timestamp * 1000, value: f.fantasma as number }))
    .sort((a, b) => a.timestamp - b.timestamp);
}

// Tope del eje Y: 15 % de aire sobre el mayor entre el dato y el umbral más
// alto, redondeado hacia arriba a la decena. Sin redondear, 77.7 × 1.15 daba
// 89.35499999999999 y recharts lo ponía tal cual como última etiqueta.
export function dominioFantasma(maxValor: number, maxUmbral: number): number {
  const tope = Math.max(maxValor, maxUmbral) * 1.15;
  return Math.ceil(tope / 10) * 10;
}
