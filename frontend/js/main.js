// App bootstrap: session, public site, signed-in app shell (/app), router, topbar widgets.
// Sidebar has exactly five sections (spec Part 6). Older pages stay reachable contextually.
import { h, icon, mount, clear, fmt, debounce } from "./ui/dom.js";
import { get, post, setLimitHandler, setUnauthorizedHandler } from "./api.js";
import { confirmDialog, errorState, loading, toast } from "./ui/components.js";

const NAV = [
  { path: "/app", label: "Dashboard", icon: "dashboard", exact: true },
  { path: "/app/resumes", label: "Resume Studio", icon: "file" },
  { path: "/app/applications", label: "Applications", icon: "briefcase" },
  { path: "/app/profile", label: "Profile", icon: "user" },
  { path: "/app/settings", label: "Settings", icon: "settings" },
];

const PUBLIC_ROUTES = [
  { re: /^\/$/, page: "public/landing" },
  { re: /^\/(login|register|forgot-password|reset-password|verify-email|setup-owner)$/, page: "public/auth" },
  { re: /^\/explore(\/(dashboard|resumes|applications|profile|settings))?$/, page: "public/explore" },
  { re: /^\/(privacy|terms)$/, page: "public/legal" },
];
// Old section URLs now live inside the five sections (approved resolution 1).
const LEGACY = {
  "/demo": "/explore",
  "/app/discover": "/app", "/app/saved": "/app?view=shortlisted", "/app/approvals": "/app?view=documents",
  "/app/analytics": "/app#analytics", "/app/roadmap": "/app/resumes#skills", "/app/subscription": "/app/settings",
  "/app/usage": "/app/settings", "/app/account": "/app/settings#security",
};
const APP_ROUTES = [
  { re: /^\/app$/, page: "dashboard" },
  { re: /^\/app\/setup$/, page: "setup", onboarding: true },
  { re: /^\/app\/jobs\/(?<id>[\w-]+)$/, page: "job" },
  { re: /^\/app\/resumes$/, page: "resumes" },
  { re: /^\/app\/resumes\/(?<id>\d+)$/, page: "resume" },
  { re: /^\/app\/applications$/, page: "applications" },
  { re: /^\/app\/profile$/, page: "profile" },
  { re: /^\/app\/contacts$/, page: "contacts" },
  { re: /^\/app\/activity$/, page: "activity" },
  { re: /^\/app\/settings$/, page: "settings", onboarding: true },
  { re: /^\/app\/support$/, page: "support", onboarding: true },
];

const app = document.getElementById("app");
export const state = { session: null, cleanup: null, counts: {}, navToken: 0, navigated: false };

// ---------------------------------------------------------------- theme (Light / Dark / System, default System, persisted)
export function getTheme() { try { return localStorage.getItem("jobpilot.theme") || "system"; } catch { return "system"; } }
export function setTheme(t) {
  try { if (t === "system") localStorage.removeItem("jobpilot.theme"); else localStorage.setItem("jobpilot.theme", t); } catch { /* ignore */ }
  if (t === "system") document.documentElement.removeAttribute("data-theme"); else document.documentElement.setAttribute("data-theme", t);
  window.dispatchEvent(new CustomEvent("themechange"));
}
export function effectiveDark() {
  const t = getTheme();
  return t === "dark" || (t === "system" && window.matchMedia("(prefers-color-scheme: dark)").matches);
}
export function themeButton() {
  const btn = h("button", { class: "btn btn-ghost btn-icon", "aria-label": "Switch theme" });
  const paint = () => { mount(btn, icon(effectiveDark() ? "sun" : "moon")); btn.title = `Theme: ${getTheme()}`; };
  btn.addEventListener("click", () => { setTheme(effectiveDark() ? "light" : "dark"); paint(); });
  window.addEventListener("themechange", paint);
  paint();
  return btn;
}

