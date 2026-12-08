"""Account security: password policy, one-time codes, progressive login throttling,
login history, security events & alerts, step-up verification, phone numbers and
risk-based CAPTCHA.

Design notes
* Every check here is enforced on the server; the browser only renders results.
* OTPs are never stored or logged in clear text: only an HMAC keyed with the server secret.
* Throttling is temporary and progressive (never a permanent lockout), keyed by account
  and by client IP separately, so an attacker can't lock a user out for long and a single
  network can't brute-force many accounts.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
from datetime import datetime, timedelta, timezone

import httpx

from .. import db
from ..config import settings

# ------------------------------------------------------------------ tunables (documented defaults)
OTP_RULES = {
    # purpose: (ttl_minutes, max_incorrect_attempts)
    "verify_email": (10, 5),
    "reset_password": (10, int(os.getenv("JOBPILOT_RESET_OTP_MAX_ATTEMPTS", "5"))),
    "step_up": (10, 5),
    "email_change_new": (10, 5),
    "verify_phone": (5, 5),
}
OTP_RESEND_COOLDOWN_S = 60        # minimum gap between two codes for the same purpose
OTP_MAX_SENDS_PER_HOUR = 5        # per account and purpose
STEP_UP_MINUTES = 10              # how long a completed step-up verification lasts
HOLD_HOURS = 24                   # suspected-compromise restriction on sensitive actions
LOGIN_HISTORY_DAYS = 90
SECURITY_EVENT_DAYS = 365

# Progressive login cooldowns
ACCOUNT_FREE_FAILURES = 5         # failures (since last success, within the decay window) before cooldowns start
ACCOUNT_BASE_S, ACCOUNT_MAX_S = 30, 15 * 60
ACCOUNT_DECAY_MIN = 60
IP_FREE_FAILURES = 20             # failures from one IP (any accounts) in IP_WINDOW_MIN before cooldowns start
IP_BASE_S, IP_MAX_S = 60, 15 * 60
IP_WINDOW_MIN = 15
CAPTCHA_ACCOUNT_FAILURES = 3
CAPTCHA_IP_FAILURES = 10


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _iso(d: datetime) -> str:
    return d.isoformat()


def _parse(s: str | None) -> datetime | None:
    if not s:
        return None
    d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _hk(value: str) -> str:
    return hmac.new(settings.secret_key.encode(), value.encode(), hashlib.sha256).hexdigest()


def key_for(kind: str, value: str | None) -> str | None:
    return f"{kind}:{_hk(kind + ':' + value.strip().lower())[:24]}" if value else None


# ------------------------------------------------------------------ client identity
def client_ip(request) -> str | None:
    """Client IP for rate limiting. On Render traffic passes through Cloudflare, which sets
    CF-Connecting-IP and overwrites any client-supplied value; X-Forwarded-For's first entry can be
    supplied by the client, so it's only a fallback (e.g. local development behind no proxy)."""
    hdr = os.getenv("JOBPILOT_CLIENT_IP_HEADER", "cf-connecting-ip").lower()
    v = request.headers.get(hdr) if hdr else None
    if v:
        return v.strip()[:64]
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()[:64]
    return request.client.host if request.client else None


def device_info(user_agent: str | None) -> dict:
    ua = user_agent or ""
    browser = next((n for k, n in (("Edg/", "Edge"), ("OPR/", "Opera"), ("SamsungBrowser", "Samsung Internet"), ("Firefox/", "Firefox"),
                                   ("CriOS", "Chrome"), ("Chrome/", "Chrome"), ("Safari/", "Safari")) if k in ua), "Unknown browser")
    os_name = next((n for k, n in (("Android", "Android"), ("iPhone", "iPhone"), ("iPad", "iPad"), ("Windows", "Windows"),
                                   ("Mac OS X", "macOS"), ("CrOS", "ChromeOS"), ("Linux", "Linux")) if k in ua), "Unknown device")
    return {"browser": browser, "os": os_name, "label": f"{browser} on {os_name}"}


def country(request) -> str | None:
    c = (request.headers.get("cf-ipcountry") or "").strip().upper()
    return c if re.fullmatch(r"[A-Z]{2}", c) and c not in ("XX", "T1") else None


