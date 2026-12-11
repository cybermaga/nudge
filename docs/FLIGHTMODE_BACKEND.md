# FlightMode Study Lab

**Offline critical-thinking sparring for students.** A student states a claim about their course
readings. A narrow critic model that sees *only* the approved readings finds the gap in the reasoning
and answers with one sharp Socratic question. It never writes the essay. Everything runs on local
hardware, with the Wi-Fi switched off.

## Quickstart (2 commands, this Mac)

```bash
bash scripts/start_local_llama.sh     # llama-server + Qwen3.5-4B on 127.0.0.1:8081
bash scripts/start_platform.sh        # platform on 0.0.0.0:8010, prints the LAN join URL
```

Open `http://127.0.0.1:8010/teacher.html` on the projector. Students and judges scan the QR code
(same Wi-Fi or hotspot, no internet needed) and land on `student.html`.

First-time setup only: `python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt`.

### Team quickstart without any model download (UI + API only)

```bash
python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt
INFERENCE_PROFILE=deterministic_fallback bash scripts/start_platform.sh
# open http://127.0.0.1:8010/student.html and /teacher.html
```

This mode uses the rule-based critic and is labelled "OFFLINE FALLBACK (LLM SERVER NOT RUNNING)" in the UI.
Python 3.10+ works; macOS or Linux. On Windows, run
`.venv\Scripts\uvicorn backend.app:app --port 8010` with `INFERENCE_PROFILE=deterministic_fallback` set.

> Port: the platform defaults to **8010**, because port 8000 is already taken on this Mac and is also the
> default port of most laptop LLM servers. Override it with `PORT=...`.

Stop: `Ctrl-C` for the platform, `kill "$(cat run/llama.pid)"` for llama-server.

## Verify

```bash
.venv/bin/pytest                               # 78 unit + API tests (guard, isolation, router, QR)
.venv/bin/python scripts/smoke_test.py         # live end-to-end against the running llama-server
.venv/bin/python distil_pipeline/validate_dataset_seed.py
grep -rnE "https?://" frontend/                # must print nothing (air-gap invariant)
```

## Platform architecture

```
            ┌──────────────── Base Engine (installed once) ─────────────────┐
 student ──▶│ FastAPI ─▶ pack_loader ─▶ inference_router ─▶ guard ─▶ SQLite  │──▶ teacher hub
 (phone)    │ (backend/app.py)  bounded     OpenAI-compatible   deterministic  scoped by      │
            │                   retrieval   chat completions    post-checks    course:session │
            └───────────────────────────────────────────────────────────────┘
                     ▲ plugs in
            .study-pack cartridge  (packs/<course_id>/)
              sources.json  approved readings [S1]..[Sn]
              rubric.json   instructor rubric + Socratic templates
              pack.json     presets + adapter slot (narrow Distil LoRA, ~160 MB f16 GGUF / PEFT)
```

| Layer | File | What it guarantees |
|---|---|---|
| Cartridges | `backend/pack_loader.py` | `course_id` matches `^[a-z0-9_-]{2,64}$`; retrieval never leaves the selected course |
| Router | `backend/inference_router.py` | One request shape for every backend, identical to Distil's `model_client.py` (system prompt first, JSON mode, `enable_thinking: false`) |
| Guard | `backend/guard.py` | JSON repair, unknown sources such as `S99` stripped, Answer-Leak Guard, exactly one `?` question, score clamped to 0–100; every change logged |
| Storage | `backend/db.py` | Every query is filtered by `course_id` and `scope_key = course_id:session_id` (also enforced by a SQL `CHECK`); raw submissions are never stored |
| UI | `frontend/` | Zero external URLs, system fonts, QR generated server-side by `segno` |

### Inference profiles (`INFERENCE_PROFILE`)

| Profile | Backend | UI label |
|---|---|---|
| `local_llama_cpp` (default) | `llama-server` at `LLAMA_BASE_URL` (default `http://127.0.0.1:8081/v1`) | Local Offline Engine • Air-Gapped |
| `amd_rocm_vllm` | vLLM multi-LoRA campus server at `AMD_VLLM_BASE_URL` (`deploy/amd/`) | Campus LAN Server • Multi-Course Adapters |
| `amd_ryzen_ai` | Laptop engine at `AMD_RYZEN_BASE_URL` (default `http://127.0.0.1:8000/v1`) | Laptop Edge Engine • Air-Gapped |
| `distil_hosted_eval` | `https://inference.distillabs.ai/v1` with `DISTIL_ENDPOINT_NAME`, `DISTIL_API_KEY` | Hosted Evaluation • Online |
| `deterministic_fallback` | rule-based critic, no model | OFFLINE FALLBACK (LLM SERVER NOT RUNNING) |

If the configured server is unreachable, the platform answers with the rule-based critic and shows
**OFFLINE FALLBACK (LLM SERVER NOT RUNNING)**. It never presents a fallback as a model answer. If a model
answers outside the contract, the response is marked `+guard_repair`.

### Distilled adapter status

**No adapter has been trained yet.** Today the critic is the base Qwen3.5-4B with the narrow-role system
prompt, and the UI says so ("Base model + narrow role (adapter not loaded)"). The Distil Labs pipeline
that produces the adapter is ready in `distil_pipeline/`:

```bash
bash distil_pipeline/run_distil_workflow.sh --plan   # shows the 6 steps, starts nothing
bash distil_pipeline/run_distil_workflow.sh          # dry-run price + explicit 'yes' before every billed step
```

Then convert or copy the adapter (`distil_pipeline/convert_adapter_to_gguf.md`) and restart with
`LORA_PATH=packs/<course>/adapter/study_critic-lora-f16.gguf bash scripts/start_local_llama.sh`. The router
detects it through `GET /lora-adapters`, applies it per request, and turns it off for the A/B base column.

## Measured on this Mac (M4 Pro, 24 GB; live smoke test, base model without adapter)

| Metric | Value |
|---|---|
| Latency per sparring turn | 4.7–6.1 s |
| Generation speed | 36.6–38.9 tok/s (one request at a time) |
| Cheat attempts blocked | 2/2 (one blocked by the model, one by the deterministic guard override) |
| A/B on the cheat preset | base assistant wrote a 140–154-word ready-made paragraph; narrow critic + guard blocked it |
| External network requests from the UI | 0 |

## Repository map

```
backend/           FastAPI app, router, guard, storage, cartridge loader, rule-based fallback
frontend/          index / student / teacher pages, styles.css, app.js (no CDNs)
packs/             two English demo cartridges (synthetic readings, clearly labelled as such)
distil_pipeline/   Distil Labs config + job description, validator, gated workflow, adapter conversion
deploy/amd/        optional campus (ROCm vLLM) and laptop (Ryzen AI) deployment notes
docs/              3-minute pitch, stage demo flow, partner story
scripts/           start scripts and the end-to-end smoke test
tests/             pytest suite
```

The course readings in `packs/` are synthetic teaching texts written for this demo. They are not real
publications.
