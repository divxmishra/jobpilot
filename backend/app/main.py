"""JobPilot multi-user SaaS: public site, user app (/app), private admin (/admin), JSON API (/api)."""
from __future__ import annotations

import logging
import os
import re
import threading
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import PlainTextResponse, Response
from starlette.routing import Match
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import audit, db, tasks
from .config import ensure_dirs, settings
from .context import NoUserContext, reset, set_user
from .routers import accounts, admin, documents, jobs, onboarding, profile, system
from .services import auth, backups, discovery, emailer, entitlements, resume_parser, security

log = logging.getLogger("jobpilot")
_maint_stop = threading.Event()


def _maintenance_loop():
    """Trial expiry + reminder notifications (server time only)."""
    while not _maint_stop.wait(900):
        try:
            cfg = entitlements.system()
            now = datetime.now(timezone.utc)
            soon = (now + timedelta(days=int(cfg["trial_reminder_days"]))).isoformat()
            from .routers.documents import notify_due_reminders
            notify_due_reminders()  # in-app follow-up reminders
            if not cfg.get("enforce_plans"):
                security.cleanup()
                continue  # MVP: plans are off, so no trial notices
            for t in db.query("SELECT t.user_id, t.ends_at, u.email FROM trials t JOIN users u ON u.id = t.user_id WHERE t.status = 'active' "
                              "AND t.ends_at <= ? AND t.reminder_sent_at IS NULL AND u.status = 'active'", (soon,)):
                if t["ends_at"] > now.isoformat():
                    days = max(1, (datetime.fromisoformat(t["ends_at"]) - now).days)
                    audit.notify_user("warning", f"Your free trial ends in {days} day(s). You'll move to the Free plan — no charge, data kept.",
                                      link="/app/subscription", user_id=t["user_id"])
                    emailer.send(t["email"], "Your JobPilot trial is ending soon",
                                 f"Your free trial ends in {days} day(s). Afterwards your account moves to the Free plan automatically. "
                                 "Nothing is charged and your data is kept.")
                db.execute("UPDATE trials SET reminder_sent_at = ? WHERE user_id = ?", (now.isoformat(), t["user_id"]))
            for t in db.query("SELECT user_id FROM trials WHERE status = 'active' AND ends_at <= ?", (now.isoformat(),)):
                entitlements.trial_info(t["user_id"])  # marks expired + notifies
            security.cleanup()  # 90-day login history, 365-day security events, expired codes and old throttle rows
        except Exception:
            log.exception("maintenance loop error")
        finally:
            db.close_thread_conn()


@asynccontextmanager
async def lifespan(app: FastAPI):
    ensure_dirs()
    recovery = backups.startup_recover() if settings.env != "test" else {"local_state": "skipped (test)", "restored": False}
    db.migrate()
    entitlements.seed_plans()
    from .config import CLEANED_ENV
    if CLEANED_ENV:
        log.warning("Removed stray spaces/line breaks from these settings: %s", ", ".join(CLEANED_ENV))
    for note in auth.provision_env_accounts():
        log.info("env accounts: %s", note)
    tasks.mark_interrupted()
    db.set_setting("last_startup_recovery", recovery | {"at": db.now_iso()})
    if recovery.get("restored") or recovery.get("errors"):
        audit.log("system", "startup_recovery", f"Startup recovery: {recovery.get('reason')}",
                  level="warning" if recovery.get("errors") else "info", details=recovery)
    if settings.is_production and not settings.persistent_storage and not backups.s3_configured():
        log.warning("Storage is not persistent and remote backups are not configured: data is lost on restart/redeploy.")
    if settings.env != "test":
        if settings.scheduler_enabled:
            discovery.start_scheduler()
        backups.start()
        threading.Thread(target=_maintenance_loop, name="jobpilot-maintenance", daemon=True).start()
    yield
    discovery.stop_scheduler()
    backups.stop()
    if settings.env != "test":
        backups.final_backup_on_shutdown()
    _maint_stop.set()


app = FastAPI(title="JobPilot", version="2.0.0", lifespan=lifespan, docs_url=None if settings.is_production else "/api/docs",
              redoc_url=None, openapi_url=None if settings.is_production else "/api/openapi.json")

