"""User-scoped dashboard, approvals, analytics, activity, notifications, tasks, search,
personal settings and personal data export."""
from __future__ import annotations

import io
import zipfile
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from .. import audit, db, tasks
from ..config import settings
from ..context import current_user, uid
from ..files import user_path
from ..services import ai, discovery, entitlements, pipeline, profile_service as ps, tracking

router = APIRouter(prefix="/api", tags=["system"])


def _system_health() -> dict:
    last = db.get_user_setting("last_discovery", None)
    failures = db.query_one("SELECT COUNT(*) n FROM audit_events WHERE user_id = ? AND level = 'error' AND at >= datetime('now','-1 day')",
                            (uid(),))["n"]
    from ..services.browser_prep import playwright_available
    pw, pw_msg = playwright_available()
    return {"database": "ok", "last_discovery": last, "errors_24h": failures, "ai": ai.status(),
            "scheduler": discovery.get_schedule(), "browser_automation": {"available": pw and entitlements.flag("browser_prep"), "message": pw_msg},
            "storage_note": None if settings.persistent_storage or not settings.is_production else
            "Hosted storage is not yet persistent: export your data regularly."}


@router.get("/dashboard")
def dashboard():
    u = uid()
    prof = ps.active_profile()
    draft = ps.latest_draft()
    c = {r["status"]: r["n"] for r in db.query("SELECT status, COUNT(*) n FROM jobs WHERE user_id = ? GROUP BY status", (u,))}
    rec = db.query("SELECT id, title, company, location, work_mode, match_score, status, posted_at, source, salary_text, verified_at, "
                   "employment_type, alt_urls, page_status, extraction_complete FROM jobs WHERE user_id = ? AND status IN ('qualified','shortlisted') "
                   "ORDER BY match_score DESC LIMIT 6", (u,))
    for r in rec:
        r["status_label"] = pipeline.STATUS_LABELS[r["status"]]
        r["alt_urls"] = db.jloads(r["alt_urls"], [])
    docs_review = db.query("SELECT r.id, r.version, r.ats_score, r.created_at, j.title, j.company FROM resumes r JOIN jobs j ON j.id = r.job_id "
                           "WHERE r.user_id = ? AND r.status = 'draft' ORDER BY r.created_at DESC LIMIT 5", (u,))
    apps = {r["status"]: r["n"] for r in db.query("SELECT status, COUNT(*) n FROM applications WHERE user_id = ? AND archived_at IS NULL GROUP BY status", (u,))}
    dated_rec = db.query_one("SELECT COUNT(*) n FROM jobs WHERE user_id = ? AND status IN ('qualified','shortlisted') AND posted_at IS NOT NULL", (u,))["n"]
    undated_rec = c.get("qualified", 0) + c.get("shortlisted", 0) - dated_rec
    recent = db.query("SELECT id, at, category, action, level, message, entity_type, entity_id FROM audit_events WHERE user_id = ? "
                      "ORDER BY id DESC LIMIT 8", (u,))
    usage = entitlements.usage_summary()
    alerts = []
    t = usage["trial"]
    if t and t["status"] == "active" and t["days_remaining"] <= entitlements.system()["trial_reminder_days"]:
        alerts.append({"level": "warning", "text": f"Your free trial ends in {t['days_remaining']} day(s). You'll move to the Free plan — no charge, data kept.",
                       "link": "/app/subscription"})
    for lim in usage["limits"]:
        if lim["limit"] and lim["used"] >= lim["limit"]:
            alerts.append({"level": "warning", "text": f"{lim['label']} limit reached ({lim['used']}/{lim['limit']}).", "link": "/app/usage"})
    return {
        "profile": {"verified": bool(prof), "version": prof["version"] if prof else None, "draft_pending": bool(draft),
                    "name": (((prof or {}).get("data", {}).get("basics", {}).get("name") or {}).get("value") if prof else None)
                    or (current_user() or {}).get("name")},
        "sections": {"recommended": dated_rec, "recommended_undated": undated_rec, "shortlisted": c.get("shortlisted", 0),
                     "near_match": c.get("near_match", 0) + c.get("below_threshold", 0), "rejected": c.get("not_eligible", 0),
                     "dismissed": c.get("dismissed", 0), "closed": c.get("expired", 0), "older": c.get("stale", 0),
                     "expired": c.get("expired", 0), "pending_verification": c.get("needs_review", 0) + c.get("new", 0),
                     "documents_awaiting_review": db.query_one("SELECT COUNT(*) n FROM resumes WHERE user_id = ? AND status = 'draft'", (u,))["n"],
                     "user_submitted": sum(v for k, v in apps.items() if k not in ("prepared", "withdrawn"))},
        "discovery": {"running": tasks.running("discovery", u), "last": db.get_user_setting("last_discovery", None),
                      "scores_outdated": bool(db.get_user_setting("scores_outdated_since", None)),
                      "needs_roles": not ps.get_preferences().get("target_roles")},
        "recommended": rec, "documents_review": docs_review, "applications": apps, "recent_activity": recent,
        "pending_approvals": len(_approvals()), "usage": ai.usage_summary(), "plan_usage": usage, "alerts": alerts,
        "health": _system_health(), "threshold": 65,
    }


