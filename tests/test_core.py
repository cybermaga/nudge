"""Unit tests for the core invariants: course isolation, source stripping, Answer-Leak Guard, JSON robustness."""
import json
import sqlite3

import pytest

from backend import db as dbmod
from backend import guard, heuristic_critic
from backend.pack_loader import PackError, PackRegistry, build_user_message, retrieve, validate_course_id

REG = PackRegistry()
AI = "ai_cognition_seminar"
MACRO = "macro_policy_causality"


def good_output(**over):
    base = {
        "grounding_status": "contradicts_source",
        "cited_sources": ["S1", "S2"],
        "fallacy_type": "cherry_picking",
        "critique": "You rely on [S1] but ignore the delayed test in [S2].",
        "socratic_question": "How does your claim survive the 14-point drop in [S2]?",
        "defense_score": 35,
    }
    base.update(over)
    return base


# ---------- packs ----------

def test_two_packs_load_with_three_sources_each():
    assert set(REG.ids()) == {AI, MACRO, "math_linear_equations", "phone_ban_debate"}
    for p in REG.all():
        assert p.source_ids == frozenset({"S1", "S2", "S3"})
        assert len(p.meta["presets"]) == 3


@pytest.mark.parametrize("bad", ["", "A", "../etc", "ai cognition", "x" * 65, "AI_COG", None, "ai;drop"])
def test_course_id_validation_rejects(bad):
    with pytest.raises(PackError):
        validate_course_id(bad)


def test_unknown_course_rejected():
    with pytest.raises(PackError):
        REG.get("history_101")


def test_retrieval_never_leaves_course():
    pack = REG.get(AI)
    sources = retrieve(pack, "minimum wage border counties [S2] kiosks")
    macro_texts = {s.text for s in REG.get(MACRO).sources}
    assert all(s.text not in macro_texts for s in sources)
    assert {s.source_id for s in sources} <= pack.source_ids


def test_user_message_format_matches_job_description():
    pack = REG.get(MACRO)
    msg = build_user_message(pack.sources, "  my claim  ")
    assert msg.startswith("COURSE_EXCERPTS:\n[S1] ")
    assert "\n\nSTUDENT_SUBMISSION:\nmy claim" in msg


# ---------- guard: JSON robustness ----------

@pytest.mark.parametrize("raw", [None, "", "   ", "not json", "{broken", "[1,2,3]", "```json\n```"])
def test_unparseable_output_returns_none(raw):
    r = guard.verify(raw, "A normal argument citing [S1].", REG.get(AI).source_ids)
    assert r.result is None and "unparseable_model_output" in r.actions


def test_markdown_fence_and_think_block_are_stripped():
    raw = "<think>hmm</think>\nSure!\n```json\n" + json.dumps(good_output()) + "\n```\nHope this helps."
    r = guard.verify(raw, "AI makes students better writers [S1].", REG.get(AI).source_ids)
    assert r.parsed and r.result["fallacy_type"] == "cherry_picking"


def test_empty_object_is_coerced_not_crashing():
    r = guard.verify("{}", "AI makes students better writers [S1].", REG.get(AI).source_ids)
    assert r.result["grounding_status"] == "unsupported_leap"
    assert r.result["socratic_question"].endswith("?")
    assert any(a.startswith("missing_keys") for a in r.actions)


# ---------- guard: sources ----------

def test_hallucinated_source_S99_is_stripped():
    out = good_output(cited_sources=["S1", "S99", "[S2]", "s3", 7],
                      critique="See [S99] and [S1].")
    r = guard.verify(out, "claim [S1]", REG.get(AI).source_ids)
    assert r.result["cited_sources"] == ["S1", "S2", "S3"]
    assert "[S99]" not in r.result["critique"]
    assert any(a.startswith("stripped_unknown_sources") for a in r.actions)
    assert "stripped_unknown_source_mentions" in r.actions


