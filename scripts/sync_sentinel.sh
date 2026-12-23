#!/bin/bash
# sync_sentinel.sh - Sincroniza los worktrees de Sentinel Omega con origin/main

set -e

# repo, ruta, rama — SOLO PROD existe (F-B-7): DEV y TEST no existen
# (solo PROD corre); sacarlos del mapa evita sincronizar rutas fantasmas.
declare -A ENTORNOS=(
  ["PROD"]="/home/deamon/Sentinel_Omega:main"
)

for NOMBRE in "${!ENTORNOS[@]}"; do
  DIR="${ENTORNOS[$NOMBRE]%%:*}"
  RAMA="${ENTORNOS[$NOMBRE]##*:}"

  echo "=============================="
  echo "[$NOMBRE] $DIR (rama: $RAMA)"
  echo "=============================="

  if [ ! -e "$DIR/.git" ]; then
    echo "⚠️  $DIR no existe o no es un worktree válido. Saltando."
    continue
  fi

  cd "$DIR"
  find . -name "*:Zone.Identifier" -delete 2>/dev/null || true

  # F-B-7: confirmación antes de tocar PROD vivo (stash + pull sobre
  # main sin avisar es lo que el hallazgo señala). Sin "s", no se toca nada.
  read -r -p "[$NOMBRE] ¿Sincronizar $DIR (rama $RAMA) con origin? [s/N] " _conf
  case "$_conf" in
    s|S) ;;
    *) echo "[$NOMBRE] cancelado por el operador. Saltando."; continue ;;
  esac

  if [ -n "$(git status --porcelain)" ]; then
    echo "Guardando cambios locales en stash..."
    git stash push -m "auto-stash $NOMBRE $(date +%F_%T)"
  fi

  git fetch origin

  # PROD: pull directo sobre main
  git checkout main
  git pull origin main

  if [ -d ".venv" ]; then
    echo "Actualizando dependencias..."
    .venv/bin/pip install -r sentinel_omega/requirements.txt --quiet
  fi

  echo "✅ $NOMBRE sincronizado."
done

echo ""
echo "Sync completo."
echo "⚠️  Si PROD tuvo cambios, reinicia el servicio manualmente:"
echo "   systemctl --user restart sentinel-omega.service"