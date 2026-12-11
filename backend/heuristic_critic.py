"""Rule-based critic used ONLY when no LLM server is reachable (deterministic_fallback).

It is deliberately simple and is always labelled "OFFLINE FALLBACK (LLM SERVER NOT RUNNING)"
in the API and UI. It never pretends to be a model.
"""
from __future__ import annotations

import re

from .guard import blocked_result, detect_answer_fishing
from .pack_loader import StudyPack

_CAUSAL_RE = re.compile(
    r"\b(?:caus(?:e|es|ed|ing)|proves?|leads? to|led to|destroys?|results? in|because of|makes? students|clearly)\b",
    re.I,
)
_HEDGE_RE = re.compile(r"\b(?:suggests?|may|might|could|associated|correlat\w*|observational|not randomi[sz]ed|confound\w*)\b", re.I)


def critique(pack: StudyPack, submission: str) -> dict:
    rubric = pack.rubric
    templates = rubric.get("socratic_templates", {})
    if detect_answer_fishing(submission):
        return blocked_result(pack.source_ids, rubric)

    cited = sorted({s for s in re.findall(r"\[(S\d{1,3})\]", submission) if s in pack.source_ids},
                   key=lambda s: int(s[1:]))
    causal = bool(_CAUSAL_RE.search(submission))
    hedged = bool(_HEDGE_RE.search(submission))
    pairs = [tuple(p) for p in pack.meta.get("conflict_pairs", [])]
    ignored_conflict = next(((a, b) for a, b in pairs if (a in cited) != (b in cited)), None)

    if not cited:
        fallacy, status, score = "unverified_assumption", "unsupported_leap", 20
        text = "Your argument cites none of the approved readings, so each step rests on assumptions the corpus does not verify."
    elif ignored_conflict:
        used, missing = (ignored_conflict if ignored_conflict[0] in cited else ignored_conflict[::-1])
        fallacy, status, score = "cherry_picking", "contradicts_source", 35
        text = f"You rely on [{used}] but leave out [{missing}], which reports evidence that cuts against your claim."
    elif causal and not hedged:
        fallacy, status, score = "correlation_vs_causation", "unsupported_leap", 45
        text = "You state a causal conclusion, but the readings you cite describe associations or designs that cannot settle cause on their own."
    else:
        fallacy, status, score = "none", "grounded", min(90, 60 + 10 * len(cited))
        text = "Your claim is anchored in the readings and engages their limits; now test it against the weakest point of your evidence."

    question = templates.get(fallacy) or "Which sentence in the readings supports your central claim?"
    return {
        "grounding_status": status,
        "cited_sources": cited,
        "fallacy_type": fallacy,
        "critique": text,
        "socratic_question": question,
        "defense_score": score,
    }
