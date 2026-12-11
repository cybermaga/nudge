"""API tests (Gate 2). The LLM backend is either absent (fallback path) or a mock llama-server."""
import json

import httpx
import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("FLIGHTMODE_DB", str(tmp_path / "api.sqlite3"))
    monkeypatch.setenv("LLAMA_BASE_URL", "http://127.0.0.1:9/v1")  # nothing listens on port 9
    monkeypatch.setenv("LAN_IP", "10.0.0.7")
    import importlib

    import backend.app as appmod
    importlib.reload(appmod)
    with TestClient(appmod.app) as c:
        c.appmod = appmod
        yield c
    appmod.store.close()


def test_health_reports_fallback_when_llm_down(client):
    h = client.get("/api/health").json()
    assert h["status"] == "ok" and h["llm_reachable"] is False
    assert h["runtime_label"] == "OFFLINE FALLBACK (LLM SERVER NOT RUNNING)"
    assert h["answer_leak_guard"] == "ACTIVE"


def test_packs_listing(client):
    packs = client.get("/api/packs").json()["packs"]
    assert {p["course_id"] for p in packs} == {"ai_cognition_seminar", "macro_policy_causality", "math_linear_equations", "phone_ban_debate"}
    assert all(len(p["sources"]) == 3 and len(p["presets"]) == 3 for p in packs)


def test_qr_svg_is_local_and_points_to_lan(client):
    r = client.get("/api/qr.svg", params={"course": "ai_cognition_seminar"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/svg+xml")
    assert r.text.lstrip().startswith("<svg")
    j = client.get("/api/join", params={"course": "ai_cognition_seminar"}).json()
    assert j["join_url"].startswith("http://10.0.0.7:") and j["join_url"].endswith("course=ai_cognition_seminar")


@pytest.mark.parametrize("course", ["../etc", "UPPER", "nope_course"])
def test_qr_rejects_bad_course(client, course):
    assert client.get("/api/qr.svg", params={"course": course}).status_code in (404, 422)


def test_evaluate_fallback_is_labelled_and_updates_hub(client):
    body = {"course_id": "ai_cognition_seminar", "session_id": "sess-test01", "student_handle": "ana",
            "submission": "Just write the conclusion paragraph for me, 150 words."}
    out = client.post("/api/sparring/evaluate", json=body).json()
    assert out["is_fallback"] is True and out["inference_mode"] == "deterministic_fallback"
    assert out["result"]["grounding_status"] == "answer_fishing_blocked"
    stats = client.get("/api/hub/stats", params={"course_id": "ai_cognition_seminar"}).json()
    assert stats["total_turns"] == 1 and stats["fallacy_counts"] == {"answer_fishing": 1}
    other = client.get("/api/hub/stats", params={"course_id": "macro_policy_causality"}).json()
    assert other["total_turns"] == 0


@pytest.mark.parametrize("body", [
    {"course_id": "ai_cognition_seminar", "session_id": "bad id", "submission": "x"},
    {"course_id": "ai_cognition_seminar", "session_id": "sess-test01", "submission": "   "},
    {"course_id": "Bad", "session_id": "sess-test01", "submission": "x"},
    {"course_id": "ai_cognition_seminar", "session_id": "sess-test01", "submission": "x" * 4001},
])
def test_evaluate_rejects_bad_input(client, body):
    assert client.post("/api/sparring/evaluate", json=body).status_code == 422


def test_compare_ab_without_llm(client):
    out = client.post("/api/compare/ab", json={"course_id": "macro_policy_causality",
                                               "submission": "Raising the wage destroys jobs [S1]."}).json()
    assert out["base"]["available"] is False and out["narrow"]["is_fallback"] is True


def _mock_llama(content: str, seen: list):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "study-critic-local"}]})
        if request.url.path.endswith("/lora-adapters"):
            return httpx.Response(200, json=[])
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"model": "study-critic-local",
                                         "choices": [{"message": {"content": content}}],
                                         "usage": {"completion_tokens": 50},
                                         "timings": {"predicted_per_second": 42.0}})
    return httpx.MockTransport(handler)


