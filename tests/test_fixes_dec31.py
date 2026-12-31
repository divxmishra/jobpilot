"""Fixes from the 31 Dec audit: honest AI status, clean env values, real 404s + SEO files, plain-text names."""
from __future__ import annotations

import os
from datetime import date

import httpx

from conftest import new_client
from helpers import experienced_text, setup_profile, wait_task


def test_ai_failure_is_reported_honestly(fresh, monkeypatch):
    """Keys exist but every provider fails: the run must say keywords only, not 'hybrid'."""
    from app.config import settings
    from app.services import ai, discovery, entitlements, net
    today = date.today().isoformat()

    def boards(url):
        if url.endswith("/boards/hy/jobs"):
            return 200, {"jobs": [{"id": 9, "title": "API Platform Developer", "location": {"name": "Bengaluru, India"}, "first_published": today}]}, None
        return 200, {"jobs": []}, None
    monkeypatch.setattr(net, "fetch_json", boards)
    discovery._cache.clear()
    monkeypatch.setattr(settings, "ai_providers", ["gemini", "groq"])
    monkeypatch.setattr(settings, "gemini_api_key", "k1")
    monkeypatch.setattr(settings, "groq_api_key", "k2")

    def broken(system, user, provider, max_tokens=1500):
        if provider == "gemini":
            raise httpx.LocalProtocolError("Illegal header value")
        raise httpx.HTTPStatusError("404", request=httpx.Request("POST", "https://x"), response=httpx.Response(404))
    monkeypatch.setattr(ai, "_call", broken)
    entitlements.save_system({"discovery": {"registry": [{"name": "Hy", "ats": "greenhouse", "token": "hy"}]}})
    setup_profile(fresh, experienced_text())
    fresh.put("/api/preferences", json={"target_roles": ["Backend Engineer"]})
    st = wait_task(fresh, fresh.post("/api/discovery/run").json()["id"], timeout=120)["result"]
    assert st["ai_status"] == "failed" and st["search_mode"] == "keywords only — AI unavailable"
    assert "404" in st["ai_error"]


def test_groq_default_model_is_current():
    from app.services import ai
    assert ai.DEFAULT_MODELS["groq"] == "openai/gpt-oss-20b"        # llama-3.1-8b-instant was shut down on 2026-08-16


def test_env_values_are_cleaned(monkeypatch):
    from app import config
    monkeypatch.setenv("GEMINI_API_KEY", "abc\n")
    monkeypatch.setenv("SMTP_PASSWORD", " pass word \r\n")
    monkeypatch.setenv("UNRELATED_VAR", "keep \n")
    cleaned = config._clean_env()
    assert os.environ["GEMINI_API_KEY"] == "abc"
    assert os.environ["SMTP_PASSWORD"] == " pass word "                # passwords keep their spaces, lose line breaks
    assert os.environ["UNRELATED_VAR"] == "keep \n"                    # other programs' settings are untouched
    assert "GEMINI_API_KEY" in cleaned and "UNRELATED_VAR" not in cleaned


def test_real_404s_and_seo_files(app_env):
    with new_client() as c:
        assert c.get("/does-not-exist").status_code == 404
        assert c.get("/explore/nope").status_code == 404
        for ok in ("/", "/login", "/explore/resumes", "/app", "/app/jobs/abc", "/admin/stats", "/privacy"):
            assert c.get(ok).status_code == 200, ok
        r = c.get("/robots.txt")
        assert r.status_code == 200 and "Disallow: /app" in r.text and r.headers["content-type"].startswith("text/plain")
        r = c.get("/sitemap.xml")
        assert r.status_code == 200 and "<urlset" in r.text
        r = c.get("/favicon.ico")
        assert r.status_code == 200 and r.headers["content-type"] == "image/x-icon"
        assert c.get("/api/definitely-not-a-route").status_code == 404
        assert c.get("/api/jobs").status_code == 401                    # real routes still need sign-in


def test_link_preview_tags_present(app_env):
    with new_client() as c:
        html = c.get("/").text
    for tag in ('property="og:title"', 'property="og:image"', 'name="twitter:card"', "<title>JobPilot — Apply where you actually fit</title>"):
        assert tag in html
    assert os.path.exists(os.path.join(os.path.dirname(__file__), "..", "frontend", "assets", "og-image.png"))


def test_names_reject_markup(client_factory):
    c = client_factory()
    body = {"email": "m@example.com", "password": "Test-pass-12345!", "confirm_password": "Test-pass-12345!", "phone": "+919876543210",
            "name": "<img src=x onerror=alert(1)>", "accept_terms": True}
    r = c.post("/api/auth/register", json=body)
    assert r.status_code == 422 and "name" in r.json().get("errors", {})
    body["name"] = "Asha D'Souza-Rao"                                  # real names with punctuation still work
    assert c.post("/api/auth/register", json=body).status_code == 200


def test_second_discovery_skips_known_jobs_without_refetching(fresh, monkeypatch):
    from app.services import discovery, entitlements, net
    today = date.today().isoformat()
    desc = "Senior Backend Engineer<br>Requirements<br>- 4+ years of experience<br>- Python, FastAPI, PostgreSQL<br>- Docker, AWS, CI/CD<br>Full-time."
    calls = {"detail": 0}

    def boards(url):
        if url.endswith("/boards/sk/jobs"):
            return 200, {"jobs": [{"id": 1, "title": "Senior Backend Engineer", "location": {"name": "Bengaluru, India"}, "first_published": today}]}, None
        if url.endswith("/boards/sk/jobs/1"):
            calls["detail"] += 1
            return 200, {"id": 1, "title": "Senior Backend Engineer", "location": {"name": "Bengaluru, India"}, "first_published": today,
                         "absolute_url": "https://boards.greenhouse.io/sk/jobs/1", "content": desc, "company_name": "Sk"}, None
        return 200, {"jobs": []}, None
    monkeypatch.setattr(net, "fetch_json", boards)
    entitlements.save_system({"discovery": {"registry": [{"name": "Sk", "ats": "greenhouse", "token": "sk"}]}})
    setup_profile(fresh, experienced_text())
    fresh.put("/api/preferences", json={"target_roles": ["Backend Engineer"]})
    discovery._cache.clear()
    first = wait_task(fresh, fresh.post("/api/discovery/run").json()["id"], timeout=120)["result"]
    assert first["new"] == 1 and calls["detail"] == 1
    discovery._cache.clear()
    second = wait_task(fresh, fresh.post("/api/discovery/run").json()["id"], timeout=120)["result"]
    assert second["already_known"] == 1 and second["new"] == 0 and calls["detail"] == 1   # no second detail download
