from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import date, timedelta
from typing import Any, Literal

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from .. import audit, db, tasks
from ..context import uid
from ..services import entitlements, tracking
from ..files import atomic_write, data_path, user_path
from ..services import browser_prep, documents, outreach, pipeline, profile_service as ps, resume_engine as re_

router = APIRouter(prefix="/api", tags=["documents"])

# Approved statuses (spec Part 13). Internal key "prepared" = "Application Started".
APP_STATUSES = {"prepared": "Application Started", "applied": "Applied", "assessment": "Assessment", "interview": "Interview",
                "shortlisted": "Shortlisted", "offer": "Offer", "rejected": "Rejected", "withdrawn": "Withdrawn"}


TAILOR_MIN_SCORE = 40.0   # any Recommended job (eligible, verified, 4.0+/10); was 8.0, lowered 2026-12-31 because real scores rarely reached it


class ResumeRename(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class ResumeEdit(BaseModel):
    content: dict[str, Any]


# ---------------------------------------------------------------- resumes
@router.post("/jobs/{job_id}/resumes")
def generate(job_id: str):
    j = pipeline.get_job(job_id)
    if not j:
        raise HTTPException(404, "Job not found")
    if j["status"] not in ("qualified", "shortlisted"):
        raise HTTPException(409, f"Tailoring is only available for recommended jobs. This job is '{j['status_label']}'.")
    if (j.get("match_score") or 0) < TAILOR_MIN_SCORE:
        raise HTTPException(409, f"Tailoring is available for Recommended jobs scoring 4.0/10 or more. This job scores {(j.get('match_score') or 0) / 10:.1f}/10.")

    entitlements.check("resumes_count")
    entitlements.consume("resume_generation")

    def work(t):
        r = re_.generate(job_id, t)
        tracking.event("resume_tailored", feature="resume", actor="system", meta={"ats_score": r["ats_score"]})
        return {"resume_id": r["id"], "ats_score": r["ats_score"]}
    return tasks.submit(f"resume:{job_id}", work, label="Generating tailored resume")


@router.get("/resumes")
def resumes(job_id: str | None = None):
    return re_.list_resumes(job_id)


@router.get("/resumes/{rid}")
def resume(rid: int):
    r = re_.get_resume(rid)
    if not r:
        raise HTTPException(404, "Resume not found")
    job = pipeline.get_job(r["job_id"])
    r["job"] = {k: job.get(k) for k in ("id", "title", "company", "description", "source_url", "match_score", "status", "status_label")}
    r["requirements"] = job.get("requirements")
    r["versions"] = db.query("SELECT id, version, status, ats_score, edited, created_at FROM resumes WHERE job_id = ? AND user_id = ? ORDER BY version DESC",
                             (r["job_id"], uid()))
    prof = ps.get_version(r["profile_version_id"])
    r["profile_version"] = prof["version"] if prof else None
    return r


@router.put("/resumes/{rid}")
def edit(rid: int, body: ResumeEdit):
    return re_.save_edit(rid, body.content)


@router.put("/resumes/{rid}/name")
def rename(rid: int, body: ResumeRename):
    if not re_.get_resume(rid):
        raise HTTPException(404, "Resume not found")
    db.execute("UPDATE resumes SET name = ?, updated_at = ? WHERE id = ? AND user_id = ?", (body.name.strip(), db.now_iso(), rid, uid()))
    return re_.get_resume(rid)


@router.delete("/resumes/{rid}")
def delete_resume(rid: int):
    """Delete a generated tailored resume (originals uploaded by the user are never deleted here)."""
    r = re_.get_resume(rid)
    if not r:
        raise HTTPException(404, "Resume not found")
    if db.query_one("SELECT 1 FROM applications WHERE resume_id = ? AND user_id = ?", (rid, uid())):
        db.execute("UPDATE applications SET resume_id = NULL WHERE resume_id = ? AND user_id = ?", (rid, uid()))
    for k in ("pdf_path", "docx_path"):
        if r.get(k):
            data_path(r[k]).unlink(missing_ok=True)
    db.execute("DELETE FROM resumes WHERE id = ? AND user_id = ?", (rid, uid()))
    audit.log("document", "resume_deleted", f"Deleted tailored resume v{r['version']}", entity_type="resume", entity_id=rid)
    return {"ok": True}


@router.post("/resumes/{rid}/approve")
def approve(rid: int):
    return re_.approve(rid)


@router.post("/resumes/{rid}/discard")
def discard(rid: int):
    return re_.reject(rid)


@router.get("/resumes/{rid}/download")
def download(rid: int, format: Literal["pdf", "docx"] = "pdf"):
    r = re_.get_resume(rid)
    if not r:
        raise HTTPException(404, "Resume not found")
    path = data_path(r["pdf_path"] if format == "pdf" else r["docx_path"])
    if not path.exists():
        raise HTTPException(404, "File missing on disk; regenerate the resume")
    name = (r["content"].get("basics", {}).get("name") or "resume").replace(" ", "_")
    tracking.event("resume_downloaded", feature="resume", meta={"format": format})
    audit.log("document", "resume_downloaded", f"Downloaded resume v{r['version']} as {format.upper()}", entity_type="resume", entity_id=rid)
    media = "application/pdf" if format == "pdf" else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    return FileResponse(path, media_type=media, filename=f"{name}_v{r['version']}.{format}")


@router.get("/resumes/{rid}/pages/{page}")
def page_png(rid: int, page: int):
    r = re_.get_resume(rid)
    if not r:
        raise HTTPException(404, "Resume not found")
    path = data_path(r["pdf_path"])
    if not path.exists():
        raise HTTPException(404, "File missing on disk")
    try:
        png, n = documents.render_page_png(path.read_bytes(), page)
    except IndexError:
        raise HTTPException(404, "Page out of range")
    return Response(png, media_type="image/png", headers={"X-Page-Count": str(n), "Cache-Control": "private, max-age=300"})


# ---------------------------------------------------------------- applications
class AppCreate(BaseModel):
    job_id: str


class ManualApp(BaseModel):
    company: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=200)
    job_url: str | None = Field(default=None, max_length=2000)
    applied_on: str | None = Field(default=None, max_length=10)
    status: str = "applied"