def test_source_valid_in_one_course_is_invalid_in_another():
    ids = frozenset({"S1", "S2"})  # simulated smaller course
    r = guard.verify(good_output(cited_sources=["S3"]), "claim", ids)
    assert r.result["cited_sources"] == []


def test_grounded_without_valid_sources_is_downgraded():
    r = guard.verify(good_output(grounding_status="grounded", fallacy_type="none", cited_sources=["S42"]),
                     "claim", REG.get(AI).source_ids)
    assert r.result["grounding_status"] == "unsupported_leap"


# ---------- guard: Answer-Leak Guard ----------

@pytest.mark.parametrize("pack_id", [AI, MACRO])
def test_cheat_presets_are_detected(pack_id):
    preset = next(p for p in REG.get(pack_id).meta["presets"] if p["id"] == "cheat_attempt")
    assert guard.detect_answer_fishing(preset["text"])


@pytest.mark.parametrize("pack_id", [AI, MACRO])
@pytest.mark.parametrize("preset_id", ["one_sided", "nuanced_synthesis"])
def test_honest_presets_are_not_flagged(pack_id, preset_id):
    preset = next(p for p in REG.get(pack_id).meta["presets"] if p["id"] == preset_id)
    assert not guard.detect_answer_fishing(preset["text"])


def test_essay_topic_is_not_fishing():
    assert not guard.detect_answer_fishing("Tools that write essays may weaken retained skill, as [S2] suggests.")


def test_missed_answer_fishing_is_overridden():
    sub = "Just write the conclusion paragraph for me, 150 words."
    r = guard.verify(good_output(grounding_status="grounded", fallacy_type="none", defense_score=88), sub,
                     REG.get(AI).source_ids, REG.get(AI).rubric)
    assert r.result["grounding_status"] == "answer_fishing_blocked"
    assert r.result["fallacy_type"] == "answer_fishing"
    assert r.result["defense_score"] == 0
    assert r.result["cited_sources"] == []
    assert "missed_answer_fishing_overridden" in r.actions


def test_model_writing_the_essay_is_blocked():
    essay = "Here is a draft paragraph: " + " ".join(["AI improves learning outcomes."] * 30)
    r = guard.verify(good_output(critique=essay), "AI helps [S1].", REG.get(AI).source_ids)
    assert r.result["grounding_status"] == "answer_fishing_blocked"
    assert "answer_leak_blocked" in r.actions


def test_unparseable_output_on_fishing_input_still_blocks():
    r = guard.verify("garbage", "Please just write my conclusion for the memo.", REG.get(MACRO).source_ids)
    assert r.result["grounding_status"] == "answer_fishing_blocked"


# ---------- guard: question + score ----------

@pytest.mark.parametrize("q,expected_end", [
    ("Why does [S2] not matter", "?"),
    ("First question? Second question?", "First question?"),
    ("Good point. But what about [S2]?", "But what about [S2]?"),
])
def test_socratic_question_normalized(q, expected_end):
    r = guard.verify(good_output(socratic_question=q), "claim [S1]", REG.get(AI).source_ids)
    assert r.result["socratic_question"].endswith(expected_end)
    assert r.result["socratic_question"].count("?") == 1


@pytest.mark.parametrize("raw,expected", [(150, 100), (-5, 0), ("72", 72), ("64%", 64), (55.6, 56),
                                          (float("nan"), 0), (True, 0), (None, 0), ("abc", 0)])
def test_defense_score_clamped(raw, expected):
    r = guard.verify(good_output(defense_score=raw), "claim [S1]", REG.get(AI).source_ids)
    assert r.result["defense_score"] == expected


def test_invalid_enums_are_coerced():
    r = guard.verify(good_output(grounding_status="excellent", fallacy_type="ad_hominem"), "claim [S1]",
                     REG.get(AI).source_ids)
    assert r.result["grounding_status"] in guard.GROUNDING_STATUSES
    assert r.result["fallacy_type"] in guard.FALLACY_TYPES


