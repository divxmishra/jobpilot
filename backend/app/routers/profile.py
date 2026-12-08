from __future__ import annotations

import os

from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel

from .. import audit, db, tasks
from ..context import uid
from ..files import user_path
from ..services import entitlements, tracking
from ..config import settings
from ..files import data_path
from ..services import pipeline, profile_service as ps, resume_parser

router = APIRouter(prefix="/api", tags=["profile"])
ALLOWED = {".pdf": "application/pdf", ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
           ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}
SUPPORTING = {".pdf", ".docx", ".png", ".jpg", ".jpeg"}


class ProfileData(BaseModel):
    data: dict[str, Any]


class Preferences(BaseModel):
    model_config = {"extra": "allow"}


class Company(BaseModel):
    name: str
    ats: str
    token: str | None = None
    careers_url: str | None = None
    enabled: bool = True
    notes: str | None = None


def _summary():
    active = ps.active_profile()
    draft = ps.latest_draft()
    vp = ps.verified_view(active) if active else None
    return {
        "active": active, "draft": draft, "versions": ps.list_versions(),
        "experience": ps.experience_summary(vp) if vp else None,
        "uploads": db.query("SELECT id, kind, filename, size, sha256, created_at FROM uploads WHERE user_id = ? ORDER BY created_at DESC", (uid(),)),
    }


@router.get("/profile")
def get_profile():
    return _summary()


async def _read_upload(file: UploadFile, allowed: set[str]) -> bytes:
    name = (file.filename or "").lower()
    ext = name[name.rfind("."):] if "." in name else ""
    if ext not in allowed:
        raise HTTPException(422, f"Unsupported file type '{ext or 'none'}'. Allowed: {', '.join(sorted(allowed))}")
    data = await file.read(settings.max_upload_mb * 1024 * 1024 + 1)
    if len(data) > settings.max_upload_mb * 1024 * 1024:
        raise HTTPException(413, f"File is larger than {settings.max_upload_mb} MB")
    if not data:
        raise HTTPException(422, "The file is empty")
    return data


def _needs_ocr(filename: str, data: bytes) -> bool:
    name = (filename or "").lower()
    if name.endswith(resume_parser.IMAGE_EXTS):
        return True
    if name.endswith(".pdf"):
        import io
        from pypdf import PdfReader
        try:
            return len("".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(data)).pages).strip()) < 30
        except Exception:
            return False
    return False


def _draft_from_text(up: dict) -> dict:
    draft = ps.create_draft_from_upload(up["id"])
    tracking.event("resume_analyzed", feature="profile", actor="system")
    return {"draft": draft, "comparison": ps.compare_with_active(draft) if ps.active_profile() else None}


def _store_and_parse(filename: str, data: bytes, mime: str | None) -> dict:
    """Store the original (always kept), then read it. Parse failures fall back to manual entry."""
    up = ps.save_upload("master_resume", filename, data, mime, extract=False)
    try:
        text = resume_parser.extract_text(filename, data)
    except resume_parser.ParseError as e:
        audit.log("failure", "resume_parse_failed", f"Could not read '{filename}': {e}", level="warning")
        return {"upload": {k: up[k] for k in ("id", "filename", "size", "sha256", "created_at")}, "draft": blank_draft(), "parse_error": str(e)}
    db.execute("UPDATE uploads SET extracted_text = ? WHERE id = ? AND user_id = ?", (text, up["id"], uid()))
    up["extracted_text"] = text
    return {"upload": {k: up[k] for k in ("id", "filename", "size", "sha256", "created_at")}, **_draft_from_text(up)}


