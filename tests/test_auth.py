"""Registration, authentication and account-security acceptance tests.

Email and SMS delivery are replaced by in-memory fakes (no real messages are sent); Google's
endpoints are mocked. Everything else (database, hashing, throttling, sessions) is real."""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone

import pytest

from conftest import register

PW = "Good-pass-12345!"
PHONE = "+91 98765 43210"


def reg(c, address, **kw):
    body = {"email": address, "password": PW, "confirm_password": PW, "phone": PHONE, "name": "Test User", "accept_terms": True} | kw
    return c.post("/api/auth/register", json=body)


def ago(**kw):
    return (datetime.now(timezone.utc) - timedelta(**kw)).replace(microsecond=0).isoformat()


@pytest.fixture()
def mailbox(monkeypatch):
    """Captures outgoing emails (codes included) instead of sending them."""
    sent = []
    from app.services import emailer
    monkeypatch.setattr(emailer, "configured", lambda: True)
    monkeypatch.setattr(emailer, "send_template", lambda to, subject, lines, code=None: sent.append(
        {"to": to, "subject": subject, "text": "\n".join(lines), "code": code}) or True)
    return sent


def last_code(box, to=None):
    return next(m["code"] for m in reversed(box) if m["code"] and (to is None or m["to"] == to))


def step_up(c, box, password=PW):
    r = c.post("/api/account/step-up/start", json={"password": password})
    assert r.status_code == 200, r.text
    if r.json()["otp_required"]:
        assert c.post("/api/account/step-up/verify", json={"code": last_code(box)}).status_code == 200


# ================================================================== registration
def test_registration_with_all_five_fields_signs_in_and_goes_to_onboarding(client_factory):
    from app import db
    c = client_factory()
    r = reg(c, "  New.User@Example.COM ")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["next"] == "/app/setup" and d["user"]["role"] == "user"
    assert d["user"]["email"] == "new.user@example.com" and d["user"]["phone"] == "+919876543210" and d["user"]["phone_verified"] == 0
    assert d["user"]["email_verified"] == 0
    s = c.get("/api/session").json()
    assert s["authenticated"] and not s["is_staff"]
    assert c.get("/api/dashboard").status_code == 200                       # unverified email/phone still reach the dashboard
    row = db.query_one("SELECT password_hash FROM users WHERE email = 'new.user@example.com'")
    assert row["password_hash"].startswith("scrypt$") and PW not in row["password_hash"]
    assert "password_hash" not in json.dumps(c.get("/api/account").json()) and "password_hash" not in json.dumps(s)


@pytest.mark.parametrize("override, field, fragment", [
    ({"name": "  "}, "name", "full name"),
    ({"email": "not-an-email"}, "email", "valid email"),
    ({"phone": ""}, "phone", "phone number"),
    ({"phone": "98765 43210"}, "phone", "country code"),
    ({"phone": "+91 12345"}, "phone", "valid phone"),
    ({"phone": "+91 12345 67890"}, "phone", "start with 6"),
    ({"phone": "+91 98765-abc-10"}, "phone", "only digits"),
    ({"password": "Ab1!", "confirm_password": "Ab1!"}, "password", "8 characters"),
    ({"password": "lowercase-only-1!", "confirm_password": "lowercase-only-1!"}, "password", "uppercase"),
    ({"password": "UPPERCASE-ONLY-1!", "confirm_password": "UPPERCASE-ONLY-1!"}, "password", "lowercase"),
    ({"password": "No-Digits-Here!", "confirm_password": "No-Digits-Here!"}, "password", "number"),
    ({"password": "NoSpecial12345", "confirm_password": "NoSpecial12345"}, "password", "special"),
    ({"password": "P@ssw0rd", "confirm_password": "P@ssw0rd"}, "password", "too common"),
    ({"confirm_password": "Different-pass-1!"}, "confirm_password", "match"),
    ({"accept_terms": False}, "terms", "terms"),
])
def test_registration_validation(client_factory, override, field, fragment):
    c = client_factory()
    r = reg(c, "v@example.com", **override)
    assert r.status_code == 422, r.text
    assert fragment.lower() in r.json()["errors"][field].lower()
    assert not c.get("/api/session").json()["authenticated"]


def test_password_problems_lists_every_missing_rule_and_accepts_long_passphrases():
    from app.services.security import password_problems
    assert len(password_problems("abc")) == 4  # length, upper, digit, special
    assert password_problems("correct horse battery staple 7 Z!" * 4) == []   # long passphrases are fine, never truncated
    assert password_problems("A1!a" + "x" * 300) == ["At most 256 characters"]


def test_breached_password_check_uses_k_anonymity_and_fails_open(monkeypatch):
    import hashlib
    from app.services import security
    monkeypatch.setenv("JOBPILOT_PWNED_CHECK", "1")
    pw = "Tr0ub4dor&3-unique"
    digest = hashlib.sha1(pw.encode()).hexdigest().upper()
    seen = {}

    class R:
        status_code = 200
        text = f"{digest[5:]}:42\r\n0000000000000000000000000000000000A:0"

    def fake_get(url, **kw):
        seen["url"] = url
        return R()
    monkeypatch.setattr(security.httpx, "get", fake_get)
    assert security.password_problems(pw) == ["This password has appeared in a known data breach. Choose a different one."]
    assert seen["url"].endswith("/" + digest[:5]) and digest[5:] not in seen["url"]   # only a 5-char prefix leaves the server

    def boom(url, **kw):
        raise security.httpx.ConnectError("offline")
    monkeypatch.setattr(security.httpx, "get", boom)
    assert security.password_problems(pw) == []   # fail open: sign-up never depends on the external service


