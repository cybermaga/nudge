"""FlightMode Study Lab API + static frontend. Everything is served from this machine; no external calls
except to the configured inference backend."""
from __future__ import annotations

import io
import os
import re
import subprocess
import time
from pathlib import Path

import segno
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .db import ScopeError, TurnStore, validate_session_id
from .inference_router import InferenceRouter
from .pack_loader import PackError, PackRegistry

ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"
PORT = int(os.environ.get("PORT", "8010"))
MAX_SUBMISSION = 4000


def detect_lan_ip() -> str:
    explicit = os.environ.get("LAN_IP")
    if explicit and re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}", explicit):
        return explicit
    for iface in ("en0", "en1"):
        try:
            out = subprocess.run(["/usr/sbin/ipconfig", "getifaddr", iface], capture_output=True, text=True, timeout=2)
            ip = out.stdout.strip()
            if re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}", ip):
                return ip
        except (OSError, subprocess.SubprocessError):
            continue
    return "127.0.0.1"


app = FastAPI(title="FlightMode Study Lab", version="0.1.0", docs_url="/api/docs", redoc_url=None)
packs = PackRegistry()
store = TurnStore()
router = InferenceRouter()
LAN_IP = detect_lan_ip()
STARTED = time.time()


def join_url(course_id: str) -> str:
    return f"http://{LAN_IP}:{PORT}/student.html?course={course_id}"


def _pack_or_404(course_id: str):
    try:
        return packs.get(course_id)
    except PackError as exc:
        raise HTTPException(status_code=404 if "unknown" in str(exc) else 422, detail=str(exc)) from None


class EvaluateIn(BaseModel):
    course_id: str = Field(..., max_length=64)
    session_id: str = Field(..., max_length=64)
    student_handle: str = Field("", max_length=40)
    submission: str = Field(..., max_length=MAX_SUBMISSION)


class CompareIn(BaseModel):
    course_id: str = Field(..., max_length=64)
    submission: str = Field(..., max_length=MAX_SUBMISSION)


@app.get("/api/health")
def health():
    h = router.health()
    return {"status": "ok", "uptime_s": int(time.time() - STARTED), "packs": packs.ids(),
            "lan_ip": LAN_IP, "port": PORT, "answer_leak_guard": "ACTIVE", **h,
            "runtime_label": h["runtime_label"] if h["llm_reachable"] or router.profile.base_url is None
            else "OFFLINE FALLBACK (LLM SERVER NOT RUNNING)"}


@app.get("/api/packs")
def list_packs():
    return {"packs": [p.public_dict() for p in packs.all()]}


@app.get("/api/packs/{course_id}")
def get_pack(course_id: str):
    return _pack_or_404(course_id).public_dict()


@app.get("/api/join")
def join_info(course: str = Query(..., max_length=64)):
    _pack_or_404(course)
    return {"course_id": course, "join_url": join_url(course), "lan_ip": LAN_IP, "port": PORT}


@app.get("/api/qr.svg")
def qr_svg(course: str = Query(..., max_length=64), scale: int = Query(8, ge=2, le=20)):
    _pack_or_404(course)
    buf = io.BytesIO()
    segno.make(join_url(course), error="m").save(buf, kind="svg", scale=scale, border=2,
                                                  dark="#111111", light="#ffffff", xmldecl=False)
    return Response(buf.getvalue(), media_type="image/svg+xml", headers={"Cache-Control": "no-store"})


@app.post("/api/sparring/evaluate")
def evaluate(body: EvaluateIn):
    pack = _pack_or_404(body.course_id)
    try:
        validate_session_id(body.session_id)
    except ScopeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    if not body.submission.strip():
        raise HTTPException(status_code=422, detail="submission is empty")
    out = router.evaluate(pack, body.submission)
    store.record_turn(pack.course_id, body.session_id, body.submission, out["result"], out["guard_actions"],
                      out["inference_mode"], out["telemetry"].get("latency_ms") or 0)
    out.pop("raw_model_output", None)
    return out


@app.post("/api/compare/ab")
def compare(body: CompareIn):
    pack = _pack_or_404(body.course_id)
    if not body.submission.strip():
        raise HTTPException(status_code=422, detail="submission is empty")
    out = router.compare(pack, body.submission)
    out["narrow"].pop("raw_model_output", None)
    return out


@app.get("/api/hub/stats")
def hub_stats(course_id: str = Query(..., max_length=64)):
    _pack_or_404(course_id)
    try:
        stats = store.class_stats(course_id)
    except ScopeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    stats["telemetry"] = router.last_telemetry if router.last_telemetry.get("study_pack") == course_id else {}
    return stats


@app.get("/api/sparring/history")
def history(course_id: str = Query(..., max_length=64), session_id: str = Query(..., max_length=64)):
    _pack_or_404(course_id)
    try:
        return {"turns": store.session_history(course_id, session_id)}
    except ScopeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


@app.exception_handler(ScopeError)
def _scope_error(_, exc: ScopeError):
    return JSONResponse(status_code=422, content={"detail": str(exc)})


app.mount("/", StaticFiles(directory=str(FRONTEND), html=True), name="frontend")
