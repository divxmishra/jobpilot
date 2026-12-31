"""Job discovery from the server-side source registry (services/sources.py) using official, public
job-board APIs (Greenhouse, Lever, Ashby) and Remotive searches built from the user's target roles.

Rules (approved spec, Part 8):
- Sources fail independently: limited retries, failures are reported, other sources continue.
- Recent = original posting date within 30 days (evaluation.FRESH_DAYS); undated jobs are kept but labelled.
- Existing results are never deleted when a run fails.
- One run per user at a time (tasks.submit unique=True).
- Automatic discovery every 24 hours.
"""
from __future__ import annotations

import contextvars
import hashlib
import re
import threading
import time
from datetime import date, datetime, timedelta, timezone

from .. import audit, db
from ..context import as_user, uid
from ..config import settings
from . import job_extract as jx
from . import ai, evaluation, net, pipeline, profile_service as ps, sources
from .evaluation import FRESH_DAYS
from .textutil import tokens

MAX_PROCESS_PER_RUN = 80  # default; admin-configurable via system settings
ROLE_STOP = {"senior", "junior", "lead", "staff", "principal", "intern", "associate", "manager", "remote", "hybrid", "india",
             "engineer", "developer", "specialist", "executive", "i", "ii", "iii", "sr", "jr", "trainee"}
RETRIES = 2
INDIA_HINTS = ("india", "bengaluru", "bangalore", "mumbai", "pune", "hyderabad", "gurgaon", "gurugram", "delhi", "noida", "chennai",
               "kolkata", "ahmedabad", "jaipur", "kochi", "remote", "anywhere", "worldwide", "global", "apac", "asia")

_cache: dict[str, tuple[float, object]] = {}
_cache_lock = threading.Lock()
CACHE_TTL = 20 * 60


def _role_terms(prefs: dict, vp: dict) -> set[str]:
    roles = list(prefs.get("target_roles") or [])
    roles += [e.get("title") for e in vp.get("experience", []) if e.get("title")]
    if vp.get("basics", {}).get("headline"):
        roles.append(vp["basics"]["headline"])
    terms = set()
    for r in roles:
        terms |= {t for t in tokens(r) if t not in ROLE_STOP and len(t) > 1}
    return terms


def _relevant(title: str, terms: set[str]) -> bool:
    if not terms:
        return False  # no target roles yet: nothing is relevant (never guess roles)
    return bool(set(tokens(title)) & terms)


def _age_days(posted: str | None) -> int | None:
    if not posted:
        return None
    try:
        return (date.today() - datetime.fromisoformat(str(posted).replace("Z", "+00:00")).date()).days
    except ValueError:
        return None


def _too_old(posted: str | None, max_days: int = FRESH_DAYS) -> bool:
    a = _age_days(posted)
    return a is not None and a > max_days


def _location_ok(loc: str | None, prefs: dict) -> bool:
    l = (loc or "").lower()
    if not l:
        return True
    if any(h in l for h in INDIA_HINTS):
        return True
    return any(p.lower() in l for p in (prefs.get("locations") or []) if p and p.lower() != "anywhere in india")


def _fetch_json(url: str):
    """Official API fetch with a short shared cache (many users hit the same boards) and limited retries."""
    now = time.time()
    with _cache_lock:
        hit = _cache.get(url)
        if hit and now - hit[0] < CACHE_TTL:
            return hit[1], None
    err = None
    for attempt in range(RETRIES + 1):
        st, data, err = net.fetch_json(url)
        if not err:
            with _cache_lock:
                if len(_cache) > 60:
                    _cache.pop(next(iter(_cache)))
                _cache[url] = (now, data)
            return data, None
        if st and 400 <= st < 500 and st != 429:
            break  # a 404 will not fix itself
        time.sleep(1.5 * (attempt + 1))
    return None, err


