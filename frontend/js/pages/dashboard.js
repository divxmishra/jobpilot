// Dashboard (spec Part 7): 3 primary + 4 secondary cards that filter in place, discovery progress, ranked job list
// (20 at a time) with expandable details, Paste-URL / Run Discovery in the topbar, analytics + skill gaps below.
import { h, icon, mount, clear, fmt } from "../ui/dom.js";
import { get, post, put, waitTask } from "../api.js";
import { badge, callout, confirmDialog, emptyState, errorState, loading, meter, modal, scoreLabel, scorePill, toast, withBusy, copyButton } from "../ui/components.js";
import { onDiscovery, startDiscovery } from "../main.js";

const PRIMARY = [
  ["recommended", "Recommended Jobs", "checkCircle", "Eligible, verified, 4.0+/10"],
  ["pending", "Pending Verification", "help", "Needs evidence before you apply"],
  ["documents", "Documents Awaiting Review", "file", "Tailored resumes to approve"],
];
const SECONDARY = [
  ["submitted", "Submitted by You", "briefcase"], ["shortlisted", "Shortlisted", "bookmark"],
  ["near_match", "Near Match", "target"], ["rejected", "Rejected / Not Eligible", "xCircle"],
];
const MORE_VIEWS = [["dismissed", "Dismissed"], ["closed", "Closed"], ["older", "Older than 30 days"]];
const MODE = { remote: "Remote", hybrid: "Hybrid", onsite: "On-site" };
const PAGE = 20;

