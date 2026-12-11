"""Worksheets: sample metadata, offline PDF/text upload, and automatic splitting into tasks.

A worksheet is {worksheet_id, title, grade, subject, tasks: [{task_id, number, text, direction, rule,
twin_example, forbidden_answers}]}. Teacher-only fields (forbidden_answers) are never sent to students:
use `public_dict()` for anything that leaves the server.
"""
from __future__ import annotations

import difflib
import hashlib
import io
import json
import re
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SAMPLES_DIR = ROOT / "worksheets" / "samples"
UPLOAD_DIR = ROOT / "data" / "worksheets"
WORKSHEET_ID_RE = re.compile(r"^[a-z0-9_-]{2,64}$")
TASK_ID_RE = re.compile(r"^(task-[0-9]{1,3}|free)$")
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_PDF_PAGES = 30
MAX_TASKS = 40

# "Task 3:", "Problem 2.", "Exercise 4)", "Aufgabe 1 -" at the start of a line
_KEYWORD_RE = re.compile(r"(?im)^[ \t]*(?:task|problem|exercise|aufgabe|question)[ \t]*(\d{1,3})[ \t]*[:.)\-]?[ \t]*")
# "1." or "2)" at the start of a line, followed by text
_NUMBERED_RE = re.compile(r"(?m)^[ \t]*(\d{1,3})[.)][ \t]+(?=\S)")
_NOISE_RE = re.compile(r"(?im)^[ \t]*(?:your work|answer|name|date|solution)[ \t]*:.*$")


class WorksheetError(ValueError):
    pass


def validate_worksheet_id(wid: str) -> str:
    if not isinstance(wid, str) or not WORKSHEET_ID_RE.fullmatch(wid):
        raise WorksheetError("invalid worksheet_id: must match ^[a-z0-9_-]{2,64}$")
    return wid


def validate_task_id(tid: str) -> str:
    if not isinstance(tid, str) or not TASK_ID_RE.fullmatch(tid):
        raise WorksheetError("invalid task_id: must be task-N or free")
    return tid


def _clean(text: str) -> str:
    text = _NOISE_RE.sub("", text)
    return " ".join(text.split()).strip(" -")


def split_tasks(text: str) -> tuple[str, list[dict]]:
    """Return (title, tasks). Keyword headers win; then numbered lines; else one task with all text."""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    matches = list(_KEYWORD_RE.finditer(text))
    if not matches:
        matches = list(_NUMBERED_RE.finditer(text))
    title = ""
    if matches:
        head = [ln.strip() for ln in text[: matches[0].start()].split("\n") if ln.strip()]
        title = head[0] if head else ""
    tasks: list[dict] = []
    seen: set[int] = set()
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = _clean(text[m.end(): end])
        num = int(m.group(1))
        if not body or num in seen:
            continue
        seen.add(num)
        tasks.append({"task_id": f"task-{num}", "number": num, "text": body})
    if not tasks:
        lines = [ln.strip() for ln in text.split("\n") if ln.strip()]
        title = lines[0] if len(lines) > 1 else ""
        body = _clean("\n".join(lines[1:] if len(lines) > 1 else lines))
        if not body:
            raise WorksheetError("no text found in the worksheet")
        tasks = [{"task_id": "task-1", "number": 1, "text": body}]
    return title[:120], tasks[:MAX_TASKS]


def extract_pdf_text(data: bytes) -> str:
    from pypdf import PdfReader  # imported lazily: only needed for uploads

    if not data.startswith(b"%PDF"):
        raise WorksheetError("not a PDF file")
    try:
        reader = PdfReader(io.BytesIO(data))
        if len(reader.pages) > MAX_PDF_PAGES:
            raise WorksheetError(f"PDF has more than {MAX_PDF_PAGES} pages")
        return "\n".join((p.extract_text() or "") for p in reader.pages)
    except WorksheetError:
        raise
    except Exception as exc:  # pypdf raises many exception types on malformed input
        raise WorksheetError(f"could not read PDF: {type(exc).__name__}") from None


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", s.lower())