# ------------------------------------------------------------------ password policy
REQUIREMENTS = [
    ("length", "At least 8 characters"),
    ("upper", "At least one uppercase letter (A–Z)"),
    ("lower", "At least one lowercase letter (a–z)"),
    ("digit", "At least one number (0–9)"),
    ("special", "At least one special character (e.g. ! @ # $ %)"),
]
MAX_PASSWORD_LEN = 256  # long passphrases are fine; nothing is ever truncated
# Small built-in list of very common passwords that satisfy the complexity rules anyway.
COMMON = {
    "password1!", "password@1", "password@123", "password#1", "password123!", "p@ssw0rd", "p@ssw0rd1", "p@ssword1", "passw0rd!",
    "welcome@123", "welcome1!", "welcome@1", "admin@123", "admin123!", "admin@1234", "qwerty@123", "qwerty123!", "qwerty1!",
    "abc@1234", "abcd@1234", "abc123!@#", "test@123", "test@1234", "india@123", "india@1234", "iloveyou1!", "letmein1!",
    "changeme1!", "summer2024!", "summer2025!", "summer2026!", "winter2025!", "spring2026!", "monkey123!", "dragon123!",
    "football1!", "baseball1!", "sunshine1!", "princess1!", "master@123", "hello@123", "user@123", "login@123", "pass@123",
    "pass@1234", "jobpilot@123", "jobpilot1!", "1qaz!qaz", "1q2w3e4r!", "zaq1@wsx", "!qaz2wsx", "aa@123456",
}


def password_problems(pw: str, email: str = "", name: str = "", *, check_breach: bool = True) -> list[str]:
    """Return human-readable unmet requirements (empty list = acceptable). Same rules as the frontend."""
    pw = pw or ""
    missing = []
    if len(pw) < 8:
        missing.append(REQUIREMENTS[0][1])
    if not re.search(r"[A-Z]", pw):
        missing.append(REQUIREMENTS[1][1])
    if not re.search(r"[a-z]", pw):
        missing.append(REQUIREMENTS[2][1])
    if not re.search(r"\d", pw):
        missing.append(REQUIREMENTS[3][1])
    if not re.search(r"[^A-Za-z0-9]", pw):
        missing.append(REQUIREMENTS[4][1])
    if len(pw) > MAX_PASSWORD_LEN:
        missing.append(f"At most {MAX_PASSWORD_LEN} characters")
    if missing:
        return missing
    low = pw.lower()
    if low in COMMON:
        return ["This password is too common. Choose something less predictable."]
    if check_breach and breached(pw):
        return ["This password has appeared in a known data breach. Choose a different one."]
    return []


def breached(pw: str) -> bool:
    """Have I Been Pwned range check (k-anonymity: only the first 5 hex chars of the SHA-1 are sent).
    Free, no key. Fails open (returns False) on any network problem so sign-up never depends on it."""
    if os.getenv("JOBPILOT_PWNED_CHECK", "1" if settings.is_production else "0") != "1":
        return False
    digest = hashlib.sha1(pw.encode()).hexdigest().upper()
    try:
        r = httpx.get(f"https://api.pwnedpasswords.com/range/{digest[:5]}", timeout=3, headers={"Add-Padding": "true"})
        if r.status_code != 200:
            return False
        for line in r.text.splitlines():
            suffix, _, count = line.partition(":")
            if suffix.strip() == digest[5:] and int(count.strip() or "0") > 0:
                return True
    except (httpx.HTTPError, ValueError):
        return False
    return False


# ------------------------------------------------------------------ phone numbers
DIAL_CODES = {"+91": "India", "+1": "United States / Canada", "+44": "United Kingdom", "+61": "Australia", "+971": "United Arab Emirates",
              "+65": "Singapore", "+49": "Germany", "+33": "France", "+31": "Netherlands", "+353": "Ireland", "+966": "Saudi Arabia",
              "+974": "Qatar", "+968": "Oman", "+965": "Kuwait", "+973": "Bahrain", "+60": "Malaysia", "+81": "Japan", "+82": "South Korea",
              "+86": "China", "+852": "Hong Kong", "+64": "New Zealand", "+27": "South Africa", "+234": "Nigeria", "+254": "Kenya",
              "+880": "Bangladesh", "+94": "Sri Lanka", "+977": "Nepal", "+92": "Pakistan", "+63": "Philippines", "+62": "Indonesia",
              "+66": "Thailand", "+84": "Vietnam", "+46": "Sweden", "+47": "Norway", "+45": "Denmark", "+41": "Switzerland",
              "+34": "Spain", "+39": "Italy", "+351": "Portugal", "+48": "Poland", "+55": "Brazil", "+52": "Mexico"}


