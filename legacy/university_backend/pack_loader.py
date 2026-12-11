"""Loads .study-pack course cartridges and retrieves excerpts strictly inside one course_id.

A cartridge is a directory under packs/ with:
  pack.json     metadata, adapter slot, demo presets
  sources.json  the bounded corpus: [{"source_id": "S1", "title", "kind", "text"}]
  rubric.json   instructor rubric and Socratic templates per fallacy type
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

PACKS_DIR = Path(__file__).resolve().parent.parent / "packs"
COURSE_ID_RE = re.compile(r"^[a-z0-9_-]{2,64}$")
SOURCE_ID_RE = re.compile(r"^S[0-9]{1,3}$")
_WORD_RE = re.compile(r"[a-z0-9]+")
_STOPWORDS = {
    "the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "is", "are", "was", "were",
    "that", "this", "it", "as", "by", "with", "be", "so", "than", "not", "but", "from", "at",
}


class PackError(ValueError):
    """Raised for an unknown or malformed cartridge."""


def validate_course_id(course_id: str) -> str:
    if not isinstance(course_id, str) or not COURSE_ID_RE.fullmatch(course_id):
        raise PackError("invalid course_id: must match ^[a-z0-9_-]{2,64}$")
    return course_id


@dataclass(frozen=True)
class Source:
    source_id: str
    title: str
    kind: str
    text: str


@dataclass
class StudyPack:
    course_id: str
    meta: dict
    sources: list[Source]
    rubric: dict
    path: Path
    source_ids: frozenset[str] = field(init=False)

    def __post_init__(self) -> None:
        self.source_ids = frozenset(s.source_id for s in self.sources)

    def adapter_gguf_path(self) -> Path | None:
        rel = (self.meta.get("adapter") or {}).get("gguf_file")
        if not rel:
            return None
        p = (self.path / rel).resolve()
        # the adapter must stay inside its own cartridge
        if self.path.resolve() not in p.parents:
            return None
        return p if p.is_file() else None

    def public_dict(self) -> dict:
        adapter = dict(self.meta.get("adapter") or {})
        adapter["gguf_present"] = self.adapter_gguf_path() is not None
        adapter.pop("gguf_file", None)
        return {
            "course_id": self.course_id,
            "title": self.meta.get("title", self.course_id),
            "subtitle": self.meta.get("subtitle", ""),
            "discipline": self.meta.get("discipline", ""),
            "pack_version": self.meta.get("pack_version", ""),
            "corpus_notice": self.meta.get("corpus_notice", ""),
            "adapter": adapter,
            "sources": [s.__dict__ for s in self.sources],
            "presets": self.meta.get("presets", []),
            "learning_goal": self.rubric.get("learning_goal", ""),
        }


def _load_one(path: Path) -> StudyPack:
    try:
        meta = json.loads((path / "pack.json").read_text(encoding="utf-8"))
        raw_sources = json.loads((path / "sources.json").read_text(encoding="utf-8"))
        rubric = json.loads((path / "rubric.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PackError(f"cannot read cartridge {path.name}: {exc}") from exc
    course_id = validate_course_id(meta.get("course_id", ""))
    if course_id != path.name:
        raise PackError(f"course_id {course_id!r} does not match directory {path.name!r}")
    if rubric.get("course_id") != course_id:
        raise PackError(f"rubric.json of {course_id} names another course")
    sources: list[Source] = []
    seen: set[str] = set()
    for item in raw_sources:
        sid = item.get("source_id", "")
        if not SOURCE_ID_RE.fullmatch(sid) or sid in seen:
            raise PackError(f"bad or duplicate source_id {sid!r} in {course_id}")
        if not str(item.get("text", "")).strip():
            raise PackError(f"empty source text {sid} in {course_id}")
        seen.add(sid)
        sources.append(Source(sid, item.get("title", sid), item.get("kind", ""), item["text"].strip()))
    if not sources:
        raise PackError(f"cartridge {course_id} has no sources")
    return StudyPack(course_id, meta, sources, rubric, path)


class PackRegistry:
    def __init__(self, packs_dir: Path = PACKS_DIR) -> None:
        self.packs_dir = packs_dir
        self._packs: dict[str, StudyPack] = {}
        self.reload()

    def reload(self) -> None:
        packs: dict[str, StudyPack] = {}
        if self.packs_dir.is_dir():
            for d in sorted(self.packs_dir.iterdir()):
                if d.is_dir() and (d / "pack.json").is_file():
                    pack = _load_one(d)
                    packs[pack.course_id] = pack
        self._packs = packs

    def ids(self) -> list[str]:
        return list(self._packs)

    def get(self, course_id: str) -> StudyPack:
        validate_course_id(course_id)
        try:
            return self._packs[course_id]
        except KeyError:
            raise PackError(f"unknown course_id {course_id!r}") from None

    def all(self) -> list[StudyPack]:
        return list(self._packs.values())


def _tokens(text: str) -> set[str]:
    return {w for w in _WORD_RE.findall(text.lower()) if w not in _STOPWORDS and len(w) > 2}


def retrieve(pack: StudyPack, submission: str, k: int = 3) -> list[Source]:
    """Rank this course's sources for a submission. Never looks outside `pack`.

    Sources the student cites explicitly ([S2]) always rank first; the rest are ordered by
    word overlap. With the small demo corpus (3 readings) every source is returned, so the
    critic can see the contradiction the student ignored.
    """
    cited = set(re.findall(r"\[(S[0-9]{1,3})\]", submission or ""))
    sub_tokens = _tokens(submission or "")

    def score(s: Source) -> tuple[int, int, str]:
        return (1 if s.source_id in cited else 0, len(sub_tokens & _tokens(s.text)), s.source_id)

    ranked = sorted(pack.sources, key=score, reverse=True)
    top = ranked[: max(1, k)]
    return sorted(top, key=lambda s: int(s.source_id[1:]))


def build_user_message(sources: list[Source], submission: str) -> str:
    """The exact input layout the Distil Labs job description trains on."""
    excerpts = "\n".join(f"[{s.source_id}] {s.title}. {s.text}" for s in sources)
    return f"COURSE_EXCERPTS:\n{excerpts}\n\nSTUDENT_SUBMISSION:\n{submission.strip()}"
