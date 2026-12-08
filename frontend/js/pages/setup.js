// Onboarding (spec Part 5). Step 1: Universal Resume Upload + one editable review page.
// Step 2: Criteria & Preferences. Drafts autosave; Back works; finishing starts discovery and opens the Dashboard.
import { h, icon, mount, clear } from "../ui/dom.js";
import { get, post, put } from "../api.js";
import { callout, errorState, loading, toast, withBusy } from "../ui/components.js";
import { comparisonView, resumeUploader, reviewEditor } from "./profile_editor.js";
import { watchDiscovery } from "../main.js";

export const ROLE_OPTIONS = ["Software Engineer", "Backend Engineer", "Frontend Engineer", "Full Stack Developer", "Python Developer", "Java Developer",
  "Data Analyst", "Data Scientist", "Data Engineer", "Machine Learning Engineer", "AI Engineer", "DevOps Engineer", "Cloud Engineer",
  "Site Reliability Engineer", "Mobile Developer", "Android Developer", "iOS Developer", "QA Engineer", "Test Automation Engineer",
  "Business Analyst", "Product Manager", "Product Analyst", "UI/UX Designer", "Security Analyst", "Network Engineer", "Technical Support Engineer",
  "Database Administrator", "Embedded Engineer", "Solutions Engineer", "Sales Engineer"];
export const LOCATION_OPTIONS = ["Anywhere in India", "Bengaluru", "Hyderabad", "Pune", "Mumbai", "Chennai", "Delhi NCR", "Gurugram", "Noida",
  "Kolkata", "Ahmedabad", "Jaipur", "Kochi", "Chandigarh", "Indore", "Coimbatore", "Thiruvananthapuram", "Bhubaneswar", "Lucknow", "Nagpur"];
export const WORK_MODES = [["remote", "Remote"], ["hybrid", "Hybrid"], ["onsite", "On-site"]];
export const EMP_TYPES = [["full-time", "Full-time"], ["internship", "Internship"], ["contract", "Contract"], ["part-time", "Part-time"]];
export const SENIORITY = [["intern", "Internship"], ["entry", "Entry-level"], ["junior", "Junior"], ["mid", "Mid-level"], ["senior", "Senior"]];

/** Searchable multi-select with optional custom values. */
export function multiSelect({ id, label, options, values = [], allowCustom = false, placeholder = "Search…", onChange }) {
  let sel = [...values];
  const chips = h("div", { class: "ms-chips" });
  const input = h("input", { id, type: "text", placeholder, autocomplete: "off", role: "combobox", "aria-expanded": "false", "aria-autocomplete": "list" });
  const list = h("div", { class: "ms-list", role: "listbox", hidden: true });
  const paintChips = () => mount(chips, sel.map((v) => h("span", { class: "chip" }, v, h("button", { type: "button", "aria-label": `Remove ${v}`, onclick: () => { sel = sel.filter((x) => x !== v); paintChips(); onChange?.(sel); } }, icon("x", 12)))));
  const add = (v) => { v = v.trim(); if (!v || sel.some((x) => x.toLowerCase() === v.toLowerCase())) return; sel.push(v); input.value = ""; paintChips(); paintList(); onChange?.(sel); };
  function paintList() {
    const q = input.value.trim().toLowerCase();
    const opts = options.filter((o) => !sel.includes(o) && (!q || o.toLowerCase().includes(q))).slice(0, 8);
    clear(list);
    opts.forEach((o) => list.append(h("button", { type: "button", role: "option", class: "ms-opt", onmousedown: (e) => { e.preventDefault(); add(o); } }, o)));
    if (allowCustom && q && !options.some((o) => o.toLowerCase() === q) && !sel.some((s) => s.toLowerCase() === q))
      list.append(h("button", { type: "button", role: "option", class: "ms-opt custom", onmousedown: (e) => { e.preventDefault(); add(input.value); } }, icon("plus", 12), `Add "${input.value.trim()}"`));
    list.hidden = !list.childNodes.length || document.activeElement !== input;
    input.setAttribute("aria-expanded", String(!list.hidden));
  }
  input.addEventListener("input", paintList);
  input.addEventListener("focus", paintList);
  input.addEventListener("blur", () => setTimeout(() => { list.hidden = true; input.setAttribute("aria-expanded", "false"); }, 120));
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); const first = list.querySelector(".ms-opt"); if (first) first.dispatchEvent(new MouseEvent("mousedown")); else if (allowCustom) add(input.value); }
    if (e.key === "Backspace" && !input.value && sel.length) { sel.pop(); paintChips(); onChange?.(sel); }
  });
  paintChips();
  return { el: h("div", { class: "field" }, h("label", { for: id }, label), h("div", { class: "ms" }, chips, input, list)), get: () => [...sel], set: (v) => { sel = [...v]; paintChips(); } };
}