def list_source(c: dict, terms: set[str] | None = None, prefs: dict | None = None, *, approved: dict[str, str] | None = None,
                collect: list | None = None, skip: set | None = None, counter: dict | None = None) -> tuple[list[dict], str | None]:
    """Return (extracted job dicts, error). Old/out-of-area listings are skipped before any detail request, so large
    boards stay cheap on the 512 MB server.

    Hybrid search: a listing is kept when its title matches the user's role keywords OR the AI approved the title
    (`approved`: lower-cased title -> reason). With `collect`, nothing is fetched in detail: every fresh, in-area title
    is appended as (title, keyword_match) so the AI can review the non-keyword ones in one batch.
    `skip`: {(source, external_id)} already saved for this user — skipped before any detail request (fast re-runs)."""
    prefs = prefs or {}
    ats, tok = c["ats"], (c.get("token") or "").strip()

    def keep(title, loc, posted, ext_id=None):
        if terms is None:
            return "keyword"
        if _too_old(posted) or not _location_ok(loc, prefs):
            return None
        if collect is None and skip and ext_id is not None and (ats, str(ext_id)) in skip:
            if counter is not None:
                counter["known"] = counter.get("known", 0) + 1
            return None
        kw = _relevant(title or "", terms)
        if collect is not None:
            collect.append((title or "", kw))
            return None
        if kw:
            return "keyword"
        if approved and (title or "").strip().lower() in approved:
            return "ai"
        return None

    out: list[dict] = []
    if ats == "greenhouse":
        data, err = _fetch_json(f"https://boards-api.greenhouse.io/v1/boards/{tok}/jobs")
        if err:
            return [], err
        for j in (data or {}).get("jobs", []):
            fb = keep(j.get("title"), (j.get("location") or {}).get("name"), j.get("first_published"), j.get("id"))
            if not fb:
                continue
            x = jx.from_greenhouse(tok, str(j.get("id")), j.get("absolute_url") or "")  # detail request for the full description
            x["company"] = c["name"]
            x["found_by"] = fb
            out.append(x)
    elif ats == "lever":
        data, err = _fetch_json(f"https://api.lever.co/v0/postings/{tok}?mode=json")
        if err:
            return [], err
        for j in data or []:
            posted = datetime.fromtimestamp(j["createdAt"] / 1000, timezone.utc).isoformat() if j.get("createdAt") else None
            fb = keep(j.get("text"), (j.get("categories") or {}).get("location"), posted, j.get("id"))
            if not fb:
                continue
            x = jx.from_lever(tok, j.get("id"), j.get("hostedUrl") or "", data=j)
            x["company"] = c["name"]
            x["found_by"] = fb
            out.append(x)
    elif ats == "ashby":
        data, err = _fetch_json(f"https://api.ashbyhq.com/posting-api/job-board/{tok}?includeCompensation=true")
        if err:
            return [], err
        for j in (data or {}).get("jobs", []):
            if j.get("isListed") is False:
                continue
            fb = keep(j.get("title"), j.get("location"), j.get("publishedAt"), j.get("id"))
            if not fb:
                continue
            x = jx.from_ashby(tok, j.get("id"), j.get("jobUrl") or "", data=j)
            x["company"] = c["name"]
            x["found_by"] = fb
            out.append(x)
    elif ats == "remotive":
        from urllib.parse import quote
        data, err = _fetch_json(f"https://remotive.com/api/remote-jobs?search={quote(tok)}&limit=50")
        if err:
            return [], err
        for j in (data or {}).get("jobs", []):
            posted = (j.get("publication_date") or "")[:10] or None
            fb = keep(j.get("title"), j.get("candidate_required_location"), posted, j.get("id"))
            if not fb:
                continue
            x = jx._empty("remotive", j.get("url") or "")
            x.update(title=j.get("title"), company=j.get("company_name"), location=j.get("candidate_required_location"),
                     work_mode="remote", employment_type=(j.get("job_type") or "").replace("_", "-") or None,
                     posted_at=posted, external_id=str(j.get("id")),
                     description=jx.html_to_text(j.get("description") or ""), salary_text=j.get("salary") or None,
                     page_status="active", page_status_detail="Listed on the Remotive public API")
            x = jx.finalize(x)
            x["found_by"] = fb
            out.append(x)
    elif ats == "career_page":
        r = net.fetch(c["careers_url"])
        if r.error or (r.status or 0) >= 400:
            return [], r.error or f"HTTP {r.status}"
        links = set(re.findall(r"https?://(?:boards|job-boards)\.greenhouse\.io/[\w\-]+/jobs/\d+|https?://jobs\.lever\.co/[\w\-]+/[\w\-]{20,}|"
                               r"https?://jobs\.ashbyhq\.com/[\w\-]+/[\w\-]{20,}", r.text))
        for u in list(links)[:40]:
            out.append(jx.extract_url(u))
    return out, None