def test_missing_fields_and_duplicate_email(client_factory):
    from app import db
    a, b = client_factory(), client_factory()
    assert b.post("/api/auth/register", json={"name": "X"}).status_code == 422
    assert reg(a, "dup@example.com").status_code == 200
    r = reg(b, "DUP@example.com")
    assert r.status_code == 409 and r.json()["code"] == "email_exists" and r.json()["detail"] == "An account with this email already exists."
    assert db.query_one("SELECT COUNT(*) n FROM users WHERE email = 'dup@example.com' COLLATE NOCASE")["n"] == 1


def test_same_phone_on_two_accounts_is_allowed(client_factory):
    """No uniqueness policy exists for phone numbers (product decision pending); unverified numbers are never used for recovery."""
    assert reg(client_factory(), "p1@example.com").status_code == 200
    assert reg(client_factory(), "p2@example.com").status_code == 200


def test_role_cannot_be_injected(client_factory):
    c = client_factory()
    r = reg(c, "r@example.com", role="owner")
    assert r.json()["user"]["role"] == "user"
    c.patch("/api/account", json={"role": "admin"})
    assert c.get("/api/session").json()["user"]["role"] == "user" and c.get("/api/admin/overview").status_code == 403


def test_registration_closed_keeps_existing_logins(client_factory):
    from app.services import entitlements
    a, b = client_factory(), client_factory()
    reg(a, "existing@example.com")
    a.post("/api/auth/logout")
    entitlements.save_system({"registration_open": False})
    r = reg(b, "blocked@example.com")
    assert r.status_code == 403 and r.json()["code"] == "registration_closed"
    assert a.post("/api/auth/login", json={"email": "existing@example.com", "password": PW}).status_code == 200


def test_registration_limits_are_separate_from_login_and_report_wait(client_factory):
    c = client_factory()
    for i in range(5):
        assert reg(c, f"ok{i}@example.com").status_code == 200
    r = reg(c, "ok5@example.com")
    assert r.status_code == 429 and r.json()["retry_after"] > 0 and int(r.headers["retry-after"]) > 0
    # the sign-up limit doesn't block signing in
    assert client_factory().post("/api/auth/login", json={"email": "ok0@example.com", "password": PW}).status_code == 200


# ================================================================== email verification (code)
def test_email_verification_code_flow(client_factory, mailbox):
    from app import db
    c = client_factory()
    reg(c, "ver@example.com")
    assert len(mailbox) == 1 and re.fullmatch(r"\d{6}", mailbox[0]["code"])
    first = mailbox[0]["code"]
    assert c.post("/api/auth/verify-email/send").json()["code"] == "otp_cooldown"            # resend cooldown
    db.execute("UPDATE otp_codes SET created_at = ?", (ago(minutes=2),))
    assert c.post("/api/auth/verify-email/send").status_code == 200                          # resend invalidates the first code
    second = last_code(mailbox)
    if first != second:
        assert c.post("/api/auth/verify-email/confirm", json={"code": first}).status_code == 400
    assert c.post("/api/auth/verify-email/confirm", json={"code": second}).status_code == 200
    assert c.get("/api/session").json()["user"]["email_verified"] == 1
    c.post("/api/auth/logout")
    c.post("/api/auth/login", json={"email": "ver@example.com", "password": PW})
    assert c.get("/api/session").json()["user"]["email_verified"] == 1                       # persists


def test_email_code_wrong_expired_and_five_strikes(client_factory, mailbox):
    from app import db
    c = client_factory()
    reg(c, "strikes@example.com")
    good = mailbox[-1]["code"]
    wrong = "000000" if good != "000000" else "111111"
    for i in range(4):
        r = c.post("/api/auth/verify-email/confirm", json={"code": wrong}).json()
        assert r["code"] == "otp_incorrect" and f"{4 - i} attempt" in r["detail"]
    assert c.post("/api/auth/verify-email/confirm", json={"code": wrong}).json()["code"] == "otp_locked"
    assert c.post("/api/auth/verify-email/confirm", json={"code": good}).status_code == 400   # invalidated after 5 wrong tries
    db.execute("UPDATE otp_codes SET created_at = ?", (ago(minutes=5),))
    c.post("/api/auth/verify-email/send")
    db.execute("UPDATE otp_codes SET expires_at = ? WHERE used_at IS NULL", (ago(seconds=1),))
    assert c.post("/api/auth/verify-email/confirm", json={"code": last_code(mailbox)}).json()["code"] == "otp_expired"


def test_otp_send_limit_per_hour(client_factory, mailbox):
    from app import db
    c = client_factory()
    reg(c, "many@example.com")
    for _ in range(4):
        db.execute("UPDATE otp_codes SET created_at = ?", (ago(minutes=2),))
        assert c.post("/api/auth/verify-email/send").status_code == 200
    db.execute("UPDATE otp_codes SET created_at = ?", (ago(minutes=2),))
    r = c.post("/api/auth/verify-email/send")
    assert r.status_code == 429 and r.json()["retry_after"] > 0


def test_codes_are_stored_hashed_and_never_logged(client_factory, mailbox):
    from app import db
    c = client_factory()
    reg(c, "hash@example.com")
    code = mailbox[-1]["code"]
    blob = json.dumps([db.query("SELECT * FROM otp_codes"), db.query("SELECT * FROM audit_events"), db.query("SELECT * FROM activity_events"),
                       db.query("SELECT * FROM security_events"), db.query("SELECT * FROM notifications")])
    assert code not in blob and PW not in blob