def _approvals() -> list[dict]:
    u = uid()
    items = []
    for j in db.query("SELECT id, title, company, match_score, created_at FROM jobs WHERE user_id = ? AND status = 'qualified' AND decision IS NULL "
                      "ORDER BY match_score DESC", (u,)):
        items.append({"type": "job_shortlist", "id": j["id"], "title": f"{j['title']} — {j['company']}", "created_at": j["created_at"],
                      "what": f"Shortlist this qualifying job (match {j['match_score']}%)",
                      "next": "Shortlisting lets you generate a truthful tailored resume. Nothing is sent or submitted.", "link": f"/app/jobs/{j['id']}"})
    for j in db.query("SELECT id, title, company, match_score, decision_reason, created_at FROM jobs WHERE user_id = ? AND status = 'needs_review' "
                      "ORDER BY match_score DESC", (u,)):
        items.append({"type": "job_verification", "id": j["id"], "title": f"{j['title']} — {j['company']}", "created_at": j["created_at"],
                      "what": j["decision_reason"] or "Requirements need your confirmation",
                      "next": "Confirm only requirements you genuinely meet; the job is then re-evaluated against the threshold.", "link": f"/app/jobs/{j['id']}"})
    for r in db.query("SELECT r.id, r.version, r.ats_score, r.consistency, r.created_at, j.title, j.company FROM resumes r JOIN jobs j ON j.id = r.job_id "
                      "WHERE r.user_id = ? AND r.status = 'draft' ORDER BY r.created_at DESC", (u,)):
        ok = db.jloads(r["consistency"], {}).get("ok")
        items.append({"type": "resume_approval", "id": r["id"], "title": f"Resume v{r['version']} for {r['title']} — {r['company']}",
                      "created_at": r["created_at"],
                      "what": f"Approve tailored resume (estimated ATS {r['ats_score']}/100{', truthfulness check passed' if ok else ', HAS UNSUPPORTED CLAIMS'})",
                      "next": "Approved resumes can be used to prepare an application. Approval never submits anything.", "link": f"/app/resumes/{r['id']}"})
    for a in db.query("SELECT a.id, a.created_at, j.title, j.company FROM applications a JOIN jobs j ON j.id = a.job_id "
                      "WHERE a.user_id = ? AND a.status = 'prepared' AND a.reviewed = 0", (u,)):
        items.append({"type": "application_review", "id": a["id"], "title": f"Application: {a['title']} — {a['company']}",
                      "created_at": a["created_at"], "what": "Review the job, selected resume and prepared answers",
                      "next": "After review you can open the application page (prefill only). You submit personally.", "link": f"/app/applications?open={a['id']}"})
    for d in db.query("SELECT d.id, d.kind, d.created_at, c.name, j.company FROM outreach_drafts d LEFT JOIN contacts c ON c.id = d.contact_id "
                      "LEFT JOIN jobs j ON j.id = d.job_id WHERE d.user_id = ? AND d.status = 'draft'", (u,)):
        items.append({"type": "outreach_approval", "id": d["id"], "title": f"{d['kind'].replace('_', ' ').title()} draft"
                      + (f" to {d['name']}" if d["name"] else "") + (f" ({d['company']})" if d["company"] else ""),
                      "created_at": d["created_at"], "what": "Edit and approve this message draft",
                      "next": "Approval does not send it. You copy and send it yourself, then mark it as sent.", "link": f"/app/contacts?draft={d['id']}"})
    return items


