// Settings (spec Part 16): Preferences & Criteria, Account Security, Data Export, Backup Status, Account Management,
// Theme — plus Activity history and Support (relocated, approved resolution 1). Saving preferences never starts discovery.
import { h, icon, mount, fmt } from "../ui/dom.js";
import { get, put } from "../api.js";
import { callout, errorState, loading, toast, withBusy } from "../ui/components.js";
import { checkGroup, EMP_TYPES, LOCATION_OPTIONS, multiSelect, ROLE_OPTIONS, SENIORITY, WORK_MODES } from "./setup.js";
import { getTheme, setTheme, startDiscovery } from "../main.js";

const TABS = [["preferences", "Preferences & Criteria", "target"], ["security", "Account Security", "shield"], ["data", "Data Export", "download"],
  ["backup", "Backup Status", "layers"], ["account", "Account Management", "user"], ["theme", "Theme", "sun"], ["activity", "Activity", "activity"], ["support", "Support", "help"]];

export async function render(ctx) {
  ctx.setTitle("Settings");
  let tab = (location.hash || "#preferences").slice(1);
  if (!TABS.some(([k]) => k === tab)) tab = "preferences";
  const panel = h("div", { class: "settings-panel", id: "settings-panel", role: "tabpanel" });
  const nav = h("nav", { class: "settings-nav", role: "tablist", "aria-label": "Settings sections" });
  const paintNav = () => mount(nav, TABS.map(([k, l, ic]) => h("button", { role: "tab", "aria-selected": String(k === tab), "aria-controls": "settings-panel",
    onclick: () => { tab = k; history.replaceState({}, "", `/app/settings#${k}`); paintNav(); paint(); } }, icon(ic, 16), h("span", null, l))));
  mount(ctx.root, h("div", { class: "page" }, h("div", { class: "page-head compact" }, h("h1", null, "Settings")), h("div", { class: "settings-layout" }, nav, panel)));

  async function paint() {
    mount(panel, loading(3));
    try { await ({ preferences, security, data, backup, account, theme, activity, support })[tab](); }
    catch (e) { mount(panel, errorState(e, paint)); }
  }

  // ---------------------------------------------------------------- preferences & criteria
  async function preferences() {
    const [p, sched] = await Promise.all([get("/api/preferences"), get("/api/discovery/runs").catch(() => ({ schedule: {} }))]);
    const roles = multiSelect({ id: "s-roles", label: "Target roles", options: ROLE_OPTIONS, values: p.target_roles || [], allowCustom: true, placeholder: "Search or type a role…", onChange: () => paintPriorities() });
    const locs = multiSelect({ id: "s-locs", label: "Preferred locations", options: LOCATION_OPTIONS, values: p.locations || [], allowCustom: true, placeholder: "Search cities…" });
    const modes = checkGroup({ name: "s-modes", label: "Work modes", options: WORK_MODES, values: p.work_modes || [] });
    const types = checkGroup({ name: "s-types", label: "Employment types", options: EMP_TYPES, values: p.employment_types || [] });
    const sen = checkGroup({ name: "s-sen", label: "Seniority", options: SENIORITY, values: p.seniority || [] });
    const fyes = h("input", { type: "radio", name: "s-fresher", checked: p.fresher === true }), fno = h("input", { type: "radio", name: "s-fresher", checked: p.fresher === false });
    let priorities = { ...(p.role_priorities || {}) };
    const prioEl = h("ol", { class: "prio-list" });
    function ordered() {
      const rs = roles.get();
      return [...rs].sort((a, b) => (priorities[a] ?? 99) - (priorities[b] ?? 99) || rs.indexOf(a) - rs.indexOf(b));
    }
    function paintPriorities() {
      const list = ordered();
      mount(prioEl, list.map((r, i) => h("li", null, h("span", { class: "grow small" }, r),
        h("button", { class: "btn btn-ghost btn-icon btn-sm", "aria-label": `Move ${r} up`, disabled: i === 0, onclick: () => { move(list, i, -1); } }, icon("chevronUp", 14)),
        h("button", { class: "btn btn-ghost btn-icon btn-sm", "aria-label": `Move ${r} down`, disabled: i === list.length - 1, onclick: () => { move(list, i, 1); } }, icon("chevronDown", 14)))));
    }
    function move(list, i, d) { const l = [...list]; [l[i], l[i + d]] = [l[i + d], l[i]]; priorities = Object.fromEntries(l.map((r, k) => [r, k + 1])); paintPriorities(); }
    const suggest = h("button", { class: "btn btn-sm btn-ghost", onclick: (e) => withBusy(e.currentTarget, async () => {
      const r = await get("/api/jobs?view=all&page=1&page_size=100");
      const score = {};
      roles.get().forEach((role) => { const t = role.toLowerCase().split(/\W+/).filter(Boolean); score[role] = r.items.filter((j) => ["qualified", "shortlisted"].includes(j.status) && t.every((w) => (j.title || "").toLowerCase().includes(w))).length; });
      const sorted = Object.entries(score).sort((a, b) => b[1] - a[1]);
      priorities = Object.fromEntries(sorted.map(([role], k) => [role, k + 1]));
      paintPriorities();
      toast("Suggested order based on how many recommended jobs match each role. Save to keep it.", "info", { timeout: 6000 });
    }) }, icon("sparkle", 14), "Suggest order");
    const auto = h("input", { type: "checkbox", id: "s-auto", checked: sched.schedule?.enabled !== false });
    const exCos = h("input", { type: "text", id: "s-excos", value: (p.excluded_companies || []).join(", "), placeholder: "Companies to never show, comma-separated" });
    const exKw = h("input", { type: "text", id: "s-exkw", value: (p.excluded_keywords || []).join(", "), placeholder: "Keywords to exclude, comma-separated" });
    const out = h("div", { role: "status" });
    const save = h("button", { class: "btn btn-primary" }, "Save preferences");
    save.addEventListener("click", () => withBusy(save, async () => {
      const body = { target_roles: roles.get(), locations: locs.get(), work_modes: modes.get(), employment_types: types.get(), seniority: sen.get(),
        fresher: fyes.checked ? true : fno.checked ? false : null, role_priorities: Object.fromEntries(ordered().map((r, k) => [r, k + 1])),
        excluded_companies: exCos.value, excluded_keywords: exKw.value };
      if (!body.target_roles.length || !body.work_modes.length || !body.employment_types.length) { mount(out, callout("danger", "Keep at least one target role, work mode and employment type.")); return; }
      try {
        await put("/api/preferences", body);
        await put("/api/settings/schedule", { enabled: auto.checked }).catch(() => {});
        mount(out, callout("success", h("span", null, "Saved. Discovery doesn't start automatically — ", h("button", { class: "linklike", onclick: () => startDiscovery() }, "Run Discovery"), " to apply your new criteria.")));
      } catch (er) { mount(out, callout("danger", er.message)); }
    }));
    paintPriorities();
    mount(panel, h("div", { class: "stack" },
      h("section", { class: "card card-pad stack" }, h("h2", { class: "h3" }, "What you're looking for"), roles.el,
        h("div", { class: "field" }, h("div", { class: "row-between" }, h("span", null, "Role priority"), suggest), prioEl,
          h("span", { class: "hint" }, "Changes the order of equally scored jobs only. It never changes scores or eligibility.")),
        locs.el, h("div", { class: "grid grid-2" }, modes.el, types.el), sen.el,
        h("fieldset", { class: "field" }, h("legend", null, "Fresher"), h("div", { class: "pill-row" }, h("label", { class: "pill-check" }, fyes, h("span", null, "Yes")), h("label", { class: "pill-check" }, fno, h("span", null, "No"))),
          h("span", { class: "hint" }, "Freshers also see roles asking up to 2 years when the posting explicitly welcomes freshers."))),
      h("section", { class: "card card-pad stack" }, h("h2", { class: "h3" }, "Exclusions"),
        h("label", { class: "field", for: "s-excos" }, "Excluded companies", exCos), h("label", { class: "field", for: "s-exkw" }, "Excluded keywords", exKw),
        h("p", { class: "xs muted" }, "Postings asking for fees, unpaid or commission-only work, or sensitive personal data are always flagged.")),
      h("section", { class: "card card-pad stack" }, h("h2", { class: "h3" }, "Matching rules"),
        h("ul", { class: "evidence-list small" }, h("li", null, "Jobs are shown only when they score 4.0/10 or more and must pass every eligibility check. This minimum is fixed."),
          h("li", null, "Recent means originally posted within the last 30 days. Undated jobs are shown separately."),
          h("li", null, "Job sources are managed by JobPilot (official company job boards and Remotive).")),
        h("label", { class: "check", for: "s-auto" }, auto, "Run discovery automatically every 24 hours")),
      out, h("div", null, save)));
  }

  // ---------------------------------------------------------------- reuse the account page in parts
  async function accountPart(part) {
    const mod = await import("./account.js");
    const sub = h("div", { class: "stack" });
    mount(panel, sub);
    await mod.render({ ...ctx, root: sub, part, setTitle: () => {} });
  }
  const security = () => accountPart("security");
  const data = () => accountPart("data");
  const account = () => accountPart("manage");

  async function backup() {
    const hl = await get("/api/health");
    const b = hl.backup || {};
    mount(panel, h("section", { class: "card card-pad stack" }, h("h2", { class: "h3" }, "Backup status"),
      h("dl", { class: "kv" }, h("dt", null, "Automatic backups"), h("dd", null, b.configured ? "On (encrypted, off-site)" : "Not configured on this server"),
        h("dt", null, "Last successful backup"), h("dd", null, b.last_success_at ? fmt.dateTime(b.last_success_at) : "None yet"),
        h("dt", null, "Database"), h("dd", null, hl.database === "ok" ? "Healthy" : "Problem detected")),
      b.configured ? h("p", { class: "small text-2" }, "Your data is backed up automatically a few minutes after changes and at least every 6 hours.")
        : callout("warn", "Backups aren't configured on this server yet, so a server restart could lose recent data. Export your data regularly (Settings → Data Export)."),
      h("p", { class: "xs muted" }, "This shows the current state only; it doesn't guarantee uptime.")));
  }

  function theme() {
    const cur = getTheme();
    const opt = (v, l, d) => h("label", { class: "pill-check big" }, h("input", { type: "radio", name: "theme", value: v, checked: cur === v, onchange: () => { setTheme(v); toast(`Theme: ${l}`, "success"); } }),
      h("span", null, h("strong", null, l), h("span", { class: "xs muted", style: { display: "block" } }, d)));
    mount(panel, h("section", { class: "card card-pad stack" }, h("h2", { class: "h3" }, "Theme"),
      h("div", { class: "pill-row" }, opt("system", "System", "Follows your device"), opt("light", "Light", "Always light"), opt("dark", "Dark", "Always dark")),
      h("p", { class: "xs muted" }, "Saved on this device.")));
  }

  async function activity() {
    const r = await get("/api/activity?page_size=30");
    mount(panel, h("section", { class: "card card-pad stack" }, h("div", { class: "row-between" }, h("h2", { class: "h3" }, "Recent activity"), h("a", { class: "small", href: "/app/activity" }, "Full activity & logs")),
      r.items.length ? h("ul", { class: "timeline" }, r.items.map((e) => h("li", null, h("span", { class: "when" }, fmt.dateTime(e.at)), h("span", { class: "small" }, e.message))))
        : h("p", { class: "small muted" }, "No activity yet.")));
  }

  async function support() {
    mount(panel, h("section", { class: "card card-pad stack" }, h("h2", { class: "h3" }, "Support"),
      h("p", { class: "small text-2" }, "Questions, problems or account recovery — message the JobPilot team."),
      h("div", null, h("a", { class: "btn btn-primary", href: "/app/support" }, icon("help", 16), "Open support"))));
  }

  paintNav();
  await paint();
}
