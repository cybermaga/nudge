#!/usr/bin/env bash
# Convert a downloaded Distil Labs PEFT adapter (model-adapter/) into the cartridge's GGUF LoRA, fully offline.
#   bash scripts/build_adapter_gguf.sh distil_pipeline/runs/<slm-id>/model-adapter [course_id]
# Requires the converter prepared per distil_pipeline/convert_adapter_to_gguf.md (~/src/llama.cpp @ 8642541b2).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ADAPTER="${1:?usage: build_adapter_gguf.sh <model-adapter-dir> [course_id]}"
COURSE="${2:-ai_cognition_seminar}"
LLAMA_SRC="${LLAMA_SRC:-$HOME/src/llama.cpp}"
PY="$LLAMA_SRC/.venv-convert/bin/python"
BASE="$(dirname "$(ls "$HOME"/.cache/huggingface/hub/models--Qwen--Qwen3.5-4B/snapshots/*/config.json | head -1)")"
OUT="$ROOT/packs/$COURSE/adapter/study_critic-lora-f16.gguf"

[[ -f "$ADAPTER/adapter_config.json" ]] || { echo "no adapter_config.json in $ADAPTER" >&2; exit 1; }
[[ -x "$PY" ]] || { echo "converter venv missing at $PY (see convert_adapter_to_gguf.md)" >&2; exit 1; }
[[ -d "$ROOT/packs/$COURSE" ]] || { echo "unknown course $COURSE" >&2; exit 1; }
grep -q '"r": 64' "$ADAPTER/adapter_config.json" || echo "warning: adapter rank is not 64" >&2

if [[ -f "$OUT" ]]; then
  mv "$OUT" "$OUT.prev-$(date +%Y%m%d-%H%M%S)"   # keep the previous adapter, never overwrite
fi
HF_HUB_OFFLINE=1 PYTHONPATH="$LLAMA_SRC/gguf-py" "$PY" "$LLAMA_SRC/convert_lora_to_gguf.py" \
  --base "$BASE" --outtype f16 --outfile "$OUT" "$ADAPTER"
shasum -a 256 "$OUT"
ls -lh "$OUT"
echo "Run with:  LORA_PATH=$OUT bash scripts/start_local_llama.sh"
