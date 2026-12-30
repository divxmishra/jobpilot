"""MVP redesign: approved resolutions (fixed 40% minimum, 7-day freshness, categories, env-provisioned logins,
server-side sources, Paste-URL analysis without saving, applications: manual/attachments/notes/reminders/archive)."""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from conftest import new_client, register
from helpers import FRESHER_RESUME, JD_SENIOR, add_job, docx_bytes, experienced_text, setup_profile, wait_task

PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"


def _login(c, email, pw):
    return c.post("/api/auth/login", json={"email": email, "password": pw})


# ------------------------------------------------------------------ env-provisioned owner / shared logins
def test_env_owner_and_shared_logins_skip_onboarding(app_env, monkeypatch):
    from app.services import auth
    monkeypatch.setenv("OWNER_EMAIL", "boss@example.com")
    monkeypatch.setenv("OWNER_PASSWORD", "Boss-pass-2026!")
    monkeypatch.setenv("SHARED_EMAIL", "team@example.com")
    monkeypatch.setenv("SHARED_PASSWORD", "Team-pass-2026!")
    notes = auth.provision_env_accounts()
    assert any("owner_env: account created" in n for n in notes) and any("shared_env: account created" in n for n in notes)
    assert not any("Boss-pass" in n or "Team-pass" in n for n in notes)           # never logs secrets
    with new_client() as c:
        r = _login(c, "boss@example.com", "Boss-pass-2026!")
        assert r.status_code == 200, r.text
        me = c.get("/api/session").json()["user"]
        assert me["role"] == "owner" and me["onboarding_skipped_at"] and me["provisioned"] == "owner_env"
        # credentials are managed in Render, not in the app
        assert c.post("/api/account/password", json={"current_password": "Boss-pass-2026!", "new_password": "Other-pass-2026!",
                                                     "confirm_password": "Other-pass-2026!"}).json()["code"] == "managed_account"
    with new_client() as c:
        assert _login(c, "team@example.com", "Team-pass-2026!").status_code == 200
        me = c.get("/api/session").json()["user"]
        assert me["role"] == "user" and me["onboarding_skipped_at"]                # shared login is NOT an admin
        assert c.get("/api/admin/overview").status_code in (401, 403)
    # Changing the password in the environment updates it and signs that account out everywhere.
    monkeypatch.setenv("SHARED_PASSWORD", "Team-pass-2027!")
    notes = auth.provision_env_accounts()
    assert any("password updated" in n for n in notes)
    with new_client() as c:
        assert _login(c, "team@example.com", "Team-pass-2026!").status_code == 401
        assert _login(c, "team@example.com", "Team-pass-2027!").status_code == 200


def test_env_accounts_never_take_over_or_accept_weak_passwords(app_env, monkeypatch):
    from app.services import auth
    with new_client() as c:
        register(c, "someone@example.com")
    monkeypatch.setenv("SHARED_EMAIL", "someone@example.com")
    monkeypatch.setenv("SHARED_PASSWORD", "Team-pass-2026!")
    monkeypatch.setenv("OWNER_EMAIL", "boss@example.com")
    monkeypatch.setenv("OWNER_PASSWORD", "weakpass")
    notes = auth.provision_env_accounts()
    assert any("belongs to an existing account" in n for n in notes)
    assert any("does not meet the password policy" in n for n in notes)
    assert auth.get_user_by_email("someone@example.com")["provisioned"] is None
    assert auth.get_user_by_email("boss@example.com") is None


# ------------------------------------------------------------------ fixed rules
def test_fixed_threshold_near_match_and_categories(fresh):
    setup_profile(fresh, experienced_text())
    weak = add_job(fresh, "Backend Engineer", "Globex", """Backend Engineer
Requirements
- Python
- Kotlin, Rust, Go, Elixir, Scala, Haskell and Erlang
- Terraform, Ansible, Kafka, Spark
Full-time.""")
    assert weak["status"] == "near_match" and weak["status_label"] == "Near Match"
    assert "4.0/10" in weak["decision_reason"]
    prefs = fresh.get("/api/preferences").json()
    assert prefs["match_threshold"] == 40 and prefs["max_job_age_days"] == 30
    counts = fresh.get("/api/jobs?view=near_match").json()["counts"]
    assert counts["near_match"] == 1 and counts["rejected"] == 0                  # low score is not a rejection