export async function render(ctx) {
  ctx.setTitle("Dashboard");
  const root = ctx.root;
  let view = ctx.query.get("view") || "recommended";
  if (view === "needs_review") view = "pending";
  let dash;
  try { dash = await get("/api/dashboard"); } catch (e) { mount(root, errorState(e, () => render(ctx))); return; }
  if (!ctx.isCurrent()) return;

  const cardsEl = h("div", { class: "dash-cards" });
  const statusEl = h("div", { id: "discovery-status" });
  const listEl = h("section", { class: "dash-list", "aria-live": "polite" });
  const analyticsEl = h("details", { class: "card analytics-panel", id: "analytics" },
    h("summary", null, icon("chart", 18), h("span", null, "Analytics & skill gaps"), h("span", { class: "grow" }), icon("chevronDown", 16)));
  const name = (ctx.session.user?.name || dash.profile?.name || "").split(" ")[0];   // the account name, same as the sidebar and menu
  mount(root, h("div", { class: "page dashboard" },
    h("div", { class: "page-head compact" }, h("div", null, h("h1", null, name ? `Hello, ${name}` : "Dashboard"),
      h("p", { class: "muted small" }, "Jobs where you actually fit — verified, explained and ranked."))),
    statusEl, cardsEl, listEl, analyticsEl));

  // ---------------------------------------------------------------- cards
  function counts() {
    const s = dash.sections;
    return { recommended: s.recommended + s.recommended_undated, pending: s.pending_verification, documents: s.documents_awaiting_review,
      submitted: s.user_submitted, shortlisted: s.shortlisted, near_match: s.near_match, rejected: s.rejected,
      dismissed: s.dismissed, closed: s.closed, older: s.older };
  }
  function paintCards() {
    const c = counts();
    const card = ([key, label, ic, sub], big) => h("button", { class: `stat-card ${big ? "big" : "small"} ${view === key ? "active" : ""}`,
      "aria-pressed": view === key ? "true" : "false", onclick: () => setView(key) },
      h("span", { class: "stat-icon" }, icon(ic, big ? 20 : 16)),
      h("span", { class: "stat-num" }, String(c[key] ?? 0)),
      h("span", { class: "stat-label" }, label), big && sub ? h("span", { class: "stat-sub" }, sub) : null);
    mount(cardsEl, h("div", { class: "stat-row primary" }, PRIMARY.map((x) => card(x, true))),
      h("div", { class: "stat-row secondary" }, SECONDARY.map((x) => card(x, false))));
  }
  function setView(v) {
    view = v;
    history.replaceState({}, "", v === "recommended" ? "/app" : `/app?view=${v}`);
    paintCards(); loadList();
  }

  // ---------------------------------------------------------------- discovery status
  function paintStatus(task) {
    const d = dash.discovery || {};
    const running = task && ["queued", "running"].includes(task.status);
    const parts = [];
    if (running) {
      parts.push(h("div", { class: "disc-run" }, h("div", { class: "row" }, h("span", { class: "spinner", "aria-hidden": "true" }),
        h("strong", null, "Discovery in progress"), h("span", { class: "small muted" }, task.message || "Starting…"),
        h("span", { class: "grow" }), h("span", { class: "small mono" }, `${Math.round((task.progress || 0) * 100)}%`)),
        meter(Math.round((task.progress || 0) * 100), 100), h("p", { class: "xs muted" }, "New results appear below as they arrive.")));
    } else if (d.needs_roles) {
      parts.push(callout("info", h("span", null, "Add at least one target role so discovery knows what to look for. ",
        h("a", { href: "/app/settings#preferences" }, "Set target roles"))));
    } else if (d.last) {
      const st = d.last.stats || {};
      const failed = st.failed_sources || [];
      parts.push(h("div", { class: "disc-last" }, icon(failed.length ? "alert" : "checkCircle", 16),
        h("span", null, `Last discovery ${fmt.ago(d.last.at)}: ${st.new ?? 0} new, ${st.qualified ?? 0} recommended`),
        failed.length ? h("span", { class: "badge b-warning", title: failed.map((f) => `${f.name}: ${f.error}`).join("\n") }, icon("alert", 12),
          `Incomplete coverage · ${failed.length} source${failed.length > 1 ? "s" : ""} unavailable`) : null,
        h("span", { class: "xs muted" }, "Runs automatically every 24 hours")));
      if (st.ai_status === "failed") parts.push(callout("warn", h("span", null, h("strong", null, "AI unavailable — keywords only. "),
        "The last search couldn't reach the AI service, so only keyword matching was used. Results may miss related job titles.")));
      if (st.search_mode) parts.push(h("div", { class: "xs muted" }, `Search: ${st.search_mode}`,
        st.ai_matches != null ? ` · ${st.keyword_matches ?? 0} keyword matches, ${st.ai_matches} more found by AI` : "",
        st.skipped_low_score ? ` · ${st.skipped_low_score} below 4.0/10 not saved` : ""));
      if (failed.length) parts.push(h("details", { class: "xs muted disc-fail" }, h("summary", null, "Which sources failed?"),
        h("ul", null, failed.map((f) => h("li", null, `${f.name}: ${f.error}`)))));
    } else {
      parts.push(h("div", { class: "disc-last" }, icon("search", 16), h("span", null, "No discovery has run yet."),
        h("button", { class: "btn btn-sm btn-primary", onclick: () => startDiscovery() }, "Run Discovery")));
    }
    if (d.scores_outdated && !running) parts.push(callout("info", "Your profile or criteria changed. Scores will be recalculated on the next discovery run."));
    mount(statusEl, h("div", { class: "card disc-card" }, parts));
  }
  let liveTimer = null;
  const offDisc = onDiscovery(async (task) => {
    paintStatus(task);
    const running = task && ["queued", "running"].includes(task.status);
    if (running && !liveTimer) liveTimer = setInterval(() => { if (!document.hidden) refresh(); }, 15000);   // new results every 15 s, paused in hidden tabs
    if (!running && liveTimer) { clearInterval(liveTimer); liveTimer = null; refresh(); }
  });
  async function refresh() {
    try { dash = await get("/api/dashboard"); if (!ctx.isCurrent()) return; paintCards(); paintStatus(dash.discovery?.running); loadList(true); } catch { /* keep current view */ }
  }

  // ---------------------------------------------------------------- list
  let page = 1, items = [];
  async function loadList(soft = false) {
    page = 1; items = [];
    if (!soft) mount(listEl, loading(3));
    try {
      if (view === "documents") return paintDocuments();
      if (view === "submitted") return paintSubmitted();
      const jobView = view === "pending" ? "pending" : view;
      const r = await get(`/api/jobs?view=${jobView}&page=1&page_size=${PAGE}`);
      items = r.items;
      let undated = null;
      if (view === "recommended") undated = await get(`/api/jobs?view=recommended_undated&page=1&page_size=${PAGE}`);
      if (!ctx.isCurrent()) return;
      paintJobs(r, undated);
    } catch (e) { mount(listEl, errorState(e, () => loadList())); }
  }

  function viewTitle() {
    return ({ recommended: "Recommended Jobs", pending: "Pending Verification", near_match: "Near Match", rejected: "Rejected / Not Eligible",
      shortlisted: "Shortlisted", dismissed: "Dismissed", closed: "Closed", older: "Older than 30 days" })[view] || "Jobs";
  }
  function viewHint() {
    return ({ pending: "Apply stays disabled until verification passes.", near_match: "Eligible, but below the 4.0/10 minimum. Not recommended.",
      rejected: "These failed a hard requirement — the exact reason is shown on each job.", closed: "Closure was verified on the source.",
      older: "Matches whose original posting date is more than 30 days ago.", dismissed: "Hidden from recommendations. History is kept." })[view];
  }

  function listHead(total) {
    return h("div", { class: "list-head" }, h("h2", null, viewTitle(), h("span", { class: "count-chip" }, String(total))),
      h("div", { class: "row wrap", style: { gap: "6px" } }, MORE_VIEWS.map(([k, l]) => h("button", { class: `fchip ${view === k ? "active" : ""}`, onclick: () => setView(k) }, l))));
  }

  function paintJobs(r, undated) {
    const block = h("div", { class: "stack" });
    const more = h("div");
    const addMore = () => {
      clear(more);
      if (r.has_more) more.append(h("button", { class: "btn btn-block", onclick: (e) => withBusy(e.currentTarget, async () => {
        page += 1;
        const nx = await get(`/api/jobs?view=${view}&page=${page}&page_size=${PAGE}`);
        nx.items.forEach((j) => block.append(jobCard(j)));
        r = nx; addMore();
      }) }, "Load 20 more"));
    };
    r.items.forEach((j) => block.append(jobCard(j)));
    addMore();
    const parts = [listHead(r.total + (undated?.total || 0))];
    if (viewHint()) parts.push(h("p", { class: "small muted" }, viewHint()));
    if (!r.items.length && !(undated?.items?.length)) parts.push(zeroState());
    else parts.push(block, more);
    if (undated?.items?.length) {
      parts.push(h("h3", { class: "section-sub" }, icon("help", 16), "Posting date unknown", h("span", { class: "count-chip" }, String(undated.total))),
        h("p", { class: "xs muted" }, "Eligible and verified open, but the source didn't state when it was posted. Not counted as recent."),
        h("div", { class: "stack" }, undated.items.map((j) => jobCard(j))));
    }
    mount(listEl, ...parts);
  }

  function zeroState() {
    if (view !== "recommended") return emptyState({ icon: "inbox", title: "Nothing here", body: "Jobs appear here after discovery or when you paste a job URL." });
    const box = h("div", { class: "card zero" }, h("h3", null, "No qualifying jobs right now"),
      h("p", { class: "small text-2" }, "That's a valid result — JobPilot never lowers the 4.0/10 minimum or relaxes eligibility rules."));
    suggestions().then((sug) => { if (sug) box.append(sug); });
    return box;
  }

  async function suggestions() {
    try {
      const [prefs, near] = await Promise.all([get("/api/preferences"), get(`/api/jobs?view=near_match&page=1&page_size=50`)]);
      const out = [];
      const titles = {};
      near.items.forEach((j) => { const t = (j.title || "").replace(/\s*\(.*?\)\s*/g, " ").trim(); if (t) titles[t] = (titles[t] || 0) + 1; });
      const have = new Set((prefs.target_roles || []).map((x) => x.toLowerCase()));
      const adj = Object.entries(titles).filter(([t]) => !have.has(t.toLowerCase())).sort((a, b) => b[1] - a[1]).slice(0, 3);
      adj.forEach(([t, n]) => out.push({ text: `Add "${t}" as a target role`, why: `${n} near-match job${n > 1 ? "s" : ""} had this title — it's adjacent to your experience.`,
        apply: { target_roles: [...(prefs.target_roles || []), t] } }));
      if (!(prefs.work_modes || []).includes("remote")) out.push({ text: "Include remote roles", why: "Remote roles open to India widen the pool without changing your eligibility rules.", apply: { work_modes: [...prefs.work_modes, "remote"] } });
      if (!(prefs.locations || []).some((l) => /anywhere in india/i.test(l))) out.push({ text: "Add \"Anywhere in India\"", why: "Your current locations may be filtering out otherwise eligible on-site/hybrid roles.", apply: { locations: [...(prefs.locations || []), "Anywhere in India"] } });
      if (!(prefs.employment_types || []).includes("contract")) out.push({ text: "Include contract roles", why: "Contract roles are often open to the same skill set.", apply: { employment_types: [...prefs.employment_types, "contract"] } });
      if (!out.length) return null;
      return h("div", { class: "stack" }, h("h4", null, "Suggestions (nothing changes without your approval)"),
        out.slice(0, 4).map((s) => h("div", { class: "suggest" }, h("div", null, h("strong", { class: "small" }, s.text), h("div", { class: "xs muted" }, s.why)),
          h("button", { class: "btn btn-sm", onclick: async (e) => {
            if (!(await confirmDialog({ title: "Update your preferences?", message: `${s.text}. Your criteria will be saved; run discovery afterwards to see new results.`, confirmLabel: "Update preferences" }))) return;
            await withBusy(e.currentTarget, async () => { await put("/api/preferences", s.apply); toast("Preferences updated. Run Discovery to search again.", "success"); });
          } }, "Apply"))));
    } catch { return null; }
  }

  async function paintDocuments() {
    const rows = (await get("/api/resumes")).filter((r) => r.status === "draft");
    if (!ctx.isCurrent()) return;
    mount(listEl, listHead(rows.length), rows.length ? h("div", { class: "stack" }, rows.map((r) => h("div", { class: "card row doc-row" },
      icon("file", 18), h("div", { class: "grow" }, h("strong", null, r.display_name), h("div", { class: "xs muted" }, `Generated ${fmt.ago(r.created_at)} · ${r.truthful ? "Truthfulness check passed" : "Has unsupported claims — edit before approving"}`)),
      badge("draft"), h("a", { class: "btn btn-sm btn-primary", href: `/app/resumes/${r.id}` }, "Review")))) :
      emptyState({ icon: "file", title: "No documents awaiting review", body: "Tailored resumes you generate appear here until you approve them." }));
  }

  async function paintSubmitted() {
    const r = await get("/api/applications");
    const rows = r.items.filter((a) => !["prepared", "withdrawn"].includes(a.status));
    if (!ctx.isCurrent()) return;
    mount(listEl, listHead(rows.length), rows.length ? h("div", { class: "stack" }, rows.map((a) => h("a", { class: "card row doc-row", href: `/app/applications?open=${a.id}` },
      icon("briefcase", 18), h("div", { class: "grow" }, h("strong", null, a.title), h("div", { class: "xs muted" }, `${a.company} · applied ${a.applied_on ? fmt.date(a.applied_on) : "—"}`)),
      badge(a.status, a.status_label)))) : emptyState({ icon: "briefcase", title: "No submitted applications yet", body: "Applications you confirm as submitted appear here." }));
  }

  // ---------------------------------------------------------------- job card (compact, expandable)
  function jobCard(j) {
    const details = h("div", { class: "jc-details", hidden: true });
    const toggle = h("button", { class: "btn btn-ghost btn-sm jc-toggle", "aria-expanded": "false" }, "Details", icon("chevronDown", 14));
    const card = h("article", { class: `card jc ${j.status}` },
      h("div", { class: "jc-main" },
        scorePill(j.match_score),
        h("div", { class: "jc-body" },
          h("div", { class: "jc-title" }, h("strong", null, j.title || "Untitled role"), h("span", { class: "muted" }, " · ", j.company || "Unknown company")),
          h("div", { class: "jc-meta" },
            h("span", null, icon("map", 13), j.location || "Location not stated"),
            j.work_mode && MODE[j.work_mode] ? h("span", null, MODE[j.work_mode]) : null,
            j.employment_type ? h("span", null, fmt.cap(j.employment_type)) : null,
            h("span", null, icon("clock", 13), j.posted_at ? `Posted ${fmt.ago(j.posted_at)}` : "Posting date unknown"),
            h("span", null, icon("rupee", 13), j.salary_text || "Salary Not Disclosed")),
          h("div", { class: "jc-tags" }, h("span", { class: "small strong" }, scoreLabel(j.match_score)), badge(j.status, j.status_label), verificationBadge(j),
            j.found_by === "ai" ? h("span", { class: "badge b-outline", title: j.found_reason || "AI judged this title relevant to your target roles" }, icon("sparkle", 12), "Found by AI") : null)),
        toggle),
      details);
    toggle.addEventListener("click", async () => {
      const open = details.hidden;
      details.hidden = !open; toggle.setAttribute("aria-expanded", String(open));
      toggle.querySelector("svg")?.replaceWith(icon(open ? "chevronUp" : "chevronDown", 14));
      if (open && !details.dataset.loaded) {
        mount(details, loading(2));
        try { const full = await get(`/api/jobs/${j.id}`); details.dataset.loaded = "1"; mount(details, jobDetails(full, card)); }
        catch (e) { mount(details, errorState(e)); }
      }
    });
    return card;
  }

  function verificationBadge(j) {
    if (["expired"].includes(j.status) || ["closed", "not_found", "expired"].includes(j.page_status)) return h("span", { class: "badge b-danger" }, icon("xCircle", 12), "Verification failed");
    if (["qualified", "shortlisted"].includes(j.status) || (j.page_status === "active" && !["needs_review", "new"].includes(j.status)))
      return h("span", { class: "badge b-success" }, icon("shield", 12), "Verified");
    return h("span", { class: "badge b-warning" }, icon("help", 12), "Verification pending");
  }

  function jobDetails(j, card) {
    const m = j.match || {};
    const gates = j.eligibility?.gates || [];
    const fails = gates.filter((g) => g.result === "fail");
    const pending = gates.filter((g) => g.result === "needs_verification");
    const domain = (m.components || []).find((c) => c.id === "domain");
    const recommended = ["qualified", "shortlisted"].includes(j.status);
    const link = j.apply_url || j.source_url;
    const canTailor = recommended;   // every Recommended job can be tailored (truthfully, from confirmed facts)
    const app = j.application;
    const actions = h("div", { class: "jc-actions" },
      recommended ? (j.status === "shortlisted"
        ? h("button", { class: "btn btn-sm", onclick: (e) => withBusy(e.currentTarget, () => decide(j, "reset", card)) }, icon("bookmark", 14), "Unsave")
        : h("button", { class: "btn btn-sm", onclick: (e) => withBusy(e.currentTarget, () => decide(j, "shortlist", card)) }, icon("bookmark", 14), "Save")) : null,
      j.status === "dismissed" ? h("button", { class: "btn btn-sm", onclick: (e) => withBusy(e.currentTarget, () => decide(j, "reset", card)) }, "Restore")
        : h("button", { class: "btn btn-sm btn-ghost", onclick: (e) => withBusy(e.currentTarget, () => decide(j, "dismiss", card)) }, icon("x", 14), "Dismiss"),
      h("span", { class: "grow" }),
      h("button", { class: "btn btn-sm", disabled: !canTailor, title: canTailor ? "Generate a truthful tailored resume" : "Available once a job is Recommended (eligible and verified)",
        onclick: (e) => withBusy(e.currentTarget, () => tailor(j)) }, icon("sparkle", 14), "Tailor Resume"),
      app ? h("a", { class: "btn btn-sm btn-primary", href: `/app/applications?open=${app.id}` }, "View application")
        : h("button", { class: "btn btn-sm btn-primary", disabled: !(recommended && link), title: !link ? "No Application Link" : recommended ? "Open the official application page" : "Apply is disabled until eligibility and verification pass",
          onclick: (e) => withBusy(e.currentTarget, () => apply(j, link)) }, icon("external", 14), link ? "Apply" : "No Application Link"));
    return h("div", { class: "stack" },
      fails.length ? callout("danger", h("div", null, h("strong", null, "Not eligible: "), fails.map((g) => `${g.label} — ${g.detail}`).join("; "))) : null,
      pending.length ? callout("warn", h("div", null, h("strong", null, "Pending verification"), h("ul", { class: "evidence-list" }, pending.map((g) => h("li", null, `${g.label}: ${g.detail}`, g.evidence ? h("div", { class: "xs muted" }, `Evidence: "${g.evidence.slice(0, 200)}"`) : null))))) : null,
      h("div", { class: "jc-grid" },
        h("div", null, h("h4", null, "Score breakdown"), h("div", { class: "breakdown compact" }, (m.components || []).filter((c) => c.id !== "domain").map((c) => h("div", { class: "bd-row" },
          h("span", { class: "small" }, c.label), c.applicable ? meter(c.points, c.weight, c.points / c.weight >= 0.85 ? "ok" : c.points / c.weight >= 0.5 ? "warn" : "bad") : h("span", { class: "xs muted" }, "n/a"),
          h("span", { class: "pts xs" }, c.applicable ? `${Math.round(c.points * 10) / 10}/${c.weight}` : ""))))),
        h("div", null, h("h4", null, "Skills"),
          h("div", { class: "xs muted" }, "Matched"), h("div", { class: "tags" }, (m.matched_skills || []).length ? m.matched_skills.map((s) => h("span", { class: "tag ok" }, s.skill)) : h("span", { class: "xs muted" }, "None")),
          h("div", { class: "xs muted mt-2" }, "Missing"), h("div", { class: "tags" }, [...(m.missing_required || []).map((s) => h("span", { class: "tag bad", title: "Required" }, s.skill)),
            ...(m.missing_preferred || []).map((s) => h("span", { class: "tag", title: "Preferred" }, s.skill))].slice(0, 16).concat((m.missing_required || []).length + (m.missing_preferred || []).length ? [] : [h("span", { class: "xs muted" }, "None")])),
          h("h4", { class: "mt-3" }, "Career alignment"), h("p", { class: "small text-2" }, domain ? domain.detail : "Not enough information", h("span", { class: "xs muted" }, " (shown separately; not part of the score)")))),
      h("div", { class: "jc-grid" },
        h("div", null, h("h4", null, "Eligibility"), h("ul", { class: "gate-list" }, gates.filter((g) => g.result !== "unknown").map((g) => h("li", { class: `g-${g.result}` }, badge(g.result), h("span", { class: "small" }, ` ${g.label}: ${g.detail}`))))),
        h("div", null, h("h4", null, "Verification & sources"),
          j.found_by === "ai" ? h("p", { class: "small" }, icon("sparkle", 12), " Found by AI: ", j.found_reason || "relevant to your target roles") : null,
          h("p", { class: "small text-2" }, j.page_status_detail || "Not verified yet", j.verified_at ? h("span", { class: "xs muted" }, ` · checked ${fmt.ago(j.verified_at)}`) : null),
          h("ul", { class: "src-list" }, [j.source_url, ...(j.alt_urls || [])].filter(Boolean).map((u) => h("li", null, h("a", { href: u, target: "_blank", rel: "noopener noreferrer" }, icon("external", 12), new URL(u).hostname)))),
          !j.extraction_complete ? h("p", { class: "xs warn-text" }, icon("alert", 12), " Incomplete description: missing ", (j.missing_fields || []).join(", ")) : null)),
      notesPanel("job", j.id),
      h("div", { class: "row small" }, h("a", { href: `/app/jobs/${j.id}` }, "Full details & requirement checks"), h("span", { class: "muted" }, " · "),
        h("a", { href: `/app/contacts?job=${j.id}` }, `Contacts${(j.contacts || []).length ? ` (${j.contacts.length})` : ""}`)),
      actions);
  }

  async function decide(j, decision, card) {
    const r = await post(`/api/jobs/${j.id}/decision`, { decision });
    toast(decision === "shortlist" ? "Saved to Shortlisted." : decision === "dismiss" ? "Dismissed. You can find it under Dismissed." : "Updated.", "success");
    if (decision !== "shortlist" || view !== "recommended") card.remove();
    dash = await get("/api/dashboard"); paintCards();
    return r;
  }

  async function tailor(j) {
    const t = await post(`/api/jobs/${j.id}/resumes`);
    toast("Generating a truthful tailored resume…", "info");
    const done = await waitTask(t.id, () => {});
    if (done.status !== "succeeded") throw new Error(done.error || "Resume generation failed");
    ctx.navigate(`/app/resumes/${done.result.resume_id}`);
  }

  async function apply(j, link) {
    // Open the tab synchronously from the click (popup blockers), without "noopener" — that makes window.open return
    // null and used to leave an extra blank tab. Cut the opener link by hand instead (same protection).
    const win = window.open("", "_blank");
    if (win) win.opener = null;
    let a;
    try { a = await post("/api/applications", { job_id: j.id }); }
    catch (e) { win?.close(); throw e; }
    if (win) win.location.replace(link); else window.open(link, "_blank", "noopener");
    applyDialog(a);
  }

  function applyDialog(a) {
    const values = h("div", { class: "stack" }, loading(1));
    get(`/api/applications/${a.id}/copy-details`).then((r) => mount(values, Object.keys(r.values).length ? h("div", { class: "copy-grid" },
      Object.entries(r.values).map(([k, v]) => h("div", { class: "copy-row" }, h("span", { class: "xs muted" }, fmt.cap(k.replace(/_/g, " "))), h("span", { class: "small mono truncate" }, v), copyButton(() => v, "")))) :
      h("p", { class: "small muted" }, r.message || "No confirmed details yet."))).catch(() => clear(values));
    const m = modal({ title: "Application Started", body: h("div", { class: "stack" },
      h("p", { class: "small" }, `The official application page for ${a.title} at ${a.company} opened in a new tab. JobPilot never submits for you.`),
      h("h4", null, "Your confirmed details (copy as needed)"), values,
      callout("info", "When you've submitted the application on the employer's site, confirm it below. Until then it stays as Application Started.")),
      footer: [h("button", { class: "btn", onclick: () => m.close() }, "Later"),
        h("button", { class: "btn btn-primary", onclick: async (e) => withBusy(e.currentTarget, async () => {
          await fetchPatch(a.id); m.close(); toast("Marked as Applied.", "success"); dash = await get("/api/dashboard"); paintCards();
        }) }, "I have submitted this application")] });
  }
  async function fetchPatch(id) { const { patch } = await import("../api.js"); return patch(`/api/applications/${id}`, { status: "applied" }); }

  // ---------------------------------------------------------------- analytics (collapsed by default)
  analyticsEl.addEventListener("toggle", () => { if (analyticsEl.open && !analyticsEl.dataset.loaded) { analyticsEl.dataset.loaded = "1"; paintAnalytics("30d"); } });
  if (location.hash === "#analytics") { analyticsEl.open = true; }
  async function paintAnalytics(range, start, end) {
    const body = analyticsEl.querySelector(".an-body") || h("div", { class: "an-body" });
    analyticsEl.append(body);
    mount(body, loading(2));
    try {
      const qs = range === "custom" ? `range=custom&start=${start}&end=${end}` : `range=${range}`;
      const [a, rm] = await Promise.all([get(`/api/analytics/summary?${qs}`), get("/api/roadmap").catch(() => null)]);
      const sel = h("select", { "aria-label": "Date range" }, [["7d", "Last 7 days"], ["30d", "Last 30 days"], ["90d", "Last 90 days"], ["all", "All time"], ["custom", "Custom…"]]
        .map(([v, l]) => h("option", { value: v, selected: v === range }, l)));
      const s = h("input", { type: "date", value: start || a.range.start, "aria-label": "Start date" }), e2 = h("input", { type: "date", value: end || a.range.end, "aria-label": "End date" });
      const custom = h("div", { class: "row", hidden: range !== "custom" }, s, e2, h("button", { class: "btn btn-sm", onclick: () => paintAnalytics("custom", s.value, e2.value) }, "Apply"));
      sel.addEventListener("change", () => { if (sel.value === "custom") custom.hidden = false; else paintAnalytics(sel.value); });
      const t = a.totals;
      const tile = (n, l) => h("div", { class: "an-tile" }, h("span", { class: "an-num" }, String(n)), h("span", { class: "xs muted" }, l));
      const bars = (rows, key) => { const max = Math.max(1, ...rows.map((r) => r[key])); return h("div", { class: "bars" }, rows.slice(-12).map((r) => h("div", { class: "bar", title: `${r.period}: ${r[key]}` }, h("span", { style: { height: `${(r[key] / max) * 100}%` } }), h("em", null, r.period.slice(-3))))); };
      const gaps = (rm?.skills || []).slice(0, 5);
      mount(body, h("div", { class: "row wrap" }, sel, custom),
        h("div", { class: "an-tiles" }, tile(t.jobs_discovered, "Jobs discovered"), tile(t.applications_submitted, "Applications submitted"), tile(t.interviews, "Interviews"), tile(t.offers, "Offers"), tile(t.rejections, "Rejections")),
        h("div", { class: "jc-grid" }, h("div", null, h("h4", null, "Weekly activity (jobs discovered)"), a.weekly.length ? bars(a.weekly, "discovered") : h("p", { class: "xs muted" }, "No activity in this range.")),
          h("div", null, h("h4", null, "Monthly applications"), a.monthly.length ? bars(a.monthly, "applied") : h("p", { class: "xs muted" }, "No applications in this range."))),
        h("h4", null, "Top skill gaps", h("a", { class: "xs", href: "/app/resumes#skills", style: { marginLeft: "8px" } }, "Full roadmap")),
        gaps.length ? h("ul", { class: "gap-list" }, gaps.map((g) => h("li", null, h("strong", { class: "small" }, g.skill), h("span", { class: "xs muted" }, ` — ${g.why || `missing in ${g.jobs_mentioning} recent jobs`}`),
          (g.resources || []).map((r) => h("a", { class: "xs", href: r.url, target: "_blank", rel: "noopener noreferrer", style: { marginLeft: "8px" } }, icon("external", 11), r.title))))) :
          h("p", { class: "xs muted" }, rm?.message || "Skill gaps appear after a few jobs have been evaluated."));
    } catch (e) { mount(body, errorState(e)); }
  }

  paintCards();
  paintStatus(dash.discovery?.running);
  await loadList();
  const onJobs = () => refresh();
  window.addEventListener("jp:jobs-changed", onJobs);
  return () => { offDisc(); if (liveTimer) clearInterval(liveTimer); window.removeEventListener("jp:jobs-changed", onJobs); };
}

