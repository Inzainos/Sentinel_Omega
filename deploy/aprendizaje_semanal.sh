#!/bin/bash
# Aprendizaje EN SOMBRA (GO del Capitán, 2026-12-16): los hijos y el Padre
# aprenden de la historia y de sus errores, en esta máquina y sin depender de
# nadie más. Lo corren DOS: el rebuild, como parte del entrenamiento
# (`--en-rebuild`), y el timer semanal, para mantenerlo al día.
#
# 1. Los siete hijos -> models/sombra/ (ventanas históricas + lecciones del Juez).
# 2. El Padre, DESPUÉS: aprende de lo que le dicen los hijos recién entrenados.
#
# No toca los modelos de producción, los pesos ni las firmas. Cada paso respalda
# el modelo anterior en models/sombra/_archive. Si uno falla, el modelo anterior
# sigue en uso y la unidad termina en error: queda a la vista en systemctl.
set -u
RAIZ="${SENTINEL_RAIZ:-/home/deamon/Sentinel_Omega}"
PY="${SENTINEL_PYTHON:-/home/deamon/.venv_unified/bin/python}"
DB="$RAIZ/sentinel_omega/data/SENTINEL_OMEGA_PRO.db"
cd "$RAIZ" || exit 1
fallos=0

if [ "${1:-}" != "--en-rebuild" ] && pgrep -u "$(id -u)" -f 'deploy/rebuild_completo[.]py' > /dev/null; then
    echo "Hay un rebuild en curso: no se entrena a la vez. Toca la próxima semana."
    exit 0
fi

paso() {
    local nombre="$1"; shift
    echo "== $nombre: $(date '+%F %T')"
    if "$@"; then echo "== $nombre: bien"; else
        echo "== $nombre: FALLÓ (salida $?); sigue en uso el modelo anterior" >&2
        fallos=$((fallos + 1)); return 1
    fi
}

# Reconciliar catálogo con USGS antes de entrenar (T1c, 2026-12-16)
paso "reconciliar catálogo USGS" "$PY" -m sentinel_omega.infrastructure.pipeline.usgs_catalogo \
        --reconciliar --dias 45 --db "$DB" \
    || echo "Reconciliación falló: se avisa y el entrenamiento sigue"

# El Padre se entrena sobre los hijos: si ellos fallan, se queda como estaba.
paso "hijos en sombra" "$PY" -m sentinel_omega.models.train_onnx_from_db \
        --db-path "$DB" --sombra \
    && paso "el Padre" "$PY" -m sentinel_omega.models.train_padre_meta --db-path "$DB"
exit "$fallos"