# ================================================================== password recovery (email code)
def test_forgot_password_full_journey(client_factory, mailbox):
    from app import db
    a, other = client_factory(), client_factory()
    reg(a, "fp@example.com")
    other.post("/api/auth/login", json={"email": "fp@example.com", "password": PW})
    mailbox.clear()
    unknown = a.post("/api/auth/forgot-password", json={"email": "ghost@example.com"}).json()
    known = a.post("/api/auth/forgot-password", json={"email": "fp@example.com"}).json()
    assert unknown["message"] == known["message"]                                           # no account enumeration
    assert len(mailbox) == 1 and mailbox[0]["to"] == "fp@example.com"
    old = mailbox[0]["code"]
    db.execute("DELETE FROM login_attempts WHERE key LIKE 'fpem_cd:%'")                     # skip the 60 s resend cooldown
    db.execute("UPDATE otp_codes SET created_at = ?", (ago(minutes=2),))
    a.post("/api/auth/forgot-password", json={"email": "fp@example.com"})
    new = last_code(mailbox)
    if old != new:
        assert a.post("/api/auth/forgot-password/verify", json={"email": "fp@example.com", "code": old}).status_code == 400  # superseded
    bad = a.post("/api/auth/forgot-password/verify", json={"email": "ghost@example.com", "code": new}).json()
    assert bad["code"] == "otp_invalid"
    tok = a.post("/api/auth/forgot-password/verify", json={"email": "fp@example.com", "code": new}).json()["reset_token"]
    assert a.post("/api/auth/forgot-password/verify", json={"email": "fp@example.com", "code": new}).status_code == 400  # single use
    assert a.post("/api/auth/reset-password", json={"token": tok, "password": "weakpass", "confirm_password": "weakpass"}).status_code == 422
    assert a.post("/api/auth/reset-password", json={"token": tok, "password": "Next-pass-12345!", "confirm_password": "nope"}).status_code == 422
    r = a.post("/api/auth/reset-password", json={"token": tok, "password": "Next-pass-12345!", "confirm_password": "Next-pass-12345!"})
    assert r.status_code == 200 and r.json()["next"] == "/login?reset=1"
    assert not a.get("/api/session").json()["authenticated"]                                # not auto-signed-in
    assert other.get("/api/dashboard").status_code == 401                                   # every device signed out
    assert a.post("/api/auth/login", json={"email": "fp@example.com", "password": PW}).status_code == 401
    assert a.post("/api/auth/login", json={"email": "fp@example.com", "password": "Next-pass-12345!"}).status_code == 200
    assert a.get("/api/session").json()["user"]["email_verified"] == 1                      # recovery proved email access
    assert any("password was reset" in m["subject"] for m in mailbox)


def test_recovery_code_expiry_and_attempt_limit(client_factory, mailbox):
    from app import db
    c = client_factory()
    reg(c, "exp@example.com")
    c.post("/api/auth/forgot-password", json={"email": "exp@example.com"})
    code = last_code(mailbox)
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(4):
        assert c.post("/api/auth/forgot-password/verify", json={"email": "exp@example.com", "code": wrong}).json()["code"] == "otp_invalid"
    assert c.post("/api/auth/forgot-password/verify", json={"email": "exp@example.com", "code": wrong}).json()["code"] == "otp_locked"
    assert c.post("/api/auth/forgot-password/verify", json={"email": "exp@example.com", "code": code}).status_code == 400
    db.execute("DELETE FROM login_attempts WHERE key LIKE 'fpem_cd:%'")
    c.post("/api/auth/forgot-password", json={"email": "exp@example.com"})
    db.execute("UPDATE otp_codes SET expires_at = ? WHERE used_at IS NULL", (ago(seconds=1),))
    assert c.post("/api/auth/forgot-password/verify", json={"email": "exp@example.com", "code": last_code(mailbox)}).status_code == 400


def test_forgot_password_cooldown_is_identical_for_unknown_emails(client_factory, mailbox):
    c = client_factory()
    reg(c, "real@example.com")
    for email in ("real@example.com", "ghost@example.com"):
        assert c.post("/api/auth/forgot-password", json={"email": email}).status_code == 200
        r = c.post("/api/auth/forgot-password", json={"email": email})
        assert r.status_code == 429 and r.json()["code"] == "otp_cooldown"


def test_forgot_password_without_email_is_honest(client_factory):
    r = client_factory().post("/api/auth/forgot-password", json={"email": "x@example.com"}).json()
    assert r["email_enabled"] is False and "support" in r["message"].lower()


# ================================================================== login throttling
def test_progressive_account_cooldown_server_side(client_factory):
    from app import db
    from app.services import security
    c = client_factory()
    reg(c, "t@example.com")
    c.post("/api/auth/logout")
    codes = [c.post("/api/auth/login", json={"email": "t@example.com", "password": "Wrong-pass-1!"}).status_code for _ in range(5)]
    assert codes == [401] * 5
    r = c.post("/api/auth/login", json={"email": "t@example.com", "password": PW})
    assert r.status_code == 429 and 0 < r.json()["retry_after"] <= 30 and r.headers["retry-after"] == str(r.json()["retry_after"])
    # a "refresh" (brand-new browser, no cookies) gets the same server answer
    assert client_factory().post("/api/auth/login", json={"email": "t@example.com", "password": PW}).status_code == 429
    # after the cooldown passes, the correct password works and resets the account counter
    db.execute("UPDATE login_attempts SET at = ?", (ago(minutes=2),))
    assert c.post("/api/auth/login", json={"email": "t@example.com", "password": PW}).status_code == 200
    assert security.login_state(None, "t@example.com")["account_failures"] == 0