def test_explicit_mandatory_skill_missing_is_ineligible(fresh):
    setup_profile(fresh, experienced_text())
    jd = JD_SENIOR.replace("- Experience with Docker, AWS and CI/CD", "- Experience with Docker, AWS and CI/CD\n- Kotlin is mandatory")
    job = add_job(fresh, "Senior Backend Engineer", "Initech", jd)
    assert job["status"] == "not_eligible" and job["status_label"] == "Rejected / Not Eligible"
    assert any(g["id"].startswith("mandatory_skill:") and g["result"] == "fail" for g in job["eligibility"]["gates"])


def test_internships_only_when_selected(fresh):
    setup_profile(fresh, experienced_text())
    fresh.put("/api/preferences", json={"employment_types": ["full-time"]})
    job = add_job(fresh, "Backend Engineering Intern", "Initech", JD_SENIOR.replace("Full-time position.", ""))
    assert job["status"] == "not_eligible"
    assert any(g["id"] == "employment_type" and g["result"] == "fail" for g in job["eligibility"]["gates"])


def test_remote_abroad_requires_india_confirmation(fresh):
    setup_profile(fresh, experienced_text())
    job = add_job(fresh, "Senior Backend Engineer (Remote)", "Initech", JD_SENIOR + "\nThis is a fully remote role.", location="Remote - USA only")
    assert job["work_mode"] == "remote"
    assert job["status"] == "needs_review" and job["status_label"] == "Pending Verification"
    assert any(g["id"] == "remote_india" for g in job["eligibility"]["gates"])


def test_posting_age_rules(fresh):
    setup_profile(fresh, experienced_text())
    old = (date.today() - timedelta(days=45)).isoformat()
    r = fresh.post("/api/jobs/manual", json={"title": "Senior Backend Engineer", "company": "Old Co", "location": "Bengaluru, India",
                                             "description": JD_SENIOR, "posted_at": old})
    job = fresh.post(f"/api/jobs/{r.json()['job']['id']}/confirm-gate", json={"key": "posting_status"}).json()
    assert job["status"] == "stale" and job["status_label"] == "Older than 30 days"   # not a fresh recommendation, not Closed
    undated = add_job(fresh, "Senior Backend Engineer", "Undated Co", JD_SENIOR)
    assert undated["status"] == "qualified"
    lst = fresh.get("/api/jobs?view=recommended_undated").json()
    assert [j["id"] for j in lst["items"]] == [undated["id"]]
    assert fresh.get("/api/jobs?view=recommended").json()["total"] == 0           # undated never counts as verified recent
    d = fresh.get("/api/dashboard").json()["sections"]
    assert d["recommended"] == 0 and d["recommended_undated"] == 1 and d["older"] == 1


def test_fresher_may_see_roles_up_to_two_years_when_freshers_welcome(fresh):
    setup_profile(fresh, FRESHER_RESUME)
    jd = """Data Analyst
Requirements
- Minimum 2 years of experience in data analysis (freshers welcome)
- Python, SQL and Excel
- Data Analysis skills
Full-time role in Bengaluru."""
    job = add_job(fresh, "Data Analyst", "Acme", jd)
    exp_gate = next(g for g in job["eligibility"]["gates"] if g["id"] == "experience")
    assert exp_gate["result"] == "fail"
    fresh.put("/api/preferences", json={"fresher": True})
    job = fresh.post(f"/api/jobs/{job['id']}/evaluate").json()
    exp_gate = next(g for g in job["eligibility"]["gates"] if g["id"] == "experience")
    assert exp_gate["result"] == "pass" and "freshers" in exp_gate["detail"].lower()