PUBLIC_API = ("/api/health", "/api/session", "/api/public/", "/api/auth/", "/api/demo/")
CSP = ("default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
       "font-src 'self' https://fonts.gstatic.com; script-src 'self'; connect-src 'self'; frame-ancestors 'none'; "
       "base-uri 'self'; form-action 'self' https://accounts.google.com")
# Cloudflare Turnstile (risk-based CAPTCHA) needs its script and iframe origin, but only when it is configured.
CSP_CAPTCHA = CSP.replace("script-src 'self'", "script-src 'self' https://challenges.cloudflare.com") + \
    "; frame-src https://challenges.cloudflare.com"
_rate: dict[str, deque] = defaultdict(deque)
_rate_cfg = {"t": 0.0, "limit": 600}


def rate_key(request: Request, user: dict | None) -> str:
    """Per signed-in device (session), so people sharing one login don't use up each other's budget;
    anonymous visitors are counted per network address."""
    sess = getattr(request.state, "session", None)
    if user and sess:
        return f"s{sess['id']}"
    if user:
        return f"u{user['id']}"
    return f"ip{auth.ip_hash(security.client_ip(request) or '?')}"


def _rate_limited(key: str) -> bool:
    now = time.time()
    if now - _rate_cfg["t"] > 30:
        try:
            lim = int(entitlements.system()["api_rate_limit_per_minute"])
            _rate_cfg.update(t=now, limit=600 if lim == 300 else lim)   # 300 was the old default; stored copies get the new one
        except Exception:
            pass
    q = _rate[key]
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= _rate_cfg["limit"]:
        return True
    q.append(now)
    return False


def _api_route_exists(scope) -> bool:
    for r in app.router.routes:
        if getattr(r, "name", "") == "spa":
            continue
        match, _ = r.matches(scope)
        if match != Match.NONE:
            return True
    return False


@app.middleware("http")
async def guard(request: Request, call_next):
    path = request.url.path
    request.state.session = None
    user = None
    found = auth.session_from_token(request.cookies.get(accounts.COOKIE)) if path.startswith("/api/") else None
    if found:
        request.state.session, user = found
    tokens = set_user(user, request.state.session["id"] if request.state.session else None)
    try:
        if path.startswith("/api/"):
            is_public = any(path == p or path.startswith(p) for p in PUBLIC_API)
            if not is_public and not user:
                if not _api_route_exists(request.scope):
                    return JSONResponse({"detail": "Not found"}, 404)   # unknown address: say so, don't ask to sign in
                return JSONResponse({"detail": "Sign in required"}, 401)
            if request.method in ("POST", "PUT", "PATCH", "DELETE") and request.headers.get("x-requested-with") != "JobPilot":
                return JSONResponse({"detail": "Missing X-Requested-With header"}, 403)
            is_staff = bool(user and user["role"] in auth.STAFF_ROLES)
            if not is_public and not is_staff and entitlements.system()["maintenance_mode"]:
                return JSONResponse({"detail": entitlements.system()["maintenance_message"], "maintenance": True}, 503)
            if settings.env != "test" and _rate_limited(rate_key(request, user)):
                return JSONResponse({"detail": "Too many requests at once. Please wait a few seconds and try again.", "code": "rate_limited",
                                     "retry_after": 10}, 429, headers={"Retry-After": "10"})
        response = await call_next(request)
    finally:
        reset(tokens)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Content-Security-Policy"] = CSP_CAPTCHA if security.captcha_configured() else CSP
    if settings.is_production:
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
    if path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    elif path.startswith("/static/"):
        # Revalidate on every load (cheap 304 via ETag) so a new deploy is picked up immediately;
        # without this, browsers heuristically reuse stale JS/CSS for hours after a release.
        response.headers.setdefault("Cache-Control", "no-cache")
    return response


def _err(status: int, msg: str, **extra):
    return JSONResponse({"detail": msg, **extra}, status)


@app.exception_handler(entitlements.LimitReached)
async def limit_reached(_, exc):
    from .services import tracking
    tracking.event("limit_reached", feature=exc.info.get("key"), success=False, error_category="limit")
    return _err(402, exc.info["message"], limit=exc.info, upgrade_url="/app/subscription")


