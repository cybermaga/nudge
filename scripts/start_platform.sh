#!/usr/bin/env bash
# Start the FlightMode Study Lab platform on 0.0.0.0:$PORT so phones on the same Wi-Fi can join.
# Default PORT is 8010 because :8000 is already used by another local app on this Mac
# (and is the default port of most laptop LLM servers). Override with PORT=...
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
export PORT="${PORT:-8010}"
export INFERENCE_PROFILE="${INFERENCE_PROFILE:-local_llama_cpp}"

if lsof -nP -iTCP:"$PORT" -sTCP:LISTEN -t >/dev/null 2>&1; then
  echo "Port $PORT is already in use; choose another with PORT=..." >&2
  exit 1
fi

LAN_IP_DETECTED="$(/usr/sbin/ipconfig getifaddr en0 2>/dev/null || /usr/sbin/ipconfig getifaddr en1 2>/dev/null || echo 127.0.0.1)"
export LAN_IP="${LAN_IP:-$LAN_IP_DETECTED}"

cat <<EOF
FlightMode Study Lab
  profile        : $INFERENCE_PROFILE
  this laptop    : http://127.0.0.1:$PORT/
  teacher hub    : http://127.0.0.1:$PORT/teacher.html
  students (LAN) : http://$LAN_IP:$PORT/student.html
EOF
curl -fsS "${LLAMA_BASE_URL:-http://127.0.0.1:8081/v1}/models" >/dev/null 2>&1 \
  && echo "  LLM server     : reachable" \
  || echo "  LLM server     : NOT reachable -> UI will show OFFLINE FALLBACK (start scripts/start_local_llama.sh)"

exec "$ROOT/.venv/bin/uvicorn" backend.app:app --host 0.0.0.0 --port "$PORT" --log-level warning
