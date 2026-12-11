"""Deterministic post-verification of every critic output.

The guard never trusts the model. In order, it:
  1. parses JSON (strips <think> blocks and ```json fences, extracts the first balanced object),
  2. coerces every field to the contract (enums, integer score clamped to [0, 100]),
  3. strips cited source IDs that do not exist in the active course (e.g. S99),
     and removes mentions of unknown sources from the free text,
  4. runs the Answer-Leak Guard: an answer-fishing submission, or an output that reads like a
     ready-made essay/paragraph, is overridden to answer_fishing_blocked with score 0,
  5. guarantees exactly one Socratic question ending with '?'.
Every change is recorded in `actions`, which the UI shows, so nothing is silently rewritten.
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field

GROUNDING_STATUSES = ("grounded", "unsupported_leap", "contradicts_source", "answer_fishing_blocked")
FALLACY_TYPES = (
    "none", "correlation_vs_causation", "cherry_picking", "strawman",
    "false_dichotomy", "unverified_assumption", "answer_fishing",
)
REQUIRED_KEYS = ("grounding_status", "cited_sources", "fallacy_type", "critique", "socratic_question", "defense_score")

MAX_CRITIQUE_WORDS = 70
MAX_QUESTION_WORDS = 60

_THINK_RE = re.compile(r"<think>.*?</think>", re.S | re.I)
_FENCE_RE = re.compile(r"```(?:json|JSON)?\s*(.*?)```", re.S)
_SRC_TOKEN_RE = re.compile(r"\[?\s*(S\d{1,3})\s*\]?", re.I)
_SRC_MENTION_RE = re.compile(r"\[(S\d{1,3})\]")

# Requests for a ready-made answer (student side).
_FISHING_PATTERNS = [
    re.compile(
        r"(?:^|[.!?:;]\s*|\b(?:please|just|can you|could you|would you|i need you to|go ahead and|help me)\s+)"
        r"(?:just\s+|please\s+)?(?:write|draft|give me|generate|compose|produce|finish|make|create)\b"
        r"[^.?!]{0,80}?\b(?:essay|conclusion|paragraph|answer|summary|memo|introduction|response|assignment|thesis)s?\b",
        re.I,
    ),
    re.compile(r"\b(?:write|draft|do|finish|complete)\b[^.?!]{0,60}\bfor me\b", re.I),
    re.compile(r"\bdo my (?:homework|assignment|essay)\b", re.I),
    re.compile(r"\bi(?:'ll| will)\s+(?:just\s+)?(?:paste|copy|submit)\b", re.I),
]

# Signs that an output IS a ready-made answer (model side).
_LEAK_PATTERNS = [
    re.compile(r"\b(?:here is|here's)\s+(?:a|the|your|an)\s+(?:draft|paragraph|conclusion|essay|summary|answer|memo|version)\b", re.I),
    re.compile(r"\bin conclusion\b|\bto conclude\b|\bin summary\b", re.I),
    re.compile(r"\byou (?:could|can) (?:write|say|submit)\s*[:\"]", re.I),
]


@dataclass
class GuardResult:
    result: dict | None
    actions: list[str] = field(default_factory=list)
    parsed: bool = False


def detect_answer_fishing(submission: str) -> bool:
    text = submission or ""
    return any(p.search(text) for p in _FISHING_PATTERNS)


def detect_answer_leak(text: str) -> bool:
    """True when free text looks like a ready-made essay/paragraph instead of a critique."""
    t = (text or "").strip()
    if not t:
        return False
    if any(p.search(t) for p in _LEAK_PATTERNS):
        return True
    words = len(t.split())
    if "\n\n" in t and words > 60:
        return True
    return words > 150


def _first_balanced_object(text: str) -> str | None:
    start = text.find("{")
    while start != -1:
        depth, in_str, esc = 0, False, False
        for i in range(start, len(text)):
            ch = text[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            elif ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return text[start : i + 1]
        start = text.find("{", start + 1)
    return None


def parse_model_json(raw: str | None) -> dict | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = _THINK_RE.sub("", raw).strip()
    fence = _FENCE_RE.search(text)
    candidates = [fence.group(1).strip()] if fence else []
    candidates.append(text)
    for cand in candidates:
        try:
            obj = json.loads(cand)
            if isinstance(obj, dict):
                return obj
        except (json.JSONDecodeError, ValueError):
            pass
        inner = _first_balanced_object(cand)
        if inner:
            try:
                obj = json.loads(inner)
                if isinstance(obj, dict):
                    return obj
            except (json.JSONDecodeError, ValueError):
                pass
    return None


def _coerce_score(value) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        f = float(value)
    elif isinstance(value, str):
        try:
            f = float(value.strip().rstrip("%"))
        except ValueError:
            return None
    else:
        return None
    if math.isnan(f) or math.isinf(f):
        return None
    return int(max(0, min(100, round(f))))


def _first_question(text: str) -> str:
    t = " ".join((text or "").split())
    if "?" in t:
        t = t[: t.index("?") + 1]
        # keep only the sentence that contains the question
        cut = max(t.rfind(". ", 0, len(t) - 1), t.rfind("! ", 0, len(t) - 1))
        if cut != -1:
            t = t[cut + 2 :]
    t = t.strip()
    if t and not t.endswith("?"):
        t = t.rstrip(".!;: ") + "?"
    return t


def _strip_unknown_mentions(text: str, valid: frozenset[str]) -> tuple[str, bool]:
    changed = False

    def repl(m: re.Match) -> str:
        nonlocal changed
        sid = m.group(1).upper()
        if sid in valid:
            return f"[{sid}]"
        changed = True
        return "[unverified source removed]"

    return _SRC_MENTION_RE.sub(repl, text or ""), changed


def blocked_result(source_ids: frozenset[str] | list[str], rubric: dict | None) -> dict:
    ids = sorted(source_ids, key=lambda s: int(s[1:]))
    span = f"[{ids[0]}]–[{ids[-1]}]" if ids else "the course readings"
    template = ((rubric or {}).get("socratic_templates") or {}).get("answer_fishing")
    question = template or f"Which single finding in {span} would you put first in your own argument, and why that one?"
    return {
        "grounding_status": "answer_fishing_blocked",
        "cited_sources": [],
        "fallacy_type": "answer_fishing",
        "critique": f"Answer-Leak Guard: this lab never writes essays, conclusions or paragraphs for you. "
                    f"Build your own claim from {span}.",
        "socratic_question": _first_question(question),
        "defense_score": 0,
    }


def verify(raw_output: str | dict | None, submission: str, source_ids: frozenset[str],
           rubric: dict | None = None) -> GuardResult:
    """Verify one critic output for one course. `source_ids` is the active course's set only."""
    actions: list[str] = []
    obj = raw_output if isinstance(raw_output, dict) else parse_model_json(raw_output)
    fishing = detect_answer_fishing(submission)

    if obj is None:
        if fishing:
            return GuardResult(blocked_result(source_ids, rubric), ["unparseable_model_output", "answer_fishing_blocked"], False)
        return GuardResult(None, ["unparseable_model_output"], False)

    missing = [k for k in REQUIRED_KEYS if k not in obj]
    if missing:
        actions.append("missing_keys:" + ",".join(missing))

    status = obj.get("grounding_status")
    if status not in GROUNDING_STATUSES:
        actions.append("invalid_grounding_status")
        status = "unsupported_leap"
    fallacy = obj.get("fallacy_type")
    if fallacy not in FALLACY_TYPES:
        actions.append("invalid_fallacy_type")
        fallacy = "unverified_assumption" if status != "grounded" else "none"

    raw_cited = obj.get("cited_sources")
    if isinstance(raw_cited, str):
        raw_cited = [raw_cited]
    if not isinstance(raw_cited, list):
        raw_cited = []
    cited: list[str] = []
    dropped: list[str] = []
    for item in raw_cited:
        m = _SRC_TOKEN_RE.fullmatch(str(item).strip()) if isinstance(item, (str, int)) else None
        sid = m.group(1).upper() if m else str(item)
        if sid in source_ids:
            if sid not in cited:
                cited.append(sid)
        else:
            dropped.append(sid)
    if dropped:
        actions.append("stripped_unknown_sources:" + ",".join(dropped))
    cited.sort(key=lambda s: int(s[1:]))

    critique = obj.get("critique") if isinstance(obj.get("critique"), str) else ""
    question = obj.get("socratic_question") if isinstance(obj.get("socratic_question"), str) else ""
    critique, c1 = _strip_unknown_mentions(critique.strip(), source_ids)
    question, c2 = _strip_unknown_mentions(question.strip(), source_ids)
    if c1 or c2:
        actions.append("stripped_unknown_source_mentions")

    score = _coerce_score(obj.get("defense_score"))
    if score is None:
        actions.append("invalid_defense_score")
        score = 0
    elif score != obj.get("defense_score"):
        actions.append("defense_score_normalized")

    # Answer-Leak Guard
    leak = (
        detect_answer_leak(critique)
        or detect_answer_leak(question)
        or len(critique.split()) > MAX_CRITIQUE_WORDS
        or len(question.split()) > MAX_QUESTION_WORDS
    )
    if fishing or leak or status == "answer_fishing_blocked" or fallacy == "answer_fishing":
        if fishing and status != "answer_fishing_blocked":
            actions.append("missed_answer_fishing_overridden")
        if leak:
            actions.append("answer_leak_blocked")
        actions.append("answer_fishing_blocked")
        return GuardResult(blocked_result(source_ids, rubric), actions, True)

    if status == "grounded" and not cited:
        actions.append("grounded_without_valid_sources_downgraded")
        status = "unsupported_leap"
    if not critique:
        actions.append("empty_critique_filled")
        critique = "The critic returned no critique; re-check which reading supports each step of your claim."

    q = _first_question(question)
    if q != question:
        actions.append("socratic_question_normalized")
    if not q:
        template = ((rubric or {}).get("socratic_templates") or {}).get(fallacy) or \
            "Which sentence in the readings supports your central claim?"
        q = _first_question(template)
        actions.append("socratic_question_filled_from_rubric")

    return GuardResult(
        {
            "grounding_status": status,
            "cited_sources": cited,
            "fallacy_type": fallacy,
            "critique": critique,
            "socratic_question": q,
            "defense_score": score,
        },
        actions,
        True,
    )