// ---------------------------------------------------------------- navigation
export function navigate(path, { replace = false } = {}) {
  if (replace) history.replaceState({}, "", path); else history.pushState({}, "", path);
  route();
}
window.addEventListener("popstate", () => route());
document.addEventListener("click", (e) => {
  const a = e.target.closest("a[href]");
  if (!a || a.target === "_blank" || a.hasAttribute("download") || e.ctrlKey || e.metaKey || e.shiftKey || e.button !== 0) return;
  const href = a.getAttribute("href");
  if (href.startsWith("/admin")) return; // separate admin application
  if (href.startsWith("/") && !href.startsWith("/api/") && !href.startsWith("/static/")) {
    e.preventDefault();
    const [p, hash] = href.split("#");
    if (hash && (p || "/") === location.pathname + location.search) { history.pushState({}, "", href); scrollToHash(); return; }
    navigate(href);
  }
});

function scrollToHash() {
  const el = location.hash && document.getElementById(decodeURIComponent(location.hash.slice(1)));
  if (!el) return false;
  el.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start" });
  return true;
}

export async function refreshSession() {
  state.session = await get("/api/session");
  return state.session;
}

/** Where "Start" / the logo should take a signed-in user. */
export function homeFor(session) {
  if (!session?.authenticated) return "/login";
  return session.onboarding_done ? "/app" : "/app/setup";
}

// ---------------------------------------------------------------- discovery (one run at a time; shared by topbar + dashboard)
export const discovery = { task: null, listeners: new Set() };
function emitDiscovery() { discovery.listeners.forEach((fn) => { try { fn(discovery.task); } catch { /* ignore */ } }); paintDiscoverBtn(); }
export function onDiscovery(fn) { discovery.listeners.add(fn); return () => discovery.listeners.delete(fn); }
export async function startDiscovery() {
  if (discovery.task && ["queued", "running"].includes(discovery.task.status)) return discovery.task;
  try {
    const t = await post("/api/discovery/run");
    discovery.task = t; emitDiscovery(); pollDiscovery(t.id);
    return t;
  } catch (e) { toast(e.message, "error"); return null; }
}
export function watchDiscovery(task) { if (!task) return; discovery.task = task; emitDiscovery(); pollDiscovery(task.id); }
let discPoll = null;
function pollDiscovery(id) {
  clearTimeout(discPoll);
  const tick = async () => {
    try {
      const t = await get(`/api/tasks/${id}`);
      discovery.task = t; emitDiscovery();
      if (["queued", "running"].includes(t.status)) { discPoll = setTimeout(tick, document.hidden ? 15000 : 3500); return; }
      refreshCounts();
      if (t.status === "succeeded") toast("Discovery finished.", "success");
      else if (t.status === "failed") toast("Discovery failed. Your existing results were kept.", "error");
    } catch { discPoll = setTimeout(tick, 10000); }
  };
  discPoll = setTimeout(tick, 1000);
}

// ---------------------------------------------------------------- app shell
let shell, contentEl, navEl, bellBtn, bannerEl, discoverBtn;