// ---------------------------------------------------------------- private notes (jobs & applications)
export function notesPanel(type, id) {
  const list = h("div", { class: "stack" });
  const input = h("textarea", { rows: 2, placeholder: "Add a private note…", "aria-label": "New note", maxlength: 5000 });
  const load = async () => {
    try {
      const r = await get(`/api/notes/${type}/${id}`);
      mount(list, r.items.map((n) => noteRow(n)));
    } catch { clear(list); }
  };
  const noteRow = (n) => {
    const text = h("p", { class: "small", style: { whiteSpace: "pre-wrap", margin: 0 } }, n.body);
    const row = h("div", { class: "note" }, text, h("div", { class: "row xs muted" }, fmt.ago(n.updated_at), h("span", { class: "grow" }),
      h("button", { class: "linklike xs", onclick: () => {
        const ed = h("textarea", { rows: 2 }, n.body); ed.value = n.body;
        mount(row, ed, h("div", { class: "row" }, h("button", { class: "btn btn-sm btn-primary", onclick: async (e) => withBusy(e.currentTarget, async () => { await put(`/api/notes/item/${n.id}`, { body: ed.value }); load(); }) }, "Save"),
          h("button", { class: "btn btn-sm", onclick: load }, "Cancel")));
      } }, "Edit"),
      h("button", { class: "linklike xs danger-text", onclick: async () => { if (await confirmDialog({ title: "Delete note?", message: "This note will be removed.", confirmLabel: "Delete", danger: true })) { const { del } = await import("../api.js"); await del(`/api/notes/item/${n.id}`); load(); } } }, "Delete")));
    return row;
  };
  load();
  return h("details", { class: "notes-panel" }, h("summary", { class: "small" }, icon("note", 14), " Private notes"),
    list, input, h("button", { class: "btn btn-sm", onclick: async (e) => { if (!input.value.trim()) return; await withBusy(e.currentTarget, async () => { await post(`/api/notes/${type}/${id}`, { body: input.value.trim() }); input.value = ""; load(); }); } }, "Add note"));
}
