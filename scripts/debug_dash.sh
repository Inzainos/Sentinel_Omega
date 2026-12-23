#!/bin/bash
# Rotar logs (F-B-6): antes se borraban al arrancar; ahora se
# conservan con timestamp para no perder la depuración anterior.
for _log in /home/deamon/api_debug.log /home/deamon/web_debug.log; do
  if [ -f "$_log" ]; then
    mv "$_log" "$_log.$(date +%Y%m%d-%H%M).bak"
  fi
done

# Start API with full traceback and unbuffered output
# Using the full path to python and uvicorn
/home/deamon/Sentinel_Omega/.venv/bin/python3 -u -m uvicorn sentinel_omega.infrastructure.dashboard.api:app --host 127.0.0.1 --port 8787 > /home/deamon/api_debug.log 2>&1 &
API_PID=$!

# Start Frontend
cd /home/deamon/Sentinel_Omega/sentinel_omega/infrastructure/dashboard/web
/home/deamon/Sentinel_Omega/.venv/bin/npm run dev -- --host 127.0.0.1 > /home/deamon/web_debug.log 2>&1 &
WEB_PID=$!

echo "Processes started. API: $API_PID, WEB: $WEB_PID"
sleep 5

echo "--- API LOG ---"
cat /home/deamon/api_debug.log
echo "--- WEB LOG ---"
cat /home/deamon/web_debug.log
echo "--- PORTS ---"
ss -tulpn | grep -E '8787|517'