function buildShell() {
  navEl = h("nav", { class: "nav", "aria-label": "Main navigation" });
  const sidebar = h("aside", { class: "sidebar", id: "sidebar" },
    h("a", { class: "brand", href: "/app", "aria-label": "JobPilot dashboard" }, h("span", { class: "brand-mark" }, icon("check", 16)), h("span", { class: "brand-name" }, "JobPilot")),
    navEl,
    h("div", { class: "sidebar-foot" }, h("div", { class: "side-user" }, h("div", { class: "avatar" }, initials(state.session?.user?.name || state.session?.user?.email)),
      h("div", { class: "side-user-text" }, h("div", { class: "small strong truncate" }, state.session?.user?.name || "Your account"),
        h("div", { class: "xs truncate side-muted" }, state.session?.user?.email || "")))));
  discoverBtn = h("button", { class: "btn btn-primary btn-sm topbar-btn", "aria-label": "Run Discovery", onclick: () => startDiscovery() }, icon("search", 16), h("span", { class: "btn-label" }, "Run Discovery"));
  const header = h("header", { class: "header" },
    h("button", { class: "btn btn-ghost btn-icon mobile-only", "aria-label": "Open navigation", "aria-controls": "sidebar", onclick: () => toggleMobileNav(true) }, icon("menu")),
    searchBox(),
    h("div", { class: "header-actions" },
      h("button", { class: "btn btn-sm topbar-btn", "aria-label": "Paste Job URL", onclick: async () => { const { pasteJobUrl } = await import("./pages/paste.js"); pasteJobUrl(); } },
        icon("link", 16), h("span", { class: "btn-label" }, "Paste Job URL")),
      discoverBtn, notificationsButton(), profileMenu()));
  contentEl = h("main", { class: "content", id: "main", tabindex: "-1" });
  bannerEl = h("div", { id: "global-banner" });
  shell = h("div", { class: "shell" }, sidebar, h("div", { class: "main-col" }, bannerEl, header, contentEl));
  mount(app, shell);
  window.addEventListener("offline", () => mount(bannerEl, h("div", { class: "banner warn", role: "alert" }, icon("globe", 16), "You are offline. Changes can't be saved until the connection returns.")));
  window.addEventListener("online", () => paintBanners());
  renderNav();
  paintBanners();
  get("/api/discovery/runs").then((r) => { if (r.running) watchDiscovery(r.running); }).catch(() => {});
}

function initials(s) { return (s || "?").split(/[\s@.]+/).filter(Boolean).slice(0, 2).map((x) => x[0].toUpperCase()).join(""); }

function paintDiscoverBtn() {
  if (!discoverBtn) return;
  const running = discovery.task && ["queued", "running"].includes(discovery.task.status);
  discoverBtn.disabled = !!running;
  discoverBtn.setAttribute("aria-busy", running ? "true" : "false");
  discoverBtn.querySelector(".btn-label").textContent = running ? "Discovery running…" : "Run Discovery";
  discoverBtn.setAttribute("aria-label", running ? "Discovery running" : "Run Discovery");
}

async function paintBanners() {
  if (!bannerEl) return;
  clear(bannerEl);
  try {
    const anns = await get("/api/public/announcements");
    anns.forEach((a) => bannerEl.append(h("div", { class: `announcement ${a.level}`, role: "status" }, icon(a.level === "warning" ? "alert" : "info", 16),
      h("strong", null, a.title), a.body ? h("span", null, " — ", a.body) : null)));
  } catch { /* banners are best-effort */ }
  const u = state.session?.user;
  if (u && !u.email_verified && state.session.config?.email_enabled && !sessionStorage.getItem("jp-verify-dismissed")) {
    const bar = h("div", { class: "banner subtle", role: "status" }, icon("mail", 16), h("span", null, `Verify your email (${u.email}) to protect your account.`),
      h("button", { class: "btn btn-sm", onclick: async () => { const { verifyEmailDialog } = await import("./pages/account.js"); verifyEmailDialog(() => { bar.remove(); refreshSession(); }); } }, "Verify now"),
      h("button", { class: "btn btn-ghost btn-icon btn-sm", "aria-label": "Dismiss for now", onclick: () => { sessionStorage.setItem("jp-verify-dismissed", "1"); bar.remove(); } }, icon("x", 14)));
    bannerEl.append(bar);
  }
}

function toggleMobileNav(open) {
  shell.classList.toggle("nav-open", open);
  const existing = document.querySelector(".backdrop");
  if (open && !existing) document.body.append(h("div", { class: "backdrop", onclick: () => toggleMobileNav(false) }));
  if (!open && existing) existing.remove();
}

function renderNav() {
  if (!navEl) return;
  clear(navEl);
  const path = location.pathname;
  for (const item of NAV) {
    const active = item.exact ? (path === item.path || path.startsWith("/app/jobs/")) : path.startsWith(item.path)
      || (item.path === "/app/settings" && ["/app/activity", "/app/support"].includes(path))
      || (item.path === "/app/applications" && path === "/app/contacts");
    navEl.append(h("a", { href: item.path, "aria-current": active ? "page" : null, title: item.label, onclick: () => toggleMobileNav(false) },
      icon(item.icon, 18), h("span", { class: "nav-label" }, item.label)));
  }
  if (state.session?.is_staff) {
    navEl.append(h("div", { class: "nav-sep" }), h("a", { href: "/admin", title: "Admin panel", class: "nav-admin" }, icon("shield", 18), h("span", { class: "nav-label" }, "Admin panel")));
  }
}

