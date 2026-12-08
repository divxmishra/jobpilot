"""Two-step onboarding (spec Part 5): Step 1 Universal Resume Upload (+ review/confirm, existing profile endpoints),
Step 2 Criteria & Preferences. Drafts autosave; returning users resume the unfinished step; completing Step 2 saves
preferences, starts discovery and opens the Dashboard."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .. import audit, db, tasks
from ..context import current_user, uid
from ..services import discovery, profile_service as ps, tracking

router = APIRouter(prefix="/api/onboarding", tags=["onboarding"])

STEP2_KEYS = ("target_roles", "locations", "work_modes", "employment_types", "seniority", "fresher", "role_priorities")


class DraftIn(BaseModel):
    data: dict = Field(default_factory=dict)
    base_version: int | None = None     # optimistic concurrency for multiple tabs


class CompleteIn(BaseModel):
    target_roles: list[str] = Field(min_length=1, max_length=20)
    locations: list[str] = Field(default_factory=list, max_length=30)
    work_modes: list[str] = Field(min_length=1)
    employment_types: list[str] = Field(min_length=1)
    seniority: list[str] = Field(default_factory=list)
    fresher: bool
    role_priorities: dict = Field(default_factory=dict)


def detect_fresher() -> dict:
    """Fresher = under 12 months of confirmed professional experience (internships excluded by the experience summary)."""
    prof = ps.active_profile()
    if not prof:
        return {"fresher": None, "reason": "No confirmed resume yet"}
    exp = ps.experience_summary(ps.verified_view(prof))
    months = exp.get("months") or 0
    return {"fresher": months < 12, "months": months,
            "reason": f"{months} month(s) of confirmed work experience in your resume" if months else "No dated work experience in your resume"}


def _state() -> dict:
    u = db.query_one("SELECT profile_completed_at, onboarding_completed_at, onboarding_skipped_at FROM users WHERE id = ?", (uid(),))
    draft = db.get_user_setting("onboarding_draft", None) or {"data": {}, "version": 0, "saved_at": None}
    if u["onboarding_completed_at"] or u["onboarding_skipped_at"]:
        step = "done"
    elif ps.active_profile():
        step = 2
    else:
        step = 1
    return {"step": step, "draft": draft, "fresher_detected": detect_fresher() if step != 1 else None,
            "pending_resume_draft": bool(ps.latest_draft()), "preferences": {k: ps.get_preferences().get(k) for k in STEP2_KEYS}}


@router.get("")
def state():
    return _state()


@router.put("/draft")
def save_draft(body: DraftIn):
    cur = db.get_user_setting("onboarding_draft", None) or {"data": {}, "version": 0}
    if body.base_version is not None and body.base_version < cur.get("version", 0):
        raise HTTPException(409, {"message": "This onboarding step was changed in another tab. Reload to see the newest version.",
                                  "code": "conflict", "current": cur})
    data = {k: v for k, v in (body.data or {}).items() if k in STEP2_KEYS}
    new = {"data": data, "version": cur.get("version", 0) + 1, "saved_at": db.now_iso()}
    db.set_user_setting("onboarding_draft", new)
    return new


@router.post("/complete")
def complete(body: CompleteIn):
    if not ps.active_profile():
        raise HTTPException(409, "Confirm your resume details first (Step 1).")
    try:
        prefs = ps.save_preferences(body.model_dump())
    except ValueError as e:
        raise HTTPException(422, str(e))
    db.execute("UPDATE users SET onboarding_completed_at = COALESCE(onboarding_completed_at, ?) WHERE id = ?", (db.now_iso(), uid()))
    db.set_user_setting("onboarding_draft", None)
    tracking.event("onboarding_completed", feature="profile")
    audit.log("profile", "onboarding_completed", "Onboarding completed; first discovery started")
    t = tasks.submit("discovery", lambda t: discovery.run(t, "onboarding"), label="First discovery run")
    db.set_user_setting("last_scheduled_discovery", db.now_iso())   # the 24-hour cycle starts now
    return {"preferences": prefs, "task": t}


@router.post("/back")
def back():
    """Step 2 -> Step 1 (edit the resume details). The confirmed profile stays until a new draft is confirmed."""
    return {"step": 1, "draft_id": ps.new_draft_from_active()["id"] if ps.active_profile() and not ps.latest_draft() else
            (ps.latest_draft() or {}).get("id")}