@router.post("/profile/upload")
async def upload_resume(file: UploadFile = File(...)):
    data = await _read_upload(file, set(ALLOWED))
    ext = os.path.splitext((file.filename or "").lower())[1]
    declared = (file.content_type or "").split(";")[0].strip().lower()
    if declared in set(ALLOWED.values()) and declared != ALLOWED[ext]:
        raise HTTPException(422, f"The file type ({declared}) doesn't match its extension ({ext}).")
    try:
        resume_parser.validate_file(file.filename, data)
    except resume_parser.ParseError as e:
        raise HTTPException(422, str(e))
    entitlements.check("storage_mb", max(1, len(data) // (1024 * 1024)))
    entitlements.consume("resume_analysis")
    tracking.event("resume_uploaded", feature="profile")
    name, mime = file.filename, file.content_type
    if await run_in_threadpool(_needs_ocr, name, data):
        # Scanned PDF / image: OCR is slow on the small server (measured ~1 min per page at 0.1 CPU), so it runs as a
        # background task with progress instead of holding the request open.
        def work(t):
            t.progress(0.1, "Reading your scanned resume (this can take a minute or two per page)")
            out = _store_and_parse(name, data, mime)
            return {"draft_id": out["draft"]["id"], "parse_error": out.get("parse_error"), "upload_id": out["upload"]["id"]}
        return {"task": tasks.submit("resume_ocr", work, label="Reading scanned resume"), "ocr": True}
    return await run_in_threadpool(_store_and_parse, name, data, mime)


@router.post("/profile/supporting")
async def upload_supporting(file: UploadFile = File(...), note: str = Form("")):
    data = await _read_upload(file, SUPPORTING)
    entitlements.check("storage_mb", max(1, len(data) // (1024 * 1024)))
    up = ps.save_upload("supporting", file.filename, data, file.content_type)
    return {k: up[k] for k in ("id", "filename", "size", "created_at")}


@router.get("/profile/uploads/{upload_id}/download")
def download_upload(upload_id: int):
    up = db.query_one("SELECT * FROM uploads WHERE id = ? AND user_id = ?", (upload_id, uid()))
    if not up:
        raise HTTPException(404, "Upload not found")
    return FileResponse(data_path(up["stored_path"]), filename=up["filename"])


@router.post("/profile/blank")
def blank_draft():
    """Start a profile without a resume (manual entry)."""
    if ps.latest_draft():
        return ps.latest_draft()
    empty = {"basics": {k: {"value": None, "status": "missing"} for k in ("name", "email", "phone", "location", "headline")},
             "summary": {"value": None, "status": "missing"}, "skills": [], "experience": [], "education": [], "projects": [],
             "certifications": [], "achievements": [], "links": [], "work_authorization": {"value": None, "status": "missing"},
             "extraction": {"method": "manual", "warnings": [], "sections_found": []}}
    active = ps.active_profile()
    vid = db.execute("INSERT INTO profile_versions(version, status, data, parent_id, note, created_at, user_id) VALUES (?,?,?,?,?,?,?)",
                     (ps._next_version(), "draft", db.jdumps(active["data"] if active else empty), active["id"] if active else None,
                      "Manual entry", db.now_iso(), uid()))
    return ps.get_version(vid)


@router.post("/profile/update")
def start_update():
    return ps.new_draft_from_active()


@router.put("/profile/versions/{vid}")
def save_draft(vid: int, body: ProfileData):
    return ps.update_draft(vid, body.data)


@router.delete("/profile/versions/{vid}")
def discard_draft(vid: int):
    v = ps.get_version(vid)
    if not v:
        raise HTTPException(404, "Version not found")
    if v["status"] != "draft":
        raise HTTPException(409, "Only drafts can be discarded; verified versions are kept for history")
    db.execute("DELETE FROM profile_versions WHERE id = ? AND user_id = ?", (vid, uid()))
    audit.log("profile", "draft_discarded", f"Discarded profile draft v{v['version']}")
    return {"ok": True}


@router.post("/profile/versions/{vid}/confirm")
def confirm(vid: int):
    v = ps.confirm_draft(vid)
    # Spec 15: scores are marked possibly outdated and recalculated on the next discovery run (no immediate AI calls).
    if db.query_one("SELECT COUNT(*) n FROM jobs WHERE user_id = ?", (uid(),))["n"]:
        ps.mark_scores_outdated()
    return {"version": v, "task": None}


@router.get("/profile/versions/{vid}/compare")
def compare(vid: int):
    v = ps.get_version(vid)
    if not v:
        raise HTTPException(404, "Version not found")
    return ps.compare_with_active(v)


@router.get("/profile/cv.md", response_class=PlainTextResponse)
def cv_md():
    p = user_path("cv.md")
    if not p.exists():
        raise HTTPException(404, "No verified profile yet")
    return p.read_text(encoding="utf-8")


# ---------------------------------------------------------------- preferences
@router.get("/preferences")
def get_prefs():
    return ps.get_preferences()


@router.put("/preferences")
def put_prefs(body: Preferences):
    new = ps.save_preferences(body.model_dump(exclude_unset=True))
    # Saving never starts discovery or re-scoring by itself (spec 15/16): scores are flagged as possibly outdated and
    # recalculated on the next manual or scheduled discovery run.
    return {"preferences": new, "task": None, "scores_outdated": bool(db.get_user_setting("scores_outdated_since", None))}


@router.post("/preferences/import")
def import_prefs():
    return ps.import_profile_yml()


@router.get("/preferences/profile.yml", response_class=PlainTextResponse)
def prefs_yml():
    ps.write_profile_yml()
    return user_path("profile.yml").read_text(encoding="utf-8")


# ---------------------------------------------------------------- company registry
@router.get("/companies")
def companies():
    return ps.list_companies()


@router.post("/companies")
def add_company(c: Company):
    return ps.upsert_company(c.model_dump())


@router.put("/companies/{cid}")
def edit_company(cid: int, c: Company):
    if not db.query_one("SELECT id FROM companies WHERE id = ? AND user_id = ?", (cid, uid())):
        raise HTTPException(404, "Company not found")
    return ps.upsert_company(c.model_dump(), cid)


@router.delete("/companies/{cid}")
def del_company(cid: int):
    ps.delete_company(cid)
    return {"ok": True}


@router.post("/companies/import")
def import_companies():
    return {"imported": ps.import_portals_yml()}


@router.get("/companies/portals.yml", response_class=PlainTextResponse)
def portals_yml():
    ps.write_portals_yml()
    return user_path("portals.yml").read_text(encoding="utf-8")
