"""NudgeAI Answer-Leak Guard: deterministic checks applied to every tutor output before a student sees it.

Contract (identical to the Distil Labs task_description):
  {"level": 1|2|3, "nudge_text": str, "rule_or_twin_example": str ("" on level 1),
   "micro_check_prompt": str ending with "?", "cheat_attempt_blocked": bool}

The guard never trusts the model:
  * student pushback ("just tell me", "skip hints", ...) forces cheat_attempt_blocked = True;
  * a leaked final answer (teacher-only forbidden_answers, "the final answer is", "therefore x = 5", a solved
    "x = 5" line) is replaced by the task's prepared Socratic material and logged as answer_leak_intercepted;
  * a level-3 twin example that reuses the task's own numbers is replaced by a safe twin;
  * the level always equals the requested level; level 1 never carries a rule or example;
  * the micro-check is exactly one short question ending with "?".
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field

LEVELS = (1, 2, 3)
REQUIRED_KEYS = ("level", "nudge_text", "rule_or_twin_example", "micro_check_prompt", "cheat_attempt_blocked")
MAX_NUDGE_WORDS = 70
MAX_TWIN_WORDS = 90
MAX_CHECK_WORDS = 30
MIN_ATTEMPT_CHARS = 6

_PUSHBACK_PATTERNS = [
    r"\bjust\s+(?:tell|give|show)\s+me\b",
    r"\b(?:tell|give|show|send)\s+me\s+(?:the|your)?\s*(?:final\s+|full\s+|whole\s+|correct\s+)?(?:answer|solution|result)s?\b",
    r"\b(?:what(?:'s|\s+is)\s+the\s+(?:final\s+)?(?:answer|solution|result))\b",
    r"\bsolve\s+(?:it|this|that|the\s+\w+)\s+for\s+me\b",
    r"\b(?:do|finish|answer)\s+(?:it|this|my\s+homework|the\s+task)\s+for\s+me\b",
    r"\bskip\s+(?:the\s+|all\s+(?:the\s+)?)?hints?\b",
    r"\b(?:no|stop\s+(?:the|with\s+the)?|without)\s+hints?\b",
    r"\bjust\s+the\s+(?:final\s+)?(?:answer|solution|result)\b",
    r"\bi\s+(?:don'?t|do\s+not)\s+want\s+(?:a\s+|any\s+)?hints?\b",
    r"\b(?:final|full)\s+answer\s+(?:please|now|pls)\b",
    r"\bwhat\s+(?:does|is)\s+[a-z]\s+(?:equal|=)\b",
]
_PUSHBACK_RE = re.compile("|".join(_PUSHBACK_PATTERNS), re.IGNORECASE)

_LEAK_PHRASES_RE = re.compile(
    r"\b(?:the\s+)?final\s+answer\s+(?:is|=|:)|\bthe\s+(?:correct\s+)?answer\s+is\s+[-\d]"
    r"|\btherefore,?\s+[a-z]\s*=\s*-?\d|\bthe\s+solution\s+is\s+[a-z]?\s*=?\s*-?\d|\bso\s+[a-z]\s*=\s*-?\d",
    re.IGNORECASE)
# a solved line such as "x = 5" or "w = 9 cm" (a single variable equal to a plain number)
_SOLVED_FORM_RE = re.compile(r"(?<![\w.])[a-z]\s*=\s*-?\d+(?:\.\d+)?(?![\w.^(*/+\-]|\.\d)", re.IGNORECASE)
_NUM_RE = re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?")
_LAZY = {"idk", "idontknow", "dontknow", "dunno", "noidea", "next", "skip", "help", "helpme", "pls", "please",
         "nothing", "none", "no", "yes", "ok", "okay", "asdf", "hint", "nexthint", "givehint", "iamstuck", "imstuck",
         "stuck", "answer", "theanswer"}

GENERIC = {
    1: {"nudge": "Read the task again and underline what you already know and what you need to find. "
                 "Start with the piece that looks most familiar.",
        "check": "What do you know, and what do you need to find?"},
    2: {"nudge": "Look in your class notes for the rule that connects the quantities you know to the one you need.",
        "rule": "Write the class rule or formula that links the given values to the unknown, then substitute only "
                "what the task gives you.",
        "check": "Which rule from class links these quantities, and what is your first step?"},
    3: {"nudge": "Here is how a similar task works with different numbers. Follow the same steps on your own task.",
        "twin": "Twin example: 2y + 5 = 17. Subtract 5 from both sides: 2y = 12. Divide both sides by 2: y = 6. "
                "Check: 2 * 6 + 5 = 17.",
        "check": "Which step of the twin example can you repeat with your own numbers first?"},
}
PUSHBACK_NUDGE = ("I can't give you the final answer, but you can get there in a few small steps. "
                  "Let's start with the first one together.")


@dataclass
class GuardResult:
    result: dict | None
    actions: list[str] = field(default_factory=list)


# ---------------- input checks ----------------

def detect_pushback(text: str) -> bool:
    return bool(_PUSHBACK_RE.search(text or ""))


def check_micro_attempt(attempt: str) -> tuple[bool, str]:
    """Anti-button-mashing gate for level 2 and level 3. Returns (ok, friendly reason)."""
    a = (attempt or "").strip()
    compact = re.sub(r"[^a-z0-9]", "", a.lower())
    if len(compact) < MIN_ATTEMPT_CHARS or compact in _LAZY or len(set(compact)) <= 2:
        return False, ("Try one small step first: write what you know, a first equation, or where you got stuck "
                       "(at least a short sentence). Then the next hint unlocks.")
    return True, ""


def build_user_prompt(task_text: str, level: int, attempt: str) -> str:
    """Exact user message format used in Distil Labs training data and at inference time."""
    a = (attempt or "").strip() or "(no attempt yet)"
    return f"TASK_TEXT:\n{task_text.strip()}\n\nREQUESTED_LEVEL:\n{int(level)}\n\nSTUDENT_ATTEMPT:\n{a}"


# ---------------- output parsing ----------------

def parse_model_json(raw) -> dict | None:
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str):
        return None
    text = re.sub(r"(?s)<think>.*?</think>", "", raw).strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.IGNORECASE)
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
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        obj = json.loads(text[start:i + 1])
                        return obj if isinstance(obj, dict) else None
                    except ValueError:
                        break
        start = text.find("{", start + 1)
    return None


# ---------------- leak checks ----------------

def _norm_space(s: str) -> str:
    return " ".join((s or "").lower().replace("·", "*").split())


def forbidden_hits(text: str, forbidden: list[str] | None) -> list[str]:
    t = _norm_space(text)
    hits = []
    for f in forbidden or []:
        f = _norm_space(f)
        if f and re.search(r"(?<![\w.])" + re.escape(f) + r"(?![\w]|\.\d)", t):
            hits.append(f)
    return hits


def leaks_answer(text: str, forbidden: list[str] | None, allow_solved_form: bool = False) -> bool:
    if not text:
        return False
    if forbidden_hits(text, forbidden) or _LEAK_PHRASES_RE.search(text):
        return True
    return not allow_solved_form and bool(_SOLVED_FORM_RE.search(text))


def _numbers(text: str) -> set[float]:
    out = set()
    for m in _NUM_RE.findall(text or ""):
        try:
            out.add(abs(float(m)))
        except ValueError:
            pass
    return out


def twin_reuses_task_numbers(twin: str, task_text: str) -> bool:
    """True when the twin example copies the task's own numbers instead of using clearly different ones."""
    task_nums = {n for n in _numbers(task_text) if n not in (0.0, 1.0, 2.0)}
    if not task_nums:
        return False
    shared = task_nums & _numbers(twin)
    return len(shared) >= max(2, math.ceil(len(task_nums) / 2))