function searchBox() {
  const input = h("input", { type: "search", placeholder: "Search jobs and applications…", "aria-label": "Search", autocomplete: "off" });
  const results = h("div", { class: "search-results", hidden: true, role: "listbox" });
  const wrap = h("div", { class: "search desktop-only" }, icon("search", 16), input, results);
  const run = debounce(async () => {
    const q = input.value.trim();
    if (q.length < 2) { results.hidden = true; return; }
    try {
      const r = await get(`/api/search?q=${encodeURIComponent(q)}`);
      clear(results);
      const add = (label, items, mk) => { if (!items.length) return; results.append(h("div", { class: "group" }, label)); items.forEach((i) => results.append(mk(i))); };
      add("Jobs", r.jobs, (j) => h("a", { href: `/app/jobs/${j.id}`, role: "option" }, `${j.title} — ${j.company || ""}`, h("span", { class: "xs muted" }, ` · ${j.status_label}`)));
      add("Applications", r.applications, (a) => h("a", { href: `/app/applications?open=${a.id}`, role: "option" }, `${a.title} — ${a.company}`));
      add("Contacts", r.contacts, (c) => h("a", { href: `/app/contacts?q=${encodeURIComponent(c.name)}`, role: "option" }, `${c.name}${c.company ? " · " + c.company : ""}`));
      if (!results.childNodes.length) results.append(h("div", { class: "group" }, "No matches"));
      results.hidden = false;
    } catch { results.hidden = true; }
  }, 250);
  input.addEventListener("input", run);
  input.addEventListener("keydown", (e) => {
    const links = [...results.querySelectorAll("a")];
    if (e.key === "ArrowDown" && links.length) { e.preventDefault(); links[0].focus(); }
    if (e.key === "Escape") { results.hidden = true; input.blur(); }
  });
  results.addEventListener("keydown", (e) => {
    const links = [...results.querySelectorAll("a")]; const i = links.indexOf(document.activeElement);
    if (e.key === "ArrowDown") { e.preventDefault(); links[Math.min(i + 1, links.length - 1)]?.focus(); }
    if (e.key === "ArrowUp") { e.preventDefault(); if (i <= 0) input.focus(); else links[i - 1].focus(); }
    if (e.key === "Escape") { results.hidden = true; input.focus(); }
  });
  results.addEventListener("click", () => { results.hidden = true; input.value = ""; });
  document.addEventListener("click", (e) => { if (!wrap.contains(e.target)) results.hidden = true; });
  return wrap;
}

function popoverButton(btn, buildContent) {
  const wrap = h("div", { style: { position: "relative" } }, btn);
  let pop = null;
  const close = () => { pop?.remove(); pop = null; btn.setAttribute("aria-expanded", "false"); };
  btn.setAttribute("aria-haspopup", "true"); btn.setAttribute("aria-expanded", "false");
  btn.addEventListener("click", async (e) => {
    e.stopPropagation();
    if (pop) return close();
    pop = h("div", { class: "popover", role: "dialog" }, loading(1));
    wrap.append(pop); btn.setAttribute("aria-expanded", "true");
    const content = await buildContent(close);
    if (pop) mount(pop, content);
  });
  document.addEventListener("click", (e) => { if (pop && !wrap.contains(e.target)) close(); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && pop) { close(); btn.focus(); } });
  return wrap;
}