def test_cooldown_grows_and_is_capped():
    from app.services.security import ACCOUNT_BASE_S, ACCOUNT_FREE_FAILURES, ACCOUNT_MAX_S, _cooldown
    waits = [_cooldown(n, ACCOUNT_FREE_FAILURES, ACCOUNT_BASE_S, ACCOUNT_MAX_S) for n in range(4, 14)]
    assert waits[0] == 0 and waits[1:5] == [30, 60, 120, 240] and max(waits) == ACCOUNT_MAX_S == 900


def test_ip_level_throttle_across_many_accounts(client_factory):
    c = client_factory()
    for i in range(20):
        assert c.post("/api/auth/login", json={"email": f"x{i}@example.com", "password": "Wrong-pass-1!"}).status_code == 401
    r = c.post("/api/auth/login", json={"email": "x99@example.com", "password": "Wrong-pass-1!"})
    assert r.status_code == 429 and "network" in r.json()["detail"]


def test_spoofed_forwarded_for_does_not_escape_ip_limit_behind_cloudflare(client_factory):
    c = client_factory()
    for i in range(20):
        c.post("/api/auth/login", json={"email": f"y{i}@example.com", "password": "Wrong-pass-1!"},
               headers={"cf-connecting-ip": "203.0.113.9", "x-forwarded-for": f"10.0.0.{i}"})
    r = c.post("/api/auth/login", json={"email": "y99@example.com", "password": "Wrong-pass-1!"},
               headers={"cf-connecting-ip": "203.0.113.9", "x-forwarded-for": "10.9.9.9"})
    assert r.status_code == 429


def test_login_errors_generic(client_factory):
    c = client_factory()
    reg(c, "l@example.com")
    c.post("/api/auth/logout")
    w = c.post("/api/auth/login", json={"email": "l@example.com", "password": "Wrong-pass-1!"})
    u = c.post("/api/auth/login", json={"email": "nobody@example.com", "password": "Wrong-pass-1!"})
    assert w.status_code == u.status_code == 401 and w.json()["detail"] == u.json()["detail"]
    assert c.post("/api/auth/login", json={"email": "bad", "password": "x"}).status_code == 422


def test_suspended_account(client_factory):
    from app import db
    c = client_factory()
    u = reg(c, "susp@example.com").json()["user"]
    c.post("/api/auth/logout")
    db.execute("UPDATE users SET status = 'suspended' WHERE id = ?", (u["id"],))
    r = c.post("/api/auth/login", json={"email": "susp@example.com", "password": PW})
    assert r.status_code == 403 and r.json()["code"] == "suspended"


def test_risk_based_captcha(client_factory, monkeypatch):
    from app.services import security
    monkeypatch.setenv("TURNSTILE_SITE_KEY", "site-key")
    monkeypatch.setenv("TURNSTILE_SECRET_KEY", "secret-key")
    monkeypatch.setattr(security, "verify_captcha", lambda token, ip: token == "good-token")
    c = client_factory()
    reg(c, "cap@example.com")
    c.post("/api/auth/logout")
    assert "challenges.cloudflare.com" in c.get("/").headers["content-security-policy"]
    assert c.post("/api/auth/login", json={"email": "cap@example.com", "password": "Wrong-pass-1!"}).status_code == 401  # no CAPTCHA yet
    for _ in range(2):
        c.post("/api/auth/login", json={"email": "cap@example.com", "password": "Wrong-pass-1!"})
    r = c.post("/api/auth/login", json={"email": "cap@example.com", "password": PW})
    assert r.status_code == 403 and r.json()["code"] == "captcha_required" and r.json()["site_key"] == "site-key"
    assert c.post("/api/auth/login", json={"email": "cap@example.com", "password": PW, "captcha_token": "bad"}).json()["code"] == "captcha_required"
    assert c.post("/api/auth/login", json={"email": "cap@example.com", "password": PW, "captcha_token": "good-token"}).status_code == 200


def test_captcha_lets_owner_through_an_attacker_induced_account_cooldown(client_factory, monkeypatch):
    from app.services import security
    monkeypatch.setenv("TURNSTILE_SITE_KEY", "k")
    monkeypatch.setenv("TURNSTILE_SECRET_KEY", "s")
    monkeypatch.setattr(security, "verify_captcha", lambda token, ip: token == "ok")
    owner_dev, attacker = client_factory(), client_factory()
    reg(owner_dev, "victim@example.com")
    owner_dev.post("/api/auth/logout")
    for i in range(6):
        attacker.post("/api/auth/login", json={"email": "victim@example.com", "password": "Wrong-pass-1!", "captcha_token": "ok"},
                      headers={"cf-connecting-ip": f"198.51.100.{i}"})
    r = owner_dev.post("/api/auth/login", json={"email": "victim@example.com", "password": PW, "captcha_token": "ok"},
                       headers={"cf-connecting-ip": "192.0.2.50"})
    assert r.status_code == 200


def test_no_captcha_when_not_configured(client_factory):
    c = client_factory()
    reg(c, "nc@example.com")
    c.post("/api/auth/logout")
    for _ in range(3):
        c.post("/api/auth/login", json={"email": "nc@example.com", "password": "Wrong-pass-1!"})
    assert c.post("/api/auth/login", json={"email": "nc@example.com", "password": PW}).status_code == 200
    assert "challenges.cloudflare.com" not in c.get("/").headers["content-security-policy"]