export function checkGroup({ name, label, options, values = [], onChange }) {
  const boxes = options.map(([v, l]) => {
    const cb = h("input", { type: "checkbox", name, value: v, checked: values.includes(v), onchange: () => onChange?.() });
    return h("label", { class: "pill-check" }, cb, h("span", null, l));
  });
  return { el: h("fieldset", { class: "field" }, h("legend", null, label), h("div", { class: "pill-row" }, boxes)),
    get: () => boxes.map((b) => b.querySelector("input")).filter((i) => i.checked).map((i) => i.value) };
}

export async function render(ctx) {
  ctx.setTitle("Get started");
  let editor = null;
  const onBeforeUnload = (e) => { if (editor?.isDirty()) { e.preventDefault(); e.returnValue = ""; } };
  window.addEventListener("beforeunload", onBeforeUnload);

  function stepper(n) {
    return h("ol", { class: "onb-steps", "aria-label": "Onboarding progress" },
      [["1", "Universal Resume Upload"], ["2", "Criteria & Preferences"]].map(([k, l], i) => h("li", { class: i + 1 < n ? "done" : i + 1 === n ? "current" : "", "aria-current": i + 1 === n ? "step" : null },
        h("span", { class: "n" }, i + 1 < n ? icon("check", 12) : k), l)));
  }

  async function load() {
    mount(ctx.root, loading(3));
    let st, prof;
    try { [st, prof] = await Promise.all([get("/api/onboarding"), get("/api/profile")]); } catch (e) { mount(ctx.root, errorState(e, load)); return; }
    if (!ctx.isCurrent()) return;
    if (st.step === "done") { ctx.navigate("/app", { replace: true }); return; }
    if (prof.draft) return step1Review(prof);
    if (st.step === 1) return step1Upload();
    return step2(st);
  }

  function step1Upload() {
    mount(ctx.root, h("div", { class: "onb" }, stepper(1),
      h("div", { class: "onb-head" }, h("h1", null, "Universal Resume Upload"),
        h("p", { class: "text-2" }, "Upload your resume once. We extract your skills, experience, education, projects and links for you to check.")),
      h("div", { class: "card card-pad stack" },
        resumeUploader({ onDone: () => load() }),
        h("p", { class: "xs muted" }, "Your original file is stored unchanged and privately. Missing information is left blank — nothing is guessed."),
        h("button", { class: "btn btn-ghost", onclick: (e) => withBusy(e.currentTarget, async () => { await post("/api/profile/blank"); load(); }) }, icon("edit", 16), "Enter details manually instead"))));
  }

  function step1Review(prof) {
    editor = reviewEditor({ draft: prof.draft, confirmLabel: "Confirm & continue", showDiscard: !!prof.active,
      onConfirmed: () => { toast("Details confirmed.", "success"); load(); }, onDiscarded: () => load() });
    mount(ctx.root, h("div", { class: "onb wide" }, stepper(1),
      h("div", { class: "onb-head" }, h("h1", null, "Check your details"),
        h("p", { class: "text-2" }, "Edit anything that's wrong and confirm what's accurate. Only confirmed details are used for matching and resumes.")),
      prof.active ? comparisonView(null) : null, editor.el));
  }

  function step2(st) {
    const d = { ...(st.preferences || {}), ...((st.draft && st.draft.data) || {}) };
    const restored = st.draft?.saved_at && Object.keys(st.draft.data || {}).length;
    let version = st.draft?.version || 0;
    const savedNote = h("span", { class: "xs muted", role: "status" }, restored ? "Draft restored." : "");
    const fr = st.fresher_detected || {};
    const roles = multiSelect({ id: "ob-roles", label: "Target roles", options: ROLE_OPTIONS, values: d.target_roles || [], allowCustom: true, placeholder: "Search or type a role…", onChange: autosave });
    const locs = multiSelect({ id: "ob-locs", label: "Preferred locations", options: LOCATION_OPTIONS, values: d.locations || [], allowCustom: true, placeholder: "Search cities…", onChange: autosave });
    const modes = checkGroup({ name: "modes", label: "Work modes", options: WORK_MODES, values: d.work_modes || ["remote", "hybrid", "onsite"], onChange: autosave });
    const types = checkGroup({ name: "types", label: "Employment types", options: EMP_TYPES, values: d.employment_types || ["full-time"], onChange: autosave });
    const sen = checkGroup({ name: "sen", label: "Seniority", options: SENIORITY, values: d.seniority || [], onChange: autosave });
    const fresherVal = d.fresher ?? fr.fresher;
    const fyes = h("input", { type: "radio", name: "fresher", value: "yes", checked: fresherVal === true, onchange: autosave });
    const fno = h("input", { type: "radio", name: "fresher", value: "no", checked: fresherVal === false, onchange: autosave });
    const fresher = h("fieldset", { class: "field" }, h("legend", null, "Are you a fresher?"),
      h("div", { class: "pill-row" }, h("label", { class: "pill-check" }, fyes, h("span", null, "Yes")), h("label", { class: "pill-check" }, fno, h("span", null, "No"))),
      fr.fresher != null ? h("span", { class: "hint" }, `Detected from your resume: ${fr.fresher ? "Yes" : "No"} (${fr.reason}). Change it if that's wrong.`) : null);
    const err = h("div", { role: "alert" });
    const collect = () => ({ target_roles: roles.get(), locations: locs.get(), work_modes: modes.get(), employment_types: types.get(), seniority: sen.get(),
      fresher: fyes.checked ? true : fno.checked ? false : null });
    let timer = null;
    function autosave() {
      clearTimeout(timer);
      timer = setTimeout(async () => {
        try { const r = await put("/api/onboarding/draft", { data: collect(), base_version: version }); version = r.version; savedNote.textContent = "Saved"; }
        catch (e) { savedNote.textContent = e.status === 409 ? "Changed in another tab — reload to see the newest version." : "Couldn't save — check your connection."; }
      }, 800);
    }
    const finish = h("button", { class: "btn btn-primary btn-lg" }, "Save & find jobs", icon("chevronRight", 16));
    finish.addEventListener("click", () => withBusy(finish, async () => {
      const body = collect();
      const problems = [];
      if (!body.target_roles.length) problems.push("Add at least one target role.");
      if (!body.work_modes.length) problems.push("Choose at least one work mode.");
      if (!body.employment_types.length) problems.push("Choose at least one employment type.");
      if (body.fresher === null) problems.push("Tell us whether you're a fresher.");
      if (problems.length) { mount(err, callout("danger", problems.join(" "))); return; }
      clear(err);
      try {
        clearTimeout(timer);
        const r = await post("/api/onboarding/complete", body);
        await ctx.refreshSession();
        if (r.task) watchDiscovery(r.task);
        ctx.navigate("/app");
      } catch (e) { mount(err, callout("danger", e.message)); }
    }));
    const back = h("button", { class: "btn", onclick: (e) => withBusy(e.currentTarget, async () => { clearTimeout(timer); await post("/api/onboarding/back"); load(); }) }, icon("chevronLeft", 16), "Back");
    mount(ctx.root, h("div", { class: "onb" }, stepper(2),
      h("div", { class: "onb-head" }, h("h1", null, "Criteria & Preferences"), h("p", { class: "text-2" }, "Tell us what you're looking for. Job sources are handled for you.")),
      h("div", { class: "card card-pad stack" }, roles.el, locs.el, h("div", { class: "grid grid-2" }, modes.el, types.el), sen.el, fresher, err,
        h("div", { class: "row-between wrap" }, back, h("div", { class: "row" }, savedNote, finish)))));
  }

  await load();
  return () => window.removeEventListener("beforeunload", onBeforeUnload);
}