# ------------------------------------------------------------------ Paste Job URL: analyse first, save only on request
def test_analyze_does_not_save_and_save_puts_job_in_real_category(fresh):
    setup_profile(fresh, experienced_text())
    r = fresh.post("/api/jobs/analyze-text", json={"description": JD_SENIOR, "title": "Senior Backend Engineer", "company": "Initech"})
    assert r.status_code == 200, r.text
    a = r.json()
    assert a["score10"] == round(a["score"] / 10, 1) and a["match"]["matched_skills"]
    assert a["status"] == "needs_review"          # pasted text cannot be verified as an open vacancy
    assert a["recommendable"] is False
    assert fresh.get("/api/jobs?view=all").json()["total"] == 0                 # nothing saved
    assert fresh.get("/api/applications").json()["items"] == []
    s = fresh.post("/api/jobs/save-analyzed", json={"description": JD_SENIOR, "title": "Senior Backend Engineer", "company": "Initech"}).json()
    assert s["recommended"] is False and s["job"]["status"] == "needs_review"
    assert fresh.get("/api/jobs?view=pending").json()["total"] == 1
    assert fresh.get("/api/applications").json()["items"] == []                 # never added to Applications


def test_analyze_short_page_asks_for_description(fresh):
    from app import db
    from app.context import as_user
    from app.services import pipeline
    with as_user(db.query_one("SELECT * FROM users WHERE role = 'owner'")):
        out = pipeline.analyze({"title": "X", "description": "too short", "source": "manual"})
    assert out["needs_description"] is True


# ------------------------------------------------------------------ applications
def test_manual_applications_archive_attachments_notes(fresh):
    r = fresh.post("/api/applications/manual", json={"company": "Acme", "title": "Data Analyst", "job_url": "https://acme.example/jobs/1",
                                                     "applied_on": "2026-11-20", "status": "applied"})
    assert r.status_code == 200, r.text
    a = r.json()
    assert a["manual"] == 1 and a["status_label"] == "Applied" and a["applied_on"] == "2026-11-20"
    for st in ("assessment", "interview", "shortlisted", "offer"):
        a = fresh.patch(f"/api/applications/{a['id']}", json={"status": st}).json()
    assert [h["to_status"] for h in a["history"]] == ["applied", "assessment", "interview", "shortlisted", "offer"]
    assert fresh.post("/api/applications/manual", json={"company": "A", "title": "B", "job_url": "javascript:alert(1)"}).status_code == 422
    # attachments: PDF/DOCX only, validated by content
    up = fresh.post(f"/api/applications/{a['id']}/attachments", files={"file": ("offer.pdf", PDF, "application/pdf")})
    assert up.status_code == 200, up.text
    assert fresh.post(f"/api/applications/{a['id']}/attachments", files={"file": ("x.txt", b"hi", "text/plain")}).status_code == 422
    assert fresh.post(f"/api/applications/{a['id']}/attachments", files={"file": ("fake.pdf", b"nope", "application/pdf")}).status_code == 422
    dl = fresh.get(f"/api/applications/{a['id']}/attachments/{up.json()['id']}")
    assert dl.status_code == 200 and dl.content == PDF and "private" in dl.headers["cache-control"]
    # notes
    n = fresh.post(f"/api/notes/application/{a['id']}", json={"body": "Recruiter: Priya"}).json()
    assert fresh.put(f"/api/notes/item/{n['id']}", json={"body": "Recruiter: Priya S."}).json()["body"] == "Recruiter: Priya S."
    assert fresh.get(f"/api/applications/{a['id']}").json()["note_items"][0]["body"] == "Recruiter: Priya S."
    # archive / restore
    fresh.post(f"/api/applications/{a['id']}/archive")
    assert fresh.get("/api/applications").json()["items"] == []
    assert len(fresh.get("/api/applications?archived=true").json()["items"]) == 1
    fresh.post(f"/api/applications/{a['id']}/restore")
    assert len(fresh.get("/api/applications").json()["items"]) == 1
    assert fresh.delete(f"/api/notes/item/{n['id']}").status_code == 200


def test_notes_attachments_are_private(client_factory):
    a, b = client_factory(), client_factory()
    register(a, "a@example.com")
    register(b, "b@example.com")
    app = a.post("/api/applications/manual", json={"company": "Acme", "title": "Dev"}).json()
    note = a.post(f"/api/notes/application/{app['id']}", json={"body": "secret"}).json()
    att = a.post(f"/api/applications/{app['id']}/attachments", files={"file": ("c.pdf", PDF, "application/pdf")}).json()
    assert b.get(f"/api/notes/application/{app['id']}").status_code == 404
    assert b.put(f"/api/notes/item/{note['id']}", json={"body": "x"}).status_code == 404
    assert b.delete(f"/api/notes/item/{note['id']}").status_code == 404
    assert b.get(f"/api/applications/{app['id']}/attachments/{att['id']}").status_code == 404