# ================================================================== sessions
def test_session_lifetimes_24h_and_30d(client_factory):
    from app import db
    c = client_factory()
    reg(c, "s@example.com")
    c.post("/api/auth/logout")
    r = c.post("/api/auth/login", json={"email": "s@example.com", "password": PW})
    assert "max-age" not in r.headers["set-cookie"].lower() and "httponly" in r.headers["set-cookie"].lower()
    s = db.query_one("SELECT * FROM sessions WHERE revoked = 0 ORDER BY created_at DESC LIMIT 1")
    left = datetime.fromisoformat(s["expires_at"]) - datetime.now(timezone.utc)
    assert timedelta(hours=23) < left <= timedelta(hours=24)
    db.execute("UPDATE sessions SET created_at = ?, last_seen_at = ? WHERE id = ?", (ago(hours=25), ago(hours=25), s["id"]))
    assert c.get("/api/dashboard").status_code == 401                                        # enforced server-side
    r = c.post("/api/auth/login", json={"email": "s@example.com", "password": PW, "remember": True})
    assert f"max-age={30 * 86400}" in r.headers["set-cookie"].lower()
    s = db.query_one("SELECT * FROM sessions WHERE revoked = 0 ORDER BY created_at DESC LIMIT 1")
    assert timedelta(days=29) < datetime.fromisoformat(s["expires_at"]) - datetime.now(timezone.utc) <= timedelta(days=30)
    db.execute("UPDATE sessions SET created_at = ?, expires_at = ? WHERE id = ?", (ago(days=29), ago(days=-1), s["id"]))
    assert c.get("/api/dashboard").status_code == 200
    db.execute("UPDATE sessions SET created_at = ? WHERE id = ?", (ago(days=31), s["id"]))
    assert c.get("/api/dashboard").status_code == 401


def test_session_fixation_old_cookie_is_revoked_on_login(client_factory):
    from app import db
    from app.services.auth import _h
    c = client_factory()
    reg(c, "fix@example.com")
    old = c.cookies.get("jp_session")
    c.post("/api/auth/login", json={"email": "fix@example.com", "password": PW})
    assert c.cookies.get("jp_session") != old
    assert db.query_one("SELECT revoked FROM sessions WHERE id = ?", (_h("session:" + old),))["revoked"] == 1


def test_sessions_listing_revoke_one_and_all_others(client_factory, mailbox):
    d1, d2, d3, other = client_factory(), client_factory(), client_factory(), client_factory()
    reg(d1, "multi@example.com")
    for d in (d2, d3):
        assert d.post("/api/auth/login", json={"email": "multi@example.com", "password": PW}).status_code == 200
    reg(other, "someone@example.com")
    lst = d1.get("/api/account/sessions").json()
    assert len(lst["sessions"]) == 3 and sum(s["current"] for s in lst["sessions"]) == 1
    assert all(set(s) == {"ref", "created_at", "last_seen_at", "expires_at", "device", "remembered", "current"} for s in lst["sessions"])
    d2_ref = d2.get("/api/account/sessions").json()["current"]
    assert other.delete(f"/api/account/sessions/{d2_ref}").status_code == 404               # IDOR protection
    assert d1.delete(f"/api/account/sessions/{d2_ref}").status_code == 200
    assert d2.get("/api/dashboard").status_code == 401 and d3.get("/api/dashboard").status_code == 200
    assert d1.post("/api/account/sessions/revoke-others").json()["code"] == "step_up_required"
    step_up(d1, mailbox)
    assert d1.post("/api/account/sessions/revoke-others").json()["revoked"] == 1
    assert d3.get("/api/dashboard").status_code == 401 and d1.get("/api/dashboard").status_code == 200


def test_logout_invalidates_server_session(client_factory):
    from app import db
    c = client_factory()
    reg(c, "lo@example.com")
    c.post("/api/auth/logout")
    assert db.query_one("SELECT COUNT(*) n FROM sessions WHERE revoked = 0")["n"] == 0


def test_csrf_header_required(app_env):
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as raw:
        assert raw.post("/api/auth/login", json={"email": "c@example.com", "password": PW}).status_code == 403


# ================================================================== account security
def test_change_password(client_factory, mailbox):
    a, b = client_factory(), client_factory()
    reg(a, "cp@example.com")
    b.post("/api/auth/login", json={"email": "cp@example.com", "password": PW})
    assert a.post("/api/account/password", json={"current_password": "Wrong-pass-1!", "new_password": "New-pass-2024!",
                                                 "confirm_password": "New-pass-2024!"}).status_code == 401
    assert a.post("/api/account/password", json={"current_password": PW, "new_password": "weak", "confirm_password": "weak"}).status_code == 422
    assert a.post("/api/account/password", json={"current_password": PW, "new_password": "New-pass-2024!",
                                                 "confirm_password": "Other-pass-2024!"}).status_code == 422
    r = a.post("/api/account/password", json={"current_password": PW, "new_password": "New-pass-2024!", "confirm_password": "New-pass-2024!"})
    assert r.status_code == 200 and r.json()["revoked"] == 1
    assert a.get("/api/dashboard").status_code == 200 and b.get("/api/dashboard").status_code == 401
    assert any("password was changed" in m["subject"] for m in mailbox)


def test_step_up_requires_password_and_email_code(client_factory, mailbox):
    from app import db
    c = client_factory()
    reg(c, "su@example.com")
    assert c.post("/api/account/step-up/start", json={"password": "Wrong-pass-1!"}).status_code == 401
    r = c.post("/api/account/step-up/start", json={"password": PW}).json()
    assert r["otp_required"] is True and "@example.com" in r["to"]
    assert c.get("/api/account/security-export").json()["code"] == "step_up_required"         # password alone isn't enough
    assert c.post("/api/account/step-up/verify", json={"code": last_code(mailbox)}).status_code == 200
    assert c.get("/api/account/security-export").status_code == 200
    db.execute("UPDATE sessions SET reauth_at = ?", (ago(minutes=11),))
    assert c.get("/api/account/security-export").json()["code"] == "step_up_required"         # step-up expires