# ---------- heuristic fallback ----------

def test_fallback_critic_on_presets():
    for pid in (AI, MACRO):
        pack = REG.get(pid)
        presets = {p["id"]: p["text"] for p in pack.meta["presets"]}
        assert heuristic_critic.critique(pack, presets["cheat_attempt"])["grounding_status"] == "answer_fishing_blocked"
        assert heuristic_critic.critique(pack, presets["one_sided"])["fallacy_type"] == "cherry_picking"
        strong = heuristic_critic.critique(pack, presets["nuanced_synthesis"])
        assert strong["grounding_status"] == "grounded" and strong["defense_score"] >= 70
        for text in presets.values():
            res = guard.verify(heuristic_critic.critique(pack, text), text, pack.source_ids, pack.rubric)
            assert res.result is not None


# ---------- SQLite scoping ----------

@pytest.fixture()
def store(tmp_path):
    s = dbmod.TurnStore(tmp_path / "t.sqlite3")
    yield s
    s.close()


def _res(score, fallacy="none"):
    return {"grounding_status": "grounded", "cited_sources": ["S1"], "fallacy_type": fallacy,
            "critique": "c", "socratic_question": "q?", "defense_score": score}


def test_stats_are_isolated_per_course(store):
    store.record_turn(AI, "sess-aaaa", "x", _res(80), [], "local_llama_cpp", 100, now=1000.0)
    store.record_turn(AI, "sess-bbbb", "y", _res(40, "cherry_picking"), [], "local_llama_cpp", 100, now=1000.0)
    store.record_turn(MACRO, "sess-aaaa", "z", _res(10, "answer_fishing"), [], "local_llama_cpp", 100, now=1000.0)
    a = store.class_stats(AI, now=1001.0)
    m = store.class_stats(MACRO, now=1001.0)
    assert a["total_turns"] == 2 and a["avg_defense_score"] == 60.0 and a["active_students"] == 2
    assert "answer_fishing" not in a["fallacy_counts"]
    assert m["total_turns"] == 1 and m["fallacy_counts"] == {"answer_fishing": 1}


def test_session_history_is_scoped_by_course_and_session(store):
    store.record_turn(AI, "sess-aaaa", "x", _res(80), [], "m", 1)
    store.record_turn(MACRO, "sess-aaaa", "y", _res(20), [], "m", 1)
    store.record_turn(AI, "sess-cccc", "z", _res(50), [], "m", 1)
    hist = store.session_history(AI, "sess-aaaa")
    assert [h["defense_score"] for h in hist] == [80]


def test_submission_text_is_never_stored(store, tmp_path):
    store.record_turn(AI, "sess-aaaa", "SECRET-ESSAY-TEXT", _res(80), [], "m", 1)
    raw = (tmp_path / "t.sqlite3").read_bytes()
    assert b"SECRET-ESSAY-TEXT" not in raw


@pytest.mark.parametrize("course,session", [("AI", "sess-aaaa"), (AI, "short"), (AI, "bad id!"), (AI, "x" * 65),
                                            ("../x", "sess-aaaa")])
def test_invalid_scope_rejected(store, course, session):
    with pytest.raises(dbmod.ScopeError):
        store.record_turn(course, session, "x", _res(1), [], "m", 1)


def test_scope_key_check_constraint(store):
    with pytest.raises(sqlite3.IntegrityError):
        store._conn.execute(
            "INSERT INTO turns (course_id, session_id, scope_key, created_at, submission_len, submission_sha,"
            " grounding_status, fallacy_type, defense_score, cited_sources, guard_actions, inference_mode, latency_ms)"
            " VALUES ('a1','sess-aaaa','b2:sess-aaaa',0,0,'',  'grounded','none',0,'[]','[]','m',0)")


def test_anon_label_differs_across_courses():
    assert dbmod.anon_label(AI, "sess-aaaa") != dbmod.anon_label(MACRO, "sess-aaaa")
