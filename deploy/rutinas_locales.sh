#!/usr/bin/env bash
# Rutinas locales de Sentinel Omega — corre vía systemd timer cada 15 min.
#
# Ritmos en hora local (el servidor ya está en America/Mexico_City, sin
# conversión UTC). Antes replicaban .github/workflows/roy-vigilante.yml;
# ese workflow está DESHABILITADO (D6, 2026-11-12) y estos ritmos son ahora
# la única fuente: el servidor mantiene estado/ actualizado sin depender
# de GitHub Actions ni de disparos manuales.
#
# NO incluye --disciplina/--barrido AQUÍ: esos flags corren por su propio
# timer (`sentinel-omega-mantenimiento.timer`, 00:45) — NO son paso manual
# (F-B-9: el encabezado anterior decía que quedaban como paso manual, y era
# falso). Pasan por el PID-check de launcher.py y chocan con el servicio
# systemd `sentinel-omega` (que corre 24/7) — por eso no van en este script
# de 15 min, sino en el mantenimiento de las 00:45.
set -uo pipefail
cd "$(dirname "$0")/.."
VENV=".venv/bin/python"

H=$(date +%-H)
M=$(date +%-M)
DIA=$(date +%-d)
DOW=$(date +%u)  # 1=lunes ... 7=domingo

log() { echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*"; }

# Estado general — cada 2h
if [ $((H % 2)) -eq 0 ] && [ "$M" -lt 15 ]; then
    log "generar_reporte.py"
    $VENV deploy/generar_reporte.py
fi

# Juez — se auto-limita a 4h internamente (pipeline/verificacion.py); lo
# llamamos cada 2h y él decide solo si le toca.
if [ $((H % 2)) -eq 0 ] && [ "$M" -lt 15 ]; then
    log "verificacion_juez.py"
    $VENV deploy/verificacion_juez.py
fi

# Reporte ejecutivo — cada 6h
if [ $((H % 6)) -eq 0 ] && [ "$M" -lt 15 ]; then
    log "reporte_ejecutivo.py"
    $VENV deploy/reporte_ejecutivo.py
fi

# Comparativo diario — 12am y 12pm
if { [ "$H" -eq 0 ] || [ "$H" -eq 12 ]; } && [ "$M" -lt 15 ]; then
    log "reporte_periodico.py --comparativo"
    $VENV deploy/reporte_periodico.py --comparativo
fi

# Semanal — domingo 12:15pm
if [ "$DOW" -eq 7 ] && [ "$H" -eq 12 ] && [ "$M" -ge 15 ] && [ "$M" -lt 30 ]; then
    log "reporte_periodico.py --semanal"
    $VENV deploy/reporte_periodico.py --semanal
fi

# Mensual — día 1 del mes, madrugada (cubre el mes recién terminado).
# Con recuperación: la ventana era UNA de 15 min al mes, y si la máquina
# estaba apagada a las 00:00 del día 1 el mensual se perdía hasta que
# alguien lo corriera a mano (el de diciembre salió el 2026-12-08 04:06;
# `Persistent=true` del timer recupera el disparo, pero aquí ya no era
# 00:0x y la condición lo descartaba — auditoría 2026-12-22). Ahora corre
# en la primera rutina del mes cuyo REPORTE_MENSUAL.md no sea de este mes.
MENSUAL_MES=$(date -r estado/REPORTE_MENSUAL.md +%Y-%m 2>/dev/null || echo "nunca")
if [ "$MENSUAL_MES" != "$(date +%Y-%m)" ]; then
    [ "$DIA" -ne 1 ] || [ "$H" -ne 0 ] && log "mensual atrasado (último: $MENSUAL_MES) — recuperando"
    log "reporte_periodico.py --mensual"
    $VENV deploy/reporte_periodico.py --mensual
fi

# Tuning diario — 5am
if [ "$H" -eq 5 ] && [ "$M" -lt 15 ]; then
    log "tuning_db.py --diario"
    $VENV deploy/tuning_db.py --diario
fi

# Despacho de correo — cada corrida (fail-soft, sin SMTP queda PENDIENTE)
log "enviar_correos.py"
$VENV deploy/enviar_correos.py