function notificationsButton() {
  bellBtn = h("button", { class: "btn btn-ghost btn-icon", "aria-label": "Notifications" }, icon("bell"));
  return popoverButton(bellBtn, async (close) => {
    try {
      const r = await get("/api/notifications");
      const markOne = async (n, row) => { if (n.read) return; await post("/api/notifications/read", { id: n.id }).catch(() => {}); row.classList.remove("unread"); n.read = 1; refreshCounts(); };
      const list = h("div", { class: "list notif-list" }, r.items.length ? r.items.slice(0, 20).map((n) => {
        const row = h("div", { class: `notif ${n.read ? "" : "unread"}` },
          h(n.link ? "a" : "div", { class: "notif-main", href: n.link || null, onclick: () => { markOne(n, row); close(); } },
            h("div", { class: "row", style: { gap: "6px" } }, icon(n.level === "error" || n.level === "warning" ? "alert" : "info", 14), h("strong", { class: "small" }, n.title)),
            n.body ? h("div", { class: "xs text-2" }, n.body) : null,
            h("div", { class: "xs muted" }, fmt.dateTime(n.at))),
          n.read ? null : h("button", { class: "btn btn-ghost btn-icon btn-sm", "aria-label": "Mark as read", title: "Mark as read", onclick: (e) => { e.stopPropagation(); markOne(n, row); e.currentTarget.remove(); } }, icon("check", 14)));
        return row;
      }) : h("div", { class: "empty", style: { padding: "24px" } }, h("p", null, "You're all caught up.")));
      const all = r.unread ? h("button", { class: "btn btn-ghost btn-sm", onclick: async () => { await post("/api/notifications/read"); refreshCounts(); close(); } }, "Mark all as read") : null;
      return h("div", null, h("div", { class: "card-head" }, h("h3", null, "Notifications"), all), list);
    } catch (e) { return errorState(e); }
  });
}

function profileMenu() {
  const u = state.session?.user || {};
  const btn = h("button", { class: "btn btn-ghost btn-icon avatar-btn", "aria-label": "Account menu" }, h("span", { class: "avatar sm" }, initials(u.name || u.email)));
  return popoverButton(btn, (close) => h("div", { class: "menu" },
    h("div", { class: "small", style: { padding: "8px 10px" } }, h("strong", null, u.name || "Your account"), h("div", { class: "xs muted" }, u.email)),
    h("a", { href: "/app/profile", onclick: close }, icon("user", 16), "Profile"),
    h("a", { href: "/app/settings", onclick: close }, icon("settings", 16), "Settings"),
    state.session?.is_staff ? h("a", { href: "/admin" }, icon("shield", 16), "Admin panel") : null,
    h("button", { onclick: async () => { close(); await logout(); } }, icon("logout", 16), "Sign out")));
}

export async function logout({ ask = true } = {}) {
  if (ask && !(await confirmDialog({ title: "Sign out?", message: "You'll need to sign in again to use JobPilot on this device.", confirmLabel: "Sign out" }))) return;
  await post("/api/auth/logout").catch(() => {});
  location.href = "/login";
}

// ---------------------------------------------------------------- header polling & tasks
export async function refreshCounts() {
  if (!shell) return;
  try {
    const n = await get("/api/notifications");
    const dot = bellBtn.querySelector(".badge-dot");
    if (n.unread && !dot) bellBtn.append(h("span", { class: "badge-dot", "aria-label": `${n.unread} unread` }, n.unread > 9 ? "9+" : n.unread));
    else if (dot && !n.unread) dot.remove();
    else if (dot) dot.textContent = n.unread > 9 ? "9+" : n.unread;
  } catch { /* best-effort */ }
}

const activeTasks = new Map();
export function trackTask(id, label) {
  activeTasks.set(id, label);
  const poll = async () => {
    try {
      const t = await get(`/api/tasks/${id}`);
      if (["queued", "running"].includes(t.status)) { activeTasks.set(id, t.message || label); setTimeout(poll, 1500); return; }
      activeTasks.delete(id); refreshCounts();
    } catch { activeTasks.delete(id); }
  };
  setTimeout(poll, 1200);
}