@router.get("/approvals")
def approvals():
    items = _approvals()
    counts = {}
    for i in items:
        counts[i["type"]] = counts.get(i["type"], 0) + 1
    return {"items": items, "counts": counts}


@router.get("/analytics")
def analytics():
    u = uid()
    advanced = bool(entitlements.effective()["entitlements"].get("advanced_analytics"))
    total = db.query_one("SELECT COUNT(*) n FROM jobs WHERE user_id = ?", (u,))["n"]
    by_status = db.query("SELECT status, COUNT(*) n FROM jobs WHERE user_id = ? GROUP BY status", (u,))
    for r in by_status:
        r["label"] = pipeline.STATUS_LABELS.get(r["status"], r["status"])
    apps = db.query("SELECT status, COUNT(*) n FROM applications WHERE user_id = ? GROUP BY status", (u,))
    applied = db.query_one("SELECT COUNT(*) n FROM application_history h JOIN applications a ON a.id = h.application_id "
                           "WHERE a.user_id = ? AND h.to_status = 'applied'", (u,))["n"]
    interviews = db.query_one("SELECT COUNT(DISTINCT h.application_id) n FROM application_history h JOIN applications a ON a.id = h.application_id "
                              "WHERE a.user_id = ? AND h.to_status = 'interview'", (u,))["n"]
    per_day = db.query("SELECT substr(created_at,1,10) day, COUNT(*) discovered, SUM(CASE WHEN status IN ('qualified','shortlisted') THEN 1 ELSE 0 END) "
                       "qualifying FROM jobs WHERE user_id = ? AND created_at >= datetime('now','-30 days') GROUP BY day ORDER BY day", (u,))
    out = {"jobs_total": total, "by_status": by_status, "applications": apps, "applied": applied, "interviews": interviews,
           "interview_rate": round(100 * interviews / applied, 1) if applied >= 3 else None, "per_day": per_day,
           "usage": ai.usage_summary(), "advanced": advanced}
    if advanced:
        gate_fails = {}
        for r in db.query("SELECT eligibility FROM jobs WHERE user_id = ? AND eligibility_result = 'fail'", (u,)):
            for g in db.jloads(r["eligibility"], {}).get("gates", []):
                if g["result"] == "fail":
                    gate_fails[g["label"]] = gate_fails.get(g["label"], 0) + 1
        out.update(
            by_source=db.query("SELECT source, COUNT(*) total, SUM(CASE WHEN status IN ('qualified','shortlisted') THEN 1 ELSE 0 END) qualifying, "
                               "ROUND(AVG(match_score),1) avg_match FROM jobs WHERE user_id = ? GROUP BY source ORDER BY total DESC", (u,)),
            match_distribution=db.query("SELECT CAST(match_score / 10 AS INT) * 10 AS bucket, COUNT(*) n FROM jobs WHERE user_id = ? "
                                        "AND match_score IS NOT NULL GROUP BY bucket ORDER BY bucket", (u,)),
            gate_failures=sorted(({"label": k, "n": v} for k, v in gate_fails.items()), key=lambda x: -x["n"]),
            rejection_reasons=db.query("SELECT COALESCE(rejection_reason, 'Not recorded') reason, COUNT(*) n FROM applications "
                                       "WHERE user_id = ? AND status = 'rejected' GROUP BY reason", (u,)),
            ai_cost=db.query("SELECT substr(at,1,10) day, ROUND(SUM(cost_inr),4) cost, COUNT(*) calls, SUM(cached) cached FROM ai_usage "
                             "WHERE user_id = ? AND at >= datetime('now','-30 days') GROUP BY day ORDER BY day", (u,)))
    return out


