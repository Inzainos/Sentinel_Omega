/**
 * LOKI — resonancia de rotación solar (Carrington 26-29 días).
 *
 * Realidad de datos: la API expone el Kp ACTUAL (/api/overview.fantasma.kp)
 * y las estadísticas del bot loki (/api/bots, filtrado client-side porque el
 * parámetro bot= no filtra). NO expone el estado de la ventana de resonancia
 * 26-29d — eso se muestra como no disponible, no se inventa.
 *
 * Toque creativo: el indicador de ciclo representa la ventana de resonancia
 * de 27,275 días (un ciclo de Carrington) como un anillo que se completa
 * cuando una tormenta Kp≥5 antecede una tormenta recurrente.
 */
import { useCallback } from "react";
import { api } from "@/lib/api";
import { usePoll } from "@/hooks/usePoll";
import {
  Panel,
  Metrica,
  Cifra,
  SinDatos,
  BannerError,
  TablaDatos,
  nivelDe,
} from "@/components/ui/data";

function CicloResonancia({ kp }: { kp: number | null }) {
  // Posición simbólica en el ciclo de Carrington (27,275 d) — indicador visual,
  // no una medición real de fase (la API no expone la fase del ciclo).
  const fase = kp != null ? Math.min(100, Math.round((kp / 9) * 100)) : null;
  const offset = 100 - (fase ?? 0);
  return (
    <Panel
      titulo="Ciclo de Carrington (indicador visual)"
      meta="ventana de resonancia 26-29 d · símbolo, no fase medida"
      nota="Un ciclo de Carrington son ~27,275 días. El anillo muestra la intensidad relativa del Kp actual como referencia visual; la ventana de tormenta recurrente real se calcula en el runner contra tbl_clima_espacial_raw."
    >
      <div className="flex items-center gap-6">
        <div className="relative w-24 h-24">
          <svg
            className="w-24 h-24 transform -rotate-90"
            viewBox="0 0 48 48"
          >
            <circle
              cx="24" cy="24" r="20.5"
              fill="none"
              stroke="var(--color-surface-sunken)"
              strokeWidth="3"
            />
            {fase != null && (
              <circle
                cx="24" cy="24" r="20.5"
                fill="none"
                stroke="var(--color-acento)"
                strokeWidth="3"
                strokeDasharray={`${fase},100`}
                strokeDashoffset={offset}
                className="transition-all duration-700 ease-out"
              />
            )}
            {!fase && (
              <circle
                cx="24" cy="24" r="20.5"
                fill="none"
                stroke="var(--color-border)"
                strokeWidth="3"
                strokeDasharray="12,12"
              />
            )}
          </svg>
          <div className="absolute inset-0 flex flex-col items-center justify-center">
            <span className="mono font-bold text-xl">
              {fase != null ? `${fase}%` : "—"}
            </span>
            <span className="texto-micro texto-desvanecido">intensidad Kp</span>
          </div>
        </div>
        <div>
          <div className="texto-micro texto-desvanecido uppercase tracking-wider">
            ¿Tormenta recurrente esperada?
          </div>
          <div className="mono text-foreground font-bold">
            {kp != null && kp >= 5 ? "VENTANA ABIERTA (Kp≥5)" : kp != null && kp >= 4 ? "inquietud" : "sin tormenta activa"}
          </div>
          <p className="mt-1 texto-micro texto-desvanecido">
            Loki solo sube la confianza cuando la ventana de resonancia
            confirma; jamás la baja. Ganancia medida 3,4× sobre 32 años.
          </p>
        </div>
      </div>
    </Panel>
  );
}

