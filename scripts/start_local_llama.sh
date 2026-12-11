#!/usr/bin/env bash
# Start (or reuse) the local llama-server for FlightMode Study Lab on 127.0.0.1:8081.
#   bash scripts/start_local_llama.sh                       # base Qwen3.5-4B + narrow role prompt
#   LORA_PATH=packs/<course>/adapter/study_critic-lora-f16.gguf bash scripts/start_local_llama.sh
# Stop:  kill "$(cat run/llama.pid)"
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LLAMA="${LLAMA_SERVER_BIN:-/opt/homebrew/bin/llama-server}"
MODEL="${MODEL_PATH:-$HOME/.cache/huggingface/Qwen3.5-4B-Q4_K_M.gguf}"
PORT="${LLAMA_PORT:-8081}"
SLOTS="${LLAMA_SLOTS:-4}"
CTX_PER_SLOT="${CTX_PER_SLOT:-4096}"
RUN="$ROOT/run"
mkdir -p "$RUN"

[[ -x "$LLAMA" ]] || { echo "llama-server not found at $LLAMA" >&2; exit 1; }
[[ -f "$MODEL" ]] || { echo "model not found at $MODEL" >&2; exit 1; }

LORA_ARGS=()
if [[ -n "${LORA_PATH:-}" ]]; then
  [[ -f "$LORA_PATH" ]] || { echo "LORA_PATH does not exist: $LORA_PATH" >&2; exit 1; }
  LORA_ARGS=(--lora "$LORA_PATH")
fi

if curl -fsS "http://127.0.0.1:$PORT/health" >/dev/null 2>&1; then
  PID="$(lsof -nP -iTCP:"$PORT" -sTCP:LISTEN -t | head -1)"
  if [[ -f "$RUN/llama.pid" && "$(cat "$RUN/llama.pid")" == "$PID" ]]; then
    echo "llama-server already running for FlightMode (pid $PID, port $PORT)"; exit 0
  fi
  echo "port $PORT is held by another process (pid $PID); not touching it. Set LLAMA_PORT and LLAMA_BASE_URL." >&2
  exit 1
fi

nohup "$LLAMA" -m "$MODEL" ${LORA_ARGS[@]+"${LORA_ARGS[@]}"} \
  --host 127.0.0.1 --port "$PORT" \
  --alias study-critic-local \
  -c $((SLOTS * CTX_PER_SLOT)) -np "$SLOTS" \
  -ngl 99 --flash-attn on --jinja \
  >"$RUN/llama.log" 2>&1 &
echo $! > "$RUN/llama.pid"

for _ in $(seq 1 120); do
  if curl -fsS "http://127.0.0.1:$PORT/health" >/dev/null 2>&1; then
    echo "llama-server ready: pid $(cat "$RUN/llama.pid"), port $PORT, $SLOTS slots${LORA_PATH:+, adapter $LORA_PATH}"
    exit 0
  fi
  if ! kill -0 "$(cat "$RUN/llama.pid")" 2>/dev/null; then
    echo "llama-server exited; last log lines:" >&2; tail -20 "$RUN/llama.log" >&2; exit 1
  fi
  sleep 1
done
echo "llama-server not healthy after 120 s; see $RUN/llama.log" >&2
exit 1