def _reevaluate_outdated(task) -> int:
    """Profile/criteria changed since the last run: re-score active jobs now (deterministic; AI only if enabled)."""
    if not db.get_user_setting("scores_outdated_since", None):
        return 0
    ids = [r["id"] for r in db.query("SELECT id FROM jobs WHERE user_id = ? AND status NOT IN ('dismissed','expired')", (uid(),))]
    for i, jid in enumerate(ids):
        if task and task.cancelled():
            break
        if task:
            task.progress(0.05 * (i + 1) / max(1, len(ids)), "Updating scores after your profile changes")
        try:
            pipeline.evaluate(jid)
        except Exception as e:
            audit.log("failure", "evaluation_failed", f"Re-evaluation failed for {jid}: {e}", level="error", entity_type="job", entity_id=jid)
    db.set_user_setting("scores_outdated_since", None)
    return len(ids)


WORKERS = 8   # network-bound work in parallel; per-host politeness limits still apply (net.API_MIN_INTERVAL)


def _parallel(fn, items):
    """Run fn over items in a small thread pool, yielding results as they finish. Each task runs inside a copy of
    the caller's context (signed-in user), and closes its thread's database connection afterwards."""
    from concurrent.futures import ThreadPoolExecutor, as_completed

    def wrapped(ctx, item):
        try:
            return ctx.run(fn, item)
        finally:
            db.close_thread_conn()
    with ThreadPoolExecutor(max_workers=min(WORKERS, max(1, len(items)))) as ex:
        futures = [ex.submit(wrapped, contextvars.copy_context(), it) for it in items]
        for f in as_completed(futures):
            yield f.result()


_slots = threading.BoundedSemaphore(1)   # one discovery run at a time on the 512 MB free server (others wait their turn)


def run(task=None, trigger: str = "manual") -> dict:
    if task:
        task.progress(0.01, "Waiting for a free discovery slot")
    with _slots:
        return _run(task, trigger)


