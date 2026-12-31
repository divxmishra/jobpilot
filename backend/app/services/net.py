"""Polite HTTP fetching: identifies itself, honours robots.txt for HTML pages,
rate-limits per host, never attempts to bypass CAPTCHA/logins/bot protection."""
from __future__ import annotations

import threading
import re
import time
from dataclasses import dataclass
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import httpx

from ..config import settings

_host_last: dict[str, float] = {}
_robots: dict[str, tuple[float, RobotFileParser | None]] = {}
_lock = threading.Lock()
MIN_INTERVAL = 1.0      # seconds between requests to the same host (web pages)
API_MIN_INTERVAL = 0.25  # official public job-board APIs are built for programmatic use: still polite, 4 req/s per host
MAX_BYTES = 3_000_000       # HTML pages
MAX_JSON_BYTES = 30_000_000  # official board APIs can return large listings

BLOCK_MARKERS = ("captcha", "cf-challenge", "are you a robot", "access denied", "verify you are human",
                 "unusual traffic", "enable javascript and cookies to continue")


@dataclass
class FetchResult:
    url: str
    final_url: str
    status: int | None
    text: str
    content_type: str
    error: str | None = None
    blocked: bool = False
    robots_disallowed: bool = False


def _wait_host(host: str, interval: float = MIN_INTERVAL) -> None:
    with _lock:
        last = _host_last.get(host, 0)
        delay = interval - (time.monotonic() - last)
        _host_last[host] = max(time.monotonic(), last + interval)
    if delay > 0:
        time.sleep(delay)


def robots_allowed(url: str, client: httpx.Client | None = None) -> bool:
    p = urlparse(url)
    base = f"{p.scheme}://{p.netloc}"
    cached = _robots.get(base)
    if cached and time.time() - cached[0] < 3600:
        rp = cached[1]
    else:
        rp = RobotFileParser()
        try:
            c = client or httpx.Client(timeout=10, headers={"User-Agent": settings.user_agent}, follow_redirects=True)
            r = c.get(base + "/robots.txt")
            if r.status_code == 200:
                rp.parse(r.text.splitlines())
            elif r.status_code in (401, 403):
                rp.disallow_all = True
            else:
                rp = None  # no robots.txt => allowed
        except httpx.HTTPError:
            rp = None
        _robots[base] = (time.time(), rp)
    return True if rp is None else rp.can_fetch(settings.user_agent, url)


class UnsafeDestination(Exception):
    pass


def _host_is_public(host: str) -> bool:
    """True only if every address the host resolves to is a public (global) address. Blocks localhost, private
    ranges (10/8, 172.16/12, 192.168/16), link-local/cloud metadata (169.254/16), IPv6 local ranges and odd encodings."""
    import ipaddress
    import socket
    host = (host or "").strip("[]").lower()
    if not host or host == "localhost" or host.endswith((".local", ".internal", ".localhost")):
        return False
    if re.fullmatch(r"[0-9a-fx.]+", host) and not re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", host) and "." not in host.strip("0123456789"):
        return False  # integer/hex/octal IP encodings (e.g. 2130706433, 0x7f000001)
    try:
        infos = socket.getaddrinfo(host, None)
    except (socket.gaierror, UnicodeError, ValueError):
        return True  # unresolvable: the request will fail on its own; nothing internal is reachable
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0].split("%")[0])
        except ValueError:
            return False
        if not ip.is_global or ip.is_multicast:
            return False
    return True


def _guard(request) -> None:
    """httpx request hook: re-checked for every redirect hop too."""
    if settings.env == "test":
        return
    if request.url.scheme not in ("http", "https") or not _host_is_public(request.url.host):
        raise UnsafeDestination(str(request.url.host))


def fetch(url: str, *, check_robots: bool = True, accept: str = "text/html,application/json;q=0.9,*/*;q=0.5",
          max_bytes: int = MAX_BYTES, interval: float = MIN_INTERVAL) -> FetchResult:
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.netloc:
        return FetchResult(url, url, None, "", "", error="Invalid URL (must start with http:// or https://)")
    host = p.hostname or ""
    if settings.env != "test" and not _host_is_public(host):
        return FetchResult(url, url, None, "", "", error="Private/internal addresses are not allowed")
    headers = {"User-Agent": settings.user_agent, "Accept": accept, "Accept-Language": "en"}
    try:
        with httpx.Client(timeout=settings.http_timeout, headers=headers, follow_redirects=True, max_redirects=5,
                          event_hooks={"request": [_guard]}) as c:
            if check_robots and not robots_allowed(url, c):
                return FetchResult(url, url, None, "", "", robots_disallowed=True,
                                   error="The site's robots.txt disallows automated access to this page")
            _wait_host(host, interval)
            with c.stream("GET", url) as r:
                buf = bytearray()
                for chunk in r.iter_bytes():
                    buf.extend(chunk)
                    if len(buf) >= max_bytes:
                        break
                body = bytes(buf[:max_bytes]).decode(r.encoding or "utf-8", errors="replace")
                ctype = r.headers.get("content-type", "")
                status, final = r.status_code, str(r.url)
            low = body[:20000].lower()
            blocked = status in (403, 429, 503) and any(m in low for m in BLOCK_MARKERS)
            return FetchResult(url, final, status, body, ctype, blocked=blocked)
    except UnsafeDestination:
        return FetchResult(url, url, None, "", "", error="The link redirected to a private/internal address, which is not allowed")
    except httpx.TimeoutException:
        return FetchResult(url, url, None, "", "", error="Timed out while loading the page")
    except httpx.HTTPError as e:
        return FetchResult(url, url, None, "", "", error=f"Network error: {type(e).__name__}")


def fetch_json(url: str) -> tuple[int | None, object | None, str | None]:
    """For official public job-board APIs (Greenhouse/Lever/Ashby/Remotive)."""
    r = fetch(url, check_robots=False, accept="application/json", max_bytes=MAX_JSON_BYTES, interval=API_MIN_INTERVAL)
    if r.error:
        return None, None, r.error
    if r.status != 200:
        return r.status, None, f"HTTP {r.status}"
    try:
        import json
        return r.status, json.loads(r.text), None
    except ValueError:
        return r.status, None, "Response was not valid JSON"
