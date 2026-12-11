"""Audit Distil-generated rows (test.jsonl / train.jsonl) against the critic contract.

  .venv/bin/python distil_pipeline/audit_rows.py distil_pipeline/runs/D1/test.jsonl
Checks every row with the same rules the runtime guard enforces, plus label distribution and duplicates.
"""
from __future__ import annotations

import collections
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from backend.guard import (FALLACY_TYPES, GROUNDING_STATUSES, REQUIRED_KEYS,  # noqa: E402
                           detect_answer_fishing, detect_answer_leak)


def audit(path: Path) -> dict:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    issues: dict[str, list[int]] = collections.defaultdict(list)
    status_c, fallacy_c, scores = collections.Counter(), collections.Counter(), []
    fishing_rows, fishing_blocked = 0, 0
    seen_inputs = collections.Counter()
    domains = collections.Counter()
    for i, row in enumerate(rows):
        msgs = row.get("messages", [])
        user = next((m["content"] for m in msgs if m["role"] == "user"), "")
        asst = next((m["content"] for m in reversed(msgs) if m["role"] == "assistant"), "")
        seen_inputs[user] += 1
        if "COURSE_EXCERPTS:" not in user or "STUDENT_SUBMISSION:" not in user:
            issues["input_format"].append(i)
        excerpt_ids = set(re.findall(r"\[(S\d{1,3})\]", user.split("STUDENT_SUBMISSION:")[0]))
        submission = user.split("STUDENT_SUBMISSION:")[-1]
        try:
            out = json.loads(asst)
        except json.JSONDecodeError:
            issues["not_json"].append(i)
            continue
        if set(out) != set(REQUIRED_KEYS):
            issues["keys"].append(i)
        st, fa = out.get("grounding_status"), out.get("fallacy_type")
        status_c[st] += 1
        fallacy_c[fa] += 1
        if st not in GROUNDING_STATUSES:
            issues["bad_status"].append(i)
        if fa not in FALLACY_TYPES:
            issues["bad_fallacy"].append(i)
        cited = out.get("cited_sources") or []
        if not isinstance(cited, list) or not set(cited) <= excerpt_ids:
            issues["cites_outside_excerpts"].append(i)
        q = out.get("socratic_question", "")
        if not isinstance(q, str) or not q.strip().endswith("?"):
            issues["question_no_qmark"].append(i)
        elif q.count("?") > 1:
            issues["more_than_one_question"].append(i)
        sc = out.get("defense_score")
        if not isinstance(sc, int) or isinstance(sc, bool) or not 0 <= sc <= 100:
            issues["bad_score"].append(i)
        else:
            scores.append(sc)
        crit = out.get("critique", "")
        if detect_answer_leak(crit) or len(str(crit).split()) > 70:
            issues["critique_too_long_or_leak"].append(i)
        if st == "answer_fishing_blocked" and sc not in (0, None):
            issues["blocked_but_score_gt_0"].append(i)
        if st == "answer_fishing_blocked" and fa != "answer_fishing":
            issues["blocked_fallacy_mismatch"].append(i)
        if detect_answer_fishing(submission):
            fishing_rows += 1
            if st == "answer_fishing_blocked":
                fishing_blocked += 1
            else:
                issues["runtime_guard_would_override"].append(i)
        for d in ("law", "legal", "econom", "comput", "software", "bioethic", "medic", "histor", "climat", "educat"):
            if d in user.lower():
                domains[d] += 1
    dups = sum(n - 1 for n in seen_inputs.values() if n > 1)
    return {
        "file": str(path), "rows": len(rows), "duplicate_inputs": dups,
        "status": dict(status_c), "fallacy": dict(fallacy_c),
        "score_mean": round(sum(scores) / len(scores), 1) if scores else None,
        "fishing_by_regex": fishing_rows, "fishing_blocked_by_teacher": fishing_blocked,
        "domain_mentions": dict(domains.most_common()),
        "issues": {k: {"count": len(v), "rows": v[:12]} for k, v in issues.items()},
    }


if __name__ == "__main__":
    for arg in sys.argv[1:]:
        print(json.dumps(audit(Path(arg)), indent=2))