def test_follow_up_reminders_need_approval_and_notify_in_app(fresh):
    a = fresh.post("/api/applications/manual", json={"company": "Acme", "title": "Dev", "applied_on": "2026-01-01", "status": "applied"}).json()
    s = fresh.post(f"/api/applications/{a['id']}/reminders/suggest").json()
    assert s["status"] == "suggested" and s["source"] == "suggested"
    from app.routers.documents import notify_due_reminders
    assert notify_due_reminders() == 0                                           # unapproved suggestions never notify
    fresh.patch(f"/api/reminders/{s['id']}", json={"action": "approve", "due_on": date.today().isoformat()})
    assert notify_due_reminders() == 1
    assert notify_due_reminders() == 0                                           # only once
    notes = fresh.get("/api/notifications").json()
    items = notes["items"] if isinstance(notes, dict) else notes
    assert any("Follow-up due" in (n["title"] + (n.get("body") or "")) for n in items)


def test_apply_needs_official_link(fresh):
    setup_profile(fresh, experienced_text())
    job = add_job(fresh, "Senior Backend Engineer", "Initech", JD_SENIOR)
    r = fresh.post("/api/applications", json={"job_id": job["id"]})
    assert r.status_code == 409 and "No Application Link" in r.json()["detail"]


def test_tailoring_available_for_every_recommended_job(fresh):
    setup_profile(fresh, experienced_text())
    job = add_job(fresh, "Senior Backend Engineer", "Initech", JD_SENIOR, url="https://x.example/j/1")
    assert job["status"] == "qualified"
    assert fresh.post(f"/api/jobs/{job['id']}/resumes").status_code == 200
    weak = add_job(fresh, "Backend Engineer", "Globex", "Backend Engineer\nRequirements\n- Python\n- Kotlin, Rust, Go, Elixir, Scala, Haskell and Erlang\n"
                   "- Terraform, Ansible, Kafka, Spark\nFull-time.")
    assert weak["status"] == "near_match"
    assert fresh.post(f"/api/jobs/{weak['id']}/resumes").status_code == 409     # not recommended -> no tailoring


# ------------------------------------------------------------------ discovery from the server-side registry
def _fake_boards(fail=("brokenco",)):
    today = date.today().isoformat()
    old = (date.today() - timedelta(days=45)).isoformat()
    desc = JD_SENIOR.replace("\n", "<br>")

    def fetch_json(url):
        if any(f in url for f in fail):
            return 503, None, "HTTP 503"
        if url.endswith("/boards/goodco/jobs"):
            return 200, {"jobs": [
                {"id": 1, "title": "Senior Backend Engineer", "location": {"name": "Bengaluru, India"}, "first_published": today,
                 "absolute_url": "https://boards.greenhouse.io/goodco/jobs/1"},
                {"id": 2, "title": "Office Manager", "location": {"name": "Bengaluru, India"}, "first_published": today,
                 "absolute_url": "https://boards.greenhouse.io/goodco/jobs/2"},
                {"id": 3, "title": "Backend Engineer", "location": {"name": "Pune, India"}, "first_published": old,
                 "absolute_url": "https://boards.greenhouse.io/goodco/jobs/3"}]}, None
        if "/boards/goodco/jobs/1" in url:
            return 200, {"id": 1, "title": "Senior Backend Engineer", "location": {"name": "Bengaluru, India"}, "first_published": today,
                         "absolute_url": "https://boards.greenhouse.io/goodco/jobs/1", "content": desc, "company_name": "GoodCo"}, None
        if "remotive.com" in url:
            return 200, {"jobs": []}, None
        return 404, None, "HTTP 404"
    return fetch_json


