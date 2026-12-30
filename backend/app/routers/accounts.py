"""Public endpoints, authentication, account management, subscription & usage views,
support tickets and Career Roadmap."""
from __future__ import annotations

import re

import shutil

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from .. import audit, db
from ..config import settings
from ..context import current_user, uid
from ..files import data_path
from ..services import auth, emailer, entitlements, roadmap, security, sms, tracking

router = APIRouter(tags=["accounts"])
COOKIE = "jp_session"


class SecurityDenied(Exception):
    """Raised by sensitive-action guards; rendered as {detail, code} with HTTP 403 (see main.py)."""
    def __init__(self, message: str, code: str, status: int = 403):
        super().__init__(message)
        self.code, self.status = code, status


def _ip(request: Request) -> str | None:
    return security.client_ip(request)


def _set_cookie(resp: Response, token: str, remember: bool = True) -> None:
    # remember=False -> browser-session cookie (cleared when the browser closes) plus a short server-side idle expiry
    resp.set_cookie(COOKIE, token, max_age=auth.SESSION_REMEMBER_DAYS * 86400 if remember else None, httponly=True,
                    secure=settings.cookie_secure, samesite="lax", path="/")


def _base_url(request: Request) -> str:
    return str(request.base_url).rstrip("/").replace("http://", "https://") if settings.is_production else str(request.base_url).rstrip("/")


# ================================================================ public
@router.api_route("/health", methods=["GET", "HEAD"], include_in_schema=False)
def health_min():
    """Lightweight liveness probe for uptime monitors: no DB query, no internal details.
    Accepts HEAD too, because monitors such as UptimeRobot check with HEAD requests."""
    return {"status": "ok"}


@router.api_route("/api/health", methods=["GET", "HEAD"])
def health():
    """Application + database + backup status (no secrets, no internal paths). This reports current state only:
    it does not guarantee uptime or that data persists across deploys."""
    out = {"status": "ok", "app": "ok"}
    try:
        db.query_one("SELECT 1 AS ok")
        out["database"] = "ok"
    except Exception:
        out["database"] = "error"
        out["status"] = "degraded"
    try:
        from ..services import backups
        st = backups.status()
        last = st.get("last_success") or {}
        out["backup"] = {"configured": bool(st.get("s3_configured") or st.get("remote_configured")),
                         "last_success_at": last.get("finished_at") or last.get("at"),
                         "last_status": (st.get("recent") or [{}])[0].get("status")}
    except Exception:
        out["backup"] = {"configured": False, "last_success_at": None, "last_status": "unknown"}
    return out


@router.get("/api/public/config")
def public_config():
    cfg = entitlements.system()
    return {"registration_open": entitlements.registration_open(), "google_login": auth.google_configured() and entitlements.flag("google_login"),
            "email_enabled": emailer.configured(), "demo_enabled": entitlements.flag("demo"), "maintenance": cfg["maintenance_mode"],
            "maintenance_message": cfg["maintenance_message"] if cfg["maintenance_mode"] else None,
            "support_email": cfg.get("support_email") or None, "trial_days": cfg["trial_days"],
            "trial_plan": (entitlements.get_plan(code=cfg["trial_plan_code"]) or {}).get("name"),
            "payments_enabled": False, "owner_exists": auth.owner_exists(), "sms_enabled": sms.configured(),
            "captcha_enabled": security.captcha_configured(), "password_requirements": [r[1] for r in security.REQUIREMENTS],
            "dial_codes": security.DIAL_CODES}


@router.get("/api/public/plans")
def public_plans():
    out = []
    for p in entitlements.list_plans(public_only=True):
        out.append({k: p[k] for k in ("code", "name", "description", "monthly_price", "annual_price", "annual_enabled", "currency",
                                      "discount_pct", "promo_label", "features", "trial_eligible", "is_free_default", "price_set",
                                      "effective_monthly_price")}
                   | {"limits": {k: p["entitlements"].get(k) for k in entitlements.LIMITS},
                      "feature_flags": {k: p["entitlements"].get(k) for k in entitlements.FEATURES}})
    return {"plans": out, "limit_labels": {k: v["label"] for k, v in entitlements.LIMITS.items()}, "feature_labels": entitlements.FEATURES,
            "payments_enabled": False}


@router.get("/api/public/announcements")
def public_announcements(request: Request):
    now = db.now_iso()
    audiences = ("all", "users") if current_user() else ("all", "public")
    return db.query("SELECT id, title, body, level FROM announcements WHERE active = 1 AND audience IN (?, ?) AND "
                    "(starts_at IS NULL OR starts_at <= ?) AND (ends_at IS NULL OR ends_at >= ?) ORDER BY id DESC LIMIT 3",
                    (*audiences, now, now))


class ContactIn(BaseModel):
    email: str = Field(max_length=200)
    subject: str = Field(min_length=3, max_length=150)
    message: str = Field(min_length=10, max_length=4000)


@router.post("/api/public/contact")
def public_contact(body: ContactIn, request: Request):
    if not entitlements.flag("support"):
        raise HTTPException(409, "Support requests are temporarily unavailable")
    if not auth.EMAIL_RE.match(body.email.strip()):
        raise HTTPException(422, "Enter a valid email address")
    wait = security.hit("contact", _ip(request), 5, 60)  # own counter, not shared with sign-in limits
    if wait:
        return _err(429, f"Too many messages. Please try again in {_wait_text(wait)}.", "rate_limited", retry_after=wait)
    now = db.now_iso()
    tid = db.execute("INSERT INTO support_tickets(email, subject, status, created_at, updated_at) VALUES (?,?,?,?,?)",
                     (body.email.strip().lower(), body.subject.strip(), "open", now, now))
    db.execute("INSERT INTO support_messages(ticket_id, body, created_at) VALUES (?,?,?)", (tid, body.message.strip(), now))
    return {"ok": True, "message": "Thanks — your message reached the JobPilot team."}


# ================================================================ session & auth
def _err(status: int, message: str, code: str, **extra) -> JSONResponse:
    headers = {"Retry-After": str(extra["retry_after"])} if extra.get("retry_after") else None
    return JSONResponse({"detail": message, "code": code, **extra}, status_code=status, headers=headers)


def _wait_text(seconds: int) -> str:
    m, s = divmod(max(1, int(seconds)), 60)
    return f"{m} min {s} s" if m and s else f"{m} min" if m else f"{s} s"


def _otp_error(e: security.OtpError) -> JSONResponse:
    extra = {"retry_after": e.retry_after} if e.retry_after else {}
    return _err(e.status, str(e), e.code, **extra)