@router.get("/activity")
def activity(q: str = "", category: str = "", level: str = "", entity_id: str = "", page: int = 1, page_size: int = 50):
    where, params = ["user_id = ?"], [uid()]
    if q:
        where.append("(message LIKE ? OR action LIKE ? OR source_ref LIKE ?)")
        params += [f"%{q}%"] * 3
    for col, val in (("category", category), ("level", level), ("entity_id", entity_id)):
        if val:
            where.append(f"{col} = ?")
            params.append(val)
    w = " AND ".join(where)
    page_size = max(1, min(200, page_size))
    total = db.query_one(f"SELECT COUNT(*) n FROM audit_events WHERE {w}", params)["n"]
    rows = db.query(f"SELECT * FROM audit_events WHERE {w} ORDER BY id DESC LIMIT ? OFFSET ?", params + [page_size, (max(1, page) - 1) * page_size])
    for r in rows:
        r["details"] = db.jloads(r["details"], None)
    return {"items": rows, "total": total, "page": page, "page_size": page_size}


@router.get("/notifications")
def notifications():
    rows = db.query("SELECT * FROM notifications WHERE user_id = ? ORDER BY id DESC LIMIT 30", (uid(),))
    unread = db.query_one("SELECT COUNT(*) n FROM notifications WHERE user_id = ? AND read = 0", (uid(),))["n"]
    return {"items": rows, "unread": unread}


class ReadIn(BaseModel):
    id: int | None = None


@router.post("/notifications/read")
def mark_read(body: ReadIn | None = None):
    """Mark one notification (id) or all as read."""
    if body and body.id:
        db.execute("UPDATE notifications SET read = 1 WHERE user_id = ? AND id = ?", (uid(), body.id))
    else:
        db.execute("UPDATE notifications SET read = 1 WHERE user_id = ? AND read = 0", (uid(),))
    return {"ok": True}


@router.get("/tasks/{tid}")
def task(tid: str):
    t = tasks.get(tid, uid())
    if not t:
        raise HTTPException(404, "Task not found")
    return t


@router.post("/tasks/{tid}/cancel")
def cancel(tid: str):
    if not tasks.get(tid, uid()):
        raise HTTPException(404, "Task not found")
    return tasks.cancel(tid)


@router.get("/search")
def search(q: str):
    q = q.strip()
    if len(q) < 2:
        return {"jobs": [], "applications": [], "contacts": []}
    like, u = f"%{q}%", uid()
    jobs = db.query("SELECT id, title, company, status FROM jobs WHERE user_id = ? AND (title LIKE ? OR company LIKE ?) ORDER BY updated_at DESC LIMIT 8",
                    (u, like, like))
    for j in jobs:
        j["status_label"] = pipeline.STATUS_LABELS.get(j["status"], j["status"])
    apps = db.query("SELECT a.id, j.title, j.company, a.status FROM applications a JOIN jobs j ON j.id = a.job_id "
                    "WHERE a.user_id = ? AND (j.title LIKE ? OR j.company LIKE ?) LIMIT 5", (u, like, like))
    contacts = db.query("SELECT id, name, company, role FROM contacts WHERE user_id = ? AND (name LIKE ? OR company LIKE ?) LIMIT 5", (u, like, like))
    return {"jobs": jobs, "applications": apps, "contacts": contacts}


# ---------------------------------------------------------------- personal settings
class AISettings(BaseModel):
    enabled: bool | None = None
    consent_profile_data: bool | None = None
    daily_cap_inr: float | None = None
    monthly_cap_inr: float | None = None
    daily_call_limit: int | None = None
    resume: bool | None = None


class Schedule(BaseModel):
    enabled: bool
    hour: int = Field(default=7, ge=0, le=23)   # legacy; discovery now runs every 24 hours


class NotifSettings(BaseModel):
    in_app: bool = True
    toasts: bool = True


@router.get("/settings")
def get_settings():
    return {"ai": ai.get_ai_settings(), "ai_status": ai.status(), "usage": ai.usage_summary(), "schedule": discovery.get_schedule(),
            "notifications": db.get_user_setting("notifications", {"in_app": True, "toasts": True}),
            "providers": {"gemini": {"env": "GEMINI_API_KEY", "configured": bool(settings.gemini_api_key)},
                          "groq": {"env": "GROQ_API_KEY", "configured": bool(settings.groq_api_key)},
                          "openai_compatible": {"env": "AI_API_KEY + AI_BASE_URL", "configured": bool(settings.openai_compat_key and settings.openai_compat_base)}},
            "storage": {"data_dir": "your private account storage", "environment": settings.env,
                        "files": ["cv.md", "profile.yml", "portals.yml", "jobs/<id>/report.md", "jobs/<id>/job.json", "resumes/", "reports/"]}}


