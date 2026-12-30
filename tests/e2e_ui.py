"""End-to-end UI journeys (Playwright, headless Chromium) against a running JobPilot with an EMPTY data dir.

Usage:  python tests/e2e_ui.py http://127.0.0.1:8765 [screenshot_dir]   (or tests/run_e2e.py)
Exits non-zero on any failed step or browser console error.
"""
from __future__ import annotations

import io
import os
import re
import sys
from pathlib import Path

import docx
from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.services.auth import totp_code  # noqa: E402

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8765"
SHOTS = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("e2e-shots")
SHOTS.mkdir(parents=True, exist_ok=True)
FIX = Path(__file__).parent / "fixtures"

JD = """We are hiring a Senior Backend Engineer in Bengaluru (hybrid).
Responsibilities
- Design and build REST APIs with Python and FastAPI
- Own PostgreSQL data models and Docker based deployments on AWS
Requirements
- 4+ years of experience in backend development
- Strong Python, Django or FastAPI, PostgreSQL
- Experience with Docker, AWS and CI/CD
- Bachelor's degree in Computer Science or equivalent experience
Nice to have
- Kubernetes, Redis, React
Full-time position. CTC: 18 - 26 LPA."""

errors: list[str] = []
results: list[tuple[str, bool, str]] = []
state: dict = {}


def step(name):
    def deco(fn):
        def run(*a, **k):
            try:
                fn(*a, **k)
                results.append((name, True, ""))
                print(f"PASS  {name}")
            except Exception as e:
                results.append((name, False, str(e)[:300]))
                print(f"FAIL  {name}: {str(e)[:300]}")
                try:
                    pg = state.get("page")
                    print("      at", pg.url, "|", pg.inner_text("body")[:300].replace(chr(10), " "))
                except Exception:
                    pass
                if os.environ.get("GITHUB_ACTIONS"):
                    print(f"::error title=E2E {name}::{str(e)[:400].replace(chr(10), ' ').replace('%', '%25')}")
        return run
    return deco


def make_resume_docx(path: Path) -> None:
    d = docx.Document()
    for line in (FIX / "experienced_resume.txt").read_text(encoding="utf-8").split("\n"):
        d.add_paragraph(line)
    buf = io.BytesIO()
    d.save(buf)
    path.write_bytes(buf.getvalue())