class AppPatch(BaseModel):
    status: str | None = None
    next_action: str | None = Field(default=None, max_length=300)
    next_action_date: str | None = None
    notes: str | None = Field(default=None, max_length=5000)
    rejection_reason: str | None = Field(default=None, max_length=300)
    reviewed: bool | None = None
    answers: list[dict] | None = None
    company: str | None = Field(default=None, max_length=200)
    title: str | None = Field(default=None, max_length=200)
    job_url: str | None = Field(default=None, max_length=2000)
    applied_on: str | None = Field(default=None, max_length=10)


def _valid_date(v: str | None) -> str | None:
    if not v:
        return None
    try:
        return date.fromisoformat(v[:10]).isoformat()
    except ValueError:
        raise HTTPException(422, "Dates must be YYYY-MM-DD")


def _valid_url(v: str | None) -> str | None:
    v = (v or "").strip() or None
    if v and not v.lower().startswith(("http://", "https://")):
        raise HTTPException(422, "Job URL must start with http:// or https://")
    return v


def _app(aid: int) -> dict:
    a = db.query_one("SELECT a.*, COALESCE(a.title, j.title) AS title, COALESCE(a.company, j.company) AS company, j.location, j.source, "
                     "j.source_url, j.apply_url, j.status AS job_status, r.version AS resume_version, r.ats_score "
                     "FROM applications a LEFT JOIN jobs j ON j.id = a.job_id LEFT JOIN resumes r ON r.id = a.resume_id "
                     "WHERE a.id = ? AND a.user_id = ?", (aid, uid()))
    if not a:
        raise HTTPException(404, "Application not found")
    a["answers"] = db.jloads(a["answers"], [])
    a["prefill_log"] = db.jloads(a["prefill_log"], None)
    a["status_label"] = APP_STATUSES.get(a["status"], a["status"])
    a["history"] = db.query("SELECT * FROM application_history WHERE application_id = ? ORDER BY id", (aid,))
    a["official_link"] = a.get("apply_url") or a.get("source_url") or a.get("job_url")
    a["attachments"] = db.query("SELECT id, filename, mime, size, created_at FROM application_attachments WHERE application_id = ? AND user_id = ? "
                                "ORDER BY id", (aid, uid()))
    a["reminders"] = db.query("SELECT * FROM reminders WHERE application_id = ? AND user_id = ? AND status != 'dismissed' ORDER BY due_on", (aid, uid()))
    a["note_items"] = notes_for("application", str(aid))
    return a