def normalize_phone(raw: str | None) -> tuple[str | None, str | None]:
    """Return (E.164 number, error). Accepts '+<country code><number>' with spaces, dashes, dots or brackets."""
    s = (raw or "").strip()
    if not s:
        return None, "Enter your phone number"
    if s.startswith("00"):
        s = "+" + s[2:]
    if not s.startswith("+"):
        return None, "Include your country code, e.g. +91 98765 43210"
    if re.search(r"[^\d\s\-().+]", s) or s.count("+") > 1:
        return None, "Phone numbers can contain only digits, spaces and dashes"
    digits = re.sub(r"\D", "", s)
    if not 8 <= len(digits) <= 15 or digits.startswith("0"):
        return None, "Enter a valid phone number with its country code (8–15 digits)"
    e164 = "+" + digits
    if e164.startswith("+91") and not re.fullmatch(r"\+91[6-9]\d{9}", e164):
        return None, "Indian mobile numbers have 10 digits and start with 6, 7, 8 or 9"
    if e164.startswith("+1") and len(digits) != 11:
        return None, "US/Canada numbers have 10 digits after +1"
    return e164, None


def mask_phone(p: str | None) -> str | None:
    return (p[:3] + " " + "•" * max(0, len(p) - 6) + p[-3:]) if p else None


def mask_email(e: str) -> str:
    local, _, dom = e.partition("@")
    return (local[:2] + "•" * max(1, len(local) - 2)) + "@" + dom


# ------------------------------------------------------------------ one-time codes
class OtpError(Exception):
    def __init__(self, message: str, code: str, retry_after: int | None = None, status: int = 400):
        super().__init__(message)
        self.code, self.retry_after, self.status = code, retry_after, status


def _otp_hash(user_id: int, purpose: str, target: str | None, code: str) -> str:
    return _hk(f"otp|{user_id}|{purpose}|{(target or '').lower()}|{code}")


def otp_send_wait(user_id: int, purpose: str) -> int:
    """Seconds until another code may be sent (0 = now)."""
    now = _now()
    rows = db.query("SELECT created_at FROM otp_codes WHERE user_id = ? AND purpose = ? AND created_at >= ? ORDER BY id DESC",
                    (user_id, purpose, _iso(now - timedelta(hours=1))))
    if rows:
        wait = OTP_RESEND_COOLDOWN_S - int((now - _parse(rows[0]["created_at"])).total_seconds())
        if wait > 0:
            return wait
    if len(rows) >= OTP_MAX_SENDS_PER_HOUR:
        oldest = _parse(rows[OTP_MAX_SENDS_PER_HOUR - 1]["created_at"])
        return max(1, int((oldest + timedelta(hours=1) - now).total_seconds()))
    return 0


def issue_otp(user_id: int, purpose: str, target: str | None = None, *, enforce_cooldown: bool = True) -> str:
    """Create a 6-digit code (previous unused codes for this purpose are invalidated). Raises OtpError if sending too often."""
    ttl, max_attempts = OTP_RULES[purpose]
    if enforce_cooldown:
        wait = otp_send_wait(user_id, purpose)
        if wait:
            raise OtpError(f"Please wait {wait} seconds before requesting another code.", "otp_cooldown", wait, 429)
    code = f"{secrets.randbelow(1_000_000):06d}"
    now = _now()
    with db.tx() as conn:
        conn.execute("UPDATE otp_codes SET used_at = ? WHERE user_id = ? AND purpose = ? AND used_at IS NULL", (_iso(now), user_id, purpose))
        conn.execute("INSERT INTO otp_codes(user_id, purpose, target, code_hash, max_attempts, expires_at, created_at) VALUES (?,?,?,?,?,?,?)",
                     (user_id, purpose, target, _otp_hash(user_id, purpose, target, code), max_attempts,
                      _iso(now + timedelta(minutes=ttl)), _iso(now)))
    return code