def _run(task=None, trigger: str = "manual") -> dict:
    run_id = db.execute("INSERT INTO discovery_runs(trigger, status, started_at, user_id) VALUES (?,?,?,?)", (trigger, "running", db.now_iso(), uid()))
    stats = {"sources": 0, "source_errors": 0, "failed_sources": [], "listed": 0, "skipped_irrelevant": 0, "skipped_old": 0, "new": 0,
             "duplicates": 0, "qualified": 0, "closed_detected": 0, "rechecked": 0, "rescored": 0, "errors": []}
    audit.log("discovery", "run_started", f"Discovery run started ({trigger})", entity_type="discovery_run", entity_id=run_id)
    try:
        from . import entitlements
        cfg = entitlements.system()["discovery"]
        allowed_types = set(cfg.get("enabled_source_types") or [])
        max_per_run = int(cfg.get("max_jobs_per_run") or MAX_PROCESS_PER_RUN)
        profile = ps.active_profile()
        vp = ps.verified_view(profile) if profile else {}
        prefs = ps.get_preferences()
        terms = _role_terms(prefs, vp)
        user_companies = [c for c in ps.list_companies() if c["enabled"]]
        plan = [c for c in sources.plan_for_user(prefs, user_companies) if c["ats"] in allowed_types]
        stats["rescored"] = _reevaluate_outdated(task)
        processed = 0
        if not terms:
            plan = []
        # ---- phase 1: list every source once, in parallel; keyword-check titles (responses are cached for phase 3)
        failed: set[str] = set()
        others: dict[str, str] = {}          # lower-cased title -> original title (no keyword match)
        if task:
            task.progress(0.05, f"Scanning {len(plan)} job sources")

        def scan(c):
            seen: list = []
            _, err = list_source(c, terms, prefs, collect=seen)
            return c, seen, err
        done = 0
        for c, seen, err in _parallel(scan, plan):
            done += 1
            if task:
                task.progress(0.05 + done / max(1, len(plan)) * 0.25, f"Scanned {done} of {len(plan)} sources")
            stats["sources"] += 1
            if err:
                failed.add(c["name"])
                stats["source_errors"] += 1
                stats["failed_sources"].append({"name": c["name"], "error": err[:160]})
                audit.log("failure", "source_error", f"Source {c['name']} ({c['ats']}) failed: {err}", level="warning",
                          entity_type="company", entity_id=c.get("id"))
                continue
            for title, kw in seen:
                if not kw and title.strip():
                    others.setdefault(title.strip().lower(), title.strip())
            stats["keyword_matches"] = stats.get("keyword_matches", 0) + sum(1 for _, kw in seen if kw)
        # ---- phase 2: AI reviews the titles keywords missed (one batched call per ~120 titles; skipped without AI)
        approved: dict[str, str] = {}
        report: dict = {"batches": 0, "ok_batches": 0, "error": None}
        ai_on = ai.status()["active"]
        if others and ai_on and not (task and task.cancelled()):
            if task:
                task.progress(0.38, f"AI is reviewing {len(others)} other job titles")
            titles = list(others.values())[:600]
            for idx, why in ai.classify_titles(prefs.get("target_roles") or [], titles, report).items():
                approved[titles[idx].lower()] = why
        stats["ai_reviewed_titles"] = len(others) if report["ok_batches"] else 0
        stats["ai_matches"] = len(approved)
        # Say what actually happened, not just whether a key exists.
        if not ai_on:
            stats["ai_status"], stats["search_mode"] = "off", "keywords only (AI not configured)"
        elif report["batches"] and not report["ok_batches"]:
            stats["ai_status"] = "failed"
            stats["search_mode"] = "keywords only — AI unavailable"
            stats["ai_error"] = report["error"]
            audit.log("failure", "ai_unavailable", f"AI title review failed ({report['error']}); this run used keywords only.",
                      level="warning", notify=True, link="/app")
        elif report["batches"] and report["ok_batches"] < report["batches"]:
            stats["ai_status"], stats["search_mode"] = "partial", "hybrid (keywords + AI, some AI batches failed)"
        elif report["batches"]:
            stats["ai_status"], stats["search_mode"] = "ok", "hybrid (keywords + AI)"
        else:
            stats["ai_status"], stats["search_mode"] = "idle", "hybrid (keywords + AI) — no extra titles needed AI review"
        # ---- phase 3: fetch new postings' details (in parallel), score them (in parallel), save those at the minimum or above
        known = {(r["source"], str(r["external_id"])) for r in
                 db.query("SELECT source, external_id FROM jobs WHERE user_id = ? AND external_id IS NOT NULL", (uid(),))}
        # Postings that scored below the minimum for this exact profile + criteria are remembered (not saved) and skipped
        # next time. The memory is dropped whenever the profile or criteria change, so they get re-scored then.
        low_key = f"{(profile or {}).get('id')}|" + hashlib.sha256(str(sorted((k, str(v)) for k, v in prefs.items())).encode()).hexdigest()[:16]
        low_mem = db.get_user_setting("discovery_low_seen", None) or {}
        low_ids = set(map(tuple, low_mem.get("ids", []))) if low_mem.get("key") == low_key else set()
        known |= low_ids
        live = [c for c in plan if c["name"] not in failed]
        if task and live:
            task.progress(0.42, "Reading new job descriptions")

        def details(c):
            counter: dict = {}
            listings, err = list_source(c, terms, prefs, approved=approved, skip=known, counter=counter)
            return c, ([] if err else listings), counter.get("known", 0)
        candidates: list[tuple[dict, dict]] = []
        seen_ids: set = set()
        for c, listings, n_known in _parallel(details, live):
            stats["already_known"] = stats.get("already_known", 0) + n_known
            for x in listings:
                k = (x.get("source"), str(x.get("external_id")))
                if x.get("external_id") and k in seen_ids:
                    continue
                seen_ids.add(k)
                candidates.append((c, x))
        stats["listed"] += len(candidates)
        candidates.sort(key=lambda cx: sources.SOURCE_PRIORITY.get(cx[0]["ats"], 9))   # keep source priority order
        if task and candidates:
            task.progress(0.6, f"Matching {len(candidates)} new jobs against your resume")

        def score(cx):
            _, x = cx
            return cx, (pipeline.assess(x, profile, vp=vp, prefs=prefs) if profile else None)
        assessed = list(_parallel(score, candidates)) if candidates else []
        order = {id(cx[1]): i for i, cx in enumerate(candidates)}
        assessed.sort(key=lambda r: order[id(r[0][1])])
        for (c, x), pre in assessed:
            if task and task.cancelled():
                break
            if processed >= max_per_run:
                break
            try:
                if pre is not None and (pre["match"].get("score") or 0) < evaluation.MATCH_THRESHOLD:
                    stats["skipped_low_score"] = stats.get("skipped_low_score", 0) + 1
                    if x.get("external_id"):
                        low_ids.add((x.get("source"), str(x["external_id"])))
                    continue           # below the minimum: not saved at all
                job, dup = pipeline.ingest(x, trigger=f"discovery:{c['name']}")
                if x.get("found_by"):
                    why = approved.get((x.get("title") or "").strip().lower()) if x["found_by"] == "ai" else None
                    db.execute("UPDATE jobs SET found_by = ?, found_reason = ? WHERE id = ? AND user_id = ?",
                               (x["found_by"], why, job["id"], uid()))
                if dup:
                    stats["duplicates"] += 1
                else:
                    stats["new"] += 1
                job = pipeline.evaluate(job["id"], pre=None if dup else pre)
                if job["status"] == "qualified" and not dup:
                    stats["qualified"] += 1
                processed += 1
            except Exception as e:
                stats["errors"].append(f"{x.get('title')}: {e}")
                audit.log("failure", "processing_error", f"Failed to process '{x.get('title')}': {e}", level="error")
        db.set_user_setting("discovery_low_seen", {"key": low_key, "ids": [list(t) for t in list(low_ids)[-3000:]]})
        # Jobs from official boards that are no longer listed are re-checked individually before being marked Closed.
        if not (task and task.cancelled()):
            stale = db.query("SELECT id, source_url FROM jobs WHERE user_id = ? AND status IN ('qualified','shortlisted','needs_review') "
                             "AND source IN ('career_page','greenhouse','lever','ashby') "
                             "AND (verified_at IS NULL OR verified_at < datetime('now','-20 hours')) LIMIT 20", (uid(),))
            for j in stale:
                if task:
                    task.progress(0.88, "Re-checking recommended jobs are still open")
                ext = jx.extract_url(j["source_url"])
                db.execute("UPDATE jobs SET page_status = ?, page_status_detail = ?, verified_at = ?, updated_at = ? WHERE id = ? AND user_id = ?",
                           (ext["page_status"], ext["page_status_detail"], db.now_iso(), db.now_iso(), j["id"], uid()))
                if ext["page_status"] in ("closed", "expired", "not_found"):
                    stats["closed_detected"] += 1
                pipeline.evaluate(j["id"])
                stats["rechecked"] += 1
        status = "cancelled" if task and task.cancelled() else "completed"
        stats["errors"] = stats["errors"][:20]
        stats["coverage"] = "partial" if stats["source_errors"] else "full"
        db.execute("UPDATE discovery_runs SET status = ?, stats = ?, finished_at = ? WHERE id = ?",
                   (status, db.jdumps(stats), db.now_iso(), run_id))
        if not terms:
            msg = "Discovery needs at least one target role. Add your target roles in Settings → Preferences & Criteria."
        else:
            msg = (f"Discovery {status}: {stats['new']} new, {stats['qualified']} recommended, {stats['duplicates']} already known"
                   + (f"; {stats['source_errors']} source(s) unavailable" if stats["source_errors"] else ""))
        attention = bool(stats["source_errors"]) or not terms
        audit.log("discovery", "run_finished", msg, entity_type="discovery_run", entity_id=run_id, details=stats,
                  notify=attention, link="/app", level="warning" if attention else "info")
        db.set_user_setting("last_discovery", {"at": db.now_iso(), "trigger": trigger, "stats": stats})
        return stats
    except Exception as e:
        db.execute("UPDATE discovery_runs SET status = 'failed', error = ?, finished_at = ? WHERE id = ?", (str(e)[:500], db.now_iso(), run_id))
        audit.log("failure", "discovery_failed", f"Discovery failed: {str(e)[:200]}. Your existing results were kept.", level="error",
                  notify=True, link="/app")
        raise


