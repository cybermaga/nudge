#!/usr/bin/env bash
# One-command Nudge demo: installs dependencies, starts the platform and opens the browser.
#   git clone https://github.com/cybermaga/nudge && cd nudge && bash scripts/demo.sh
# Uses the local model on :8081 if one is running; otherwise the rule-based offline mode (no model needed).
set -euo pipefail
cd "$(dirname "$0")/.."
PORT="${PORT:-8010}"

PY=""
for c in python3.13 python3.12 python3.11 python3.10 python3; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
    PY="$(command -v "$c")"; break
  fi
done
[[ -n "$PY" ]] || { echo "Nudge needs Python 3.10 or newer (python.org/downloads)." >&2; exit 1; }

if [[ ! -x .venv/bin/python ]]; then
  echo "==> Creating .venv with $PY"
  "$PY" -m venv .venv
fi
echo "==> Installing dependencies"
.venv/bin/python -m pip install -q --disable-pip-version-check -r requirements.txt

if curl -fsS -m 2 http://127.0.0.1:8081/v1/models >/dev/null 2>&1; then
  export INFERENCE_PROFILE="${INFERENCE_PROFILE:-local_llama_cpp}"
else
  export INFERENCE_PROFILE="${INFERENCE_PROFILE:-deterministic_fallback}"
fi
echo "==> Inference mode: $INFERENCE_PROFILE"

if curl -fsS -m 2 "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1; then
  echo "Port $PORT is already serving something. Run with another port: PORT=8020 bash scripts/demo.sh" >&2; exit 1
fi

PORT="$PORT" .venv/bin/python -m uvicorn backend.app:app --host 0.0.0.0 --port "$PORT" --log-level warning &
SERVER=$!
trap 'kill $SERVER 2>/dev/null' EXIT INT TERM
for _ in $(seq 1 40); do
  curl -fsS -m 1 "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1 && break
  sleep 0.5
done
curl -fsS -m 2 "http://127.0.0.1:$PORT/api/health" >/dev/null || { echo "Nudge did not start." >&2; exit 1; }

open_url() {
  if command -v open >/dev/null 2>&1; then open "$1"
  elif command -v xdg-open >/dev/null 2>&1; then xdg-open "$1" >/dev/null 2>&1
  fi
}
open_url "http://127.0.0.1:$PORT/nudge/teacher.html"
sleep 1
open_url "http://127.0.0.1:$PORT/nudge/student.html"

cat <<EOF

Nudge is running (offline). Press Ctrl+C to stop.
  Teacher (Nudge app):  http://127.0.0.1:$PORT/nudge/teacher.html
  Student (Nudge app):  http://127.0.0.1:$PORT/nudge/student.html
  Classic demo + A/B:   http://127.0.0.1:$PORT/teacher.html
EOF
wait $SERVER
