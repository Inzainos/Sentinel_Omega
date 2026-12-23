// Muro de los 4 Frentes para MuroChart, desde /api/muro (TBL_MURO_EVENTOS).
//
// Una fila de /api/muro trae cada frente como columna (wall_geofisico, ...)
// y el conteo del propio muro en walls_active. MuroChart espera un punto con
// `walls: Record<frente, valor>`. Hasta el 2026-12-22 Principal le pasaba las
// filas de /api/ciclos, que no traen `walls`, y la pestaña tronaba en cuanto
// la SPA empezó a recibir datos del API.
//
// Función pura y sin imports: la prueba la corre con Node tal cual
// (tests/test_spa_muro_principal.py).

export interface MuroFilaApi {
  timestamp: number; // epoch en segundos
  walls_active?: number | null;
  total_walls?: number | null;
  wall_geofisico?: number | null;
  wall_atmosferico?: number | null;
  wall_oceanico?: number | null;
  wall_solar?: number | null;
}

export interface MuroPunto {
  timestamp: number; // epoch en milisegundos (MuroChart usa new Date(timestamp))
  walls: Record<string, number>;
  total?: number;
}

// Los 4 frentes que votan. El financiero se retiró el 2026-11-12: la columna
// wall_financiero sigue en la tabla, pero no cuenta para el breach.
export const MURO_PAREDES: ReadonlyArray<readonly [string, keyof MuroFilaApi]> = [
  ["Geofísico", "wall_geofisico"],
  ["Atmosférico", "wall_atmosferico"],
  ["Oceánico", "wall_oceanico"],
  ["Solar / Geomag.", "wall_solar"],
];

const esNumero = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);

export function muroDesdeApi(filas: MuroFilaApi[]): MuroPunto[] {
  return filas.map((f) => {
    const walls: Record<string, number> = {};
    for (const [nombre, columna] of MURO_PAREDES) {
      const v = f[columna];
      // Frente sin dato: se omite, no se inventa un 0.
      if (esNumero(v)) walls[nombre] = v;
    }
    const punto: MuroPunto = { timestamp: f.timestamp * 1000, walls };
    if (esNumero(f.walls_active)) punto.total = f.walls_active;
    return punto;
  });
}