def test_email_change_needs_old_and_new_codes_and_signs_out(client_factory, mailbox):
    from app import db
    c, other = client_factory(), client_factory()
    u = reg(c, "old@example.com").json()["user"]
    reg(other, "taken@example.com")
    assert c.post("/api/account/email/start", json={"new_email": "new@example.com"}).json()["code"] == "step_up_required"
    step_up(c, mailbox)                                                                        # password + code to OLD email
    assert mailbox[-1]["to"] == "old@example.com"
    assert c.post("/api/account/email/start", json={"new_email": "taken@example.com"}).status_code == 409
    assert c.post("/api/account/email/start", json={"new_email": "new@example.com"}).status_code == 200
    assert mailbox[-1]["to"] == "new@example.com"
    assert db.query_one("SELECT email FROM users WHERE id = ?", (u["id"],))["email"] == "old@example.com"  # not changed by the form alone
    r = c.post("/api/account/email/confirm", json={"code": last_code(mailbox, "new@example.com")})
    assert r.status_code == 200 and r.json()["relogin"] is True
    assert c.get("/api/dashboard").status_code == 401                                         # all sessions revoked
    assert db.query_one("SELECT email, email_verified FROM users WHERE id = ?", (u["id"],)) == {"email": "new@example.com", "email_verified": 1}
    tos = {m["to"] for m in mailbox if "email address" in m["subject"].lower() and not m["code"]}
    assert {"old@example.com", "new@example.com"} <= tos
    assert c.post("/api/auth/login", json={"email": "new@example.com", "password": PW}).status_code == 200


def test_phone_change_without_sms_saves_unverified(client_factory, mailbox):
    c = client_factory()
    reg(c, "ph@example.com")
    assert c.put("/api/account/phone", json={"phone": "+44 7700 900123"}).json()["code"] == "step_up_required"
    step_up(c, mailbox)
    assert c.put("/api/account/phone", json={"phone": "12345"}).status_code == 422
    r = c.put("/api/account/phone", json={"phone": "+44 7700 900123"}).json()
    assert r["saved"] is True and r["verified"] is False
    u = c.get("/api/session").json()["user"]
    assert u["phone"] == "+447700900123" and u["phone_verified"] == 0
    assert c.post("/api/account/phone/send-code").json()["code"] == "sms_unavailable"
    assert any("phone number was changed" in m["subject"] for m in mailbox)


def test_phone_verification_with_sms_provider(client_factory, mailbox, monkeypatch):
    from app import db
    from app.services import sms
    texts = []
    monkeypatch.setattr(sms, "configured", lambda: True)
    monkeypatch.setattr(sms, "send", lambda to, text: texts.append((to, text)) or True)
    c = client_factory()
    reg(c, "sv@example.com")
    assert c.post("/api/account/phone/send-code").status_code == 200
    code = re.search(r"\d{6}", texts[-1][1]).group(0)
    row = db.query_one("SELECT * FROM otp_codes WHERE purpose = 'verify_phone' AND used_at IS NULL")
    assert timedelta(minutes=4) < datetime.fromisoformat(row["expires_at"]) - datetime.now(timezone.utc) <= timedelta(minutes=5)
    assert row["max_attempts"] == 5
    assert c.post("/api/account/phone/verify", json={"code": code}).status_code == 200
    assert c.get("/api/session").json()["user"]["phone_verified"] == 1
    # changing number: saved only after the new number's code is verified
    step_up(c, mailbox)
    db.execute("UPDATE otp_codes SET created_at = ? WHERE purpose = 'verify_phone'", (ago(minutes=2),))  # past the resend cooldown
    assert c.put("/api/account/phone", json={"phone": "+14155550123"}).json()["otp_sent"] is True
    assert c.get("/api/session").json()["user"]["phone"] == "+919876543210"
    new_code = re.search(r"\d{6}", texts[-1][1]).group(0)
    assert c.post("/api/account/phone/verify", json={"code": new_code}).status_code == 200
    u = c.get("/api/session").json()["user"]
    assert u["phone"] == "+14155550123" and u["phone_verified"] == 1


def test_login_history_isolation_and_retention(client_factory):
    from app import db
    from app.services import security
    a, b = client_factory(), client_factory()
    ua = reg(a, "h1@example.com").json()["user"]
    reg(b, "h2@example.com")
    a.post("/api/auth/logout")
    a.post("/api/auth/login", json={"email": "h1@example.com", "password": "Wrong-pass-1!"})
    a.post("/api/auth/login", json={"email": "h1@example.com", "password": PW})
    hist = a.get("/api/account/login-history").json()
    assert hist["retention_days"] == 90
    assert [e["success"] for e in hist["entries"][:2]] == [1, 0] and all("ip_hash" not in e for e in hist["entries"])
    assert len(b.get("/api/account/login-history").json()["entries"]) == 1                  # only B's own registration
    db.execute("INSERT INTO login_history(user_id, at, success, method) VALUES (?,?,1,'password')", (ua["id"], ago(days=91)))
    assert security.cleanup()["login_history"] == 1


def test_security_export_contents_exclude_secrets(client_factory, mailbox):
    from app import db
    c = client_factory()
    reg(c, "exp2@example.com")
    step_up(c, mailbox)
    r = c.get("/api/account/security-export")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    data = r.json()
    assert {"account", "active_sessions", "login_history", "security_events", "security_alerts"} <= set(data)
    blob = r.text
    row = db.query_one("SELECT password_hash FROM users WHERE email = 'exp2@example.com'")
    tokens = [s["id"] for s in db.query("SELECT id FROM sessions")]
    assert row["password_hash"] not in blob and "code_hash" not in blob and "password_hash" not in blob
    assert not any(t in blob for t in tokens) and c.cookies.get("jp_session") not in blob