@router.get("/applications")
def list_apps(status: str = "", q: str = "", sort: str = "updated", archived: bool = False):
    where, params = ["a.user_id = ?", "a.archived_at IS NOT NULL" if archived else "a.archived_at IS NULL"], [uid()]
    if status:
        vals = status.split(",")
        where.append(f"a.status IN ({','.join('?' for _ in vals)})")
        params += vals
    if q:
        where.append("(COALESCE(a.title, j.title) LIKE ? OR COALESCE(a.company, j.company) LIKE ?)")
        params += [f"%{q}%"] * 2
    order = {"updated": "a.updated_at DESC", "company": "COALESCE(a.company, j.company) COLLATE NOCASE",
             "next": "COALESCE(a.next_action_date,'9999')", "created": "a.created_at DESC",
             "applied": "COALESCE(a.applied_on, substr(a.submitted_at,1,10), '') DESC"}.get(sort, "a.updated_at DESC")
    rows = db.query(f"SELECT a.id, a.status, a.next_action, a.next_action_date, a.created_at, a.updated_at, a.submitted_at, a.reviewed, "
                    f"a.manual, a.archived_at, a.applied_on, a.job_url, j.id AS job_id, COALESCE(a.title, j.title) AS title, "
                    f"COALESCE(a.company, j.company) AS company, j.source, j.location, "
                    f"(SELECT COUNT(*) FROM application_attachments t WHERE t.application_id = a.id) AS attachment_count, "
                    f"(SELECT MIN(due_on) FROM reminders m WHERE m.application_id = a.id AND m.status = 'pending') AS next_reminder "
                    f"FROM applications a LEFT JOIN jobs j ON j.id = a.job_id WHERE {' AND '.join(where)} ORDER BY {order}", params)
    for r in rows:
        r["status_label"] = APP_STATUSES.get(r["status"], r["status"])
    counts = {s: db.query_one("SELECT COUNT(*) n FROM applications WHERE status = ? AND user_id = ? AND archived_at IS NULL", (s, uid()))["n"]
              for s in APP_STATUSES}
    counts["archived"] = db.query_one("SELECT COUNT(*) n FROM applications WHERE user_id = ? AND archived_at IS NOT NULL", (uid(),))["n"]
    return {"items": rows, "counts": counts, "statuses": APP_STATUSES}


@router.post("/applications")
def create_app(body: AppCreate):
    """Start an application for a recommended job: opens the official link for the user to apply personally.
    Status stays 'Application Started' until the user confirms they submitted it. Never auto-submits."""
    j = pipeline.get_job(body.job_id)
    if not j:
        raise HTTPException(404, "Job not found")
    if j["status"] not in ("qualified", "shortlisted"):
        raise HTTPException(409, "Apply is available only for recommended jobs that passed eligibility and verification.")
    link = j.get("apply_url") or j.get("source_url")
    if not link:
        raise HTTPException(409, "No Application Link: this posting has no official application URL.")
    existing = db.query_one("SELECT id FROM applications WHERE job_id = ? AND user_id = ? AND status NOT IN ('withdrawn')", (body.job_id, uid()))
    if existing:
        return _app(existing["id"])
    # An approved tailored resume is used when there is one; otherwise the user applies with their own resume.
    resume = db.query_one("SELECT id FROM resumes WHERE job_id = ? AND user_id = ? AND status = 'approved' ORDER BY version DESC LIMIT 1", (body.job_id, uid()))
    prof = ps.active_profile()
    answers = re_.draft_answers(j, ps.verified_view(prof)) if prof else []
    now = db.now_iso()
    entitlements.check("applications_tracked")
    aid = db.execute("INSERT INTO applications(job_id, resume_id, status, next_action, answers, created_at, updated_at, user_id, company, title, job_url) "
                     "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                     (body.job_id, resume["id"] if resume else None, "prepared", "Apply on the official page, then confirm here",
                      db.jdumps(answers), now, now, uid(), j["company"], j["title"], link))
    tracking.event("application_prepared", feature="applications", actor="system")
    db.execute("INSERT INTO application_history(application_id, from_status, to_status, note, at) VALUES (?,?,?,?,?)",
               (aid, None, "prepared", "Application started", now))
    audit.log("decision", "application_prepared", f"Application started for '{j['title']}' at {j['company']} (not submitted)",
              entity_type="application", entity_id=aid)
    return _app(aid)