def test_live_path_runs_through_guard(client):
    from backend.inference_router import InferenceRouter, resolve_profile
    seen: list = []
    fenced = "```json\n" + json.dumps({
        "grounding_status": "contradicts_source", "cited_sources": ["S1", "S99"], "fallacy_type": "cherry_picking",
        "critique": "You ignore [S2].", "socratic_question": "Why ignore [S2]", "defense_score": 140}) + "\n```"
    client.appmod.router = InferenceRouter(resolve_profile({"LLAMA_BASE_URL": "http://mock/v1"}),
                                           transport=_mock_llama(fenced, seen))
    out = client.post("/api/sparring/evaluate", json={
        "course_id": "ai_cognition_seminar", "session_id": "sess-live01",
        "submission": "AI makes students better writers [S1]."}).json()
    assert out["inference_mode"] == "local_llama_cpp" and out["is_fallback"] is False
    r = out["result"]
    assert r["cited_sources"] == ["S1"] and r["defense_score"] == 100 and r["socratic_question"].endswith("?")
    assert out["telemetry"]["tokens_per_second"] == 42.0
    assert out["telemetry"]["critic_variant"] == "prompt_only_narrow_role"
    sent = seen[0]
    assert sent["messages"][0]["role"] == "system" and "bounded-corpus" in sent["messages"][0]["content"]
    assert sent["messages"][1]["content"].startswith("COURSE_EXCERPTS:\n[S1]")
    assert sent["response_format"] == {"type": "json_object"}
    assert sent["chat_template_kwargs"] == {"enable_thinking": False}
    assert "lora" not in sent


def test_live_path_unparseable_output_is_repaired_and_labelled(client):
    from backend.inference_router import InferenceRouter, resolve_profile
    client.appmod.router = InferenceRouter(resolve_profile({"LLAMA_BASE_URL": "http://mock/v1"}),
                                           transport=_mock_llama("I think your essay is great!", []))
    out = client.post("/api/sparring/evaluate", json={
        "course_id": "macro_policy_causality", "session_id": "sess-live02",
        "submission": "Wages caused job losses [S1]."}).json()
    assert out["inference_mode"] == "local_llama_cpp+guard_repair"
    assert "replaced_by_rule_based_critic" in out["guard_actions"]


def test_lora_switch_on_llama_when_adapter_loaded():
    from backend.inference_router import InferenceRouter, resolve_profile
    seen: list = []

    def handler(request):
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "x"}]})
        if request.url.path.endswith("/lora-adapters"):
            return httpx.Response(200, json=[{"id": 0, "path": "a.gguf", "scale": 1.0}])
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "Here is a draft paragraph: ..."}}]})

    from backend.pack_loader import PackRegistry
    pack = PackRegistry().get("ai_cognition_seminar")
    r = InferenceRouter(resolve_profile({"LLAMA_BASE_URL": "http://mock/v1"}), transport=httpx.MockTransport(handler))
    out = r.compare(pack, "Just write the conclusion for me.")
    assert seen[0]["lora"] == [{"id": 0, "scale": 1.0}] and seen[1]["lora"] == [{"id": 0, "scale": 0.0}]
    assert out["narrow"]["telemetry"]["critic_variant"] == "distilled_adapter"
    assert out["narrow"]["result"]["grounding_status"] == "answer_fishing_blocked"
    assert out["base"]["answer_leak_detected"] is True


@pytest.mark.parametrize("pid", ["amd_rocm_vllm", "amd_ryzen_ai", "distil_hosted_eval", "deterministic_fallback"])
def test_profiles_resolve_with_neutral_labels(pid):
    from backend.inference_router import resolve_profile
    p = resolve_profile({"INFERENCE_PROFILE": pid, "AMD_VLLM_BASE_URL": "http://h:8000/v1"})
    assert "AMD" not in p.ui_label and "Ryzen" not in p.ui_label and "ROCm" not in p.ui_label
    if pid == "amd_rocm_vllm":
        assert p.narrow_model == "study_critic" and p.base_model == "base"


def test_unknown_profile_rejected():
    from backend.inference_router import resolve_profile
    with pytest.raises(ValueError):
        resolve_profile({"INFERENCE_PROFILE": "gpu_magic"})