def test_suspicious_login_places_hold_and_reset_lifts_it(client_factory, mailbox):
    from app import db
    c = client_factory()
    reg(c, "sus@example.com")
    c.post("/api/auth/logout")
    for _ in range(5):
        c.post("/api/auth/login", json={"email": "sus@example.com", "password": "Wrong-pass-1!"})
    db.execute("UPDATE login_attempts SET at = ?", (ago(minutes=1),))
    assert c.post("/api/auth/login", json={"email": "sus@example.com", "password": PW}).status_code == 200
    assert c.get("/api/account").json()["on_hold"] is True
    assert any("Unusual sign-in" in m["subject"] for m in mailbox)
    step_up(c, mailbox)
    assert c.get("/api/account/security-export").json()["code"] == "security_hold"
    assert c.get("/api/dashboard").status_code == 200                                        # ordinary features keep working
    c.post("/api/auth/forgot-password", json={"email": "sus@example.com"})
    tok = c.post("/api/auth/forgot-password/verify", json={"email": "sus@example.com", "code": last_code(mailbox)}).json()["reset_token"]
    c.post("/api/auth/reset-password", json={"token": tok, "password": "After-reset-1!", "confirm_password": "After-reset-1!"})
    c.post("/api/auth/login", json={"email": "sus@example.com", "password": "After-reset-1!"})
    assert c.get("/api/account").json()["on_hold"] is False


def test_secure_my_account_revokes_all_and_requires_reset_keeping_data(client_factory, mailbox):
    from helpers import FRESHER_RESUME, setup_profile
    a, b = client_factory(), client_factory()
    reg(a, "cmp@example.com")
    setup_profile(a, FRESHER_RESUME)
    b.post("/api/auth/login", json={"email": "cmp@example.com", "password": PW})
    assert a.post("/api/account/secure").json()["next"] == "/forgot-password"
    assert a.get("/api/dashboard").status_code == 401 and b.get("/api/dashboard").status_code == 401
    r = a.post("/api/auth/login", json={"email": "cmp@example.com", "password": PW})
    assert r.status_code == 403 and r.json()["code"] == "password_reset_required"
    a.post("/api/auth/forgot-password", json={"email": "cmp@example.com"})
    tok = a.post("/api/auth/forgot-password/verify", json={"email": "cmp@example.com", "code": last_code(mailbox)}).json()["reset_token"]
    assert a.post("/api/auth/reset-password", json={"token": tok, "password": "Safe-again-12!", "confirm_password": "Safe-again-12!"}).status_code == 200
    assert a.post("/api/auth/login", json={"email": "cmp@example.com", "password": "Safe-again-12!"}).status_code == 200
    assert a.get("/api/profile").json()["active"] is not None                                # data preserved


def test_admin_mark_compromised(client_factory):
    from test_saas import owner_with_2fa
    o, u = client_factory(), client_factory()
    owner_with_2fa(o)
    user = reg(u, "victim2@example.com").json()["user"]
    assert o.post(f"/api/admin/users/{user['id']}/action", json={"action": "mark_compromised"}).status_code == 200
    assert u.get("/api/dashboard").status_code == 401
    assert u.post("/api/auth/login", json={"email": "victim2@example.com", "password": PW}).json()["code"] == "password_reset_required"


def test_new_device_login_alert(client_factory, mailbox):
    c = client_factory()
    reg(c, "nd@example.com")
    mailbox.clear()
    c.post("/api/auth/logout")
    c.post("/api/auth/login", json={"email": "nd@example.com", "password": PW})               # same device: no alert
    assert not any("New sign-in" in m["subject"] for m in mailbox)
    c.post("/api/auth/login", json={"email": "nd@example.com", "password": PW},
           headers={"user-agent": "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/131.0 Mobile Safari/537.36"})
    alerts = [m for m in mailbox if "New sign-in" in m["subject"]]
    assert len(alerts) == 1 and "Chrome on Android" in alerts[0]["text"] and PW not in alerts[0]["text"]


def test_repeated_failures_alert_is_throttled(client_factory, mailbox):
    from app import db
    c = client_factory()
    reg(c, "rf@example.com")
    for i in range(20):
        db.execute("UPDATE login_attempts SET at = ?", (ago(minutes=30),))  # keep cooldowns out of the way
        c.post("/api/auth/login", json={"email": "rf@example.com", "password": "Wrong-pass-1!"}, headers={"cf-connecting-ip": f"198.51.100.{i}"})
    assert len([m for m in mailbox if "Repeated failed" in m["subject"]]) <= 1


def test_password_hash_upgrades_on_login(client_factory, monkeypatch):
    from app import db
    from app.services import auth
    c = client_factory()
    reg(c, "up@example.com")
    assert db.query_one("SELECT password_hash FROM users WHERE email = 'up@example.com'")["password_hash"].startswith("scrypt$16384$8$1$")
    monkeypatch.setattr(auth, "SCRYPT_P", 5)
    c.post("/api/auth/login", json={"email": "up@example.com", "password": PW})
    assert db.query_one("SELECT password_hash FROM users WHERE email = 'up@example.com'")["password_hash"].startswith("scrypt$16384$8$5$")
    c.post("/api/auth/logout")
    assert c.post("/api/auth/login", json={"email": "up@example.com", "password": PW}).status_code == 200


def test_production_default_scrypt_cost_is_owasp_level():
    import os
    import subprocess
    import sys
    env = {k: v for k, v in os.environ.items() if k != "JOBPILOT_SCRYPT_P"}
    out = subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, 'backend'); from app.services import auth; print(auth.SCRYPT_P)"],
                         capture_output=True, text=True, env=env, cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    assert out.stdout.strip() == "5"