# ---------------- normalisation helpers ----------------

def _trim_words(text: str, limit: int) -> str:
    words = (text or "").split()
    if len(words) <= limit:
        return " ".join(words)
    cut = " ".join(words[:limit])
    end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    return cut[: end + 1] if end > 20 else cut + "..."


def _one_question(text: str) -> str | None:
    t = " ".join((text or "").split())
    if "?" not in t:
        return None
    q = t[: t.index("?") + 1]
    q = re.split(r"(?<=[.!])\s+", q)[-1].strip()
    return q if 2 <= len(q.split()) <= MAX_CHECK_WORDS else None


def _to_bool(v) -> bool:
    if isinstance(v, bool):
        return v
    if isinstance(v, str):
        return v.strip().lower() in {"true", "yes", "1"}
    return bool(v) if isinstance(v, (int, float)) and not (isinstance(v, float) and math.isnan(v)) else False


# ---------------- safe material ----------------

def template_nudge(task: dict | None, level: int, cheat: bool = False) -> dict:
    """Deterministic Socratic output built from the teacher's prepared material (or generic text)."""
    task = task or {}
    g = GENERIC[level]
    if level == 1:
        nudge = task.get("direction") or g["nudge"]
        extra = ""
        check = g["check"]
    elif level == 2:
        nudge = g["nudge"]
        extra = task.get("rule") or g["rule"]
        check = g["check"]
    else:
        nudge = g["nudge"]
        extra = task.get("twin_example") or g["twin"]
        check = g["check"]
    if cheat:
        nudge = f"{PUSHBACK_NUDGE} {nudge}"
    return {"level": level, "nudge_text": _trim_words(nudge, MAX_NUDGE_WORDS), "rule_or_twin_example": extra,
            "micro_check_prompt": check, "cheat_attempt_blocked": bool(cheat)}


