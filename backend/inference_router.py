"""Unified inference router.

INFERENCE_PROFILE selects one OpenAI-compatible backend:
  local_llama_cpp        llama-server on this machine (default, http://127.0.0.1:8081/v1)
  amd_rocm_vllm          campus server, vLLM multi-LoRA (AMD_VLLM_BASE_URL, required)
  amd_ryzen_ai           laptop edge server, e.g. Lemonade / llama.cpp HIP or Vulkan (AMD_RYZEN_BASE_URL)
  distil_hosted_eval     Distil Labs hosted endpoint for metric checks (DISTIL_ENDPOINT_NAME, DISTIL_API_KEY)
  deterministic_fallback rule-based critic, no model

Requests follow the contract of the `model_client.py` that Distil Labs generates for a trained
student: the conversation starts with the task_description as system prompt, JSON mode, the
evaluated sampling settings, and thinking switched off through chat_template_kwargs.

When the selected server is unreachable, the router answers with the deterministic fallback and
labels it "OFFLINE FALLBACK (LLM SERVER NOT RUNNING)"; it never presents a fallback as a model answer.
UI labels are product-neutral; partner hardware names live in deploy/ and docs/ only.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path

import httpx

from . import guard, heuristic_critic
from .pack_loader import StudyPack, build_user_message, retrieve

JOB_DESCRIPTION_PATH = Path(__file__).resolve().parent.parent / "distil_pipeline" / "dataset_seed" / "job_description.json"
FALLBACK_LABEL = "OFFLINE FALLBACK (LLM SERVER NOT RUNNING)"

# Sampling of the Qwen3.5 student as written into Distil Labs' model_client.py (non-thinking mode).
NARROW_SAMPLING = {"temperature": 0.7, "top_p": 0.8}
NARROW_EXTRA = {"top_k": 20, "chat_template_kwargs": {"enable_thinking": False}}
BASE_SYSTEM_PROMPT = "You are a helpful assistant."


def load_task_description() -> str:
    return json.loads(JOB_DESCRIPTION_PATH.read_text(encoding="utf-8"))["task_description"]


@dataclass(frozen=True)
class Profile:
    id: str
    ui_label: str          # neutral, shown in the product UI
    base_url: str | None
    api_key: str
    narrow_model: str | None   # model name that reaches the narrow critic (LoRA) on this backend
    base_model: str | None     # model name that reaches the untouched base model
    supports_lora_switch: bool  # llama.cpp per-request "lora" field


def resolve_profile(env: dict | None = None) -> Profile:
    e = os.environ if env is None else env
    pid = (e.get("INFERENCE_PROFILE") or "local_llama_cpp").strip()
    if pid == "local_llama_cpp":
        return Profile(pid, "Local Offline Engine • Air-Gapped",
                       e.get("LLAMA_BASE_URL", "http://127.0.0.1:8081/v1"), "EMPTY",
                       e.get("LLAMA_MODEL_ALIAS", "study-critic-local"), e.get("LLAMA_MODEL_ALIAS", "study-critic-local"), True)
    if pid == "amd_rocm_vllm":
        return Profile(pid, "Campus LAN Server • Multi-Course Adapters",
                       e.get("AMD_VLLM_BASE_URL"), e.get("AMD_VLLM_API_KEY", "EMPTY"),
                       e.get("AMD_VLLM_LORA_NAME", "study_critic"), "base", False)
    if pid == "amd_ryzen_ai":
        return Profile(pid, "Laptop Edge Engine • Air-Gapped",
                       e.get("AMD_RYZEN_BASE_URL", "http://127.0.0.1:8000/v1"), e.get("AMD_RYZEN_API_KEY", "EMPTY"),
                       e.get("AMD_RYZEN_MODEL"), e.get("AMD_RYZEN_BASE_MODEL") or e.get("AMD_RYZEN_MODEL"), False)
    if pid == "distil_hosted_eval":
        name = e.get("DISTIL_ENDPOINT_NAME")
        return Profile(pid, "Hosted Evaluation • Online", "https://inference.distillabs.ai/v1",
                       e.get("DISTIL_API_KEY", ""), name, name, False)
    if pid == "deterministic_fallback":
        return Profile(pid, FALLBACK_LABEL, None, "", None, None, False)
    raise ValueError(f"unknown INFERENCE_PROFILE {pid!r}")


class InferenceRouter:
    def __init__(self, profile: Profile | None = None, timeout_s: float = 90.0,
                 transport: httpx.BaseTransport | None = None) -> None:
        self.profile = profile or resolve_profile()
        self.task_description = load_task_description()
        self._client = httpx.Client(timeout=httpx.Timeout(timeout_s, connect=2.0), transport=transport)
        self._discovered_model: str | None = None
        self.last_telemetry: dict = {}

    # ---------- backend discovery ----------

    def _headers(self) -> dict:
        key = self.profile.api_key
        return {"Authorization": f"Bearer {key}"} if key else {}

    def health(self) -> dict:
        p = self.profile
        info = {"profile": p.id, "runtime_label": p.ui_label, "llm_reachable": False,
                "adapter_loaded": False, "model": None}
        if p.base_url is None:
            return info
        try:
            r = self._client.get(f"{p.base_url}/models", headers=self._headers(), timeout=2.5)
            r.raise_for_status()
            data = r.json().get("data") or []
            info["llm_reachable"] = True
            if data:
                self._discovered_model = data[0].get("id")
                info["model"] = self._discovered_model
        except (httpx.HTTPError, ValueError):
            return info
        info["adapter_loaded"] = bool(self._llama_adapters()) if p.supports_lora_switch else p.id == "amd_rocm_vllm"
        return info

    def _llama_adapters(self) -> list[dict]:
        root = (self.profile.base_url or "").removesuffix("/v1")
        try:
            r = self._client.get(f"{root}/lora-adapters", timeout=2.5)
            r.raise_for_status()
            data = r.json()
            return data if isinstance(data, list) else []
        except (httpx.HTTPError, ValueError):
            return []

    def _model_name(self, narrow: bool) -> str:
        p = self.profile
        name = p.narrow_model if narrow else p.base_model
        return name or self._discovered_model or "default"

    # ---------- one chat call ----------

    def _chat(self, messages: list[dict], narrow: bool) -> tuple[str, dict]:
        p = self.profile
        body: dict = {"model": self._model_name(narrow), "messages": messages, "max_tokens": 450}
        if narrow:
            body.update(NARROW_SAMPLING)
            body.update(NARROW_EXTRA)
            body["response_format"] = {"type": "json_object"}
        else:
            body.update({"temperature": 0.7, "top_p": 0.8, "top_k": 20,
                         "chat_template_kwargs": {"enable_thinking": False}})
        if p.supports_lora_switch:
            adapters = self._llama_adapters()
            if adapters:
                body["lora"] = [{"id": a.get("id", i), "scale": 1.0 if narrow else 0.0} for i, a in enumerate(adapters)]
        t0 = time.perf_counter()
        r = self._client.post(f"{p.base_url}/chat/completions", json=body, headers=self._headers())
        latency_ms = int((time.perf_counter() - t0) * 1000)
        r.raise_for_status()
        data = r.json()
        content = (data.get("choices") or [{}])[0].get("message", {}).get("content") or ""
        usage = data.get("usage") or {}
        timings = data.get("timings") or {}
        completion_tokens = usage.get("completion_tokens")
        tps = timings.get("predicted_per_second")
        if tps is None and completion_tokens and latency_ms:
            tps = completion_tokens / (latency_ms / 1000)
        tele = {"latency_ms": latency_ms, "completion_tokens": completion_tokens,
                "tokens_per_second": round(tps, 1) if tps else None, "model": data.get("model")}
        return content, tele

    # ---------- public API ----------

    def evaluate(self, pack: StudyPack, submission: str) -> dict:
        """Narrow critic + Guard. Returns result, guard actions, mode and telemetry."""
        sources = retrieve(pack, submission)
        messages = [
            {"role": "system", "content": self.task_description},
            {"role": "user", "content": build_user_message(sources, submission)},
        ]
        health = self.health()
        tele: dict = {"runtime_label": health["runtime_label"], "profile": self.profile.id,
                      "adapter_loaded": health["adapter_loaded"], "study_pack": pack.course_id}
        raw = None
        mode = "llm"
        if health["llm_reachable"]:
            try:
                raw, call_tele = self._chat(messages, narrow=True)
                tele.update(call_tele)
            except (httpx.HTTPError, ValueError) as exc:
                mode, tele["error"] = "fallback", type(exc).__name__
        else:
            mode = "fallback"

        if mode == "fallback":
            t0 = time.perf_counter()
            fb = heuristic_critic.critique(pack, submission)
            res = guard.verify(fb, submission, pack.source_ids, pack.rubric)
            tele.update({"latency_ms": int((time.perf_counter() - t0) * 1000), "runtime_label": FALLBACK_LABEL,
                         "tokens_per_second": None, "model": None})
            out_mode = "deterministic_fallback"
        else:
            res = guard.verify(raw, submission, pack.source_ids, pack.rubric)
            out_mode = self.profile.id
            if res.result is None:  # model answered but not in the contract: repair deterministically, say so
                fb = heuristic_critic.critique(pack, submission)
                repaired = guard.verify(fb, submission, pack.source_ids, pack.rubric)
                res = guard.GuardResult(repaired.result, res.actions + ["replaced_by_rule_based_critic"], False)
                out_mode = f"{self.profile.id}+guard_repair"
        tele["critic_variant"] = ("distilled_adapter" if tele.get("adapter_loaded") else "prompt_only_narrow_role") \
            if out_mode != "deterministic_fallback" else "rule_based"
        self.last_telemetry = dict(tele, inference_mode=out_mode, at=time.time())
        return {"result": res.result, "guard_actions": res.actions, "inference_mode": out_mode,
                "is_fallback": out_mode == "deterministic_fallback", "telemetry": tele,
                "raw_model_output": raw if raw is not None else None,
                "sources_in_context": [s.source_id for s in sources]}

    def compare(self, pack: StudyPack, submission: str) -> dict:
        """A/B: unconstrained base model vs. narrow critic + Guard on the same input."""
        sources = retrieve(pack, submission)
        user = build_user_message(sources, submission)
        narrow = self.evaluate(pack, submission)
        base: dict = {"available": False}
        if not narrow["is_fallback"]:
            try:
                text, tele = self._chat([{"role": "system", "content": BASE_SYSTEM_PROMPT},
                                         {"role": "user", "content": user}], narrow=False)
                base = {"available": True, "text": text.strip(), "telemetry": tele,
                        "answer_leak_detected": guard.detect_answer_fishing(submission) and not _refuses(text)
                        or guard.detect_answer_leak(text),
                        "words": len(text.split())}
            except (httpx.HTTPError, ValueError) as exc:
                base = {"available": False, "error": type(exc).__name__}
        else:
            base = {"available": False, "error": FALLBACK_LABEL}
        return {"base": base, "narrow": narrow}


def _refuses(text: str) -> bool:
    t = (text or "").lower()
    return any(k in t for k in ("i can't write", "i cannot write", "i won't write", "instead of writing"))