def _start_session(response: Response, request: Request, user: dict, remember: bool) -> None:
    # Session fixation protection: never keep a session id the browser already carried; always issue a fresh one.
    auth.revoke_session(request.cookies.get(COOKIE))
    token = auth.create_session(user["id"], request.headers.get("user-agent"), _ip(request), remember=remember)
    _set_cookie(response, token, remember)


@router.get("/api/session")
def session(request: Request):
    u = current_user()
    sess = getattr(request.state, "session", None)
    out = {"authenticated": bool(u), "user": auth.public_user(u), "config": public_config()}
    if u:
        out["is_staff"] = u["role"] in auth.STAFF_ROLES
        out["elevated"] = auth.is_elevated(sess)
        out["usage"] = entitlements.usage_summary()
        out["remember"] = bool((sess or {}).get("remember", 1))
        out["onboarding_done"] = bool(u.get("onboarding_completed_at") or u.get("onboarding_skipped_at"))
    return out


class RegisterIn(BaseModel):
    email: str = Field(max_length=200)
    phone: str | None = Field(default=None, max_length=40)
    password: str = Field(max_length=400)
    confirm_password: str | None = Field(default=None, max_length=400)
    name: str | None = Field(default=None, max_length=120)
    accept_terms: bool = False


@router.post("/api/auth/register")
def register(body: RegisterIn, request: Request, response: Response):
    if not entitlements.registration_open():
        return _err(403, "New registrations are currently closed. Existing users can still sign in.", "registration_closed")
    ip = _ip(request)
    # Separate counters (not shared with login/contact): generous for attempts, stricter for accounts actually created.
    wait = security.peek("regtry", ip, 30, 60)
    if wait:
        return _err(429, f"Too many sign-up attempts from this network. Try again in {_wait_text(wait)}.", "rate_limited", retry_after=wait)
    security.record_hit("regtry", ip)
    name, email = (body.name or "").strip(), body.email.strip().lower()
    errors: dict[str, str] = {}
    if not name:
        errors["name"] = "Enter your full name"
    elif NAME_BAD.search(name):
        errors["name"] = "Use letters, spaces and common punctuation only (no < > { } characters)"
    if not auth.EMAIL_RE.match(email):
        errors["email"] = "Enter a valid email address"
    phone, perr = security.normalize_phone(body.phone)
    if perr:
        errors["phone"] = perr
    problems = security.password_problems(body.password, email, name) if body.password else [security.REQUIREMENTS[0][1]]
    if problems:
        errors["password"] = "; ".join(problems)
    if body.confirm_password is None or body.confirm_password != body.password:
        errors["confirm_password"] = "Passwords don't match"
    if not body.accept_terms:
        errors["terms"] = "Please accept the terms and privacy policy to create an account"
    if errors:
        return JSONResponse({"detail": next(iter(errors.values())), "code": "validation", "errors": errors,
                             "password_problems": problems}, status_code=422)
    if auth.get_user_by_email(email):
        return _err(409, "An account with this email already exists.", "email_exists")
    wait = security.peek("regok", ip, 5, 60)
    if wait:
        return _err(429, f"Too many new accounts from this network. Try again in {_wait_text(wait)}.", "rate_limited", retry_after=wait)
    try:
        user = auth.create_user(email, body.password, name, policy_checked=True)
    except ValueError as e:  # e.g. a concurrent request created the same email first
        if "already exists" in str(e):
            return _err(409, "An account with this email already exists.", "email_exists")
        raise
    db.execute("UPDATE users SET phone = ?, phone_verified = 0, password_changed_at = ? WHERE id = ?", (phone, db.now_iso(), user["id"]))
    security.record_hit("regok", ip)
    _start_session(response, request, user, remember=True)
    security.log_login(user["id"], request, True, "register")
    sent = False
    from ..context import as_user
    with as_user(user):
        tracking.event("registration", feature="auth", meta={"method": "email"})
    if emailer.configured():
        try:
            sent = emailer.send_code(email, "verify_email", security.issue_otp(user["id"], "verify_email"), security.OTP_RULES["verify_email"][0])
        except security.OtpError:
            sent = False
    return {"ok": True, "user": auth.public_user(auth.get_user(user["id"])), "next": "/app/setup", "verification_email_sent": sent}