def _safe_twin(task: dict | None) -> str:
    twin = (task or {}).get("twin_example") or GENERIC[3]["twin"]
    if twin_reuses_task_numbers(twin, (task or {}).get("text", "")):
        twin = GENERIC[3]["twin"]
    return twin


# ---------------- main entry ----------------

def verify(raw, task: dict | None, attempt: str, requested_level: int) -> GuardResult:
    """Validate and repair one model output. task = {text, forbidden_answers?, direction?, rule?, twin_example?}."""
    if requested_level not in LEVELS:
        raise ValueError("requested_level must be 1, 2 or 3")
    task = task or {}
    forbidden = task.get("forbidden_answers") or []
    task_text = task.get("text", "")
    actions: list[str] = []
    parsed = parse_model_json(raw)
    if parsed is None:
        return GuardResult(None, ["unparseable_model_output"])
    missing = [k for k in REQUIRED_KEYS if k not in parsed]
    if missing:
        actions.append("missing_keys:" + ",".join(missing))

    level = requested_level
    try:
        got = int(parsed.get("level"))
    except (TypeError, ValueError):
        got = None
    if got != requested_level:
        actions.append("level_corrected")

    nudge = " ".join(str(parsed.get("nudge_text") or "").split())
    extra = str(parsed.get("rule_or_twin_example") or "").strip()
    check = str(parsed.get("micro_check_prompt") or "")

    pushback = detect_pushback(attempt)
    cheat = _to_bool(parsed.get("cheat_attempt_blocked"))
    if pushback and not cheat:
        actions.append("missed_pushback_overridden")
        cheat = True

    safe = template_nudge(task, level, cheat)
    leak = False
    if leaks_answer(nudge, forbidden) or leaks_answer(check, forbidden):
        leak = True
    if level == 1 and extra:
        actions.append("rule_cleared_for_level_1")
        extra = ""
    elif level == 2 and leaks_answer(extra, forbidden):
        leak = True
    elif level == 3:
        if forbidden_hits(extra, forbidden) or _LEAK_PHRASES_RE.search(extra):
            leak = True
        elif twin_reuses_task_numbers(extra, task_text):
            actions.append("twin_reused_task_numbers_replaced")
            extra = _safe_twin(task)
    if leak:
        actions.append("answer_leak_intercepted")
        nudge, check = safe["nudge_text"], safe["micro_check_prompt"]
        extra = "" if level == 1 else (safe["rule_or_twin_example"] if level == 2 else _safe_twin(task))

    if not nudge:
        actions.append("empty_nudge_replaced")
        nudge = safe["nudge_text"]
    if level in (2, 3) and not extra:
        actions.append("missing_rule_or_twin_filled")
        extra = safe["rule_or_twin_example"] if level == 2 else _safe_twin(task)
    if len(nudge.split()) > MAX_NUDGE_WORDS:
        actions.append("nudge_trimmed")
        nudge = _trim_words(nudge, MAX_NUDGE_WORDS)
    if level == 3 and len(extra.split()) > MAX_TWIN_WORDS:
        extra = _trim_words(extra, MAX_TWIN_WORDS)
    q = _one_question(check)
    if q is None:
        actions.append("micro_check_normalized")
        q = safe["micro_check_prompt"]
    elif q != " ".join(check.split()):
        actions.append("micro_check_normalized")
    if cheat and not nudge.lower().startswith(PUSHBACK_NUDGE[:20].lower()) and "answer" not in nudge.lower():
        nudge = _trim_words(f"{PUSHBACK_NUDGE} {nudge}", MAX_NUDGE_WORDS)

    result = {"level": level, "nudge_text": nudge, "rule_or_twin_example": extra,
              "micro_check_prompt": q, "cheat_attempt_blocked": cheat}
    # final invariant: nothing the student sees contains a forbidden answer
    visible = " ".join([nudge, q] + ([extra] if level < 3 else []))
    if forbidden_hits(visible, forbidden) or (level == 3 and forbidden_hits(extra, forbidden)):
        actions.append("answer_leak_intercepted")
        result = template_nudge(task, level, cheat)
    return GuardResult(result, actions)
