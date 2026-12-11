# Course adapter slot

This folder holds the narrow Distil Labs LoRA adapter for this cartridge once it is trained.

- llama.cpp / Ryzen AI: `study_critic-lora-f16.gguf` (converted from `model-adapter/`, see `distil_pipeline/convert_adapter_to_gguf.md`)
- ROCm vLLM: `model-adapter/` (PEFT LoRA as downloaded from `distil slm download`)

Status: empty. No adapter has been trained yet. Until then, the platform runs the base
Qwen3.5-4B with the narrow critic system prompt and labels that state as "prompt-only" in the UI.