@router.post("/applications/manual")
def create_manual_app(body: ManualApp):
    if body.status not in APP_STATUSES:
        raise HTTPException(422, "Unknown status")
    now = db.now_iso()
    applied_on = _valid_date(body.applied_on)
    aid = db.execute("INSERT INTO applications(job_id, status, created_at, updated_at, user_id, company, title, job_url, applied_on, manual, "
                     "submitted_at, outcome_source) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                     (None, body.status, now, now, uid(), body.company.strip(), body.title.strip(), _valid_url(body.job_url), applied_on, 1,
                      (applied_on + "T00:00:00+00:00") if applied_on and body.status != "prepared" else None, "user_reported"))
    db.execute("INSERT INTO application_history(application_id, from_status, to_status, note, at) VALUES (?,?,?,?,?)",
               (aid, None, body.status, "Added manually", now))
    tracking.event("application_status_updated", feature="applications", meta={"to_status": body.status, "manual": True})
    audit.log("decision", "application_manual", f"Added application: '{body.title}' at {body.company}", entity_type="application", entity_id=aid)
    return _app(aid)


@router.get("/applications/{aid}")
def get_app(aid: int):
    return _app(aid)


@router.get("/applications/{aid}/copy-details")
def copy_details(aid: int):
    """Confirmed profile details to copy into the employer's form (manual application assistance)."""
    _app(aid)
    prof = ps.active_profile()
    if not prof:
        return {"values": {}, "message": "Confirm your profile to see your details here."}
    return {"values": browser_prep.build_values(ps.verified_view(prof))}


@router.patch("/applications/{aid}")
def patch_app(aid: int, body: AppPatch):
    a = _app(aid)
    fields, now = {}, db.now_iso()
    if body.status and body.status != a["status"]:
        if body.status not in APP_STATUSES:
            raise HTTPException(422, "Unknown status")
        fields["status"] = body.status
        if body.status == "applied" and not a.get("submitted_at"):
            fields["submitted_at"] = now
            fields["applied_on"] = a.get("applied_on") or now[:10]
        db.execute("INSERT INTO application_history(application_id, from_status, to_status, note, at) VALUES (?,?,?,?,?)",
                   (aid, a["status"], body.status, body.notes if body.notes and body.notes != a["notes"] else None, now))
        fields["outcome_source"] = "user_reported"
        tracking.event({"interview": "interview_reported", "offer": "offer_reported"}.get(body.status, "application_status_updated"),
                       feature="applications", meta={"from_status": a["status"], "to_status": body.status})
        audit.log("decision", "application_status", f"'{a['title']}' at {a['company']}: {APP_STATUSES.get(a['status'], a['status'])} → "
                  f"{APP_STATUSES[body.status]} (updated by you)", entity_type="application", entity_id=aid,
                  notify=body.status in ("interview", "offer", "assessment"), link=f"/app/applications?open={aid}")
    for f in ("next_action", "next_action_date", "notes", "rejection_reason"):
        v = getattr(body, f)
        if v is not None:
            fields[f] = v or None
    for f in ("company", "title"):
        v = getattr(body, f)
        if v is not None and v.strip():
            fields[f] = v.strip()
    if body.job_url is not None:
        fields["job_url"] = _valid_url(body.job_url)
    if body.applied_on is not None:
        fields["applied_on"] = _valid_date(body.applied_on)
    if body.reviewed is not None:
        fields["reviewed"] = 1 if body.reviewed else 0
        if body.reviewed:
            audit.log("decision", "application_reviewed", f"User reviewed prepared data for '{a['title']}'", entity_type="application", entity_id=aid)
    if body.answers is not None:
        fields["answers"] = db.jdumps([{"question": str(x.get("question", ""))[:300], "answer": str(x.get("answer", ""))[:3000],
                                        "source": "Edited by you" if x.get("edited") else str(x.get("source", ""))[:100]} for x in body.answers][:40])
    if fields:
        fields["updated_at"] = now
        db.execute(f"UPDATE applications SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ? AND user_id = ?", (*fields.values(), aid, uid()))
    return _app(aid)


@router.post("/applications/{aid}/archive")
def archive_app(aid: int):
    a = _app(aid)
    db.execute("UPDATE applications SET archived_at = ?, updated_at = ? WHERE id = ? AND user_id = ?", (db.now_iso(), db.now_iso(), aid, uid()))
    audit.log("decision", "application_archived", f"Archived '{a['title']}' at {a['company']}", entity_type="application", entity_id=aid)
    return _app(aid)