def verify_otp(user_id: int, purpose: str, code: str, target: str | None = None) -> dict:
    """Check a code. Returns the OTP row on success; raises OtpError otherwise. Codes are single use."""
    code = re.sub(r"\s", "", code or "")
    row = db.query_one("SELECT * FROM otp_codes WHERE user_id = ? AND purpose = ? AND used_at IS NULL ORDER BY id DESC LIMIT 1",
                       (user_id, purpose))
    if not row:
        raise OtpError("This code is invalid or has expired. Request a new code.", "otp_invalid")
    if _parse(row["expires_at"]) < _now():
        db.execute("UPDATE otp_codes SET used_at = ? WHERE id = ?", (_iso(_now()), row["id"]))
        raise OtpError("This code has expired. Request a new code.", "otp_expired")
    if target is not None and (row["target"] or "").lower() != target.lower():
        raise OtpError("This code is invalid or has expired. Request a new code.", "otp_invalid")
    if not re.fullmatch(r"\d{6}", code) or not hmac.compare_digest(row["code_hash"], _otp_hash(user_id, purpose, row["target"], code)):
        attempts = row["attempts"] + 1
        locked = attempts >= row["max_attempts"]
        db.execute("UPDATE otp_codes SET attempts = ?, used_at = ? WHERE id = ?", (attempts, _iso(_now()) if locked else None, row["id"]))
        if locked:
            raise OtpError("Too many incorrect attempts. This code no longer works; request a new one.", "otp_locked")
        left = row["max_attempts"] - attempts
        raise OtpError(f"Incorrect code. {left} attempt(s) left.", "otp_incorrect")
    with db.tx() as conn:
        if conn.execute("UPDATE otp_codes SET used_at = ? WHERE id = ? AND used_at IS NULL", (_iso(_now()), row["id"])).rowcount != 1:
            raise OtpError("This code is invalid or has expired. Request a new code.", "otp_invalid")
    return row


# ------------------------------------------------------------------ progressive throttling
def _fail_count(key: str, since: datetime) -> tuple[int, datetime | None]:
    """Failures for a key since `since`, counted after the most recent success."""
    last_ok = db.query_one("SELECT MAX(at) at FROM login_attempts WHERE key = ? AND success = 1", (key,))["at"]
    start = max(since, _parse(last_ok)) if last_ok else since
    r = db.query_one("SELECT COUNT(*) n, MAX(at) last FROM login_attempts WHERE key = ? AND success = 0 AND at > ?", (key, _iso(start)))
    return r["n"], _parse(r["last"])