# ------------------------------------------------------------------ scheduler (every 24 hours)
_stop = threading.Event()
INTERVAL = timedelta(hours=24)


def get_schedule() -> dict:
    s = {"enabled": settings.scheduler_enabled, "every_hours": 24}
    stored = db.get_user_setting("schedule", {}) or {}
    if "enabled" in stored:
        s["enabled"] = bool(stored["enabled"]) and settings.scheduler_enabled
    last = db.get_user_setting("last_scheduled_discovery", None)
    s["last_run"] = last if last and "T" in str(last) else None
    return s


def _due(last) -> bool:
    if not last or "T" not in str(last):
        return True  # never ran (older versions stored a plain date)
    try:
        t = datetime.fromisoformat(str(last).replace("Z", "+00:00"))
        t = t if t.tzinfo else t.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) - t >= INTERVAL
    except ValueError:
        return True


def scheduler_tick() -> int:
    """Start a discovery run for every eligible user whose last automatic run was 24+ hours ago."""
    from .. import tasks
    from . import entitlements
    if not entitlements.flag("discovery"):
        return 0
    started = 0
    for u in db.query("SELECT * FROM users WHERE status = 'active' AND (profile_completed_at IS NOT NULL OR onboarding_skipped_at IS NOT NULL)"):
        with as_user(u):
            if not get_schedule().get("enabled") or not entitlements.effective(u)["entitlements"].get("automation"):
                continue
            if not (ps.get_preferences().get("target_roles")):
                continue
            if _due(db.get_user_setting("last_scheduled_discovery", None)) and not tasks.running("discovery", u["id"]):
                db.set_user_setting("last_scheduled_discovery", db.now_iso())
                tasks.submit("discovery", lambda t: run(t, "scheduled"), label="Scheduled discovery")
                started += 1
    return started


def _scheduler_loop():
    while not _stop.wait(600):
        try:
            scheduler_tick()
        except Exception as e:  # never kill the loop
            try:
                audit.log("failure", "scheduler_error", f"Scheduler error: {e}", level="error")
            except Exception:
                pass
        finally:
            db.close_thread_conn()


def start_scheduler() -> None:
    t = threading.Thread(target=_scheduler_loop, name="jobpilot-scheduler", daemon=True)
    t.start()


def stop_scheduler() -> None:
    _stop.set()
