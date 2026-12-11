#!/usr/bin/env bash
# Campus / classroom hub: one Qwen3.5-4B base in GPU memory, many 50 MB course adapters on top.
# Target: AMD Instinct MI300X or Radeon PRO with ROCm, inside the rocm/vllm container
# (see docker-compose.rocm.yml). Not executed on the development Mac: no AMD GPU there.
#
# Then point the platform at it:
#   INFERENCE_PROFILE=amd_rocm_vllm AMD_VLLM_BASE_URL=http://<server-lan-ip>:8000/v1 bash scripts/start_platform.sh
set -euo pipefail

PACKS_DIR="${PACKS_DIR:-/packs}"
PORT="${VLLM_PORT:-8000}"

# One --lora-modules entry per cartridge that has a trained adapter (name=path).
LORA_ARGS=()
for pack in "$PACKS_DIR"/*/; do
  name="$(basename "$pack")"
  if [[ -f "$pack/adapter/model-adapter/adapter_config.json" ]]; then
    LORA_ARGS+=("${name}=${pack}adapter/model-adapter")
  fi
done
# The shared critic used by every pack (pack.json -> adapter.lora_module_name = study_critic).
SHARED="${STUDY_CRITIC_ADAPTER:-$PACKS_DIR/ai_cognition_seminar/adapter/model-adapter}"
[[ -f "$SHARED/adapter_config.json" ]] && LORA_ARGS=("study_critic=$SHARED" ${LORA_ARGS[@]+"${LORA_ARGS[@]}"})

if [[ ${#LORA_ARGS[@]} -eq 0 ]]; then
  echo "No trained adapters found under $PACKS_DIR/*/adapter/model-adapter; serving the base model only." >&2
fi

exec vllm serve Qwen/Qwen3.5-4B \
  --served-model-name base \
  --host 0.0.0.0 --port "$PORT" \
  --enable-lora \
  --max-lora-rank 64 \
  --max-loras "${MAX_LORAS:-8}" \
  ${LORA_ARGS[@]+--lora-modules "${LORA_ARGS[@]}"} \
  --enable-auto-tool-choice --tool-call-parser qwen3_xml --reasoning-parser qwen3 \
  --max-model-len "${MAX_MODEL_LEN:-8192}" \
  --gpu-memory-utilization "${GPU_MEM_UTIL:-0.85}" \
  --api-key "${VLLM_API_KEY:-EMPTY}"