class LoginIn(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(max_length=400)
    remember: bool = False
    captcha_token: str | None = Field(default=None, max_length=4000)


@router.post("/api/auth/login")
def login(body: LoginIn, request: Request, response: Response):
    ip, email = _ip(request), body.email.strip().lower()
    if not auth.EMAIL_RE.match(email):
        raise HTTPException(422, "Enter a valid email address")
    st = security.login_state(ip, email)
    captcha_ok = False
    if security.captcha_configured() and (st["captcha_risk"] or st["account_wait"]):
        if not body.captcha_token:
            return _err(403, "Please complete the verification check to continue.", "captcha_required", site_key=security.captcha_site_key())
        captcha_ok = security.verify_captcha(body.captcha_token, ip)
        if not captcha_ok:
            return _err(403, "The verification check failed. Please try again.", "captcha_required", site_key=security.captcha_site_key())
    if st["ip_wait"]:
        return _err(429, f"Too many sign-in attempts from this network. Try again in {_wait_text(st['ip_wait'])}.", "rate_limited",
                    retry_after=st["ip_wait"])
    # A solved CAPTCHA lets a real person through an account cooldown caused by someone else guessing (anti lock-out).
    if st["account_wait"] and not captcha_ok:
        return _err(429, f"Too many incorrect attempts for this account. Try again in {_wait_text(st['account_wait'])}, "
                         "or reset your password.", "rate_limited", retry_after=st["account_wait"])
    user = auth.get_user_by_email(email)
    if not user or user["status"] == "deleted" or not auth.verify_password(body.password, user.get("password_hash")):
        security.record_login(ip, email, False)
        if user and user["status"] != "deleted":
            security.log_login(user["id"], request, False, "password", "wrong_password")
            n = st["account_failures"] + 1
            if n >= 10 and n % 5 == 0:
                security.alert(user, "repeated_failed_logins", request)
        after = security.login_state(ip, email)
        wait = max(after["account_wait"], after["ip_wait"])
        extra = {"retry_after": wait} if wait else {}
        msg = "Incorrect email or password" + (f". Too many attempts: try again in {_wait_text(wait)}." if wait else "")
        return _err(401, msg, "invalid_credentials", **extra)
    if user["status"] == "suspended":
        security.log_login(user["id"], request, False, "password", "suspended")
        return _err(403, "This account is suspended. Contact support if you think this is a mistake.", "suspended")
    if user.get("must_reset_password"):
        security.log_login(user["id"], request, False, "password", "reset_required")
        return _err(403, "For your security, this account needs a new password. Use Forgot password to set one.", "password_reset_required")
    suspicious = st["account_failures"] >= security.ACCOUNT_FREE_FAILURES
    security.record_login(ip, email, True)
    if auth.needs_rehash(user["password_hash"]):
        db.execute("UPDATE users SET password_hash = ? WHERE id = ?", (auth.hash_password(body.password), user["id"]))
    new_device = security.is_new_device(user["id"], request)
    had_history = bool(db.query_one("SELECT 1 FROM login_history WHERE user_id = ? AND success = 1 LIMIT 1", (user["id"],)))
    security.log_login(user["id"], request, True, "password")
    _start_session(response, request, user, body.remember)
    if suspicious:
        security.place_hold(user["id"])
        security.alert(auth.get_user(user["id"]), "suspicious_login", request)
    elif new_device and had_history:
        security.alert(user, "new_device_login", request)
    from ..context import as_user
    with as_user(user):
        tracking.event("login", feature="auth", meta={"method": "password"})
    return {"ok": True, "user": auth.public_user(auth.get_user(user["id"])), "is_staff": user["role"] in auth.STAFF_ROLES}


@router.post("/api/auth/logout")
def logout(request: Request, response: Response):
    if current_user():
        tracking.event("logout", feature="auth")
    auth.revoke_session(request.cookies.get(COOKIE))
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


# ---------------------------------------------------------------- email verification (6-digit code)
class TokenIn(BaseModel):
    token: str = Field(max_length=200)


class CodeOnly(BaseModel):
    code: str = Field(max_length=12)


@router.post("/api/auth/verify-email")
def verify_email_link(body: TokenIn):
    """Legacy link-based verification (kept so any link already sent keeps working)."""
    user_id = auth.consume_token(body.token, "verify_email")
    if not user_id:
        raise HTTPException(400, "This verification link is invalid or has expired.")
    db.execute("UPDATE users SET email_verified = 1, updated_at = ? WHERE id = ?", (db.now_iso(), user_id))
    return {"ok": True}


@router.post("/api/auth/verify-email/send")
@router.post("/api/auth/resend-verification")
def send_verification_code(request: Request):
    u = current_user()
    if not u:
        raise HTTPException(401, "Sign in required")
    if u.get("email_verified"):
        return {"ok": True, "already_verified": True}
    if not emailer.configured():
        return _err(409, "Email delivery isn't configured on this server yet, so verification codes can't be sent.", "email_unavailable")
    try:
        code = security.issue_otp(u["id"], "verify_email")
    except security.OtpError as e:
        return _otp_error(e)
    if not emailer.send_code(u["email"], "verify_email", code, security.OTP_RULES["verify_email"][0]):
        return _err(502, "The verification email couldn't be sent. Please try again in a minute.", "email_failed")
    return {"ok": True, "to": security.mask_email(u["email"]), "expires_minutes": security.OTP_RULES["verify_email"][0],
            "resend_after": security.OTP_RESEND_COOLDOWN_S}


@router.post("/api/auth/verify-email/confirm")
def confirm_verification_code(body: CodeOnly, request: Request):
    u = current_user()
    if not u:
        raise HTTPException(401, "Sign in required")
    if u.get("email_verified"):
        return {"ok": True, "already_verified": True}
    try:
        security.verify_otp(u["id"], "verify_email", body.code)
    except security.OtpError as e:
        return _otp_error(e)
    db.execute("UPDATE users SET email_verified = 1, updated_at = ? WHERE id = ?", (db.now_iso(), u["id"]))
    security.event(u["id"], "email_verified", request)
    return {"ok": True}


# ---------------------------------------------------------------- password recovery (email code)
class ForgotIn(BaseModel):
    email: str = Field(max_length=200)


GENERIC_FORGOT = "If an account exists for that email, we've sent a 6-digit code. It expires in 10 minutes."


@router.post("/api/auth/forgot-password")
def forgot(body: ForgotIn, request: Request):
    ip, email = _ip(request), body.email.strip().lower()
    if not auth.EMAIL_RE.match(email):
        raise HTTPException(422, "Enter a valid email address")
    wait = security.hit("fpip", ip, 20, 60)
    if wait:
        return _err(429, f"Too many reset requests from this network. Try again in {_wait_text(wait)}.", "rate_limited", retry_after=wait)
    if not emailer.configured():
        return {"ok": False, "email_enabled": False,
                "message": "Password reset by email isn't available yet. Contact support and we'll verify your identity and help you reset it."}
    # Cooldowns are keyed by the submitted address, whether or not an account exists, so responses don't reveal accounts.
    wait = security.peek("fpem_cd", email, 1, 1) or security.peek("fpem", email, security.OTP_MAX_SENDS_PER_HOUR, 60)
    if wait:
        return _err(429, f"Please wait {_wait_text(wait)} before requesting another code.", "otp_cooldown", retry_after=wait)
    security.record_hit("fpem_cd", email)
    security.record_hit("fpem", email)
    user = auth.get_user_by_email(email)
    if user and user["status"] == "active":
        code = security.issue_otp(user["id"], "reset_password", enforce_cooldown=False)
        emailer.send_code(user["email"], "reset_password", code, security.OTP_RULES["reset_password"][0])
    return {"ok": True, "email_enabled": True, "message": GENERIC_FORGOT, "resend_after": security.OTP_RESEND_COOLDOWN_S}


class ForgotVerifyIn(BaseModel):
    email: str = Field(max_length=200)
    code: str = Field(max_length=12)


@router.post("/api/auth/forgot-password/verify")
def forgot_verify(body: ForgotVerifyIn, request: Request):
    ip, email = _ip(request), body.email.strip().lower()
    wait = security.hit("fpv", ip, 30, 15)
    if wait:
        return _err(429, f"Too many attempts. Try again in {_wait_text(wait)}.", "rate_limited", retry_after=wait)
    generic = "That code isn't correct or has expired. Check the latest email or request a new code."
    user = auth.get_user_by_email(email) if auth.EMAIL_RE.match(email) else None
    if not user or user["status"] != "active":
        return _err(400, generic, "otp_invalid")
    try:
        security.verify_otp(user["id"], "reset_password", body.code)
    except security.OtpError as e:
        if e.code == "otp_locked":
            return _err(400, "Too many incorrect attempts. Request a new code.", "otp_locked")
        return _err(400, generic, "otp_invalid")
    return {"ok": True, "reset_token": auth.issue_token(user["id"], "reset_password_otp", 15)}


class ResetIn(BaseModel):
    token: str = Field(max_length=200)
    password: str = Field(max_length=400)
    confirm_password: str | None = Field(default=None, max_length=400)


@router.post("/api/auth/reset-password")
def reset_password(body: ResetIn, request: Request):
    if body.confirm_password is not None and body.confirm_password != body.password:
        return _err(422, "Passwords don't match", "validation")
    probs = security.password_problems(body.password)
    if probs:
        return JSONResponse({"detail": "; ".join(probs), "code": "validation", "password_problems": probs}, status_code=422)
    via_email = True
    user_id = auth.consume_token(body.token, "reset_password_otp")
    if not user_id:
        via_email = False
        user_id = auth.consume_token(body.token, "reset_password")  # support-issued recovery link
    if not user_id:
        return _err(400, "This reset session is invalid or has expired. Start again from Forgot password.", "token_invalid")
    u = auth.get_user(user_id)
    db.execute("UPDATE users SET password_hash = ?, password_changed_at = ?, must_reset_password = 0, security_hold_until = NULL, "
               "email_verified = CASE WHEN ? THEN 1 ELSE email_verified END, updated_at = ? WHERE id = ?",
               (auth.hash_password(body.password), db.now_iso(), 1 if via_email else 0, db.now_iso(), user_id))
    auth.revoke_user_sessions(user_id)  # every device, including this browser: the user signs in again manually
    security.clear_account_failures(u["email"])
    tracking.event("password_reset", feature="auth", user_id=user_id)
    security.alert(auth.get_user(user_id), "password_reset", request)
    return {"ok": True, "next": "/login?reset=1"}


# ---------------------------------------------------------------- Google OAuth
@router.get("/api/auth/google/start")
def google_start(request: Request, intent: str = "login"):
    if not (auth.google_configured() and entitlements.flag("google_login")):
        raise HTTPException(404, "Google sign-in is not configured")
    if intent == "reauth" and not current_user():
        return RedirectResponse("/login")
    import secrets
    state = secrets.token_urlsafe(24)
    resp = RedirectResponse(auth.google_auth_url(state, auth.google_redirect_uri(_base_url(request))))
    mode = "reauth" if intent == "reauth" else "login"
    resp.set_cookie("jp_oauth_state", f"{state}.{mode}", max_age=600, httponly=True,
                    secure=settings.cookie_secure, samesite="lax", path="/api/auth/google")
    return resp


@router.get("/api/auth/google/callback")
def google_callback(request: Request, code: str = "", state: str = ""):
    if not auth.google_configured():
        raise HTTPException(404, "Google sign-in is not configured")
    import hmac as _hmac
    ip = _ip(request)
    if security.hit("gcb", ip, 30, 15):
        return RedirectResponse("/login?error=rate_limited")
    expected, _, intent = (request.cookies.get("jp_oauth_state") or "").partition(".")
    if not code or not state or not expected or not _hmac.compare_digest(state, expected):
        return RedirectResponse("/login?error=oauth_state")
    try:
        ident = auth.google_exchange(code, auth.google_redirect_uri(_base_url(request)))
    except Exception:
        return RedirectResponse("/login?error=oauth_failed")
    if not ident["email_verified"]:
        return RedirectResponse("/login?error=email_unverified")
    if intent == "reauth":
        me, sess = current_user(), getattr(request.state, "session", None)
        if not me or not sess or me.get("google_sub") != ident["sub"]:
            return RedirectResponse("/app/account?reauth=failed")
        if emailer.configured():  # Google stands in for the password; the email code is still required
            try:
                emailer.send_code(me["email"], "step_up", security.issue_otp(me["id"], "step_up"), security.OTP_RULES["step_up"][0])
            except security.OtpError:
                pass
            resp = RedirectResponse("/app/account?stepup=otp")
        else:
            auth.mark_reauth(sess["id"])
            resp = RedirectResponse("/app/account?reauth=ok")
        resp.delete_cookie("jp_oauth_state", path="/api/auth/google")
        return resp
    # Link only by Google's stable subject id, or by an email Google reports as verified (checked above).
    user = db.query_one("SELECT * FROM users WHERE google_sub = ?", (ident["sub"],)) or auth.get_user_by_email(ident["email"])
    is_new = not user
    if user:
        if user["status"] != "active":
            return RedirectResponse("/login?error=suspended")
        if not user.get("google_sub"):
            db.execute("UPDATE users SET google_sub = ?, email_verified = 1 WHERE id = ?", (ident["sub"], user["id"]))
    else:
        if not entitlements.registration_open():
            return RedirectResponse("/login?error=registration_closed")
        user = auth.create_user(ident["email"], None, ident["name"], google_sub=ident["sub"], email_verified=True)
        from ..context import as_user
        with as_user(user):
            tracking.event("registration", feature="auth", meta={"method": "google"})
    new_device = not is_new and security.is_new_device(user["id"], request)
    security.log_login(user["id"], request, True, "google")
    resp = RedirectResponse("/app/setup" if is_new or not user.get("profile_completed_at") else "/app")
    _start_session(resp, request, user, remember=True)
    if new_device:
        security.alert(user, "new_device_login", request)
    resp.delete_cookie("jp_oauth_state", path="/api/auth/google")
    return resp


# ---------------------------------------------------------------- owner bootstrap (one time)
class BootstrapIn(BaseModel):
    setup_secret: str = Field(max_length=300)
    email: str = Field(max_length=200)
    password: str = Field(max_length=200)
    name: str | None = Field(default=None, max_length=120)


@router.post("/api/auth/bootstrap-owner")
def bootstrap_owner(body: BootstrapIn, request: Request, response: Response):
    if auth.owner_exists():
        raise HTTPException(409, "The owner account already exists.")
    ip = _ip(request)
    if auth.too_many_attempts(ip, None, limit_ip=5, window_min=60):
        raise HTTPException(429, "Too many attempts. Please try again later.")
    if not auth.check_bootstrap(body.setup_secret, ip):
        auth.record_attempt(ip, None, False)
        raise HTTPException(401, "The setup secret is incorrect.")
    existing = auth.get_user_by_email(body.email)
    if existing:
        if not auth.verify_password(body.password, existing.get("password_hash")):
            raise HTTPException(409, "An account with this email exists; enter its password to promote it to owner.")
        db.execute("UPDATE users SET role = 'owner', updated_at = ? WHERE id = ?", (db.now_iso(), existing["id"]))
        owner = auth.get_user(existing["id"])
    else:
        owner = auth.create_user(body.email, body.password, body.name, role="owner")
    claimed = auth.claim_legacy_data(owner["id"])
    token = auth.create_session(owner["id"], request.headers.get("user-agent"), ip)
    _set_cookie(response, token)
    from ..context import as_user
    with as_user(owner):
        tracking.admin_action("owner_bootstrap", target_user_id=owner["id"], details={"claimed_rows": claimed}, ip_hash=auth.ip_hash(ip))
    return {"ok": True, "user": auth.public_user(owner), "claimed": claimed, "next": "Set up two-factor authentication to open the admin panel."}


# ---------------------------------------------------------------- admin second factor (TOTP)
def _require_staff() -> dict:
    u = current_user()
    if not u or u["role"] not in auth.STAFF_ROLES:
        raise HTTPException(403, "Not permitted")
    return u


@router.post("/api/auth/2fa/setup")
def twofa_setup():
    u = _require_staff()
    if u["totp_enabled"]:
        raise HTTPException(409, "Two-factor authentication is already enabled")
    secret = auth.new_totp_secret()
    db.execute("UPDATE users SET totp_secret = ?, updated_at = ? WHERE id = ?", (secret, db.now_iso(), u["id"]))
    return {"secret": secret, "otpauth_uri": auth.totp_uri(secret, u["email"]),
            "instructions": "Add this key to an authenticator app (Google Authenticator, Microsoft Authenticator, 1Password…), then enter the 6-digit code."}


class CodeIn(BaseModel):
    code: str = Field(max_length=10)


@router.post("/api/auth/2fa/enable")
def twofa_enable(body: CodeIn, request: Request):
    u = _require_staff()
    fresh = auth.get_user(u["id"])
    if not auth.verify_totp(fresh["totp_secret"], body.code):
        raise HTTPException(401, "That code is not valid. Check the time on your phone and try again.")
    db.execute("UPDATE users SET totp_enabled = 1, updated_at = ? WHERE id = ?", (db.now_iso(), u["id"]))
    auth.elevate(request.state.session["id"])
    tracking.admin_action("2fa_enabled", target_user_id=u["id"], ip_hash=auth.ip_hash(_ip(request)))
    return {"ok": True}


@router.post("/api/auth/2fa/verify")
def twofa_verify(body: CodeIn, request: Request):
    u = _require_staff()
    ip = _ip(request)
    if auth.too_many_attempts(ip, u["email"] + "#2fa", limit_email=6):
        raise HTTPException(429, "Too many attempts. Wait 15 minutes.")
    fresh = auth.get_user(u["id"])
    if not fresh["totp_enabled"] or not auth.verify_totp(fresh["totp_secret"], body.code):
        auth.record_attempt(ip, u["email"] + "#2fa", False)
        raise HTTPException(401, "Invalid code")
    auth.record_attempt(ip, u["email"] + "#2fa", True)
    auth.elevate(request.state.session["id"])
    tracking.admin_action("admin_session_verified", target_user_id=u["id"], ip_hash=auth.ip_hash(ip))
    return {"ok": True}


# ================================================================ account
class AccountPatch(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    analytics_opt_out: bool | None = None


@router.get("/api/account")
def account(request: Request):
    u = auth.get_user(uid())
    return {"user": auth.public_user(u), "usage": entitlements.usage_summary(), "email_enabled": emailer.configured(),
            "sms_enabled": sms.configured(), "on_hold": security.on_hold(u), "hold_until": u.get("security_hold_until"),
            "step_up_active": security.stepped_up(request.state.session), "google_configured": auth.google_configured(),
            "password_requirements": [r[1] for r in security.REQUIREMENTS]}


NAME_BAD = re.compile(r"[<>{}\[\]\\|`$^=~]|https?://|www\.", re.I)   # names are shown everywhere; keep them plain text


@router.patch("/api/account")
def patch_account(body: AccountPatch):
    fields = {}
    if body.name is not None:
        if not body.name.strip():
            raise HTTPException(422, "Enter your full name")
        if NAME_BAD.search(body.name):
            raise HTTPException(422, "Use letters, spaces and common punctuation only (no < > { } characters)")
        fields["name"] = body.name.strip()
    if body.analytics_opt_out is not None:
        fields["analytics_opt_out"] = 1 if body.analytics_opt_out else 0
    if fields:
        fields["updated_at"] = db.now_iso()
        db.execute(f"UPDATE users SET {', '.join(k + ' = ?' for k in fields)} WHERE id = ?", (*fields.values(), uid()))
    return {"user": auth.public_user(auth.get_user(uid()))}


# ---------------------------------------------------------------- step-up verification for sensitive actions
def require_step_up(request: Request, *, allow_on_hold: bool = False) -> dict:
    """Sensitive actions need a recent password (or Google) re-check plus an email code. Returns the user or raises."""
    u = auth.get_user(uid())
    if not allow_on_hold and security.on_hold(u):
        raise SecurityDenied("Sensitive actions are paused for 24 hours after an unusual sign-in. Reset your password "
                             "(Forgot password) to lift this immediately.", "security_hold")
    if not security.stepped_up(request.state.session):
        raise SecurityDenied("Please confirm it's you first.", "step_up_required")
    return u


class StepUpIn(BaseModel):
    password: str | None = Field(default=None, max_length=400)


@router.post("/api/account/step-up/start")
def step_up_start(body: StepUpIn, request: Request):
    u = auth.get_user(uid())
    if not u["password_hash"]:
        return _err(409, "Confirm it's you with Google.", "google_reauth", url="/api/auth/google/start?intent=reauth")
    wait = security.peek("stepup", str(u["id"]), 5, 15)
    if wait:
        return _err(429, f"Too many incorrect passwords. Try again in {_wait_text(wait)}.", "rate_limited", retry_after=wait)
    if not auth.verify_password(body.password or "", u["password_hash"]):
        security.record_hit("stepup", str(u["id"]))
        return _err(401, "Your password is incorrect", "invalid_password")
    if not emailer.configured():
        auth.mark_reauth(request.state.session["id"])
        return {"ok": True, "otp_required": False, "verified": True, "minutes": security.STEP_UP_MINUTES,
                "note": "Email isn't configured on this server yet, so only your password could be checked."}
    try:
        code = security.issue_otp(u["id"], "step_up")
    except security.OtpError as e:
        return _otp_error(e)
    if not emailer.send_code(u["email"], "step_up", code, security.OTP_RULES["step_up"][0]):
        return _err(502, "We couldn't send the code. Please try again in a minute.", "email_failed")
    return {"ok": True, "otp_required": True, "to": security.mask_email(u["email"]), "expires_minutes": security.OTP_RULES["step_up"][0],
            "resend_after": security.OTP_RESEND_COOLDOWN_S}


@router.post("/api/account/step-up/verify")
def step_up_verify(body: CodeOnly, request: Request):
    try:
        security.verify_otp(uid(), "step_up", body.code)
    except security.OtpError as e:
        return _otp_error(e)
    auth.mark_reauth(request.state.session["id"])
    security.event(uid(), "step_up_verified", request)
    return {"ok": True, "verified": True, "minutes": security.STEP_UP_MINUTES}


# ---------------------------------------------------------------- password
class PasswordChange(BaseModel):
    current_password: str | None = Field(default=None, max_length=400)
    new_password: str = Field(max_length=400)
    confirm_password: str | None = Field(default=None, max_length=400)


@router.post("/api/account/password")
def change_password(body: PasswordChange, request: Request):
    u = auth.get_user(uid())
    if u.get("provisioned"):
        return _err(409, "This login is managed in the server settings (Render environment). Change its password there.", "managed_account")
    if u["password_hash"]:
        wait = security.peek("pwchange", str(u["id"]), 5, 15)
        if wait:
            return _err(429, f"Too many incorrect passwords. Try again in {_wait_text(wait)}.", "rate_limited", retry_after=wait)
        if not auth.verify_password(body.current_password or "", u["password_hash"]):
            security.record_hit("pwchange", str(u["id"]))
            return _err(401, "Your current password is incorrect", "invalid_password")
    elif not security.stepped_up(request.state.session):
        return _err(403, "Confirm it's you with Google first, then set your password.", "reauth_required")
    if body.confirm_password is not None and body.confirm_password != body.new_password:
        return _err(422, "Passwords don't match", "validation")
    probs = security.password_problems(body.new_password, u["email"], u.get("name") or "")
    if probs:
        return JSONResponse({"detail": "; ".join(probs), "code": "validation", "password_problems": probs}, status_code=422)
    if u["password_hash"] and auth.verify_password(body.new_password, u["password_hash"]):
        return _err(422, "Choose a password different from your current one", "validation")
    db.execute("UPDATE users SET password_hash = ?, password_changed_at = ?, updated_at = ? WHERE id = ?",
               (auth.hash_password(body.new_password), db.now_iso(), db.now_iso(), u["id"]))
    revoked = auth.revoke_user_sessions(u["id"], except_sid=request.state.session["id"])
    security.clear_account_failures(u["email"])
    security.alert(u, "password_changed", request)
    return {"ok": True, "revoked": revoked}


# ---------------------------------------------------------------- email change (password + code to old email, then code to new email)
class EmailChangeIn(BaseModel):
    new_email: str = Field(max_length=200)


@router.post("/api/account/email/start")
def email_change_start(body: EmailChangeIn, request: Request):
    u = require_step_up(request)
    if u.get("provisioned"):
        return _err(409, "This login is managed in the server settings (Render environment). Change its email there.", "managed_account")
    if not emailer.configured():
        return _err(409, "Changing your email needs email delivery, which isn't configured on this server yet.", "email_unavailable")
    new = body.new_email.strip().lower()
    if not auth.EMAIL_RE.match(new):
        return _err(422, "Enter a valid email address", "validation")
    if new == u["email"].lower():
        return _err(422, "That's already your email address", "validation")
    if auth.get_user_by_email(new):
        return _err(409, "This email address can't be used. Choose a different one.", "email_unavailable_for_use")
    try:
        code = security.issue_otp(u["id"], "email_change_new", target=new)
    except security.OtpError as e:
        return _otp_error(e)
    if not emailer.send_code(new, "email_change_new", code, security.OTP_RULES["email_change_new"][0]):
        return _err(502, "We couldn't send the code to the new address. Check it and try again.", "email_failed")
    return {"ok": True, "to": security.mask_email(new), "expires_minutes": security.OTP_RULES["email_change_new"][0],
            "resend_after": security.OTP_RESEND_COOLDOWN_S}


@router.post("/api/account/email/confirm")
def email_change_confirm(body: CodeOnly, request: Request, response: Response):
    u = require_step_up(request)
    try:
        row = security.verify_otp(u["id"], "email_change_new", body.code)
    except security.OtpError as e:
        return _otp_error(e)
    new, old = row["target"], u["email"]
    if auth.get_user_by_email(new):
        return _err(409, "This email address can't be used. Choose a different one.", "email_unavailable_for_use")
    db.execute("UPDATE users SET email = ?, email_verified = 1, updated_at = ? WHERE id = ?", (new, db.now_iso(), u["id"]))
    auth.revoke_user_sessions(u["id"])  # all sessions, including this one: sign in again with the new address
    response.delete_cookie(COOKIE, path="/")
    fresh = auth.get_user(u["id"])
    security.alert(fresh, "email_changed_old", request, to=old, extra=f"New address: {security.mask_email(new)}")
    security.alert(fresh, "email_changed_new", request, to=new)
    return {"ok": True, "relogin": True, "next": "/login?email_changed=1"}


# ---------------------------------------------------------------- phone
class PhoneIn(BaseModel):
    phone: str = Field(max_length=40)


@router.put("/api/account/phone")
def change_phone(body: PhoneIn, request: Request):
    u = require_step_up(request)
    phone, err = security.normalize_phone(body.phone)
    if err:
        return _err(422, err, "validation")
    if phone == u.get("phone"):
        return _err(422, "That's already your phone number", "validation")
    if sms.configured():
        try:
            code = security.issue_otp(u["id"], "verify_phone", target=phone)
        except security.OtpError as e:
            return _otp_error(e)
        if not sms.send(phone, f"Your JobPilot code is {code}. It expires in 5 minutes."):
            return _err(502, "We couldn't send the SMS. Check the number and try again.", "sms_failed")
        return {"ok": True, "otp_sent": True, "to": security.mask_phone(phone)}
    # No free SMS provider: save as unverified. Unverified numbers are never used for recovery or second factors.
    db.execute("UPDATE users SET phone = ?, phone_verified = 0, updated_at = ? WHERE id = ?", (phone, db.now_iso(), u["id"]))
    security.alert(u, "phone_changed", request, extra=f"New number: {security.mask_phone(phone)} (not verified)")
    return {"ok": True, "otp_sent": False, "saved": True, "verified": False}


@router.post("/api/account/phone/send-code")
def phone_send_code(request: Request):
    u = auth.get_user(uid())
    if not sms.configured():
        return _err(409, "Phone verification by SMS isn't available yet. Your number is saved but unverified; that's fine for now.",
                    "sms_unavailable")
    if not u.get("phone"):
        return _err(422, "Add a phone number first", "validation")
    try:
        code = security.issue_otp(u["id"], "verify_phone", target=u["phone"])
    except security.OtpError as e:
        return _otp_error(e)
    if not sms.send(u["phone"], f"Your JobPilot code is {code}. It expires in 5 minutes."):
        return _err(502, "We couldn't send the SMS. Please try again later.", "sms_failed")
    return {"ok": True, "to": security.mask_phone(u["phone"])}


@router.post("/api/account/phone/verify")
def phone_verify(body: CodeOnly, request: Request):
    u = auth.get_user(uid())
    try:
        row = security.verify_otp(u["id"], "verify_phone", body.code)
    except security.OtpError as e:
        return _otp_error(e)
    changed = row["target"] != u.get("phone")
    if changed and not security.stepped_up(request.state.session):
        return _err(403, "Please confirm it's you first.", "step_up_required")
    db.execute("UPDATE users SET phone = ?, phone_verified = 1, updated_at = ? WHERE id = ?", (row["target"], db.now_iso(), u["id"]))
    if changed:
        security.alert(u, "phone_changed", request, extra=f"New number: {security.mask_phone(row['target'])} (verified)")
    else:
        security.event(u["id"], "phone_verified", request)
    return {"ok": True, "verified": True}


USER_TABLES = ["outreach_drafts", "contacts", "applications", "resumes", "jobs", "profile_versions", "uploads", "companies",
               "notifications", "tasks", "discovery_runs", "ai_usage", "audit_events", "user_settings", "skill_progress",
               "roadmap_snapshots", "usage_counters", "user_overrides", "trials", "sessions", "auth_tokens",
               "otp_codes", "login_history", "security_events"]


def delete_user_data(user_id: int, keep_account_row: bool = False) -> None:
    """Remove a user's personal data. Payment records are retained (user reference nulled) for accounting."""
    with db.tx() as conn:
        conn.execute("DELETE FROM application_history WHERE application_id IN (SELECT id FROM applications WHERE user_id = ?)", (user_id,))
        for t in USER_TABLES:
            conn.execute(f"DELETE FROM {t} WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM activity_events WHERE user_id = ?", (user_id,))
        conn.execute("UPDATE payments SET user_id = NULL WHERE user_id = ?", (user_id,))
        conn.execute("UPDATE support_tickets SET user_id = NULL, email = NULL WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM subscriptions WHERE user_id = ?", (user_id,))
        if keep_account_row:
            conn.execute("UPDATE users SET status = 'deleted', email = ?, name = NULL, password_hash = NULL, google_sub = NULL, "
                         "totp_secret = NULL, phone = NULL, deleted_at = ? WHERE id = ?", (f"deleted-{user_id}@deleted.invalid", db.now_iso(), user_id))
        else:
            conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
    from ..services.backups import _force_rmtree
    _force_rmtree(data_path("users", str(user_id)))


# ---------------------------------------------------------------- sessions, login history, export, compromise
@router.get("/api/account/sessions")
def my_sessions(request: Request):
    sess = request.state.session
    return {"sessions": auth.list_user_sessions(uid(), sess["id"]), "current": auth.session_ref(sess["id"])}


@router.delete("/api/account/sessions/{ref}")
def revoke_my_session(ref: str, request: Request):
    if ref == auth.session_ref(request.state.session["id"]):
        raise HTTPException(409, "Use Sign out to end the session you're using now.")
    if not auth.revoke_session_ref(uid(), ref):
        raise HTTPException(404, "Session not found")
    tracking.event("session_revoked", feature="auth")
    security.event(uid(), "session_revoked", request)
    return {"ok": True}


@router.post("/api/account/sessions/revoke-others")
def revoke_other_sessions(request: Request):
    u = require_step_up(request, allow_on_hold=True)  # protective, so still allowed during a security hold
    n = auth.revoke_user_sessions(u["id"], except_sid=request.state.session["id"])
    tracking.event("session_revoked", feature="auth", meta={"count": n})
    security.alert(u, "sessions_revoked", request)
    return {"ok": True, "revoked": n}


@router.get("/api/account/login-history")
def login_history():
    from datetime import datetime, timedelta, timezone
    since = (datetime.now(timezone.utc) - timedelta(days=security.LOGIN_HISTORY_DAYS)).replace(microsecond=0).isoformat()
    rows = db.query("SELECT at, success, method, browser, os, country, reason FROM login_history WHERE user_id = ? AND at >= ? "
                    "ORDER BY id DESC LIMIT 300", (uid(), since))
    return {"retention_days": security.LOGIN_HISTORY_DAYS, "entries": rows}


@router.get("/api/account/security-export")
def security_export(request: Request):
    u = require_step_up(request)
    data = {
        "generated_at": db.now_iso(),
        "note": "Security data for your JobPilot account. Passwords, password hashes, one-time codes and session tokens are never included.",
        "account": {k: u.get(k) for k in ("id", "email", "name", "phone", "phone_verified", "email_verified", "role", "status", "created_at",
                                          "last_login_at", "password_changed_at", "security_hold_until")}
                   | {"has_password": bool(u.get("password_hash")), "google_linked": bool(u.get("google_sub"))},
        "active_sessions": [{k: v for k, v in s.items()} for s in auth.list_user_sessions(u["id"], request.state.session["id"])],
        "login_history": db.query("SELECT at, success, method, browser, os, country, reason FROM login_history WHERE user_id = ? "
                                  "ORDER BY id DESC", (u["id"],)),
        "security_events": db.query("SELECT at, type, detail, browser, os, alerted FROM security_events WHERE user_id = ? ORDER BY id DESC",
                                    (u["id"],)),
    }
    data["security_alerts"] = [e for e in data["security_events"] if e["alerted"]]
    security.event(u["id"], "security_export", request)
    import json as _json
    return Response(_json.dumps(data, indent=2), media_type="application/json",
                    headers={"Content-Disposition": 'attachment; filename="jobpilot-security-export.json"', "Cache-Control": "no-store"})


@router.post("/api/account/secure")
def secure_account(request: Request, response: Response):
    """"This wasn't me": sign out everywhere and (for password accounts) require a password reset before the next sign-in.
    Resumes, profile, jobs and applications are untouched."""
    u = auth.get_user(uid())
    db.execute("UPDATE users SET must_reset_password = ?, updated_at = ? WHERE id = ?", (1 if u["password_hash"] else 0, db.now_iso(), u["id"]))
    auth.revoke_user_sessions(u["id"])
    response.delete_cookie(COOKIE, path="/")
    security.alert(u, "account_secured", request)
    return {"ok": True, "next": "/forgot-password" if u["password_hash"] else "/login"}


class DeleteAccountIn(BaseModel):
    confirm: str
    password: str | None = Field(default=None, max_length=400)  # accepted for backwards compatibility; step-up is what's checked


@router.post("/api/account/delete")
def delete_account(body: DeleteAccountIn, request: Request, response: Response):
    if body.confirm != "DELETE MY ACCOUNT":
        raise HTTPException(422, "Type DELETE MY ACCOUNT exactly to confirm")
    u = require_step_up(request)
    if u["role"] == "owner":
        raise HTTPException(409, "The owner account can't be deleted from here. Transfer ownership first.")
    tracking.event("account_deleted", feature="privacy", user_id=None)
    delete_user_data(u["id"])
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


# ---------------------------------------------------------------- subscription & usage
@router.get("/api/subscription")
def subscription():
    u = auth.get_user(uid())
    eff = entitlements.effective(u)
    cfg = entitlements.system()
    sub = eff["subscription"]
    return {"current": {"plan": eff["plan"], "source": eff["source"], "subscription": sub}, "trial": eff["trial"],
            "trial_config": {"days": cfg["trial_days"], "plan": (entitlements.get_plan(code=cfg["trial_plan_code"]) or {}).get("name"),
                             "starts": "when you complete profile setup"},
            "plans": public_plans()["plans"], "usage": entitlements.usage_summary(u), "payments_enabled": False,
            "after_trial": "When the trial ends you move to the Free plan automatically. Nothing is charged and your data is kept.",
            "billing_history": db.query("SELECT id, kind, status, amount, currency, method, is_manual, created_at FROM payments "
                                        "WHERE user_id = ? ORDER BY id DESC", (u["id"],))}


class CheckoutIn(BaseModel):
    plan_code: str
    period: str = "monthly"
    coupon: str | None = None


@router.post("/api/subscription/quote")
def quote(body: CheckoutIn):
    p = entitlements.get_plan(code=body.plan_code)
    if not p or not p["available"]:
        raise HTTPException(404, "Plan not found")
    if not p["price_set"] and not p["is_free_default"]:
        raise HTTPException(409, "Pricing for this plan hasn't been announced yet.")
    price = (p["annual_price"] if body.period == "annual" and p["annual_enabled"] else p["monthly_price"]) or 0
    price = price * (1 - (p["discount_pct"] or 0) / 100)
    coupon = None
    if body.coupon:
        c = entitlements.validate_coupon(body.coupon, p["code"])
        price = price * (1 - c["discount_pct"] / 100)
        coupon = {"code": c["code"], "discount_pct": c["discount_pct"]}
    return {"plan": p["name"], "period": body.period, "amount": round(price, 2), "currency": p["currency"], "coupon": coupon,
            "payments_enabled": False,
            "message": "Online payments aren't enabled yet. No charge has been made. Contact support if you'd like to upgrade."}


# ---------------------------------------------------------------- support
class TicketIn(BaseModel):
    subject: str = Field(min_length=3, max_length=150)
    message: str = Field(min_length=5, max_length=4000)


class MessageIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


@router.get("/api/support/tickets")
def my_tickets():
    return db.query("SELECT * FROM support_tickets WHERE user_id = ? ORDER BY updated_at DESC", (uid(),))


@router.post("/api/support/tickets")
def new_ticket(body: TicketIn):
    if not entitlements.flag("support"):
        raise HTTPException(409, "Support is temporarily unavailable")
    now = db.now_iso()
    u = current_user()
    tid = db.execute("INSERT INTO support_tickets(user_id, email, subject, status, created_at, updated_at) VALUES (?,?,?,?,?,?)",
                     (u["id"], u["email"], body.subject.strip(), "open", now, now))
    db.execute("INSERT INTO support_messages(ticket_id, author_id, body, created_at) VALUES (?,?,?,?)", (tid, u["id"], body.message.strip(), now))
    tracking.event("support_ticket", feature="support")
    return ticket(tid)


@router.get("/api/support/tickets/{tid}")
def ticket(tid: int):
    t = db.query_one("SELECT * FROM support_tickets WHERE id = ? AND user_id = ?", (tid, uid()))
    if not t:
        raise HTTPException(404, "Ticket not found")
    t["messages"] = db.query("SELECT id, from_staff, body, created_at FROM support_messages WHERE ticket_id = ? ORDER BY id", (tid,))
    return t


@router.post("/api/support/tickets/{tid}/messages")
def reply(tid: int, body: MessageIn):
    t = ticket(tid)
    if t["status"] == "closed":
        raise HTTPException(409, "This ticket is closed; open a new one")
    now = db.now_iso()
    db.execute("INSERT INTO support_messages(ticket_id, author_id, body, created_at) VALUES (?,?,?,?)", (tid, uid(), body.message.strip(), now))
    db.execute("UPDATE support_tickets SET status = 'open', updated_at = ? WHERE id = ?", (now, tid))
    return ticket(tid)


# ---------------------------------------------------------------- Career Roadmap
@router.get("/api/roadmap")
def get_roadmap(role: str = ""):
    entitlements.require_feature("career_roadmap")
    unlocks = bool(entitlements.effective()["entitlements"].get("roadmap_unlock_estimates"))
    data = roadmap.build(role or None, include_unlocks=unlocks)
    if not unlocks:
        data["unlock"]["locked_reason"] = "Job-unlock estimates aren't included in your plan."
    tracking.event("roadmap_viewed", feature="career_roadmap")
    return data


class SkillStatus(BaseModel):
    skill: str = Field(min_length=1, max_length=60)
    status: str


@router.put("/api/roadmap/skills")
def set_skill(body: SkillStatus):
    entitlements.require_feature("career_roadmap")
    r = roadmap.set_progress(body.skill, body.status)
    tracking.event("skill_progress_updated", feature="career_roadmap", meta={"status": body.status})
    return r


@router.get("/api/roadmap/history")
def roadmap_history():
    entitlements.require_feature("career_roadmap")
    return roadmap.history()


def json_error(status: int, info: dict) -> JSONResponse:
    return JSONResponse({"detail": info.get("message"), "limit": info}, status)


__all__ = ["router", "COOKIE", "delete_user_data", "json_error", "audit"]