def _cooldown(n: int, free: int, base: int, cap: int, step: int = 1) -> int:
    if n < free:
        return 0
    return min(cap, base * (2 ** ((n - free) // step)))


def login_state(ip: str | None, email: str | None) -> dict:
    """Server-side throttle state for a login attempt (account + IP), with the remaining wait in seconds."""
    now = _now()
    out = {"account_wait": 0, "ip_wait": 0, "account_failures": 0, "ip_failures": 0}
    ak = key_for("acct", email)
    if ak:
        n, last = _fail_count(ak, now - timedelta(minutes=ACCOUNT_DECAY_MIN))
        out["account_failures"] = n
        cd = _cooldown(n, ACCOUNT_FREE_FAILURES, ACCOUNT_BASE_S, ACCOUNT_MAX_S)
        if cd and last:
            out["account_wait"] = max(0, int((last + timedelta(seconds=cd) - now).total_seconds()))
    ik = key_for("lip", ip)
    if ik:
        n, last = _fail_count(ik, now - timedelta(minutes=IP_WINDOW_MIN))
        out["ip_failures"] = n
        cd = _cooldown(n, IP_FREE_FAILURES, IP_BASE_S, IP_MAX_S, step=5)
        if cd and last:
            out["ip_wait"] = max(0, int((last + timedelta(seconds=cd) - now).total_seconds()))
    out["captcha_risk"] = out["account_failures"] >= CAPTCHA_ACCOUNT_FAILURES or out["ip_failures"] >= CAPTCHA_IP_FAILURES
    return out


def record_login(ip: str | None, email: str | None, success: bool) -> None:
    now = db.now_iso()
    for k in (key_for("acct", email), key_for("lip", ip)):
        if k:
            db.execute("INSERT INTO login_attempts(key, success, at) VALUES (?,?,?)", (k, 1 if success else 0, now))


def hit(kind: str, value: str | None, limit: int, window_min: int) -> int:
    """Generic sliding-window limiter for non-login actions. Records the hit and returns seconds to wait (0 = allowed)."""
    k = key_for(kind, value)
    if not k:
        return 0
    now = _now()
    since = now - timedelta(minutes=window_min)
    rows = db.query("SELECT at FROM login_attempts WHERE key = ? AND success = 0 AND at > ? ORDER BY at", (k, _iso(since)))
    if len(rows) >= limit:
        return max(1, int((_parse(rows[0]["at"]) + timedelta(minutes=window_min) - now).total_seconds()))
    db.execute("INSERT INTO login_attempts(key, success, at) VALUES (?,?,?)", (k, 0, _iso(now)))
    return 0


def peek(kind: str, value: str | None, limit: int, window_min: int) -> int:
    """Like hit() but without recording."""
    k = key_for(kind, value)
    if not k:
        return 0
    now = _now()
    rows = db.query("SELECT at FROM login_attempts WHERE key = ? AND success = 0 AND at > ? ORDER BY at", (k, _iso(now - timedelta(minutes=window_min))))
    if len(rows) >= limit:
        return max(1, int((_parse(rows[0]["at"]) + timedelta(minutes=window_min) - now).total_seconds()))
    return 0


def record_hit(kind: str, value: str | None) -> None:
    k = key_for(kind, value)
    if k:
        db.execute("INSERT INTO login_attempts(key, success, at) VALUES (?,?,?)", (k, 0, db.now_iso()))


# ------------------------------------------------------------------ CAPTCHA (Cloudflare Turnstile, free; optional)
def captcha_configured() -> bool:
    return bool(os.getenv("TURNSTILE_SITE_KEY") and os.getenv("TURNSTILE_SECRET_KEY"))


def captcha_site_key() -> str | None:
    return os.getenv("TURNSTILE_SITE_KEY") if captcha_configured() else None


def verify_captcha(token: str | None, ip: str | None) -> bool:
    if not captcha_configured() or not token:
        return False
    try:
        r = httpx.post("https://challenges.cloudflare.com/turnstile/v0/siteverify", timeout=8,
                       data={"secret": os.getenv("TURNSTILE_SECRET_KEY"), "response": token, "remoteip": ip or ""})
        return bool(r.json().get("success"))
    except (httpx.HTTPError, ValueError):
        return False


# ------------------------------------------------------------------ login history & security events
def log_login(user_id: int, request, success: bool, method: str, reason: str | None = None) -> None:
    d = device_info(request.headers.get("user-agent"))
    from .auth import ip_hash
    db.execute("INSERT INTO login_history(user_id, at, success, method, browser, os, country, ip_hash, reason) VALUES (?,?,?,?,?,?,?,?,?)",
               (user_id, db.now_iso(), 1 if success else 0, method, d["browser"], d["os"], country(request), ip_hash(client_ip(request)), reason))


def is_new_device(user_id: int, request) -> bool:
    d = device_info(request.headers.get("user-agent"))
    since = _iso(_now() - timedelta(days=LOGIN_HISTORY_DAYS))
    return not db.query_one("SELECT 1 FROM login_history WHERE user_id = ? AND success = 1 AND browser = ? AND os = ? AND at >= ? LIMIT 1",
                            (user_id, d["browser"], d["os"], since))


def event(user_id: int | None, type_: str, request=None, detail: dict | None = None, alerted: bool = False) -> None:
    d = device_info(request.headers.get("user-agent")) if request is not None else {"browser": None, "os": None}
    from .auth import ip_hash
    db.execute("INSERT INTO security_events(user_id, at, type, detail, browser, os, ip_hash, alerted) VALUES (?,?,?,?,?,?,?,?)",
               (user_id, db.now_iso(), type_, json.dumps(detail or {}), d["browser"], d["os"],
                ip_hash(client_ip(request)) if request is not None else None, 1 if alerted else 0))


ALERT_THROTTLE_MIN = {"new_device_login": 60, "repeated_failed_logins": 60, "suspicious_login": 60}

ALERT_TEXT = {
    "password_changed": ("Your JobPilot password was changed", "The password for your JobPilot account was changed. Other devices were signed out."),
    "password_reset": ("Your JobPilot password was reset", "Your JobPilot password was reset using a one-time code. All devices were signed out."),
    "new_device_login": ("New sign-in to your JobPilot account", "Your account was signed in from a device we haven't seen recently."),
    "email_changed_old": ("Your JobPilot email address was changed", "The sign-in email for your JobPilot account was changed to a new address."),
    "email_changed_new": ("This is now your JobPilot email address", "This address is now the sign-in email for your JobPilot account."),
    "phone_changed": ("Your JobPilot phone number was changed", "The phone number on your JobPilot account was changed."),
    "repeated_failed_logins": ("Repeated failed sign-in attempts on your JobPilot account",
                               "Someone has repeatedly entered a wrong password for your account. Sign-ins are slowed down automatically."),
    "suspicious_login": ("Unusual sign-in to your JobPilot account",
                         "Your account was signed in right after several failed attempts. As a precaution, sensitive actions "
                         "(changing email or phone, exporting data, deleting the account) are paused for 24 hours unless you reset your password."),
    "account_secured": ("Your JobPilot account was secured", "All sessions were signed out and a password reset is required before signing in again."),
    "manual_recovery": ("A JobPilot support recovery was issued", "JobPilot support issued a password-reset link for your account after verifying your identity."),
    "sessions_revoked": ("You signed out of other devices", "All other sessions on your JobPilot account were signed out."),
}


def alert(user: dict, type_: str, request=None, extra: str | None = None, to: str | None = None) -> bool:
    """Record a security event and email the account holder (throttled). Never raises: a delivery problem must not
    undo the security operation that triggered it. Returns True if an email was sent."""
    sent = False
    try:
        from . import emailer
        throttle = ALERT_THROTTLE_MIN.get(type_)
        recent = throttle and db.query_one("SELECT 1 FROM security_events WHERE user_id = ? AND type = ? AND alerted = 1 AND at >= ? LIMIT 1",
                                           (user["id"], type_, _iso(_now() - timedelta(minutes=throttle))))
        if emailer.configured() and not recent:
            subject, body = ALERT_TEXT[type_]
            d = device_info(request.headers.get("user-agent")) if request is not None else None
            when = _now().strftime("%d %b %Y, %H:%M UTC")
            c = country(request) if request is not None else None
            lines = [body, "", f"When: {when}"]
            if d:
                lines.append(f"Device: {d['label']}")
            if c:
                lines.append(f"Approximate location: {c} (country, from network)")
            if extra:
                lines += ["", extra]
            lines += ["", "If this wasn't you: reset your password from the sign-in page (Forgot password) and review "
                          "Account → Signed-in devices. You can also use \"Secure my account\" to sign out everywhere."]
            sent = emailer.send_template(to or user["email"], subject, lines)
        event(user["id"], type_, request, alerted=sent)
        from .. import audit
        audit.notify_user("warning" if type_ in ("suspicious_login", "repeated_failed_logins", "new_device_login") else "info",
                          ALERT_TEXT[type_][0], link="/app/account", user_id=user["id"])
    except Exception:  # noqa: BLE001 - alerts are best-effort by design
        pass
    return sent


# ------------------------------------------------------------------ holds / step-up
def on_hold(user: dict) -> bool:
    return bool(user.get("security_hold_until") and _parse(user["security_hold_until"]) > _now())


def place_hold(user_id: int) -> None:
    db.execute("UPDATE users SET security_hold_until = ? WHERE id = ?", (_iso(_now() + timedelta(hours=HOLD_HOURS)), user_id))


def stepped_up(session: dict | None) -> bool:
    return bool(session and session.get("reauth_at") and _parse(session["reauth_at"]) > _now() - timedelta(minutes=STEP_UP_MINUTES))


# ------------------------------------------------------------------ retention
def cleanup() -> dict:
    now = _now()
    with db.tx() as conn:
        out = {
            "login_history": conn.execute("DELETE FROM login_history WHERE at < ?", (_iso(now - timedelta(days=LOGIN_HISTORY_DAYS)),)).rowcount,
            "security_events": conn.execute("DELETE FROM security_events WHERE at < ?", (_iso(now - timedelta(days=SECURITY_EVENT_DAYS)),)).rowcount,
            "otp_codes": conn.execute("DELETE FROM otp_codes WHERE expires_at < ?", (_iso(now - timedelta(days=1)),)).rowcount,
            "login_attempts": conn.execute("DELETE FROM login_attempts WHERE at < ?", (_iso(now - timedelta(days=2)),)).rowcount,
        }
    return out


def clear_account_failures(email: str | None) -> None:
    """After a verified password change/reset, the account's failed-attempt counter starts fresh."""
    k = key_for("acct", email)
    if k:
        db.execute("DELETE FROM login_attempts WHERE key = ? AND success = 0", (k,))