@router.put("/settings/ai")
def put_ai(body: AISettings):
    return ai.save_ai_settings(body.model_dump(exclude_none=True))


@router.post("/settings/ai/test")
def test_ai():
    return ai.test_connection()


@router.put("/settings/schedule")
def put_schedule(body: Schedule):
    if body.enabled:
        entitlements.require_feature("automation")
    db.set_user_setting("schedule", body.model_dump())
    audit.log("settings", "schedule", f"Automatic discovery every 24 hours {'enabled' if body.enabled else 'disabled'}")
    return discovery.get_schedule()


@router.put("/settings/notifications")
def put_notifs(body: NotifSettings):
    db.set_user_setting("notifications", body.model_dump())
    return body.model_dump()


EXPORT_TABLES = {"profile_versions": "user_id", "uploads": "user_id", "jobs": "user_id", "resumes": "user_id", "applications": "user_id",
                 "contacts": "user_id", "outreach_drafts": "user_id", "companies": "user_id", "notifications": "user_id",
                 "audit_events": "user_id", "user_settings": "user_id", "skill_progress": "user_id", "subscriptions": "user_id",
                 "activity_events": "user_id", "notes": "user_id", "reminders": "user_id", "application_attachments": "user_id"}
# Never exported: password/OTP/session/token hashes, API keys, secrets. user_settings rows that hold secrets are filtered too.
SECRET_SETTING_KEYS = ("ai_api_key", "api_key", "token", "secret")


def _export_records(u: int) -> dict:
    me = db.query_one("SELECT id, email, name, phone, role, created_at, last_login_at, profile_completed_at FROM users WHERE id = ?", (u,))
    out = {"account": me}
    for t, col in EXPORT_TABLES.items():
        rows = db.query(f"SELECT * FROM {t} WHERE {col} = ?", (u,))
        if t == "user_settings":
            rows = [r for r in rows if not any(k in (r.get("key") or "").lower() for k in SECRET_SETTING_KEYS)]
        if t == "uploads":
            for r in rows:
                r.pop("stored_path", None)
        out[t] = rows
    out["application_history"] = db.query("SELECT h.* FROM application_history h JOIN applications a ON a.id = h.application_id WHERE a.user_id = ?", (u,))
    return out