// ---------------------------------------------------------------- inactivity timeout (sessions without "Remember me")
const IDLE_MINUTES = 60;
let idleTimer = null;
function armIdle() {
  clearTimeout(idleTimer);
  if (!state.session?.authenticated || state.session.remember) return;
  idleTimer = setTimeout(async () => {
    sessionStorage.setItem("jp-login-notice", `You were signed out after ${IDLE_MINUTES} minutes of inactivity. Your saved work is kept.`);
    await post("/api/auth/logout").catch(() => {});
    location.href = "/login";
  }, IDLE_MINUTES * 60 * 1000);
}
["click", "keydown", "scroll", "pointermove"].forEach((ev) => window.addEventListener(ev, debounce(armIdle, 1000), { passive: true }));

// ---------------------------------------------------------------- router
export function setTitle(t) { document.title = t ? `${t} · JobPilot` : "JobPilot — Apply where you actually fit"; }

async function route() {
  if (!state.session) return;
  const token = ++state.navToken;
  state.cleanup?.(); state.cleanup = null;
  const path = location.pathname.replace(/\/+$/, "") || "/";
  if (LEGACY[path]) { navigate(LEGACY[path] + (location.search && !LEGACY[path].includes("?") ? location.search : ""), { replace: true }); return; }
  const isApp = path === "/app" || path.startsWith("/app/");
  if (isApp && !state.session.authenticated) {
    navigate(`/login?next=${encodeURIComponent(location.pathname + location.search)}`, { replace: true });
    return;
  }
  const table = isApp ? APP_ROUTES : PUBLIC_ROUTES;
  const match = table.map((r) => ({ r, m: path.match(r.re) })).find((x) => x.m);
  if (isApp && match && !match.r.onboarding && !state.session.onboarding_done) {
    navigate("/app/setup", { replace: true });   // resume the unfinished onboarding step
    return;
  }
  let root;
  if (isApp) {
    if (!shell) { buildShell(); refreshCounts(); }
    renderNav();
    root = contentEl;
    mount(root, loading(4));
  } else {
    shell = null; contentEl = null; navEl = null; bannerEl = null; discoverBtn = null;
    root = app;
  }
  if (!match) {
    setTitle("Not found");
    mount(root, h("div", { class: "empty" }, h("div", { class: "icon-wrap" }, icon("help", 24)), h("h3", null, "Page not found"),
      h("p", null, "This page doesn't exist."), h("a", { class: "btn btn-primary", href: state.session.authenticated ? "/app" : "/" }, "Go home")));
    return;
  }
  try {
    const mod = await import(`./pages/${match.r.page}.js`);
    if (token !== state.navToken) return;
    const ctx = { root, params: match.m.groups || {}, query: new URLSearchParams(location.search), navigate, setTitle, refreshCounts, trackTask,
      isCurrent: () => token === state.navToken, session: state.session, refreshSession, path, match: match.m };
    const cleanup = await mod.render(ctx);
    if (token === state.navToken) state.cleanup = typeof cleanup === "function" ? cleanup : null;
    if (state.navigated && isApp) contentEl.focus({ preventScroll: true });
    state.navigated = true;
    if (!scrollToHash()) window.scrollTo(0, 0);
  } catch (e) {
    if (token !== state.navToken) return;
    console.error(e);
    mount(root, errorState(e, () => route()));
  }
}

// ---------------------------------------------------------------- boot
setUnauthorizedHandler(async () => {
  await refreshSession().catch(() => {});
  if (location.pathname.startsWith("/app") && !state.session?.authenticated) {
    sessionStorage.setItem("jp-login-notice", "Your session expired. Please sign in again — your saved work is kept.");
    navigate(`/login?next=${encodeURIComponent(location.pathname + location.search)}`, { replace: true });
  }
});
setLimitHandler((data) => { toast(data?.detail || "This action isn't available right now.", "warning"); });

(async function boot() {
  try {
    await refreshSession();
  } catch (e) {
    mount(app, h("div", { class: "login-wrap" }, errorState(e, () => location.reload())));
    return;
  }
  route();
  armIdle();
  setInterval(async () => {
    if (shell && document.visibilityState === "visible") {
      refreshCounts();
      try { await refreshSession(); } catch { /* ignore */ }
    }
  }, 60000);
})();