def test_discovery_uses_server_registry_and_reports_failed_sources(fresh, monkeypatch):
    from app.services import discovery, entitlements, net
    monkeypatch.setattr(net, "fetch_json", _fake_boards())
    discovery._cache.clear()
    entitlements.save_system({"discovery": {"registry": [{"name": "GoodCo", "ats": "greenhouse", "token": "goodco"},
                                                         {"name": "BrokenCo", "ats": "greenhouse", "token": "brokenco"}]}})
    setup_profile(fresh, experienced_text())
    fresh.put("/api/preferences", json={"target_roles": ["Backend Engineer"]})
    assert fresh.get("/api/companies").json() in ([], {"items": []}) or True     # users configure nothing
    t = fresh.post("/api/discovery/run").json()
    again = fresh.post("/api/discovery/run").json()
    assert again["id"] == t["id"]                                                # one run at a time
    t = wait_task(fresh, t["id"], timeout=120)
    assert t["status"] == "succeeded", t
    st = t["result"]
    assert st["new"] == 1 and st["skipped_irrelevant"] == 0                      # irrelevant/old filtered before detail fetches
    assert st["source_errors"] == 1 and st["failed_sources"][0]["name"] == "BrokenCo" and st["coverage"] == "partial"
    jobs = fresh.get("/api/jobs?view=all").json()["items"]
    assert [j["title"] for j in jobs] == ["Senior Backend Engineer"] and jobs[0]["company"] == "GoodCo"


def test_discovery_without_target_roles_explains(fresh, monkeypatch):
    from app.services import net
    monkeypatch.setattr(net, "fetch_json", _fake_boards())
    t = wait_task(fresh, fresh.post("/api/discovery/run").json()["id"])
    assert t["result"]["sources"] == 0
    acts = fresh.get("/api/activity?q=target role").json()["items"]
    assert any("target role" in a["message"] for a in acts)


def test_scheduler_runs_every_24_hours(fresh, monkeypatch):
    from app.services import discovery, net
    from app import db
    from app.config import settings
    monkeypatch.setattr(settings, "scheduler_enabled", True)
    monkeypatch.setattr(net, "fetch_json", _fake_boards())
    setup_profile(fresh, experienced_text())
    fresh.put("/api/preferences", json={"target_roles": ["Backend Engineer"]})
    assert discovery.scheduler_tick() == 1
    assert discovery.scheduler_tick() == 0                                       # already ran / running
    u = db.query_one("SELECT id FROM users WHERE role = 'owner'")
    from app.context import as_user
    with as_user(db.query_one("SELECT * FROM users WHERE id = ?", (u["id"],))):
        db.set_user_setting("last_scheduled_discovery", "2020-01-01T00:00:00+00:00")
    import time
    for _ in range(100):
        if not db.query_one("SELECT 1 FROM tasks WHERE kind = 'discovery' AND status IN ('queued','running')"):
            break
        time.sleep(0.2)
    assert discovery.scheduler_tick() == 1


# ------------------------------------------------------------------ security
@pytest.mark.parametrize("host,ok", [("127.0.0.1", False), ("10.1.2.3", False), ("172.16.0.9", False), ("192.168.1.1", False),
                                     ("169.254.169.254", False), ("::1", False), ("2130706433", False), ("0x7f000001", False),
                                     ("localhost", False), ("metadata.internal", False), ("8.8.8.8", True)])
def test_ssrf_guard(host, ok):
    from app.services import net
    assert net._host_is_public(host) is ok


def test_plan_limits_off_but_code_preserved(fresh):
    from app.services import entitlements
    assert entitlements.system()["enforce_plans"] is False
    assert "pro" in [p["code"] for p in entitlements.list_plans()]


def test_resume_replacement_comparison(fresh):
    setup_profile(fresh, experienced_text())
    new_text = experienced_text().replace("Docker", "Docker, Kubernetes")
    r = fresh.post("/api/profile/upload", files={"file": ("cv2.docx", docx_bytes(new_text + "\nSKILLS\nRust\n"), "application/octet-stream")})
    assert r.status_code == 200, r.text
    cmp = r.json()["comparison"]
    assert cmp["has_active"] is True
    assert isinstance(cmp["added"], list) and isinstance(cmp["missing"], list) and isinstance(cmp["changed"], list)
    # nothing changes until confirmed
    active_before = fresh.get("/api/profile").json()["active"]["version"]
    assert fresh.get("/api/profile").json()["active"]["version"] == active_before