class WorksheetStore:
    def __init__(self, samples_dir: Path = SAMPLES_DIR, upload_dir: Path = UPLOAD_DIR) -> None:
        self.samples_dir = samples_dir
        self.upload_dir = upload_dir
        self._lock = threading.Lock()
        self._sheets: dict[str, dict] = {}
        self.reload()

    def reload(self) -> None:
        sheets: dict[str, dict] = {}
        for d in (self.samples_dir, self.upload_dir):
            if d.is_dir():
                for p in sorted(d.glob("*.json")):
                    meta = json.loads(p.read_text(encoding="utf-8"))
                    validate_worksheet_id(meta["worksheet_id"])
                    meta["source"] = "sample" if d == self.samples_dir else "upload"
                    sheets[meta["worksheet_id"]] = meta
        self._sheets = sheets

    def ids(self) -> list[str]:
        return list(self._sheets)

    def get(self, wid: str) -> dict:
        validate_worksheet_id(wid)
        try:
            return self._sheets[wid]
        except KeyError:
            raise WorksheetError(f"unknown worksheet {wid!r}") from None

    def task(self, wid: str, tid: str) -> dict:
        validate_task_id(tid)
        for t in self.get(wid)["tasks"]:
            if t["task_id"] == tid:
                return t
        raise WorksheetError(f"unknown task {tid!r} in {wid!r}")

    def all(self) -> list[dict]:
        return list(self._sheets.values())

    def _enrich_from_samples(self, tasks: list[dict]) -> str | None:
        """If uploaded tasks match a sample worksheet (e.g. its printed PDF), reuse its teacher metadata."""
        for meta in self._sheets.values():
            if meta.get("source") != "sample" or len(meta["tasks"]) != len(tasks):
                continue
            def same(a: str, b: str) -> bool:
                na, nb = _norm(a), _norm(b)
                return nb.startswith(na) or difflib.SequenceMatcher(None, na, nb).ratio() >= 0.9

            if all(same(a["text"], b["text"]) for a, b in zip(meta["tasks"], tasks)):
                for sample_task, task in zip(meta["tasks"], tasks):
                    for k in ("direction", "rule", "twin_example", "forbidden_answers"):
                        task[k] = sample_task.get(k)
                return meta["worksheet_id"]
        return None

    def add_upload(self, data: bytes, filename: str, content_type: str) -> dict:
        if not data:
            raise WorksheetError("empty upload")
        if len(data) > MAX_UPLOAD_BYTES:
            raise WorksheetError("upload larger than 10 MB")
        is_pdf = data.startswith(b"%PDF") or filename.lower().endswith(".pdf") or content_type == "application/pdf"
        if is_pdf:
            text = extract_pdf_text(data)
        else:
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                raise WorksheetError("plain-text upload must be UTF-8") from None
        title, tasks = split_tasks(text)
        matched = self._enrich_from_samples(tasks)
        stem = re.sub(r"[^a-z0-9]+", "-", Path(filename or "worksheet").stem.lower()).strip("-")[:32] or "worksheet"
        wid = f"up-{stem}-{hashlib.sha256(data).hexdigest()[:8]}"
        meta = {
            "worksheet_id": wid,
            "title": title or Path(filename or "Uploaded worksheet").stem,
            "grade": None,
            "subject": "Uploaded worksheet",
            "matched_sample": matched,
            "tasks": [{"direction": None, "rule": None, "twin_example": None, "forbidden_answers": [], **t} for t in tasks],
        }
        with self._lock:
            self.upload_dir.mkdir(parents=True, exist_ok=True)
            (self.upload_dir / f"{wid}.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
            meta["source"] = "upload"
            self._sheets[wid] = meta
        return meta


def public_dict(meta: dict) -> dict:
    """What students and the browser may see: no forbidden answers, no prepared twin examples."""
    return {
        "worksheet_id": meta["worksheet_id"],
        "title": meta.get("title", ""),
        "grade": meta.get("grade"),
        "subject": meta.get("subject", ""),
        "source": meta.get("source", ""),
        "matched_sample": meta.get("matched_sample"),
        "tasks": [{"task_id": t["task_id"], "number": t["number"], "text": t["text"]} for t in meta["tasks"]],
    }