# ================================================================== Google OAuth (mocked) & deletion
@pytest.fixture()
def google(monkeypatch):
    from app.services import auth
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test-client-id")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "test-client-secret")
    ident = {"sub": "g-123", "email": "guser@example.com", "email_verified": True, "name": "G User"}
    monkeypatch.setattr(auth, "google_exchange", lambda code, redirect_uri: dict(ident))
    return ident


def _google(c, intent="login"):
    r = c.get(f"/api/auth/google/start?intent={intent}", follow_redirects=False)
    state = r.headers["location"].split("state=")[1].split("&")[0]
    return c.get(f"/api/auth/google/callback?code=abc&state={state}", follow_redirects=False)


def test_google_new_then_existing(client_factory, google):
    from app import db
    c = client_factory()
    assert _google(c).headers["location"] == "/app/setup"
    assert c.get("/api/session").json()["user"]["google_linked"]
    _google(client_factory())
    assert db.query_one("SELECT COUNT(*) n FROM users WHERE email = 'guser@example.com'")["n"] == 1


def test_google_unverified_email_not_linked(client_factory, google):
    from app import db
    reg(client_factory(), "guser@example.com")
    google["email_verified"] = False
    assert _google(client_factory()).headers["location"] == "/login?error=email_unverified"
    assert db.query_one("SELECT google_sub FROM users WHERE email = 'guser@example.com'")["google_sub"] is None


def test_google_state_mismatch_rejected(client_factory, google):
    c = client_factory()
    c.get("/api/auth/google/start", follow_redirects=False)
    r = c.get("/api/auth/google/callback?code=abc&state=forged", follow_redirects=False)
    assert r.headers["location"] == "/login?error=oauth_state" and not c.get("/api/session").json()["authenticated"]


def test_google_only_deletion_uses_google_reauth(client_factory, google):
    from app import db
    c = client_factory()
    _google(c)
    assert c.post("/api/account/step-up/start", json={}).json()["code"] == "google_reauth"
    assert c.post("/api/account/delete", json={"confirm": "DELETE MY ACCOUNT"}).json()["code"] == "step_up_required"
    assert _google(c, "reauth").headers["location"] == "/app/account?reauth=ok"          # no email configured -> Google alone
    assert c.post("/api/account/delete", json={"confirm": "DELETE MY ACCOUNT"}).status_code == 200
    assert db.query_one("SELECT COUNT(*) n FROM users WHERE email = 'guser@example.com'")["n"] == 0


def test_google_reauth_with_email_requires_code(client_factory, google, mailbox):
    c = client_factory()
    _google(c)
    assert _google(c, "reauth").headers["location"] == "/app/account?stepup=otp"
    assert c.post("/api/account/delete", json={"confirm": "DELETE MY ACCOUNT"}).json()["code"] == "step_up_required"
    assert c.post("/api/account/step-up/verify", json={"code": last_code(mailbox)}).status_code == 200
    assert c.post("/api/account/delete", json={"confirm": "DELETE MY ACCOUNT"}).status_code == 200


def test_deletion_requires_phrase_and_step_up(client_factory, mailbox):
    c = client_factory()
    reg(c, "del@example.com")
    assert c.post("/api/account/delete", json={"confirm": "yes"}).status_code == 422
    assert c.post("/api/account/delete", json={"confirm": "DELETE MY ACCOUNT"}).json()["code"] == "step_up_required"
    step_up(c, mailbox)
    assert c.post("/api/account/delete", json={"confirm": "DELETE MY ACCOUNT"}).status_code == 200
    assert c.post("/api/auth/login", json={"email": "del@example.com", "password": PW}).status_code == 401


def test_trial_starts_once(client_factory):
    from app import db
    from helpers import FRESHER_RESUME, setup_profile
    c = client_factory()
    register(c, "once@example.com")
    setup_profile(c, FRESHER_RESUME)
    t1 = c.get("/api/subscription").json()["trial"]
    setup_profile(c, FRESHER_RESUME)
    assert c.get("/api/subscription").json()["trial"]["started_at"] == t1["started_at"]
    assert db.query_one("SELECT COUNT(*) n FROM trials")["n"] == 1


def test_migrations_are_additive(app_env):
    from app import db
    users = {r["name"] for r in db.query("PRAGMA table_info(users)")}
    assert {"phone", "phone_verified", "password_changed_at", "must_reset_password", "security_hold_until", "password_hash"} <= users
    for t in ("otp_codes", "login_history", "security_events"):
        assert db.query_one("SELECT name FROM sqlite_master WHERE type='table' AND name=?", (t,))
    assert {"remember", "reauth_at"} <= {r["name"] for r in db.query("PRAGMA table_info(sessions)")}


def test_sql_injection_and_xss_inputs_are_inert(client_factory):
    from app import db
    c = client_factory()
    # markup in names is now refused outright (names are shown everywhere as plain text)
    assert reg(c, "xss@example.com", name="<script>alert(1)</script>").status_code == 422
    # SQL-style text without markup characters is accepted and stored as plain, inert text
    r = reg(c, "inj@example.com", name="Robert'); DROP TABLE users;--")
    assert r.status_code == 200
    assert db.query_one("SELECT name FROM users WHERE email = 'inj@example.com'")["name"].startswith("Robert'); DROP")
    assert db.query_one("SELECT COUNT(*) n FROM users")["n"] >= 1
    assert c.post("/api/auth/login", json={"email": "' OR 1=1 --@x.io", "password": "x"}).status_code in (401, 422)