def main():
    resume = SHOTS / "resume_fixture.docx"
    make_resume_docx(resume)
    pdf = SHOTS / "offer_letter.pdf"
    pdf.write_bytes(b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF")
    H = {"X-Requested-With": "JobPilot"}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1366, "height": 900}, accept_downloads=True)
        page = ctx.new_page()
        page.on("console", lambda m: errors.append(f"{m.type}: {m.text}") if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
        page.set_default_timeout(20000)
        state["page"] = page

        @step("Landing: one screen, headline, Start → login, author card, sample-data preview")
        def s_landing():
            page.goto(BASE + "/")
            expect(page.get_by_role("heading", level=1)).to_have_text("Apply where you actually fit.")
            start = page.get_by_role("link", name="Start")
            expect(start).to_have_attribute("href", "/login")                       # logged out → Login
            expect(page.get_by_text("Divyanshu Mishra · AI Engineer")).to_be_visible()
            expect(page.get_by_text("Replacing resume spam with verified job matching.")).to_be_visible()
            expect(page.get_by_role("link", name="LinkedIn")).to_have_attribute("href", "https://www.linkedin.com/in/divyanshu-mishra-a3ab70279/")
            expect(page.locator(".lp-preview")).to_be_visible()
            assert page.locator(".lp-preview").get_attribute("aria-hidden") == "true"   # non-interactive preview
            assert page.evaluate("document.documentElement.scrollHeight <= window.innerHeight + 1"), "landing should not scroll on desktop"
            body = page.locator(".lp").inner_text().lower()
            for banned in ("testimonial", "trusted by", "customers", "success rate", "% of users"):
                assert banned not in body, f"unsupported claim on landing: {banned}"
            start.click()
            expect(page.get_by_role("heading", name="Welcome back")).to_be_visible()
            expect(page.get_by_role("link", name="Create an account")).to_be_visible()  # login → registration
            page.goto(BASE + "/")
            page.screenshot(path=SHOTS / "01-landing.png")
        s_landing()

        @step("Explore: read-only tour of the five sections; every action asks to sign in")
        def s_explore():
            page.goto(BASE + "/")
            page.get_by_role("link", name="Explore the app").click()
            expect(page).to_have_url(re.compile(r"/explore$"))
            expect(page.get_by_text("Explore mode — sample data.")).to_be_visible()
            for sec, title in (("resumes", "Resume Studio"), ("applications", "Applications"), ("profile", "Profile"), ("settings", "Settings"), ("dashboard", "Hello, Sample user")):
                page.get_by_role("navigation", name="Explore sections").get_by_role("link", name=title.replace("Hello, Sample user", "Dashboard"), exact=True).click()
                expect(page.get_by_role("heading", level=1)).to_have_text(title)
            page.get_by_role("button", name="Run Discovery").click()
            gate = page.get_by_role("dialog", name="Sign in to use this")
            expect(gate.get_by_role("link", name="Create account")).to_be_visible()
            gate.get_by_role("button", name="Keep exploring").click()
            assert page.request.get(BASE + "/api/jobs", headers={"X-Requested-With": "JobPilot"}).status == 401   # no data access without login
            page.goto(BASE + "/demo")
            expect(page).to_have_url(re.compile(r"/explore$"))
        s_explore()

        @step("App routes require sign-in (redirect to login)")
        def s_guard():
            page.goto(BASE + "/app/applications")
            expect(page).to_have_url(re.compile(r"/login\?next="))
        s_guard()

        @step("Owner setup + mandatory two-factor + admin Statistics")
        def s_owner():
            page.goto(BASE + "/setup-owner")
            page.locator("#secret").fill("local-dev")
            page.locator("#name").fill("Owner")
            page.locator("#email").fill("owner@example.com")
            page.locator("#pw").fill("Owner-pass-12345!")
            page.get_by_role("button", name="Create owner account").click()
            expect(page.get_by_role("heading", name="Set up two-factor authentication")).to_be_visible()
            secret = page.locator("code").first.inner_text().replace(" ", "")
            page.locator("input[autocomplete=one-time-code]").fill(totp_code(secret))
            page.get_by_role("button", name="Enable two-factor").click()
            expect(page.get_by_role("heading", name="Statistics")).to_be_visible()
            for label in ("Users", "Job discovery", "Applications", "Documents", "AI", "Infrastructure"):
                expect(page.get_by_role("heading", name=label, exact=True).first).to_be_visible()
            # keep the E2E run offline: no external job boards during this test
            # (and a higher per-IP request limit: the E2E browser loads dozens of pages a minute from one address)
            r = page.request.put(BASE + "/api/admin/settings", data={"discovery": {"enabled_source_types": ["career_page"]},
                                                                     "api_rate_limit_per_minute": 3000}, headers=H)
            assert r.ok, r.text()
            page.screenshot(path=SHOTS / "02-admin-stats.png", full_page=True)
        s_owner()

        @step("Every admin section renders without errors")
        def s_admin_pages():
            for key, title in [("users", "Users"), ("activity", "User activity"), ("health", "System health"), ("ai", "AI usage & costs"),
                               ("sources", "Job sources"), ("announcements", "Announcements"), ("support", "Support"), ("audit", "Audit log"),
                               ("security", "Security"), ("settings", "Settings"), ("overview", "Overview"), ("plans", "Plans & pricing")]:
                page.goto(BASE + f"/admin/{key}")
                expect(page.get_by_role("heading", name=title, exact=True)).to_be_visible()
                assert page.locator(".empty.error").count() == 0, f"error state on /admin/{key}"
            page.get_by_role("button", name="Sign out").click()
            expect(page.get_by_role("heading", level=1)).to_have_text("Apply where you actually fit.")
        s_admin_pages()

        @step("Register (validation, then success) → onboarding Step 1")
        def s_register():
            page.goto(BASE + "/register")
            page.get_by_role("button", name="Create account").click()
            expect(page.get_by_text("Enter your full name.")).to_be_visible()
            page.locator("#name").fill("Priya Sharma")
            page.locator("#email").fill("priya@example.com")
            page.locator("#phone").fill("98765 43210")
            page.locator("#pw").fill("priyapass1")
            page.locator("#pw2").fill("priyapass1")
            page.locator("#terms").check()
            page.get_by_role("button", name="Create account").click()
            expect(page.locator("#pw-err")).to_contain_text("uppercase")
            page.locator("#pw").fill("Priya-pass-12345!")
            page.locator("#pw2").fill("Priya-pass-12345!")
            page.get_by_role("button", name="Create account").click()
            expect(page.get_by_role("heading", name="Universal Resume Upload")).to_be_visible()
            assert page.url.endswith("/app/setup")
            page.goto(BASE + "/app/applications")                                     # unfinished onboarding is resumed
            expect(page.get_by_role("heading", name="Universal Resume Upload")).to_be_visible()
        s_register()

        @step("Step 1: upload → one editable review page → confirm")
        def s_step1():
            page.locator("input[type=file]").first.set_input_files(str(resume))
            expect(page.get_by_role("heading", name="Check your details")).to_be_visible(timeout=30000)
            for sec in ("Skills", "Experience", "Education", "Projects", "Links"):
                expect(page.locator(".review-sec summary h3", has_text=sec).first).to_be_visible()
            page.get_by_role("button", name="Confirm & continue").click()
            expect(page.get_by_text("Please confirm your name")).to_be_visible()
            page.get_by_role("button", name="Confirm all clear items").click()
            page.get_by_role("button", name="Confirm & continue").click()
            expect(page.get_by_role("heading", name="Criteria & Preferences")).to_be_visible(timeout=20000)
            page.screenshot(path=SHOTS / "03-onboarding-step2.png", full_page=True)
        s_step1()

        @step("Step 2: searchable roles, autosave + 'Draft restored', Back, finish → Dashboard with discovery")
        def s_step2():
            expect(page.get_by_text("Detected from your resume")).to_be_visible()
            page.locator("#ob-roles").fill("Backend")
            page.get_by_role("option", name="Backend Engineer").click()
            page.locator("#ob-roles").fill("Platform Reliability Engineer")
            page.keyboard.press("Enter")                                                # custom role
            expect(page.get_by_text("Saved", exact=True)).to_be_visible(timeout=10000)
            page.reload()
            expect(page.get_by_text("Draft restored.")).to_be_visible()
            expect(page.locator(".ms-chips .chip", has_text="Platform Reliability Engineer")).to_be_visible()
            page.get_by_role("button", name="Back", exact=True).click()
            expect(page.get_by_role("heading", name="Check your details")).to_be_visible()
            page.get_by_role("button", name="Confirm & continue").click()
            expect(page.get_by_role("heading", name="Criteria & Preferences")).to_be_visible(timeout=20000)
            page.get_by_role("button", name="Save & find jobs").click()
            expect(page).to_have_url(re.compile(r"/app$"), timeout=20000)
            expect(page.get_by_role("button", name=re.compile("Recommended Jobs"))).to_be_visible()
            expect(page.locator("#discovery-status")).to_contain_text(re.compile("Discovery|discovery"))
        s_step2()

        @step("Sidebar has exactly five sections; topbar controls present")
        def s_nav():
            items = page.get_by_role("navigation", name="Main navigation").get_by_role("link").all_inner_texts()
            assert [i.strip() for i in items] == ["Dashboard", "Resume Studio", "Applications", "Profile", "Settings"], items
            expect(page.get_by_role("button", name="Paste Job URL")).to_be_visible()
            expect(page.get_by_role("button", name=re.compile("Run Discovery|Discovery running"))).to_be_visible()
            expect(page.get_by_role("button", name="Notifications")).to_be_visible()
        s_nav()

        @step("Dashboard cards filter in place (no navigation)")
        def s_cards():
            page.get_by_role("button", name=re.compile("Pending Verification")).first.click()
            expect(page).to_have_url(re.compile(r"/app\?view=pending"))
            expect(page.locator(".list-head h2")).to_contain_text("Pending Verification")
            page.get_by_role("button", name=re.compile("Recommended Jobs")).first.click()
            expect(page.locator(".list-head h2")).to_contain_text("Recommended Jobs")
        s_cards()

        @step("Waking server: reads retry automatically after 502s instead of showing an error")
        def s_wakeup():
            hits = {"n": 0}

            def flaky(route):
                hits["n"] += 1
                if hits["n"] <= 2:
                    route.fulfill(status=502, body="Bad Gateway")
                else:
                    route.continue_()
            page.route("**/api/dashboard", flaky)
            page.goto(BASE + "/app")
            expect(page.get_by_role("button", name=re.compile("Recommended Jobs"))).to_be_visible(timeout=20000)
            page.unroute("**/api/dashboard")
            assert hits["n"] >= 3 and page.locator(".empty.error").count() == 0
        s_wakeup()

        @step("Paste Job URL: unreadable page → paste description → analysis (not saved) → Save")
        def s_paste():
            page.get_by_role("button", name="Paste Job URL").click()
            dlg = page.get_by_role("dialog", name="Paste Job URL")
            dlg.locator("#pj-url").fill("https://jobs.example.invalid/backend-123")
            dlg.get_by_role("button", name="Analyse").click()
            expect(dlg.locator("#pj-desc")).to_be_visible(timeout=30000)
            dlg.locator("#pj-title").fill("Senior Backend Engineer")
            dlg.locator("#pj-company").fill("Initech")
            dlg.locator("#pj-desc").fill(JD)
            dlg.get_by_role("button", name="Analyse description").click()
            expect(dlg.locator(".score-pill")).to_be_visible(timeout=20000)
            expect(dlg.get_by_text("Matched skills")).to_be_visible()
            r = page.request.get(BASE + "/api/jobs?view=all", headers=H).json()
            assert r["total"] == 0, "analysis must not save the job"
            dlg.get_by_role("button", name="Save").click()
            expect(page.get_by_text(re.compile("Saved (to|under)"))).to_be_visible()
            r = page.request.get(BASE + "/api/jobs?view=all", headers=H).json()
            assert r["total"] == 1
            state["job_id"] = r["items"][0]["id"]
        s_paste()

        @step("Verify a pending job → Recommended; expand details; Apply opens official link → Application Started → submitted")
        def s_apply():
            page.goto(BASE + f"/app/jobs/{state['job_id']}")
            page.get_by_role("button", name="I meet this").first.click()
            page.get_by_role("dialog").get_by_role("button", name="I confirm").click()
            expect(page.get_by_text("Confirmed and re-evaluated")).to_be_visible()
            page.goto(BASE + "/app")
            card = page.locator("article.jc").first
            expect(card).to_be_visible()
            expect(card.locator(".score-pill")).to_be_visible()
            expect(card.get_by_text("Posting date unknown")).to_be_visible()
            card.get_by_role("button", name="Details").click()
            expect(card.get_by_text("Score breakdown")).to_be_visible()
            expect(card.get_by_text("Career alignment")).to_be_visible()
            with page.expect_popup() as pop:
                card.get_by_role("button", name="Apply").click()
            pop.value.close()
            dlg = page.get_by_role("dialog", name="Application Started")
            expect(dlg).to_be_visible()
            dlg.get_by_role("button", name="I have submitted this application").click()
            expect(page.get_by_text("Marked as Applied.")).to_be_visible()
            page.screenshot(path=SHOTS / "04-dashboard.png", full_page=True)
        s_apply()

        @step("Tailor Resume (any Recommended job) → side-by-side → approve → rename")
        def s_tailor():
            page.goto(BASE + "/app")
            card = page.locator("article.jc").first
            card.get_by_role("button", name="Details").click()
            btn = card.get_by_role("button", name="Tailor Resume")
            if btn.is_disabled():
                state["tailored"] = False
                return
            btn.click()
            expect(page).to_have_url(re.compile(r"/app/resumes/\d+"), timeout=60000)
            expect(page.get_by_role("heading", name="Job posting")).to_be_visible()
            expect(page.get_by_role("heading", name="Tailored resume")).to_be_visible()
            expect(page.locator(".badge", has_text="Awaiting Review").first).to_be_visible()
            page.get_by_role("button", name="Approve").click()
            page.get_by_role("dialog").get_by_role("button", name="Approve").click()
            expect(page.get_by_text("Resume approved")).to_be_visible()
            page.get_by_role("button", name="Rename").click()
            page.get_by_role("dialog").locator("#rn").fill("Initech backend resume")
            page.get_by_role("dialog").get_by_role("button", name="Save").click()
            expect(page.get_by_role("heading", name="Initech backend resume")).to_be_visible()
            state["tailored"] = True
        s_tailor()

        @step("Resume Studio: original resume, tailored list, skill gaps")
        def s_studio():
            page.goto(BASE + "/app/resumes")
            expect(page.get_by_role("heading", name="Original resume")).to_be_visible()
            expect(page.get_by_text("never modified")).to_be_visible()
            expect(page.get_by_role("heading", name="Skill gaps & learning roadmap")).to_be_visible()
            if state.get("tailored"):
                expect(page.get_by_text("Initech backend resume")).to_be_visible()
        s_studio()

        @step("Applications: manual add, notes, reminder suggestion + approval, attachment, archive/restore")
        def s_apps():
            page.goto(BASE + "/app/applications")
            expect(page.locator(".app-row", has_text="Senior Backend Engineer")).to_be_visible()
            page.get_by_role("button", name="Add application").first.click()
            dlg = page.get_by_role("dialog", name="Add application")
            dlg.get_by_label("Company name").fill("Acme")
            dlg.get_by_label("Job title").fill("Python Developer")
            dlg.get_by_role("button", name="Add").click()
            drawer = page.get_by_role("dialog", name="Application")
            expect(drawer.get_by_role("heading", name="Python Developer")).to_be_visible()
            drawer.locator("#ap-file").set_input_files(str(pdf))
            expect(drawer.get_by_text("offer_letter.pdf")).to_be_visible()
            drawer.get_by_role("button", name="Suggest a date").click()
            expect(drawer.get_by_text("needs your approval")).to_be_visible()
            drawer.get_by_role("button", name="Approve").click()
            expect(drawer.get_by_text("needs your approval")).to_have_count(0)
            drawer.locator("summary", has_text="Private notes").click()
            drawer.get_by_label("New note").fill("Recruiter: Asha")
            drawer.get_by_role("button", name="Add note").click()
            expect(drawer.get_by_text("Recruiter: Asha")).to_be_visible()
            drawer.get_by_role("button", name="Archive").click()
            page.get_by_role("button", name=re.compile("^Archived")).click()
            expect(page.locator(".app-row", has_text="Python Developer")).to_be_visible()
            page.locator(".app-row", has_text="Python Developer").click()
            page.get_by_role("dialog", name="Application").get_by_role("button", name="Restore").click()
            expect(page.get_by_text("Restored", exact=True)).to_be_visible()
            page.screenshot(path=SHOTS / "05-applications.png", full_page=True)
        s_apps()

        @step("Profile: completeness, edit creates a draft that can be discarded")
        def s_profile():
            page.goto(BASE + "/app/profile")
            expect(page.get_by_role("heading", name="Profile completeness")).to_be_visible()
            page.get_by_role("button", name="Edit profile").click()
            expect(page.get_by_role("heading", name="Edit profile")).to_be_visible()
            page.get_by_role("button", name="Discard").click()
            page.get_by_role("dialog").get_by_role("button", name="Discard").click()
            expect(page.get_by_role("heading", name="Profile", exact=True)).to_be_visible()
        s_profile()

        @step("Settings: sections render; saving preferences doesn't start discovery; theme persists")
        def s_settings():
            page.goto(BASE + "/app/settings")
            for tab in ("Account Security", "Data Export", "Backup Status", "Account Management", "Activity", "Support", "Theme"):
                page.get_by_role("tab", name=tab).click()
                assert page.locator(".empty.error").count() == 0, tab
            page.get_by_text("Dark", exact=True).click()
            page.reload()
            assert page.evaluate("document.documentElement.getAttribute('data-theme')") == "dark"
            page.screenshot(path=SHOTS / "06-settings-dark.png", full_page=True)
            page.get_by_role("tab", name="Theme").click()
            page.get_by_text("System", exact=True).click()
            page.get_by_role("tab", name="Preferences & Criteria").click()
            runs_before = len(page.request.get(BASE + "/api/discovery/runs", headers=H).json()["runs"])
            page.get_by_role("button", name="Save preferences").click()
            expect(page.get_by_text("Discovery doesn't start automatically")).to_be_visible()
            page.wait_for_timeout(1500)
            assert len(page.request.get(BASE + "/api/discovery/runs", headers=H).json()["runs"]) == runs_before
        s_settings()

        @step("Login cooldown is server-driven; forgot-password offers manual recovery")
        def s_throttle():
            other = browser.new_context()
            op = other.new_page()
            op.goto(BASE + "/login")
            for _ in range(5):
                op.locator("#email").fill("priya@example.com")
                op.locator("#pw").fill("Wrong-pass-1!")
                op.get_by_role("button", name="Sign in").click()
                op.wait_for_timeout(250)
            expect(op.get_by_text("refreshing won't skip it")).to_be_visible()
            op.reload()
            op.locator("#email").fill("priya@example.com")
            op.locator("#pw").fill("Priya-pass-12345!")
            op.get_by_role("button", name="Sign in").click()
            expect(op.get_by_text("refreshing won't skip it")).to_be_visible()
            other.close()
        s_throttle()

        @step("Legacy URLs land inside the five sections; contacts and activity stay reachable")
        def s_legacy():
            for old, want in (("/app/saved", r"/app\?view=shortlisted"), ("/app/discover", r"/app$"), ("/app/roadmap", r"/app/resumes#skills"),
                              ("/app/subscription", r"/app/settings")):
                page.goto(BASE + old)
                expect(page).to_have_url(re.compile(want))
            for path in ("/app/contacts", "/app/activity", "/app/support"):
                page.goto(BASE + path)
                assert page.locator(".empty.error").count() == 0, path
        s_legacy()

        @step("Normal user cannot open admin")
        def s_admin_denied():
            page.goto(BASE + "/admin")
            expect(page.get_by_role("heading", name="Not permitted")).to_be_visible()
            expect(page.get_by_role("button", name="Sign out and switch account")).to_be_visible()
            expect(page.get_by_text("priya@example.com")).to_be_visible()
        s_admin_denied()

        @step("Mobile & tablet: no horizontal overflow; hamburger nav with five sections")
        def s_mobile():
            for vw, vh in ((340, 740), (390, 844), (820, 1180)):
                m = browser.new_context(viewport={"width": vw, "height": vh}, storage_state=ctx.storage_state())
                mp = m.new_page()
                mp.on("pageerror", lambda e: errors.append(f"mobile pageerror: {e}"))
                for path in ["/", "/app", "/app?view=pending", "/app/resumes", "/app/applications", "/app/profile", "/app/settings"]:
                    mp.goto(BASE + path)
                    mp.wait_for_timeout(700)
                    over = mp.evaluate("document.documentElement.scrollWidth - window.innerWidth")
                    assert over <= 1, f"{vw}px {path} overflows by {over}px"
                if vw < 400:
                    mp.goto(BASE + "/app")
                    mp.get_by_role("button", name="Open navigation").click()
                    nav = mp.get_by_role("navigation", name="Main navigation")
                    expect(nav).to_be_visible()
                    assert nav.get_by_role("link").count() == 5
                    mp.wait_for_timeout(400)                                           # let the drawer finish sliding in
                    mp.screenshot(path=SHOTS / f"07-mobile-nav-{vw}.png")
                    mp.goto(BASE + "/")
                    try:
                        expect(mp.get_by_role("heading", level=1)).to_have_text("Apply where you actually fit.", timeout=15000)
                    except Exception:
                        print("      mobile page:", mp.url, mp.inner_text("body")[:400].replace(chr(10), " "))
                        raise
                    expect(mp.locator(".lp-mobile-preview")).to_be_visible(timeout=10000)
                    mp.screenshot(path=SHOTS / f"08-mobile-landing-{vw}.png", full_page=True)
                m.close()
        s_mobile()

        @step("Signed-out screens fit 340 px")
        def s_mobile_public():
            m = browser.new_context(viewport={"width": 340, "height": 740})
            mp = m.new_page()
            for path in ["/", "/login", "/register", "/setup-owner", "/forgot-password", "/privacy", "/terms"]:
                mp.goto(BASE + path)
                mp.wait_for_timeout(500)
                over = mp.evaluate("document.documentElement.scrollWidth - window.innerWidth")
                assert over <= 1, f"{path} overflows by {over}px"
            m.close()
        s_mobile_public()

        @step("Logout asks for confirmation; unknown route shows not-found")
        def s_logout():
            page.goto(BASE + "/app/does-not-exist")
            expect(page.get_by_text("Page not found")).to_be_visible()
            page.goto(BASE + "/app")
            page.get_by_role("button", name="Account menu").click()
            page.get_by_role("button", name="Sign out").click()
            page.get_by_role("dialog").get_by_role("button", name="Sign out").click()
            expect(page).to_have_url(re.compile(r"/login"))
        s_logout()
        browser.close()

    # "502 (Bad Gateway)" lines come from the wake-up step, which fakes two 502 responses on purpose
    real = [e for e in errors if "favicon" not in e and "404 (Not Found)" not in e and "502 (Bad Gateway)" not in e and "401" not in e and "403" not in e and "402" not in e]
    print(f"\n{sum(r[1] for r in results)}/{len(results)} steps passed; {len(real)} console errors")
    for e in real[:20]:
        print("  console:", e[:300])
        if os.environ.get("GITHUB_ACTIONS"):
            print(f"::error title=E2E console error::{e[:300]}")
    sys.exit(0 if all(r[1] for r in results) and not real else 1)


if __name__ == "__main__":
    main()