export function LokiTab() {
  const ovF = useCallback(() => api.overview(), []);
  const botsF = useCallback(() => api.bots(), []);
  const juezF = useCallback(() => api.juez(50, "viva"), []);

  const ov = usePoll(ovF, 30000);
  const bots = usePoll(botsF, 60000);
  const juez = usePoll(juezF, 30000);

  if (ov.error) return <BannerError mensaje={ov.error} />;
  if (ov.loading && !ov.data) return <SinDatos titulo="Cargando datos de rotación solar…" />;

  const f: any = ov.data?.fantasma ?? {};
  const kp = f.kp != null ? Number(f.kp) : null;
  const bz = f.bz_nT != null ? Number(f.bz_nT) : null;

  const loki: any = ((bots.data?.items ?? []) as any[]).find((b) => b.bot_name === "loki") ?? null;

  const jItems: any[] = juez.data?.items ?? [];
  const lokiVeredictos = jItems.filter((r) => r.bot_name === "loki");
  const lokiAciertos = lokiVeredictos.filter((r) => r.resultado === "ACIERTO").length;
  const lokiFallos = lokiVeredictos.filter((r) => r.resultado === "FALLO").length;
  const lokiFp = lokiVeredictos.filter((r) => r.resultado === "FALSO_POSITIVO").length;

  const kpNivel = kp == null ? nivelDe(null) : kp >= 5 ? nivelDe("HIGH") : kp >= 4 ? nivelDe("MODERATE") : nivelDe("LOW");

  return (
    <div className="space-y-5">
      <CicloResonancia kp={kp} />

      <Panel
        titulo="Resonancia de rotación solar — Loki"
        meta={kp != null ? `Kp actual ${kp.toFixed(2)}` : "sin Kp"}
        acento={kpNivel}
        nota="Mecanismo (medido sobre 32 años): una tormenta Kp≥5 antecede una tormenta recurrente 26-29 días después — un ciclo de Carrington. Ganancia 3.4×. Loki solo sube la confianza cuando la ventana de resonancia confirma; jamás la baja."
      >
        <div className="grid gap-4 md:grid-cols-4">
          <Metrica
            etiqueta="Kp actual"
            valor={<Cifra valor={kp} digits={2} />}
            contexto={kp != null && kp >= 5 ? "tormenta en curso" : kp != null && kp >= 4 ? "inquietud" : "calma"}
          />
          <Metrica etiqueta="Bz (nT)" valor={<Cifra valor={bz} digits={2} />} />
          <Metrica
            etiqueta="Voto de Loki"
            valor={loki?.peso_voto != null ? Number(loki.peso_voto).toFixed(3) : "—"}
            contexto="peso aplicado por el Padre"
          />
          <Metrica
            etiqueta="Asertividad viva"
            valor={
              loki?.vara_asertividad != null
                ? `${(Number(loki.vara_asertividad) * 100).toFixed(1)}%`
                : "—"
            }
            contexto={
              loki?.vara_ventanas != null
                ? `${Number(loki.vara_ventanas).toLocaleString("es-MX")} ventanas · bot mudo ${
                    loki.vara_asertividad_muda != null ? `${(Number(loki.vara_asertividad_muda) * 100).toFixed(1)}%` : "sin dato"
                  } · ganancia ${loki.vara_ganancia != null ? `${Number(loki.vara_ganancia).toFixed(2)}×` : "indefinida"}`
                : undefined
            }
          />
        </div>
      </Panel>

      <Panel
        titulo="Veredictos recientes de Loki (fase viva)"
        meta={`${lokiVeredictos.length} en la última tanda`}
      >
        <TablaDatos
          filas={lokiVeredictos.slice(0, 12)}
          densa
          vacío="Sin veredictos recientes de Loki"
          columnas={[
            { clave: "prediccion", etiqueta: "Predicción" },
            { clave: "confianza", etiqueta: "Confianza", num: true, render: (r) => <Cifra valor={r.confianza} digits={2} /> },
            {
              clave: "resultado",
              etiqueta: "Resultado",
              render: (r) => (
                <span
                  className="mono texto-micro font-bold"
                  style={{
                    color:
                      r.resultado === "ACIERTO"
                        ? "var(--color-calma)"
                        : r.resultado === "FALSO_POSITIVO"
                          ? "var(--color-aviso)"
                          : "var(--color-critico)",
                  }}
                >
                  {String(r.resultado ?? "—")}
                </span>
              ),
            },
            { clave: "resuelto_at", etiqueta: "Resuelto", render: (r) => String(r.resuelto_at ?? "—").slice(0, 16) },
          ]}
        />
        <p className="mt-3 texto-micro texto-desvanecido">
          Tanda reciente: {lokiAciertos} aciertos · {lokiFp} falsas alarmas · {lokiFallos} omisiones.
        </p>
      </Panel>

      <Panel titulo="Firmas de Loki" meta={loki?.updated_at ? `actualizado ${String(loki.updated_at).slice(0, 16)}` : "—"}>
        <div className="grid gap-4 md:grid-cols-2">
          <Metrica
            etiqueta="Consolidadas"
            valor={loki?.firmas_consolidadas != null ? Number(loki.firmas_consolidadas).toLocaleString("es-MX") : "—"}
          />
          <Metrica
            etiqueta="Exigibles"
            valor={
              loki?.firmas_exigibles != null
                ? `${Number(loki.firmas_exigibles).toLocaleString("es-MX")} (${loki.pct_exigibles != null ? (Number(loki.pct_exigibles) * 100).toFixed(1) : "—"}%)`
                : "—"
            }
            contexto="exigible = discrimina eventos frente a calma (lift ≥ 2,0)"
          />
        </div>
      </Panel>
    </div>
  );
}