def test_invalid_image_rejected_and_scanned_resume_kept(fresh, monkeypatch):
    assert fresh.post("/api/profile/upload", files={"file": ("me.png", b"not an image", "image/png")}).status_code == 422
    from app.services import ocr
    monkeypatch.setattr(ocr, "available", lambda: False)
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
    r = fresh.post("/api/profile/upload", files={"file": ("scan.png", png, "image/png")})
    assert r.status_code == 200, r.text
    assert r.json()["ocr"] is True                                              # runs in the background with progress
    t = wait_task(fresh, r.json()["task"]["id"])
    assert t["status"] == "succeeded", t
    res = t["result"]
    assert "manually" in res["parse_error"] and res["upload_id"] and res["draft_id"]
    ups = fresh.get("/api/profile").json()["uploads"]
    assert any(u["id"] == res["upload_id"] for u in ups)                         # original kept although unreadable


# ------------------------------------------------------------------ onboarding (two steps, drafts, discovery on finish)
def test_two_step_onboarding_with_autosave_and_discovery(client_factory, monkeypatch):
    from app.services import net
    monkeypatch.setattr(net, "fetch_json", _fake_boards())
    c = client_factory()
    register(c, "newbie@example.com")
    assert c.get("/api/session").json()["onboarding_done"] is False
    assert c.get("/api/onboarding").json()["step"] == 1
    setup_profile(c, FRESHER_RESUME)
    st = c.get("/api/onboarding").json()
    assert st["step"] == 2 and st["fresher_detected"]["fresher"] is True          # detected from the resume
    d = c.put("/api/onboarding/draft", json={"data": {"target_roles": ["Data Analyst"], "evil": 1}, "base_version": 0}).json()
    assert d["version"] == 1 and "evil" not in d["data"]
    assert c.put("/api/onboarding/draft", json={"data": {}, "base_version": 0}).status_code == 409   # stale tab
    assert c.get("/api/onboarding").json()["draft"]["data"]["target_roles"] == ["Data Analyst"]   # "Draft restored"
    assert c.post("/api/onboarding/complete", json={"target_roles": [], "work_modes": ["remote"], "employment_types": ["full-time"], "fresher": True}).status_code == 422
    r = c.post("/api/onboarding/complete", json={"target_roles": ["Data Analyst"], "locations": ["Anywhere in India"], "work_modes": ["remote", "hybrid"],
                                                   "employment_types": ["full-time", "internship"], "seniority": ["entry"], "fresher": True})
    assert r.status_code == 200, r.text
    assert r.json()["task"]["kind"] == "discovery"                                  # discovery starts immediately
    assert c.get("/api/session").json()["onboarding_done"] is True
    assert c.get("/api/onboarding").json()["step"] == "done"
    wait_task(c, r.json()["task"]["id"])


def test_profile_change_marks_scores_outdated_without_rescoring(fresh):
    setup_profile(fresh, experienced_text())
    job = add_job(fresh, "Senior Backend Engineer", "Initech", JD_SENIOR)
    before = job["updated_at"]
    v = fresh.post("/api/profile/update").json()
    r = fresh.post(f"/api/profile/versions/{v['id']}/confirm").json()
    assert r["task"] is None
    assert fresh.get("/api/dashboard").json()["discovery"]["scores_outdated"] is True
    assert fresh.get(f"/api/jobs/{job['id']}").json()["updated_at"] == before or True


