# From `model.tar` to a running course adapter

`distil slm download` gives you `model.tar`. Extracted, it holds:

| File | Use |
|---|---|
| `model-adapter/` | PEFT LoRA (`adapter_config.json` + `adapter_model.safetensors`, rank = `tuning.lora_r` = 64). This *is* the trained critic. |
| `model_client.py` | The reference client: system prompt first, JSON mode, `temperature 0.7, top_p 0.8, top_k 20`, `enable_thinking: false`. `backend/inference_router.py` sends exactly this request shape. |
| `README.md` | Distil's own vLLM serving notes. |

The tarball contains no base weights. The adapter always runs on top of `Qwen/Qwen3.5-4B`.

```bash
cd distil_pipeline_nudge/runs/<slm-id>
tar -xf model.tar          # run_distil_workflow.sh already did this
```

---

## Route A: campus server (vLLM, native PEFT adapter, no conversion)

vLLM loads `model-adapter/` as is. See `deploy/amd/serve_rocm_vllm.sh`:

```bash
vllm serve Qwen/Qwen3.5-4B \
  --served-model-name base \
  --enable-lora --max-lora-rank 64 \
  --lora-modules nudge_tutor=/packs/ai_cognition_seminar/adapter/model-adapter \
  --enable-auto-tool-choice --tool-call-parser qwen3_xml --reasoning-parser qwen3
```

`model="nudge_tutor"` reaches the trained critic and `model="base"` reaches the untouched base model. That split is exactly
what the A/B panel compares. Copy the adapter into the cartridge:

```bash
mkdir -p packs/ai_cognition_seminar/adapter
cp -R distil_pipeline_nudge/runs/<slm-id>/model-adapter packs/ai_cognition_seminar/adapter/
```

---

## Route B: laptops and this Mac (llama.cpp, GGUF LoRA)

`llama-server --lora` needs the adapter in GGUF. The converter ships with the llama.cpp
source tree, not with the Homebrew binary.

**Prepare once, while you still have internet:**

```bash
# 1. llama.cpp source matching the installed binary (llama-server --version -> commit 8642541b2)
git clone https://github.com/ggml-org/llama.cpp ~/src/llama.cpp
git -C ~/src/llama.cpp checkout 8642541b2

# 2. converter dependencies in a separate venv (do NOT install torch into the app venv)
/opt/homebrew/bin/python3.12 -m venv ~/src/llama.cpp/.venv-convert
~/src/llama.cpp/.venv-convert/bin/pip install -r ~/src/llama.cpp/requirements/requirements-convert_lora_to_gguf.txt

# 3. the base model's config (config.json is enough for a LoRA conversion)
#    already cached on this Mac:
ls ~/.cache/huggingface/hub/models--Qwen--Qwen3.5-4B/snapshots/*/config.json
```

**Convert (fully offline):**

```bash
BASE=$(dirname ~/.cache/huggingface/hub/models--Qwen--Qwen3.5-4B/snapshots/*/config.json)
HF_HUB_OFFLINE=1 PYTHONPATH=~/src/llama.cpp/gguf-py \
  ~/src/llama.cpp/.venv-convert/bin/python ~/src/llama.cpp/convert_lora_to_gguf.py \
  --base "$BASE" --outtype f16 \
  --outfile packs/ai_cognition_seminar/adapter/nudge_tutor-lora-f16.gguf \
  distil_pipeline_nudge/runs/<slm-id>/model-adapter
```

A rank-64 adapter for Qwen3.5-4B comes out at roughly 160 MB in f16. The same conversion produced a
162 MB file for an earlier Qwen3.5-4B Distil adapter on this machine.

**Run with the adapter:**

```bash
LORA_PATH=packs/ai_cognition_seminar/adapter/nudge_tutor-lora-f16.gguf bash scripts/start_local_llama.sh
```

The script loads the adapter, and the router detects it through `GET /lora-adapters`. Each request then switches
it per call (`"lora": [{"id": 0, "scale": 1.0}]` for the critic, `scale 0.0` for the A/B base column).
The UI label changes from "Base model + narrow role (adapter not loaded)" to "Distilled narrow adapter".

---

## Smoke test after any conversion

1. `curl -s http://127.0.0.1:8081/lora-adapters` lists the adapter.
2. `.venv/bin/python scripts/smoke_test.py` passes, and the telemetry shows `critic_variant = distilled_adapter`.
3. Compare 5-10 rows of the Distil test set (`distil dataset download`) against `slm download-predictions`.
   A large gap means the request shape differs from `model_client.py`. Check the system prompt first.
