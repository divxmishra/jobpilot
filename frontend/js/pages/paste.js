// Paste Job URL (spec Part 10): analyse only; nothing is saved unless the user clicks Save.
// If the page can't be read, the user can paste the description instead. Never added to Applications.
import { h, icon, mount, clear } from "../ui/dom.js";
import { post } from "../api.js";
import { badge, callout, loading, modal, scoreLabel, scorePill, toast, withBusy } from "../ui/components.js";

export function pasteJobUrl() {
  const url = h("input", { type: "url", id: "pj-url", placeholder: "https://company.com/careers/job/123", autocomplete: "off", required: true });
  const out = h("div", { class: "stack", "aria-live": "polite" });
  const go = h("button", { class: "btn btn-primary" }, "Analyse");
  let last = null;   // what was analysed: {url} or {description,title,company,url}
  const m = modal({ title: "Paste Job URL", wide: true,
    body: h("div", { class: "stack" },
      h("label", { class: "field", for: "pj-url" }, "Job posting link", url, h("span", { class: "hint" }, "We analyse it against your confirmed profile. Nothing is saved unless you choose Save.")),
      out),
    footer: [h("button", { class: "btn", onclick: () => m.close() }, "Close"), go] });
  const analyse = (e) => withBusy(go, async () => {
    e?.preventDefault?.();
    const u = url.value.trim();
    if (!/^https?:\/\//i.test(u)) { mount(out, callout("danger", "Enter a full link starting with https://")); return; }
    mount(out, loading(2));
    try { last = { url: u }; show(await post("/api/jobs/analyze", { url: u })); }
    catch (er) { mount(out, callout("danger", er.message)); }
  });
  go.addEventListener("click", analyse);
  url.addEventListener("keydown", (e) => { if (e.key === "Enter") analyse(e); });
  url.focus();

  function describeForm(prefillUrl, message) {
    const title = h("input", { id: "pj-title", placeholder: "Job title" });
    const company = h("input", { id: "pj-company", placeholder: "Company" });
    const desc = h("textarea", { id: "pj-desc", rows: 8, placeholder: "Paste the full job description here (at least 200 characters)…" });
    const btn = h("button", { class: "btn btn-primary" }, "Analyse description");
    btn.addEventListener("click", () => withBusy(btn, async () => {
      if (desc.value.trim().length < 200) { toast("Paste the full description (at least 200 characters).", "warning"); return; }
      last = { url: prefillUrl || null, description: desc.value.trim(), title: title.value.trim() || null, company: company.value.trim() || null };
      try { show(await post("/api/jobs/analyze-text", last)); } catch (er) { toast(er.message, "error"); }
    }));
    return h("div", { class: "stack" }, callout("warn", message || "We couldn't read this page."),
      h("div", { class: "form-grid" }, h("label", { class: "field", for: "pj-title" }, "Job title", title), h("label", { class: "field", for: "pj-company" }, "Company", company)),
      h("label", { class: "field", for: "pj-desc" }, "Job description", desc,
        h("span", { class: "hint" }, "Only what you paste is analysed. JobPilot never invents requirements.")), btn);
  }

  function show(a) {
    if (a.needs_description) { mount(out, describeForm(a.url, a.message)); return; }
    if (a.needs_profile) { mount(out, callout("info", h("span", null, a.message, " ", h("a", { href: "/app/profile", onclick: () => m.close() }, "Go to Profile")))); return; }
    const mt = a.match || {};
    const gates = a.eligibility?.gates || [];
    const fails = gates.filter((g) => g.result === "fail"), pend = gates.filter((g) => g.result === "needs_verification");
    const domain = (mt.components || []).find((c) => c.id === "domain");
    const save = h("button", { class: "btn btn-primary" }, icon("bookmark", 14), "Save");
    save.addEventListener("click", () => withBusy(save, async () => {
      const r = await post("/api/jobs/save-analyzed", last);
      toast(r.recommended ? "Saved to Recommended Jobs." : `Saved under ${r.job.status_label}. It isn't added to Recommended Jobs because it doesn't pass every rule.`, r.recommended ? "success" : "info", { timeout: 7000 });
      m.close();
      window.dispatchEvent(new CustomEvent("jp:jobs-changed"));
    }));
    mount(out,
      h("div", { class: "row analyse-head" }, scorePill(a.score, { big: true }),
        h("div", { class: "grow" }, h("strong", null, a.job?.title || "Untitled role"), h("div", { class: "small muted" }, a.job?.company || "Company not stated"),
          h("div", { class: "row", style: { gap: "6px", marginTop: "4px" } }, h("span", { class: "small strong" }, scoreLabel(a.score)), badge(a.status, a.status_label),
            a.ai_used ? h("span", { class: "badge b-outline" }, icon("sparkle", 12), "AI-assisted") : h("span", { class: "badge b-outline" }, "Deterministic analysis")))),
      fails.length ? callout("danger", "Not eligible: " + fails.map((g) => `${g.label} — ${g.detail}`).join("; ")) : null,
      pend.length ? callout("warn", "Needs verification: " + pend.map((g) => `${g.label} — ${g.detail}`).join("; ")) : null,
      !fails.length && !pend.length && a.status === "near_match" ? callout("info", a.reason) : null,
      h("div", { class: "jc-grid" },
        h("div", null, h("h4", null, "Matched skills"), h("div", { class: "tags" }, (mt.matched_skills || []).map((s) => h("span", { class: "tag ok" }, s.skill)))),
        h("div", null, h("h4", null, "Missing skills"), h("div", { class: "tags" }, [...(mt.missing_required || []).map((s) => h("span", { class: "tag bad" }, s.skill)), ...(mt.missing_preferred || []).map((s) => h("span", { class: "tag" }, s.skill))]))),
      h("p", { class: "small text-2" }, h("strong", null, "Career alignment: "), domain?.detail || "Not enough information"),
      h("p", { class: "xs muted" }, "Verification: ", a.job?.page_status_detail || "Not verified"),
      h("div", { class: "row" }, h("span", { class: "grow xs muted" }, a.recommendable ? "Passes every rule — Save adds it to Recommended Jobs." : "Save keeps it under its category; it won't be added to Recommended Jobs."), save));
  }
}
