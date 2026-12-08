"""Server-side job-source registry (approved resolution 7).

Users never configure sources. Discovery checks these official, public ATS job boards plus Remotive
searches built from each user's target roles. Every board below was checked to respond and to list
openings (most with India locations) before being added. Admins can replace the list through the
existing system settings (System → discovery.registry) without a deploy.

Compliance (resolution 8): only official public job-board APIs are used. LinkedIn, Naukri, Indeed,
Foundit and similar sites are not scraped.
"""
from __future__ import annotations

# (display name, ats, board token)
DEFAULT_REGISTRY: list[tuple[str, str, str]] = [
    # Greenhouse
    ("Stripe", "greenhouse", "stripe"), ("Databricks", "greenhouse", "databricks"), ("GitLab", "greenhouse", "gitlab"),
    ("MongoDB", "greenhouse", "mongodb"), ("Elastic", "greenhouse", "elastic"), ("Twilio", "greenhouse", "twilio"),
    ("Okta", "greenhouse", "okta"), ("Coinbase", "greenhouse", "coinbase"), ("Druva", "greenhouse", "druva"),
    ("HackerRank", "greenhouse", "hackerrank"), ("Rubrik", "greenhouse", "rubrik"), ("Groww", "greenhouse", "groww"),
    ("Zscaler", "greenhouse", "zscaler"), ("Samsara", "greenhouse", "samsara"), ("Airbnb", "greenhouse", "airbnb"),
    ("Datadog", "greenhouse", "datadog"), ("Figma", "greenhouse", "figma"),
    # Lever
    ("CRED", "lever", "cred"), ("Zeta", "lever", "zeta"), ("Meesho", "lever", "meesho"), ("Paytm", "lever", "paytm"),
    ("Mindtickle", "lever", "mindtickle"), ("FamPay", "lever", "fampay"), ("Spotify", "lever", "spotify"),
    # Ashby
    ("Notion", "ashby", "notion"), ("Sarvam AI", "ashby", "sarvam"), ("OpenAI", "ashby", "openai"),
    ("ClickHouse", "ashby", "clickhouse"),
]
SOURCE_PRIORITY = {"career_page": 1, "greenhouse": 2, "lever": 2, "ashby": 2, "remotive": 3, "manual": 3}  # display/ordering of sources only
MAX_REMOTIVE_ROLES = 5


def registry() -> list[dict]:
    """Effective registry: admin override from system settings, else the built-in list."""
    from . import entitlements
    custom = (entitlements.system().get("discovery") or {}).get("registry")
    rows = custom if isinstance(custom, list) and custom else [{"name": n, "ats": a, "token": t} for n, a, t in DEFAULT_REGISTRY]
    out = []
    for r in rows:
        if isinstance(r, dict) and r.get("ats") in ("greenhouse", "lever", "ashby") and r.get("token") and r.get("name"):
            out.append({"name": str(r["name"])[:80], "ats": r["ats"], "token": str(r["token"]).strip()[:80], "enabled": r.get("enabled", True)})
    return [r for r in out if r["enabled"]]


def plan_for_user(prefs: dict, user_companies: list[dict]) -> list[dict]:
    """Ordered list of sources to check for one user: official boards first, then Remotive searches per target role.
    Companies a user added in earlier versions are kept (preserved functionality) but are never required."""
    seen, plan = set(), []
    for c in user_companies + registry():
        key = (c["ats"], (c.get("token") or c.get("careers_url") or "").lower())
        if key in seen:
            continue
        seen.add(key)
        plan.append({"name": c["name"], "ats": c["ats"], "token": c.get("token"), "careers_url": c.get("careers_url"), "id": c.get("id")})
    for role in (prefs.get("target_roles") or [])[:MAX_REMOTIVE_ROLES]:
        plan.append({"name": f"Remotive: {role}", "ats": "remotive", "token": role, "id": None})
    plan.sort(key=lambda c: SOURCE_PRIORITY.get(c["ats"], 9))
    return plan