@router.get("/data/export")
def export(request: Request, format: str = "zip"):
    """Everything belonging to the signed-in user. zip = records + private files; json / yaml = records only.
    Sensitive: needs a recent step-up (password + email code)."""
    from .accounts import require_step_up
    u = require_step_up(request)["id"]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")
    if format in ("json", "yaml"):
        recs = _export_records(u)
        if format == "json":
            body, media = db.jdumps(recs).encode("utf-8"), "application/json"
        else:
            import json as _json
            import yaml
            body, media = yaml.safe_dump(_json.loads(db.jdumps(recs)), allow_unicode=True, sort_keys=False).encode("utf-8"), "application/x-yaml"
        tracking.event("data_exported", feature="privacy", meta={"format": format})
        audit.log("system", "export", f"You exported your data ({format.upper()})")
        return StreamingResponse(io.BytesIO(body), media_type=media,
                                 headers={"Content-Disposition": f'attachment; filename="jobpilot-export-{stamp}.{format}"'})
    if format != "zip":
        raise HTTPException(422, "Format must be zip, json or yaml")
    buf = io.BytesIO()
    tables = EXPORT_TABLES
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        recs = _export_records(u)
        z.writestr("account.json", db.jdumps(recs.pop("account")))
        for t, rows in recs.items():
            z.writestr(f"records/{t}.json", db.jdumps(rows))
        root = user_path()
        if root.exists():
            for p in root.rglob("*"):
                if p.is_file():
                    z.write(p, "files/" + p.relative_to(root).as_posix())
    buf.seek(0)
    tracking.event("data_exported", feature="privacy")
    audit.log("system", "export", "You exported your data")
    return StreamingResponse(buf, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="jobpilot-export-{stamp}.zip"'})


@router.get("/profile/export")
def profile_export(format: str = "pdf"):
    """Your confirmed profile as a clean single-column document (PDF or DOCX). Only confirmed facts are included."""
    from ..services import documents, resume_engine
    prof = ps.active_profile()
    if not prof:
        raise HTTPException(409, "Confirm your profile first.")
    vp = ps.verified_view(prof)
    content = resume_engine.build_content(vp, {"title": "", "company": "", "description": ""},
                                          {"required_skills": [], "preferred_skills": [], "keywords": [], "responsibilities": []})
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    if format == "pdf":
        data, _ = documents.render_pdf(content)
        media = "application/pdf"
    elif format == "docx":
        data = documents.render_docx(content)
        media = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    else:
        raise HTTPException(422, "Format must be pdf or docx")
    audit.log("system", "profile_export", f"You exported your profile ({format.upper()})")
    return StreamingResponse(io.BytesIO(data), media_type=media,
                             headers={"Content-Disposition": f'attachment; filename="jobpilot-profile-{stamp}.{format}"'})


@router.get("/analytics/summary")
def analytics_summary(range: str = "30d", start: str | None = None, end: str | None = None):
    """Dashboard analytics with date filters: 7d / 30d / 90d / all / custom (start & end, YYYY-MM-DD)."""
    from datetime import date as _date, timedelta as _td
    u = uid()
    today = _date.today()
    if range == "custom":
        try:
            s_d, e_d = _date.fromisoformat(start or ""), _date.fromisoformat(end or "")
        except ValueError:
            raise HTTPException(422, "Custom ranges need start and end dates (YYYY-MM-DD).")
        if s_d > e_d:
            raise HTTPException(422, "The start date must be before the end date.")
    elif range == "all":
        s_d, e_d = _date(2000, 1, 1), today
    else:
        days = {"7d": 7, "30d": 30, "90d": 90}.get(range)
        if not days:
            raise HTTPException(422, "Range must be 7d, 30d, 90d, all or custom.")
        s_d, e_d = today - _td(days=days - 1), today
    a, b = s_d.isoformat(), (e_d + _td(days=1)).isoformat()

    def hist(status):
        return db.query_one("SELECT COUNT(DISTINCT h.application_id) n FROM application_history h JOIN applications ap ON ap.id = h.application_id "
                            "WHERE ap.user_id = ? AND h.to_status = ? AND h.at >= ? AND h.at < ?", (u, status, a, b))["n"]
    totals = {"jobs_discovered": db.query_one("SELECT COUNT(*) n FROM jobs WHERE user_id = ? AND created_at >= ? AND created_at < ?", (u, a, b))["n"],
              "applications_submitted": hist("applied"), "interviews": hist("interview"), "offers": hist("offer"), "rejections": hist("rejected")}

    def series(fmt):
        jobs = {r["p"]: r["n"] for r in db.query(f"SELECT strftime('{fmt}', created_at) p, COUNT(*) n FROM jobs WHERE user_id = ? AND created_at >= ? "
                                                 f"AND created_at < ? GROUP BY p", (u, a, b))}
        out = {}
        for r in db.query(f"SELECT strftime('{fmt}', h.at) p, h.to_status s, COUNT(DISTINCT h.application_id) n FROM application_history h "
                          f"JOIN applications ap ON ap.id = h.application_id WHERE ap.user_id = ? AND h.at >= ? AND h.at < ? "
                          f"AND h.to_status IN ('applied','interview','offer','rejected') GROUP BY p, s", (u, a, b)):
            out.setdefault(r["p"], {})[r["s"]] = r["n"]
        keys = sorted(set(jobs) | set(out))
        return [{"period": k, "discovered": jobs.get(k, 0), **{s: out.get(k, {}).get(s, 0) for s in ("applied", "interview", "offer", "rejected")}}
                for k in keys]
    return {"range": {"start": s_d.isoformat(), "end": e_d.isoformat(), "kind": range}, "totals": totals,
            "weekly": series("%Y-W%W"), "monthly": series("%Y-%m")}
