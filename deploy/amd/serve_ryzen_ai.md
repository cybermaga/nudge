# Solo flight mode: the same `.study-pack` on an AMD Ryzen AI laptop

The platform needs one thing from the laptop: an OpenAI-compatible `/v1/chat/completions`
endpoint on localhost. Two ways to get it on Ryzen AI hardware:

| Option | Engine | Good for |
|---|---|---|
| **Lemonade Server** (AMD's local LLM server, OpenAI-compatible) | llama.cpp with Vulkan or ROCm, and NPU/hybrid builds for supported models | Easiest install on Windows Ryzen AI laptops |
| **llama.cpp `llama-server`** built with HIP (ROCm) or Vulkan | Same GGUF files as the Mac demo | Exact parity with `scripts/start_local_llama.sh`, Linux or Windows |

> Status: not executed on Ryzen AI hardware during development. The model names and flags below
> must be checked against the installed Lemonade/llama.cpp version before an event.

## Option 1: llama.cpp (HIP or Vulkan build)

Use the same files as on the Mac: base `Qwen3.5-4B-Q4_K_M.gguf` (or `Qwen3.5-0.8B` for low-power
laptops) plus the cartridge's `adapter/study_critic-lora-f16.gguf`.

```bash
llama-server -m Qwen3.5-4B-Q4_K_M.gguf \
  --lora packs/ai_cognition_seminar/adapter/study_critic-lora-f16.gguf \
  --host 127.0.0.1 --port 8000 -c 8192 -np 1 -ngl 99 --flash-attn on --jinja
```

Note: an adapter trained on Qwen3.5-4B only works on Qwen3.5-4B. A 0.8B laptop needs its own
Distil run with `student_model_name: Qwen3.5-0.8B`.

## Option 2: Lemonade Server

1. Install Lemonade Server and pull a Qwen3.5 GGUF model with its model manager.
2. Start it. By default it serves an OpenAI-compatible API under `http://localhost:8000/api/v1`.
   Use whatever base URL your version prints.
3. List the model names it serves: `curl http://localhost:8000/api/v1/models`.

Custom LoRA adapters may not be loadable in every Lemonade build. In that case run Option 1 for the
distilled critic, and use Lemonade for the prompt-only narrow role.

## Point the platform at the laptop engine

```bash
# llama.cpp (Option 1): http://127.0.0.1:8000/v1
# Lemonade  (Option 2): the base URL Lemonade prints, typically ending in /api/v1
INFERENCE_PROFILE=amd_ryzen_ai \
AMD_RYZEN_BASE_URL=http://127.0.0.1:8000/v1 \
AMD_RYZEN_MODEL=<name from /v1/models>   # optional: the router uses the first listed model otherwise
PORT=8010 bash scripts/start_platform.sh
```

Keep `PORT` different from the engine's port. The UI shows the neutral label
"Laptop Edge Engine • Air-Gapped". Partner branding stays in these deploy docs only.