@router.post("/applications/{aid}/restore")
def restore_app(aid: int):
    a = _app(aid)
    db.execute("UPDATE applications SET archived_at = NULL, updated_at = ? WHERE id = ? AND user_id = ?", (db.now_iso(), aid, uid()))
    audit.log("decision", "application_restored", f"Restored '{a['title']}' at {a['company']}", entity_type="application", entity_id=aid)
    return _app(aid)


@router.delete("/applications/{aid}")
def delete_app(aid: int):
    a = _app(aid)
    for t in db.query("SELECT stored_path FROM application_attachments WHERE application_id = ? AND user_id = ?", (aid, uid())):
        data_path(t["stored_path"]).unlink(missing_ok=True)
    db.execute("DELETE FROM notes WHERE user_id = ? AND entity_type = 'application' AND entity_id = ?", (uid(), str(aid)))
    db.execute("DELETE FROM applications WHERE id = ? AND user_id = ?", (aid, uid()))
    audit.log("decision", "application_deleted", f"Deleted application record for '{a['title']}'", entity_type="application", entity_id=aid)
    return {"ok": True}


# ---------------------------------------------------------------- application attachments (PDF/DOCX)
ATTACH_TYPES = {".pdf": "application/pdf", ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
MAX_ATTACH_MB = 10


@router.post("/applications/{aid}/attachments")
async def add_attachment(aid: int, file: UploadFile = File(...)):
    _app(aid)
    name = os.path.basename(file.filename or "file")
    ext = os.path.splitext(name.lower())[1]
    if ext not in ATTACH_TYPES:
        raise HTTPException(422, "Attachments must be PDF or DOCX files.")
    data = await file.read(MAX_ATTACH_MB * 1024 * 1024 + 1)
    if len(data) > MAX_ATTACH_MB * 1024 * 1024:
        raise HTTPException(413, f"Attachments can be at most {MAX_ATTACH_MB} MB.")
    if ext == ".pdf" and not data.startswith(b"%PDF"):
        raise HTTPException(422, "This file is not a valid PDF.")
    if ext == ".docx" and not data.startswith(b"PK"):
        raise HTTPException(422, "This file is not a valid DOCX document.")
    n = db.query_one("SELECT COUNT(*) n FROM application_attachments WHERE application_id = ? AND user_id = ?", (aid, uid()))["n"]
    if n >= 20:
        raise HTTPException(409, "An application can have at most 20 attachments.")
    sha = hashlib.sha256(data).hexdigest()
    safe = re.sub(r"[^A-Za-z0-9._\-]", "_", name)[:80]
    path = user_path("attachments", f"app{aid}_{sha[:12]}{ext}")
    atomic_write(path, data)
    tid = db.execute("INSERT INTO application_attachments(user_id, application_id, filename, stored_path, mime, size, sha256, created_at) "
                     "VALUES (?,?,?,?,?,?,?,?)", (uid(), aid, safe, str(path.relative_to(data_path())), ATTACH_TYPES[ext], len(data), sha, db.now_iso()))
    audit.log("document", "attachment_added", f"Attached '{safe}' to an application", entity_type="application", entity_id=aid)
    return db.query_one("SELECT id, filename, mime, size, created_at FROM application_attachments WHERE id = ?", (tid,))


def _attachment(aid: int, tid: int) -> dict:
    t = db.query_one("SELECT * FROM application_attachments WHERE id = ? AND application_id = ? AND user_id = ?", (tid, aid, uid()))
    if not t:
        raise HTTPException(404, "Attachment not found")
    return t


@router.get("/applications/{aid}/attachments/{tid}")
def get_attachment(aid: int, tid: int, inline: bool = False):
    t = _attachment(aid, tid)
    path = data_path(t["stored_path"])
    if not path.exists():
        raise HTTPException(404, "File missing on disk")
    return FileResponse(path, media_type=t["mime"], filename=t["filename"], content_disposition_type="inline" if inline and t["mime"] == "application/pdf" else "attachment",
                        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


@router.delete("/applications/{aid}/attachments/{tid}")
def delete_attachment(aid: int, tid: int):
    t = _attachment(aid, tid)
    data_path(t["stored_path"]).unlink(missing_ok=True)
    db.execute("DELETE FROM application_attachments WHERE id = ? AND user_id = ?", (tid, uid()))
    audit.log("document", "attachment_deleted", f"Removed attachment '{t['filename']}'", entity_type="application", entity_id=aid)
    return {"ok": True}


# ---------------------------------------------------------------- private notes (jobs & applications)
class NoteIn(BaseModel):
    body: str = Field(min_length=1, max_length=5000)


def _owns(entity_type: str, entity_id: str) -> None:
    if entity_type == "job":
        ok = db.query_one("SELECT 1 FROM jobs WHERE id = ? AND user_id = ?", (entity_id, uid()))
    elif entity_type == "application":
        ok = db.query_one("SELECT 1 FROM applications WHERE id = ? AND user_id = ?", (entity_id, uid()))
    else:
        raise HTTPException(422, "Notes can be added to jobs or applications")
    if not ok:
        raise HTTPException(404, "Not found")


def notes_for(entity_type: str, entity_id: str) -> list[dict]:
    return db.query("SELECT id, body, created_at, updated_at FROM notes WHERE user_id = ? AND entity_type = ? AND entity_id = ? ORDER BY id DESC",
                    (uid(), entity_type, entity_id))


@router.get("/notes/{entity_type}/{entity_id}")
def list_notes(entity_type: str, entity_id: str):
    _owns(entity_type, entity_id)
    return {"items": notes_for(entity_type, entity_id)}


@router.post("/notes/{entity_type}/{entity_id}")
def add_note(entity_type: str, entity_id: str, body: NoteIn):
    _owns(entity_type, entity_id)
    now = db.now_iso()
    nid = db.execute("INSERT INTO notes(user_id, entity_type, entity_id, body, created_at, updated_at) VALUES (?,?,?,?,?,?)",
                     (uid(), entity_type, entity_id, body.body.strip(), now, now))
    return db.query_one("SELECT id, body, created_at, updated_at FROM notes WHERE id = ?", (nid,))


@router.put("/notes/item/{nid}")
def edit_note(nid: int, body: NoteIn):
    if not db.query_one("SELECT 1 FROM notes WHERE id = ? AND user_id = ?", (nid, uid())):
        raise HTTPException(404, "Note not found")
    db.execute("UPDATE notes SET body = ?, updated_at = ? WHERE id = ? AND user_id = ?", (body.body.strip(), db.now_iso(), nid, uid()))
    return db.query_one("SELECT id, body, created_at, updated_at FROM notes WHERE id = ?", (nid,))


@router.delete("/notes/item/{nid}")
def delete_note(nid: int):
    if not db.query_one("SELECT 1 FROM notes WHERE id = ? AND user_id = ?", (nid, uid())):
        raise HTTPException(404, "Note not found")
    db.execute("DELETE FROM notes WHERE id = ? AND user_id = ?", (nid, uid()))
    return {"ok": True}


# ---------------------------------------------------------------- follow-up reminders (in-app only)
class ReminderIn(BaseModel):
    due_on: str = Field(max_length=10)
    note: str | None = Field(default=None, max_length=300)


class ReminderPatch(BaseModel):
    action: Literal["approve", "done", "dismiss", "reschedule"]
    due_on: str | None = None


FOLLOW_UP_DAYS = {"applied": 7, "assessment": 3, "interview": 2}


@router.get("/reminders")
def list_reminders(include_done: bool = False):
    rows = db.query("SELECT m.*, COALESCE(a.title, j.title) AS title, COALESCE(a.company, j.company) AS company FROM reminders m "
                    "LEFT JOIN applications a ON a.id = m.application_id LEFT JOIN jobs j ON j.id = a.job_id WHERE m.user_id = ? "
                    + ("" if include_done else "AND m.status IN ('pending','suggested') ") + "ORDER BY m.due_on", (uid(),))
    return {"items": rows}


@router.post("/applications/{aid}/reminders")
def add_reminder(aid: int, body: ReminderIn):
    _app(aid)
    due = _valid_date(body.due_on)
    now = db.now_iso()
    rid = db.execute("INSERT INTO reminders(user_id, application_id, due_on, note, source, status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
                     (uid(), aid, due, (body.note or "").strip() or "Follow up", "manual", "pending", now, now))
    return db.query_one("SELECT * FROM reminders WHERE id = ?", (rid,))


@router.post("/applications/{aid}/reminders/suggest")
def suggest_reminder(aid: int):
    """Suggest a follow-up date (needs the user's approval before it becomes a reminder). Nothing is sent to anyone."""
    a = _app(aid)
    days = FOLLOW_UP_DAYS.get(a["status"])
    if not days:
        raise HTTPException(409, "Follow-up suggestions are available for Applied, Assessment and Interview applications.")
    base = (a.get("applied_on") or (a.get("submitted_at") or a["updated_at"])[:10]) if a["status"] == "applied" else a["updated_at"][:10]
    due = max(date.fromisoformat(base) + timedelta(days=days), date.today() + timedelta(days=1)).isoformat()
    why = {"applied": "about a week after applying is a common time for a polite follow-up",
           "assessment": "a few days after an assessment is a reasonable time to check on next steps",
           "interview": "a thank-you or status check a couple of days after an interview is common"}[a["status"]]
    now = db.now_iso()
    db.execute("DELETE FROM reminders WHERE application_id = ? AND user_id = ? AND status = 'suggested'", (aid, uid()))
    rid = db.execute("INSERT INTO reminders(user_id, application_id, due_on, note, source, status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
                     (uid(), aid, due, f"Follow up — {why}", "suggested", "suggested", now, now))
    return db.query_one("SELECT * FROM reminders WHERE id = ?", (rid,))


@router.patch("/reminders/{rid}")
def patch_reminder(rid: int, body: ReminderPatch):
    r = db.query_one("SELECT * FROM reminders WHERE id = ? AND user_id = ?", (rid, uid()))
    if not r:
        raise HTTPException(404, "Reminder not found")
    fields = {"updated_at": db.now_iso()}
    if body.action == "approve":
        if r["status"] != "suggested":
            raise HTTPException(409, "Only suggested reminders need approval")
        fields["status"] = "pending"
        if body.due_on:
            fields["due_on"] = _valid_date(body.due_on)
    elif body.action == "done":
        fields["status"] = "done"
    elif body.action == "dismiss":
        fields["status"] = "dismissed"
    else:
        fields.update(due_on=_valid_date(body.due_on) or r["due_on"], notified_at=None)
    db.execute(f"UPDATE reminders SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ? AND user_id = ?", (*fields.values(), rid, uid()))
    return db.query_one("SELECT * FROM reminders WHERE id = ?", (rid,))


def notify_due_reminders() -> int:
    """Maintenance loop: one in-app notification per due reminder (no email/push)."""
    from ..context import as_user
    n = 0
    for r in db.query("SELECT m.*, COALESCE(a.title, j.title) AS title, COALESCE(a.company, j.company) AS company FROM reminders m "
                      "LEFT JOIN applications a ON a.id = m.application_id LEFT JOIN jobs j ON j.id = a.job_id "
                      "WHERE m.status = 'pending' AND m.notified_at IS NULL AND m.due_on <= ?", (date.today().isoformat(),)):
        u = db.query_one("SELECT * FROM users WHERE id = ?", (r["user_id"],))
        if not u:
            continue
        with as_user(u):
            audit.log("reminder", "follow_up_due", f"Follow-up due: {r['title'] or 'application'} at {r['company'] or ''} — {r['note'] or ''}".strip(),
                      notify=True, link=f"/app/applications?open={r['application_id']}", entity_type="application", entity_id=r["application_id"])
        db.execute("UPDATE reminders SET notified_at = ? WHERE id = ?", (db.now_iso(), r["id"]))
        n += 1
    return n


@router.get("/browser/status")
def browser_available():
    ok, why = browser_prep.playwright_available()
    return {"available": ok, "message": why}


@router.post("/applications/{aid}/launch-browser")
def launch(aid: int):
    if not entitlements.flag("browser_prep"):
        raise HTTPException(409, "Browser preparation is disabled by the administrator.")
    entitlements.require_feature("automation")
    a = _app(aid)
    if not a["reviewed"]:
        raise HTTPException(409, "Review the job, selected resume and prepared form data first.")
    ok, why = browser_prep.playwright_available()
    if not ok:
        raise HTTPException(409, why)
    r = re_.get_resume(a["resume_id"])
    vp = ps.verified_view(ps.get_version(r["profile_version_id"]))
    log = data_path("tmp", f"prefill_u{uid()}_app{aid}.json")
    browser_prep.launch(a["apply_url"] or a["source_url"], browser_prep.build_values(vp), data_path(r["pdf_path"]), log)
    db.execute("UPDATE applications SET prefill_log = ?, updated_at = ? WHERE id = ? AND user_id = ?",
               (db.jdumps({"status": "launching", "log_file": str(log.name)}), db.now_iso(), aid))
    audit.log("automation", "browser_launched", f"Opened application page for '{a['title']}' in your local browser profile. "
              "JobPilot fills supported fields only and never submits.", entity_type="application", entity_id=aid,
              source_ref=a["apply_url"])
    return {"ok": True}


@router.get("/applications/{aid}/prefill")
def prefill_status(aid: int):
    a = _app(aid)
    log = data_path("tmp", f"prefill_u{uid()}_app{aid}.json")
    if not log.exists():
        return a["prefill_log"] or {"status": "not_started"}
    try:
        data = json.loads(log.read_text(encoding="utf-8"))
    except ValueError:
        return {"status": "starting"}
    if data.get("status") in ("paused_for_user", "browser_closed", "failed") and (a["prefill_log"] or {}).get("status") != data["status"]:
        db.execute("UPDATE applications SET prefill_log = ? WHERE id = ? AND user_id = ?", (db.jdumps(data), aid, uid()))
        audit.log("automation", "prefill_" + data["status"], f"Prefill for '{a['title']}': {data['status']} — "
                  f"{len([f for f in data.get('filled', []) if f.get('action') in ('filled', 'attached')])} field(s) filled",
                  level="warning" if data["status"] == "failed" else "info", entity_type="application", entity_id=aid,
                  details={"filled": data.get("filled"), "error": data.get("error")})
    return data


# ---------------------------------------------------------------- contacts & outreach
class ContactIn(BaseModel):
    name: str
    role: str | None = None
    company: str | None = None
    email: str | None = None
    profile_url: str | None = None
    source_url: str | None = None
    source_label: str | None = None
    verification: Literal["verified", "public_unverified", "inferred"] = "public_unverified"
    relationship: str | None = None
    notes: str | None = None
    job_id: str | None = None


class DraftCreate(BaseModel):
    kind: Literal["referral", "recruiter_email", "connection", "follow_up"]
    job_id: str | None = None
    contact_id: int | None = None


class DraftPatch(BaseModel):
    subject: str | None = None
    body: str | None = None
    action: Literal["approve", "mark_sent"] | None = None


@router.get("/contacts")
def contacts(q: str = "", job_id: str = ""):
    where, params = ["c.user_id = ?"], [uid()]
    if q:
        where.append("(c.name LIKE ? OR c.company LIKE ? OR c.role LIKE ?)")
        params += [f"%{q}%"] * 3
    if job_id:
        where.append("c.job_id = ?")
        params.append(job_id)
    rows = db.query(f"SELECT c.*, j.title AS job_title FROM contacts c LEFT JOIN jobs j ON j.id = c.job_id WHERE {' AND '.join(where)} "
                    f"ORDER BY c.created_at DESC", params)
    drafts = db.query("SELECT d.*, c.name AS contact_name, j.title AS job_title, j.company AS job_company FROM outreach_drafts d "
                      "LEFT JOIN contacts c ON c.id = d.contact_id LEFT JOIN jobs j ON j.id = d.job_id WHERE d.user_id = ? ORDER BY d.updated_at DESC", (uid(),))
    return {"contacts": rows, "drafts": drafts, "verification_labels": outreach.VERIFICATION, "kinds": outreach.KINDS}


@router.post("/contacts")
def add_contact(c: ContactIn):
    return outreach.save_contact(c.model_dump())


@router.put("/contacts/{cid}")
def edit_contact(cid: int, c: ContactIn):
    if not db.query_one("SELECT id FROM contacts WHERE id = ? AND user_id = ?", (cid, uid())):
        raise HTTPException(404, "Contact not found")
    return outreach.save_contact(c.model_dump(), cid)


@router.delete("/contacts/{cid}")
def del_contact(cid: int):
    c = db.query_one("SELECT * FROM contacts WHERE id = ? AND user_id = ?", (cid, uid()))
    if not c:
        raise HTTPException(404, "Contact not found")
    db.execute("DELETE FROM contacts WHERE id = ? AND user_id = ?", (cid, uid()))
    audit.log("decision", "contact_deleted", f"Deleted contact {c['name']}", entity_type="contact", entity_id=cid)
    return {"ok": True}


@router.post("/outreach")
def new_draft(body: DraftCreate):
    entitlements.require_feature("outreach")
    return outreach.generate_draft(body.kind, body.job_id, body.contact_id)


@router.patch("/outreach/{did}")
def patch_draft(did: int, body: DraftPatch):
    return outreach.update_draft(did, body.model_dump(exclude_unset=True))


@router.delete("/outreach/{did}")
def del_draft(did: int):
    outreach.delete_draft(did)
    return {"ok": True}