@app.exception_handler(entitlements.FeatureLocked)
async def feature_locked(_, exc):
    return _err(402, exc.info["message"], feature=exc.info, upgrade_url="/app/subscription")


@app.exception_handler(NoUserContext)
async def no_user(_, exc):
    return _err(401, "Sign in required")


@app.exception_handler(accounts.SecurityDenied)
async def security_denied(_, exc):
    return JSONResponse({"detail": str(exc), "code": exc.code}, exc.status)


@app.exception_handler(ValueError)
async def value_error(_, exc: ValueError):
    return _err(422, str(exc))


@app.exception_handler(LookupError)
async def lookup_error(_, exc: LookupError):
    return _err(404, str(exc).strip("'\""))


@app.exception_handler(PermissionError)
async def permission_error(_, exc: PermissionError):
    return _err(409, str(exc))


@app.exception_handler(resume_parser.ParseError)
async def parse_error(_, exc):
    return _err(422, str(exc))


@app.exception_handler(RequestValidationError)
async def validation_error(_, exc: RequestValidationError):
    msgs = []
    for e in exc.errors():
        loc = ".".join(str(x) for x in e.get("loc", []) if x not in ("body", "query"))
        msgs.append(f"{loc}: {e.get('msg')}" if loc else e.get("msg"))
    return _err(422, "; ".join(msgs))


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    log.exception("Unhandled error on %s", request.url.path)
    try:
        audit.log("failure", "server_error", f"Unexpected error on {request.method} {request.url.path}: {type(exc).__name__}", level="error")
        from .services import tracking
        tracking.event("error", feature=request.url.path.split("/")[2] if request.url.path.startswith("/api/") else None,
                       success=False, error_category=type(exc).__name__)
    except Exception:
        pass
    return _err(500, "Unexpected server error. It has been recorded.")


app.include_router(accounts.router)
app.include_router(admin.router)
app.include_router(system.router)
app.include_router(profile.router)
app.include_router(jobs.router)
app.include_router(documents.router)
app.include_router(onboarding.router)

FRONTEND = settings.frontend_dir
app.mount("/static", StaticFiles(directory=FRONTEND), name="static")


SITE_URL = os.getenv("JOBPILOT_PUBLIC_URL", "https://jobpilot-xg5p.onrender.com").rstrip("/")
# Pages the single-page app knows (mirrors frontend/js/main.js). Anything else gets a real 404 status.
KNOWN_PAGES = re.compile(r"^(|login|register|forgot-password|reset-password|verify-email|setup-owner|privacy|terms|demo"
                         r"|explore(/(dashboard|resumes|applications|profile|settings))?|app(/.*)?|admin(/.*)?)/?$")
PUBLIC_PAGES = ("", "explore", "login", "register", "privacy", "terms")


@app.api_route("/robots.txt", methods=["GET", "HEAD"], include_in_schema=False)
def robots():
    return PlainTextResponse(f"User-agent: *\nAllow: /\nDisallow: /app\nDisallow: /admin\nDisallow: /api/\n\nSitemap: {SITE_URL}/sitemap.xml\n")


@app.api_route("/sitemap.xml", methods=["GET", "HEAD"], include_in_schema=False)
def sitemap():
    urls = "".join(f"<url><loc>{SITE_URL}/{p}</loc></url>" for p in PUBLIC_PAGES)
    return Response(f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>',
                    media_type="application/xml")


@app.api_route("/favicon.ico", methods=["GET", "HEAD"], include_in_schema=False)
def favicon():
    return FileResponse(FRONTEND / "assets" / "favicon.ico", media_type="image/x-icon", headers={"Cache-Control": "public, max-age=86400"})


@app.api_route("/{full_path:path}", methods=["GET", "HEAD"], include_in_schema=False)   # HEAD: uptime monitors
def spa(full_path: str):
    if full_path.startswith("api/"):
        raise HTTPException(404, "Not found")
    page = "admin.html" if full_path == "admin" or full_path.startswith("admin/") else "index.html"
    # Unknown pages still render the app's friendly "Page not found" screen, but with a real 404 status
    # (search engines and link checkers treat 200 as "this page exists").
    status = 200 if KNOWN_PAGES.match(full_path) else 404
    return FileResponse(FRONTEND / page, status_code=status, headers={"Cache-Control": "no-cache"})