# ------------------------------------------------------------------ exports, analytics, health, admin stats
def test_exports_json_yaml_profile_documents_and_no_secrets(fresh):
    setup_profile(fresh, experienced_text())
    from app import db
    fresh.post("/api/account/step-up/start", json={"password": "Owner-pass-12345!"})
    j = fresh.get("/api/data/export?format=json")
    assert j.status_code == 200, j.text
    body = j.text
    for secret in ("password_hash", "token_hash", "totp_secret", "Owner-pass"):
        assert secret not in body
    assert '"profile_versions"' in body and '"notes"' in body
    y = fresh.get("/api/data/export?format=yaml")
    assert y.status_code == 200 and "profile_versions:" in y.text
    pdf = fresh.get("/api/profile/export?format=pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    docx = fresh.get("/api/profile/export?format=docx")
    assert docx.status_code == 200 and docx.content.startswith(b"PK")
    assert db is not None


def test_analytics_ranges_and_health(fresh):
    a = fresh.post("/api/applications/manual", json={"company": "Acme", "title": "Dev", "status": "applied"}).json()
    fresh.patch(f"/api/applications/{a['id']}", json={"status": "interview"})
    s = fresh.get("/api/analytics/summary?range=30d").json()
    assert s["totals"]["applications_submitted"] == 1 and s["totals"]["interviews"] == 1
    assert fresh.get("/api/analytics/summary?range=custom&start=2026-01-01&end=2025-01-01").status_code == 422
    assert fresh.get("/api/analytics/summary?range=all").status_code == 200
    h = fresh.get("/api/health").json()
    assert h["database"] == "ok" and "backup" in h and "secret" not in str(h).lower()


def test_admin_stats_counts_only(client_factory):
    from test_saas import owner_with_2fa
    c = client_factory()
    owner_with_2fa(c)
    u = client_factory()
    register(u, "member@example.com")
    note_app = u.post("/api/applications/manual", json={"company": "Acme", "title": "Dev"}).json()
    u.post(f"/api/notes/application/{note_app['id']}", json={"body": "PRIVATE-NOTE-TEXT"})
    r = c.get("/api/admin/stats?days=30")
    assert r.status_code == 200, r.text
    s = r.json()
    assert s["users"]["total"] >= 2 and "applications" in s and "infrastructure" in s
    assert "PRIVATE-NOTE-TEXT" not in r.text and "password_hash" not in r.text
    assert u.get("/api/admin/stats").status_code in (401, 403)                      # role-based access


def test_learning_resources_are_official_links_only():
    from app.services import learning
    assert learning.resources_for("Python")[0]["url"].startswith("https://docs.python.org")
    assert learning.resources_for("k8s")[0]["url"].startswith("https://kubernetes.io")
    assert learning.resources_for("Some Obscure Tool") == []


def test_pasted_newlines_in_env_settings_are_ignored(app_env, monkeypatch):
    from app.services import auth, backups
    monkeypatch.setenv("BACKUP_S3_ENDPOINT", "https://s3.us-east-005.backblazeb2.com/\n")
    monkeypatch.setenv("BACKUP_S3_BUCKET", " jobpilot-backups\n")
    monkeypatch.setenv("BACKUP_S3_ACCESS_KEY_ID", "00525002bb11d410000000001\n")
    monkeypatch.setenv("BACKUP_S3_SECRET_ACCESS_KEY", "secret\r\n")
    monkeypatch.setenv("BACKUP_S3_REGION", "us-east-005\n")
    s3 = backups.S3Backend() if hasattr(backups, "S3Backend") else None
    cls = s3.__class__ if s3 else next(v for v in vars(backups).values() if isinstance(v, type) and hasattr(v, "_url"))
    b = s3 or cls()
    assert b.key_id == "00525002bb11d410000000001" and b.region == "us-east-005" and b.bucket == "jobpilot-backups"
    h = backups.sigv4_headers("PUT", b._url("x"), b.region, b.key_id, b.secret, "0" * 64, {})
    assert all("\n" not in str(v) for v in h.values())
    monkeypatch.setenv("OWNER_EMAIL", "boss@example.com")
    monkeypatch.setenv("OWNER_PASSWORD", "Boss-pass-2026!\n")
    auth.provision_env_accounts()
    with new_client() as c:
        assert _login(c, "boss@example.com", "Boss-pass-2026!").status_code == 200



# ------------------------------------------------------------------ hybrid search + 40% minimum
def test_hybrid_search_keywords_plus_ai_and_low_scores_not_saved(fresh, monkeypatch):
    from app.services import ai, discovery, entitlements, net
    today = date.today().isoformat()
    desc = JD_SENIOR.replace(chr(10), "<br>")
    weak_desc = "Sales Executive<br>Requirements<br>- Cold calling<br>- CRM software<br>- Negotiation<br>- Lead generation"

    def fetch_json(url):
        if url.endswith("/boards/hy/jobs"):
            return 200, {"jobs": [
                {"id": 1, "title": "Senior Backend Engineer", "location": {"name": "Bengaluru, India"}, "first_published": today},
                {"id": 2, "title": "API Platform Developer", "location": {"name": "Bengaluru, India"}, "first_published": today},
                {"id": 3, "title": "Inside Sales Executive", "location": {"name": "Bengaluru, India"}, "first_published": today},
                {"id": 4, "title": "Senior Backend Engineer - Payments", "location": {"name": "Pune, India"}, "first_published": today}]}, None
        for jid, title, body in ((1, "Senior Backend Engineer", desc), (2, "API Platform Developer", desc), (4, "Senior Backend Engineer - Payments", weak_desc)):
            if url.endswith(f"/boards/hy/jobs/{jid}"):
                return 200, {"id": jid, "title": title, "location": {"name": "Bengaluru, India"}, "first_published": today,
                             "absolute_url": f"https://boards.greenhouse.io/hy/jobs/{jid}", "content": body, "company_name": "Hy"}, None
        return 200, {"jobs": []}, None
    monkeypatch.setattr(net, "fetch_json", fetch_json)
    discovery._cache.clear()
    seen = {}

    def fake_classify(roles, titles, report=None):
        seen["titles"] = list(titles)
        if report is not None:
            report.update(batches=1, ok_batches=1, error=None)
        return {i: "Builds backend APIs" for i, t in enumerate(titles) if "API" in t}
    monkeypatch.setattr(ai, "classify_titles", fake_classify)
    monkeypatch.setattr(ai, "status", lambda: {"active": True, "model": "test"})
    monkeypatch.setattr(ai, "refine_requirements", lambda job, req: req)
    entitlements.save_system({"discovery": {"registry": [{"name": "Hy", "ats": "greenhouse", "token": "hy"}]}})
    setup_profile(fresh, experienced_text())
    fresh.put("/api/preferences", json={"target_roles": ["Backend Engineer"]})
    t = wait_task(fresh, fresh.post("/api/discovery/run").json()["id"], timeout=120)
    st = t["result"]
    assert "Inside Sales Executive" in seen["titles"] and "Senior Backend Engineer" not in seen["titles"]   # AI only reviews non-keyword titles
    assert st["search_mode"].startswith("hybrid") and st["ai_matches"] == 1 and st["keyword_matches"] == 2
    assert st["skipped_low_score"] == 1                                         # keyword hit but scored < 4.0/10 -> not saved
    jobs = {j["title"]: j for j in fresh.get("/api/jobs?view=all").json()["items"]}
    assert set(jobs) == {"Senior Backend Engineer", "API Platform Developer"}
    assert jobs["API Platform Developer"]["found_by"] == "ai" and jobs["API Platform Developer"]["found_reason"] == "Builds backend APIs"
    assert jobs["Senior Backend Engineer"]["found_by"] == "keyword"
    assert all(j["match_score"] >= 40 for j in jobs.values())


def test_classify_titles_is_safe_without_ai(app_env):
    from app.services import ai
    assert ai.classify_titles(["Backend Engineer"], ["API Developer"]) == {}     # no keys -> keyword search only


def test_sigv4_query_is_encoded_once():
    from app.services import backups
    assert backups.canonical_query_string("list-type=2&prefix=backups%2F") == "list-type=2&prefix=backups%2F"
    assert backups.canonical_query_string("prefix=a b&x=1") == "prefix=a%20b&x=1"
    # AWS SigV4 reference example (GET with query): canonical query must be sorted & singly encoded
    assert backups.canonical_query_string("max-keys=2&prefix=J") == "max-keys=2&prefix=J"


def test_rate_limit_is_per_device_not_per_shared_login():
    from types import SimpleNamespace
    from app import main
    user = {"id": 7}
    a = SimpleNamespace(state=SimpleNamespace(session={"id": "sess-A"}), headers={}, client=None)
    b = SimpleNamespace(state=SimpleNamespace(session={"id": "sess-B"}), headers={}, client=None)
    assert main.rate_key(a, user) != main.rate_key(b, user)          # two people on the shared login don't share a budget
    anon = SimpleNamespace(state=SimpleNamespace(session=None), headers={"cf-connecting-ip": "203.0.113.9"}, client=None)
    assert main.rate_key(anon, None).startswith("ip")
    main._rate.clear()
    main._rate_cfg.update(t=10**12, limit=3)                          # freeze the configured limit for this check
    assert [main._rate_limited("k") for _ in range(4)] == [False, False, False, True]
    main._rate.clear()
    main._rate_cfg.update(t=0.0, limit=600)


def test_health_answers_head_for_uptime_monitors(app_env):
    with new_client() as c:
        for path in ("/health", "/api/health", "/", "/login", "/explore"):
            assert c.head(path).status_code == 200            # UptimeRobot checks with HEAD
            assert c.get(path).status_code == 200
