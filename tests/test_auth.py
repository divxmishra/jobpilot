"""Authentication & registration acceptance tests (registration repair, verification, reset,
sessions, rate limits, Google OAuth flows with a mocked Google, re-auth for sensitive actions)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from conftest import register

PW = "good-pass-12345"


def reg(c, address, **kw):
    body = {"email": address, "password": PW, "confirm_password": PW, "name": "Test User", "accept_terms": True} | kw
    return c.post("/api/auth/register", json=body)


# ------------------------------------------------------------------ registration
def test_new_registration_creates_user_session_and_points_to_onboarding(client_factory):
    from app import db
    c = client_factory()
    r = reg(c, "  New.User@Example.COM ")
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["next"] == "/app/setup"
    assert data["user"]["email"] == "new.user@example.com"            # normalised
    assert data["user"]["role"] == "user"                            # never staff
    assert data["user"]["email_verified"] == 0
    s = c.get("/api/session").json()                                  # auto-login: session cookie set
    assert s["authenticated"] and s["user"]["email"] == "new.user@example.com" and not s["is_staff"]
    row = db.query_one("SELECT password_hash FROM users WHERE email = 'new.user@example.com'")
    assert row["password_hash"].startswith("scrypt$") and PW not in row["password_hash"]
    assert c.get("/api/subscription").json()["trial"] is None        # trial not started at registration


@pytest.mark.parametrize("override, fragment", [
    ({"email": "not-an-email"}, "valid email"),
    ({"password": "short1", "confirm_password": "short1"}, "10 characters"),
    ({"password": "onlyletterspassword", "confirm_password": "onlyletterspassword"}, "Mix letters"),
    ({"confirm_password": "different-pass-1"}, "don't match"),
    ({"name": "   "}, "full name"),
    ({"accept_terms": False}, "terms"),
])
def test_registration_validation(client_factory, override, fragment):
    c = client_factory()
    r = reg(c, "v@example.com", **override)
    assert r.status_code == 422 and fragment.lower() in r.json()["detail"].lower()
    assert not c.get("/api/session").json()["authenticated"]


def test_missing_fields_rejected(client_factory):
    c = client_factory()
    assert c.post("/api/auth/register", json={"name": "X"}).status_code == 422


def test_duplicate_email_rejected_without_new_account(client_factory):
    from app import db
    a, b = client_factory(), client_factory()
    assert reg(a, "dup@example.com").status_code == 200
    r = reg(b, "DUP@example.com")
    assert r.status_code == 409 and r.json()["code"] == "email_exists"
    assert r.json()["detail"] == "An account with this email already exists."
    assert db.query_one("SELECT COUNT(*) n FROM users WHERE email = 'dup@example.com' COLLATE NOCASE")["n"] == 1


def test_role_cannot_be_injected_at_registration_or_via_account(client_factory):
    c = client_factory()
    r = c.post("/api/auth/register", json={"email": "r@example.com", "password": PW, "name": "R", "accept_terms": True, "role": "owner"})
    assert r.json()["user"]["role"] == "user"
    c.patch("/api/account", json={"role": "admin"})
    assert c.get("/api/session").json()["user"]["role"] == "user"
    assert c.get("/api/admin/overview").status_code == 403


def test_registration_disabled_keeps_existing_logins(client_factory):
    from app.services import entitlements
    a, b = client_factory(), client_factory()
    assert reg(a, "existing@example.com").status_code == 200
    a.post("/api/auth/logout")
    entitlements.save_system({"registration_open": False})
    assert b.get("/api/public/config").json()["registration_open"] is False
    r = reg(b, "blocked@example.com")
    assert r.status_code == 403 and r.json()["code"] == "registration_closed"
    assert a.post("/api/auth/login", json={"email": "existing@example.com", "password": PW}).status_code == 200


def test_registration_rate_limited_per_ip(client_factory):
    c = client_factory()
    codes = [reg(c, f"spam{i}@example.com", password="x").status_code for i in range(12)]
    assert codes[:10] == [422] * 10 and codes[-1] == 429


# ------------------------------------------------------------------ login & sessions
def test_login_errors_are_generic_and_validated(client_factory):
    c = client_factory()
    reg(c, "l@example.com")
    c.post("/api/auth/logout")
    wrong = c.post("/api/auth/login", json={"email": "l@example.com", "password": "wrong-pass-123"})
    unknown = c.post("/api/auth/login", json={"email": "nobody@example.com", "password": "wrong-pass-123"})
    assert wrong.status_code == unknown.status_code == 401 and wrong.json()["detail"] == unknown.json()["detail"]
    assert c.post("/api/auth/login", json={"email": "bad", "password": "x"}).status_code == 422


def test_suspended_account_message(client_factory):
    from app import db
    c = client_factory()
    u = reg(c, "susp@example.com").json()["user"]
    c.post("/api/auth/logout")
    db.execute("UPDATE users SET status = 'suspended' WHERE id = ?", (u["id"],))
    r = c.post("/api/auth/login", json={"email": "susp@example.com", "password": PW})
    assert r.status_code == 403 and "suspended" in r.json()["detail"]


def test_remember_me_controls_cookie_persistence(client_factory):
    from app import db
    c = client_factory()
    reg(c, "rm@example.com")
    c.post("/api/auth/logout")
    r = c.post("/api/auth/login", json={"email": "rm@example.com", "password": PW, "remember": False})
    assert "max-age" not in r.headers["set-cookie"].lower()  # browser-session cookie
    s = db.query_one("SELECT * FROM sessions WHERE revoked = 0 AND remember = 0")
    left = datetime.fromisoformat(s["expires_at"]) - datetime.now(timezone.utc)
    assert left < timedelta(hours=13)
    r = c.post("/api/auth/login", json={"email": "rm@example.com", "password": PW, "remember": True})
    assert "max-age=604800" in r.headers["set-cookie"].lower()


def test_multi_device_sessions_list_and_revoke(client_factory):
    d1, d2, d3, other = client_factory(), client_factory(), client_factory(), client_factory()
    reg(d1, "multi@example.com")
    for d in (d2, d3):
        assert d.post("/api/auth/login", json={"email": "multi@example.com", "password": PW}).status_code == 200
    reg(other, "someone@example.com")
    lst = d1.get("/api/account/sessions").json()
    assert len(lst["sessions"]) == 3 and sum(s["current"] for s in lst["sessions"]) == 1
    assert all("token" not in s and len(s["ref"]) == 16 for s in lst["sessions"])
    d2_ref = d2.get("/api/account/sessions").json()["current"]
    # another user can't revoke it
    assert other.delete(f"/api/account/sessions/{d2_ref}").status_code == 404
    assert d2.get("/api/dashboard").status_code == 200
    # owner of the session can
    assert d1.delete(f"/api/account/sessions/{d2_ref}").status_code == 200
    assert d2.get("/api/dashboard").status_code == 401
    # current session can't be revoked via this endpoint
    assert d1.delete(f"/api/account/sessions/{lst['current']}").status_code == 409
    # sign out everywhere else
    assert d1.post("/api/account/sessions/revoke-others").json()["revoked"] == 1
    assert d3.get("/api/dashboard").status_code == 401 and d1.get("/api/dashboard").status_code == 200


def test_logout_invalidates_server_session(client_factory):
    from app import db
    c = client_factory()
    reg(c, "lo@example.com")
    c.post("/api/auth/logout")
    assert db.query_one("SELECT COUNT(*) n FROM sessions WHERE revoked = 0")["n"] == 0


def test_csrf_header_required(client_factory):
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as raw:  # no X-Requested-With header
        assert raw.post("/api/auth/register", json={"email": "c@example.com", "password": PW, "name": "C", "accept_terms": True}).status_code == 403


# ------------------------------------------------------------------ email verification (SMTP mocked)
@pytest.fixture()
def mailbox(monkeypatch):
    sent = []
    from app.services import emailer
    monkeypatch.setattr(emailer, "configured", lambda: True)
    monkeypatch.setattr(emailer, "send", lambda to, subject, body: sent.append({"to": to, "subject": subject, "body": body}) or True)
    return sent


def _token(mail):
    return mail["body"].split("token=")[1].split()[0]


def test_email_verification_flow(client_factory, mailbox):
    from app import db
    c = client_factory()
    reg(c, "ver@example.com")
    assert len(mailbox) == 1 and "/verify-email?token=" in mailbox[0]["body"]
    assert c.get("/api/dashboard").status_code == 200                       # not blocked while unverified
    first = _token(mailbox[0])
    assert c.post("/api/auth/resend-verification").status_code == 200       # resend invalidates the first link
    second = _token(mailbox[1])
    assert c.post("/api/auth/verify-email", json={"token": first}).status_code == 400
    assert c.post("/api/auth/verify-email", json={"token": second}).status_code == 200
    assert c.get("/api/session").json()["user"]["email_verified"] == 1
    assert c.post("/api/auth/verify-email", json={"token": second}).status_code == 400  # single use
    # expired token
    db.execute("UPDATE users SET email_verified = 0")
    c.post("/api/auth/resend-verification")
    db.execute("UPDATE auth_tokens SET expires_at = ? WHERE used_at IS NULL", ((datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(),))
    assert c.post("/api/auth/verify-email", json={"token": _token(mailbox[-1])}).status_code == 400


def test_resend_verification_rate_limited(client_factory, mailbox):
    c = client_factory()
    reg(c, "rl@example.com")
    codes = [c.post("/api/auth/resend-verification").status_code for _ in range(5)]
    assert codes[:3] == [200, 200, 200] and codes[3] == 429


# ------------------------------------------------------------------ password reset by email (SMTP mocked)
def test_forgot_and_reset_password_flow(client_factory, mailbox):
    a, other_device = client_factory(), client_factory()
    reg(a, "fp@example.com")
    other_device.post("/api/auth/login", json={"email": "fp@example.com", "password": PW})
    mailbox.clear()
    unknown = a.post("/api/auth/forgot-password", json={"email": "ghost@example.com"}).json()
    known = a.post("/api/auth/forgot-password", json={"email": "fp@example.com"}).json()
    assert unknown["message"] == known["message"]                           # no account enumeration
    assert len(mailbox) == 1 and mailbox[0]["to"] == "fp@example.com"
    old = _token(mailbox[0])
    a.post("/api/auth/forgot-password", json={"email": "fp@example.com"})
    new = _token(mailbox[1])
    assert a.post("/api/auth/reset-password", json={"token": old, "password": "next-pass-12345"}).status_code == 400  # superseded
    assert a.post("/api/auth/reset-password", json={"token": new, "password": "next-pass-12345", "confirm_password": "nope-12345678"}).status_code == 422
    assert a.post("/api/auth/reset-password", json={"token": "garbage", "password": "next-pass-12345"}).status_code == 400
    assert a.post("/api/auth/reset-password", json={"token": new, "password": "next-pass-12345", "confirm_password": "next-pass-12345"}).status_code == 200
    assert a.post("/api/auth/reset-password", json={"token": new, "password": "again-pass-12345"}).status_code == 400  # single use
    assert other_device.get("/api/dashboard").status_code == 401 and a.get("/api/dashboard").status_code == 401  # all sessions ended
    assert a.post("/api/auth/login", json={"email": "fp@example.com", "password": PW}).status_code == 401
    assert a.post("/api/auth/login", json={"email": "fp@example.com", "password": "next-pass-12345"}).status_code == 200


def test_reset_token_expires(client_factory, mailbox):
    from app import db
    c = client_factory()
    reg(c, "exp@example.com")
    c.post("/api/auth/forgot-password", json={"email": "exp@example.com"})
    db.execute("UPDATE auth_tokens SET expires_at = ? WHERE purpose = 'reset_password'", ((datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(),))
    assert c.post("/api/auth/reset-password", json={"token": _token(mailbox[-1]), "password": "next-pass-12345"}).status_code == 400


def test_forgot_password_rate_limited_per_email(client_factory, mailbox):
    c = client_factory()
    codes = [c.post("/api/auth/forgot-password", json={"email": "target@example.com"}).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]


# ------------------------------------------------------------------ Google OAuth (Google endpoints mocked)
@pytest.fixture()
def google(monkeypatch):
    from app.services import auth
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test-client-id")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "test-client-secret")
    ident = {"sub": "g-123", "email": "guser@example.com", "email_verified": True, "name": "G User"}
    monkeypatch.setattr(auth, "google_exchange", lambda code, redirect_uri: dict(ident))
    return ident


def _google_login(c, intent="login"):
    r = c.get(f"/api/auth/google/start?intent={intent}", follow_redirects=False)
    assert r.status_code in (302, 307) and r.headers["location"].startswith("https://accounts.google.com/")
    state = r.headers["location"].split("state=")[1].split("&")[0]
    return c.get(f"/api/auth/google/callback?code=abc&state={state}", follow_redirects=False)


def test_google_new_user_goes_to_onboarding_then_existing_user_logs_in(client_factory, google):
    from app import db
    c = client_factory()
    r = _google_login(c)
    assert r.headers["location"] == "/app/setup"
    s = c.get("/api/session").json()
    assert s["authenticated"] and s["user"]["email_verified"] == 1 and s["user"]["role"] == "user" and s["user"]["google_linked"]
    c.post("/api/auth/logout")
    d = client_factory()
    _google_login(d)
    assert d.get("/api/session").json()["authenticated"]
    assert db.query_one("SELECT COUNT(*) n FROM users WHERE email = 'guser@example.com'")["n"] == 1  # no duplicate


def test_google_unverified_email_is_not_linked(client_factory, google):
    from app import db
    a = client_factory()
    reg(a, "guser@example.com")
    google["email_verified"] = False
    b = client_factory()
    assert _google_login(b).headers["location"] == "/login?error=email_unverified"
    assert db.query_one("SELECT google_sub FROM users WHERE email = 'guser@example.com'")["google_sub"] is None


def test_google_state_mismatch_rejected(client_factory, google):
    c = client_factory()
    c.get("/api/auth/google/start", follow_redirects=False)
    r = c.get("/api/auth/google/callback?code=abc&state=forged", follow_redirects=False)
    assert r.headers["location"] == "/login?error=oauth_state" and not c.get("/api/session").json()["authenticated"]


def test_google_registration_respects_closed_registration(client_factory, google):
    from app.services import entitlements
    entitlements.save_system({"registration_open": False})
    c = client_factory()
    assert _google_login(c).headers["location"] == "/login?error=registration_closed"


def test_google_only_account_deletion_requires_reauth(client_factory, google):
    from app import db
    c = client_factory()
    _google_login(c)
    r = c.post("/api/account/delete", json={"confirm": "DELETE MY ACCOUNT"})
    assert r.status_code == 403 and r.json()["code"] == "reauth_required"
    google_other = dict(google)
    r = _google_login(c, intent="reauth")
    assert r.headers["location"] == "/app/account?reauth=ok"
    assert c.post("/api/account/delete", json={"confirm": "DELETE MY ACCOUNT"}).status_code == 200
    assert db.query_one("SELECT COUNT(*) n FROM users WHERE email = ?", (google_other["email"],))["n"] == 0


# ------------------------------------------------------------------ account deletion & trial idempotency
def test_password_account_deletion_requires_confirmation_and_password(client_factory):
    c = client_factory()
    reg(c, "del@example.com")
    assert c.post("/api/account/delete", json={"confirm": "yes", "password": PW}).status_code == 422
    assert c.post("/api/account/delete", json={"confirm": "DELETE MY ACCOUNT", "password": "wrong-pass-123"}).status_code == 401
    assert c.post("/api/account/delete", json={"confirm": "DELETE MY ACCOUNT", "password": PW}).status_code == 200
    assert c.post("/api/auth/login", json={"email": "del@example.com", "password": PW}).status_code == 401


def test_trial_starts_once_even_if_onboarding_repeats(client_factory):
    from app import db
    from helpers import FRESHER_RESUME, setup_profile
    c = client_factory()
    register(c, "once@example.com")
    setup_profile(c, FRESHER_RESUME)
    t1 = c.get("/api/subscription").json()["trial"]
    setup_profile(c, FRESHER_RESUME)  # a second profile confirmation must not restart the trial
    t2 = c.get("/api/subscription").json()["trial"]
    assert t1["started_at"] == t2["started_at"] and t1["ends_at"] == t2["ends_at"]
    assert db.query_one("SELECT COUNT(*) n FROM trials")["n"] == 1


def test_migration_003_is_additive(app_env):
    from app import db
    cols = {r["name"] for r in db.query("PRAGMA table_info(sessions)")}
    assert {"remember", "reauth_at", "id", "user_id", "expires_at"} <= cols
