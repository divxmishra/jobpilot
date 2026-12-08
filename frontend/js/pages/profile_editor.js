// Shared resume review editor (onboarding Step 1 and Profile). Extracted facts are shown on one editable page;
// nothing is invented — empty fields show "Not provided". Only confirmed facts are used for matching and tailoring.
import { h, icon, mount, fmt } from "../ui/dom.js";
import { get, post, put, del, upload, waitTask } from "../api.js";
import { badge, callout, confirmDialog, loading, meter, toast, withBusy } from "../ui/components.js";

export const LISTS = {
  skills: { title: "Skills", fields: [["name", "Skill", "text"]], blank: { name: "" } },
  experience: { title: "Experience", fields: [["title", "Job title", "text"], ["company", "Employer", "text"], ["location", "Location", "text"],
    ["start", "Start (YYYY-MM)", "text"], ["end", "End (YYYY-MM or present)", "text"], ["is_internship", "Internship / traineeship", "check"], ["bullets", "Responsibilities & achievements (one per line)", "lines"]],
    blank: { title: "", company: "", location: "", start: "", end: "", is_internship: false, bullets: [] } },
  education: { title: "Education", fields: [["degree", "Degree", "text"], ["field", "Field of study", "text"], ["institution", "Institution", "text"],
    ["start", "Start year", "text"], ["end", "Completion year", "text"], ["grade", "Grade / CGPA", "text"]], blank: { degree: "", field: "", institution: "", start: "", end: "", grade: "" } },
  projects: { title: "Projects", fields: [["name", "Project name", "text"], ["link", "Link", "text"], ["bullets", "Description (one point per line)", "lines"]], blank: { name: "", link: "", bullets: [] } },
  links: { title: "Links", fields: [["label", "Label", "text"], ["url", "URL", "text"]], blank: { label: "Portfolio", url: "" } },
  certifications: { title: "Certifications", fields: [["name", "Certification", "text"]], blank: { name: "" } },
  achievements: { title: "Achievements", fields: [["text", "Achievement", "text"]], blank: { text: "" } },
};
export const BASICS = [["name", "Full name"], ["email", "Email"], ["phone", "Phone"], ["location", "Location"], ["headline", "Headline / current title"]];
export const RESUME_ACCEPT = ".pdf,.docx,.jpg,.jpeg,.png,.webp";

/** Resume upload with progress; scanned files run OCR in the background (measured ~1 min/page on the server). */
export function resumeUploader({ label = "Drop your resume here", onDone }) {
  const input = h("input", { type: "file", accept: RESUME_ACCEPT, class: "sr-only", id: `ru-${Math.random().toString(36).slice(2)}` });
  const status = h("div", { class: "stack", style: { width: "100%", maxWidth: "440px" }, "aria-live": "polite" });
  const zone = h("label", { class: "dropzone", for: input.id, tabindex: "0", role: "button" },
    h("div", { class: "icon-wrap", style: { color: "var(--brand-text)" } }, icon("upload", 28)),
    h("strong", null, label), h("span", { class: "small text-2" }, "PDF, DOCX, JPG, PNG or WEBP · one file · up to 10 MB · ", h("span", { style: { color: "var(--brand-text)", fontWeight: 600 } }, "browse")), status);
  zone.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); input.click(); } });
  ["dragenter", "dragover"].forEach((ev) => zone.addEventListener(ev, (e) => { e.preventDefault(); zone.classList.add("over"); }));
  ["dragleave", "drop"].forEach((ev) => zone.addEventListener(ev, (e) => { e.preventDefault(); zone.classList.remove("over"); }));
  zone.addEventListener("drop", (e) => { if (e.dataTransfer.files.length > 1) { mount(status, callout("danger", "Please upload one file.")); return; } const f = e.dataTransfer.files[0]; if (f) start(f); });
  input.addEventListener("change", () => { if (input.files[0]) start(input.files[0]); input.value = ""; });
  let last = null;
  async function start(file) {
    last = file;
    const ext = file.name.slice(file.name.lastIndexOf(".")).toLowerCase();
    if (!RESUME_ACCEPT.split(",").includes(ext)) return fail(`"${file.name}" isn't supported. Upload a PDF, DOCX, JPG, PNG or WEBP file.`);
    if (file.size > 10 * 1024 * 1024) return fail(`"${file.name}" is ${(file.size / 1048576).toFixed(1)} MB; the limit is 10 MB.`);
    const bar = meter(0, 100); const msg = h("span", { class: "small" }, `Uploading ${file.name}…`);
    mount(status, msg, bar);
    try {
      let res = await upload("/api/profile/upload", file, (p) => { bar.firstChild.style.width = `${Math.round(p * 100)}%`; if (p >= 1) msg.textContent = "Reading your resume…"; });
      if (res.task) {
        msg.textContent = "Scanned document: reading text (this can take a minute or two per page)…";
        const t = await waitTask(res.task.id, (x) => { bar.firstChild.style.width = `${Math.round((x.progress || 0.1) * 100)}%`; });
        if (t.status !== "succeeded") throw new Error(t.error || "Reading the scanned resume failed. Your file was kept; you can enter details manually.");
        res = { parse_error: t.result.parse_error, draft: { id: t.result.draft_id } };
      }
      mount(status, res.parse_error ? callout("warn", res.parse_error) : h("span", { class: "badge b-success" }, icon("check", 12), `${file.name} read`));
      onDone?.(res);
    } catch (e) { fail(e.message, true); }
  }
  function fail(message, retry) {
    mount(status, callout("danger", message), retry ? h("button", { type: "button", class: "btn btn-sm", onclick: (e) => { e.preventDefault(); start(last); } }, icon("refresh", 14), "Retry") : null);
  }
  return h("div", null, zone, input);
}

/** Changes a replacement resume would make (spec 11.2). */
export function comparisonView(cmp) {
  if (!cmp || !cmp.has_active) return null;
  const list = (items, kind) => items.length ? h("ul", { class: "cmp-list" }, items.map((x) => h("li", { class: kind },
    h("span", { class: "xs muted" }, fmt.cap(x.section)), " ", h("strong", { class: "small" }, x.item || ""),
    x.from ? h("span", { class: "xs" }, `: "${x.from}" → "${x.to}"`) : x.fields ? h("span", { class: "xs muted" }, ` (${x.fields.join(", ")} changed)`) : x.value ? h("span", { class: "xs" }, `: ${x.value}`) : null))) : h("p", { class: "xs muted" }, "None");
  return h("div", { class: "card card-pad cmp" }, h("h3", null, "What the new resume changes"),
    h("p", { class: "small text-2" }, "Nothing in your profile changes until you review and confirm below. Previous resume versions are kept."),
    h("div", { class: "grid grid-3" }, h("div", null, h("h4", null, "Additions"), list(cmp.added, "add")), h("div", null, h("h4", null, "Changed"), list(cmp.changed, "chg")),
      h("div", null, h("h4", null, "Missing from the new resume"), list(cmp.missing, "miss"))));
}

/**
 * Editable review of a profile draft. Returns { el, isDirty() }.
 * onConfirmed(version) runs after the draft becomes the confirmed profile.
 */
export function reviewEditor({ draft, onConfirmed, onDiscarded, confirmLabel = "Confirm details", showDiscard = true }) {
  let dirty = false;
  const data = structuredClone(draft.data);
  for (const k of Object.keys(LISTS)) data[k] = data[k] || [];
  data.basics = data.basics || {};
  for (const [k] of BASICS) data.basics[k] = data.basics[k] || { value: null, status: "missing" };
  data.summary = data.summary || { value: null, status: "missing" };
  data.work_authorization = data.work_authorization || { value: null, status: "missing" };
  const warnings = data.extraction?.warnings || [];
  const body = h("div", { class: "stack" });
  const counter = h("span", { class: "small text-2", role: "status" });
  const savedNote = h("span", { class: "xs muted" });
  let autosave = null;
  const markDirty = () => { dirty = true; updateCounter(); clearTimeout(autosave); autosave = setTimeout(() => save().then(() => { savedNote.textContent = "Draft saved"; }).catch(() => { savedNote.textContent = "Couldn't save — check your connection"; }), 1500); };

  function updateCounter() {
    let ver = 0, total = 0, unc = 0;
    for (const [k] of BASICS) { if (data.basics[k].value) { total++; if (data.basics[k].status === "verified") ver++; } }
    for (const k of Object.keys(LISTS)) for (const i of data[k]) { total++; if (i.status === "verified") ver++; if (i.status === "uncertain") unc++; }
    counter.textContent = `${ver} of ${total} items confirmed${unc ? ` · ${unc} uncertain` : ""}`;
  }
  function verifyToggle(obj, label) {
    const orig = obj._orig || (obj.status === "verified" ? "unverified" : obj.status);
    obj._orig = orig;
    const cb = h("input", { type: "checkbox", checked: obj.status === "verified", "aria-label": `Confirm ${label} is accurate`,
      onchange: () => { obj.status = cb.checked ? "verified" : (orig === "missing" ? "unverified" : orig); markDirty(); renderSections(); } });
    return h("label", { class: "check", title: "Only confirm facts that are accurate" }, cb, "Confirmed");
  }
  function basicsEditor() {
    const rows = BASICS.map(([k, label]) => {
      const f = data.basics[k];
      const inp = h("input", { type: k === "email" ? "email" : "text", value: f.value || "", id: `b-${k}`, placeholder: "Not provided",
        oninput: () => { f.value = inp.value.trim() || null; if (f.status === "missing" && f.value) { f.status = "unverified"; f._orig = "unverified"; } markDirty(); } });
      return h("div", { class: "fact" + (f.status === "verified" ? " verified" : "") },
        h("span"), h("label", { class: "field", for: `b-${k}` }, label, inp), h("div", null, badge(f.status), h("div", { class: "mt-2" }, verifyToggle(f, label))));
    });
    const sum = h("textarea", { id: "b-summary", placeholder: "Not provided", oninput: () => { data.summary.value = sum.value.trim() || null; if (data.summary.status === "missing" && data.summary.value) data.summary.status = "unverified"; markDirty(); } });
    sum.value = data.summary.value || "";
    return h("div", { class: "stack" }, rows,
      h("div", { class: "fact" + (data.summary.status === "verified" ? " verified" : "") }, h("span"),
        h("label", { class: "field", for: "b-summary" }, "Professional summary (optional)", sum),
        h("div", null, badge(data.summary.status), h("div", { class: "mt-2" }, verifyToggle(data.summary, "summary")))));
  }
  function listEditor(key) {
    const spec = LISTS[key];
    const items = data[key];
    const wrap = h("div", { class: "stack" });
    if (!items.length && key !== "skills") wrap.append(h("p", { class: "xs muted" }, "Not provided in the resume."));
    if (key === "skills") {
      const chips = items.map((s, idx) => h("div", { class: `fact ${s.status}`, style: { gridTemplateColumns: "1fr auto auto", padding: "8px 12px" } },
        h("div", null, h("strong", null, s.name || "(empty)"), s.evidence?.length ? h("div", { class: "xs muted" }, s.evidence.join("; ")) : null),
        verifyToggle(s, s.name),
        h("button", { class: "btn btn-ghost btn-icon btn-sm", "aria-label": `Remove ${s.name}`, onclick: () => { items.splice(idx, 1); markDirty(); renderSections(); } }, icon("trash", 14))));
      const add = h("input", { type: "text", placeholder: "Add a skill you genuinely have, e.g. PostgreSQL", "aria-label": "New skill" });
      const addBtn = h("button", { class: "btn", type: "button", onclick: () => {
        const v = add.value.trim(); if (!v) return;
        if (items.some((s) => s.name.toLowerCase() === v.toLowerCase())) { toast("That skill is already listed", "warning"); return; }
        items.push({ name: v, status: "unverified", evidence: ["Added by you"], category: "custom" }); add.value = ""; markDirty(); renderSections();
      } }, icon("plus", 14), "Add");
      add.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); addBtn.click(); } });
      if (!items.length) wrap.append(h("p", { class: "xs muted" }, "No skills found in the resume. Add the ones you have."));
      wrap.append(h("div", { class: "grid grid-2" }, chips), h("div", { class: "row" }, h("div", { class: "grow" }, add), addBtn));
      return wrap;
    }
    items.forEach((item, idx) => {
      const grid = h("div", { class: "form-grid" });
      for (const [f, label, type] of spec.fields) {
        const id = `${key}-${idx}-${f}`;
        if (type === "check") {
          const cb = h("input", { type: "checkbox", id, checked: !!item[f], onchange: () => { item[f] = cb.checked; markDirty(); } });
          grid.append(h("label", { class: "check full", for: id }, cb, label));
        } else if (type === "lines") {
          const ta = h("textarea", { id, placeholder: "Not provided", oninput: () => { item[f] = ta.value.split("\n").map((x) => x.trim()).filter(Boolean); markDirty(); } });
          ta.value = (item[f] || []).join("\n");
          grid.append(h("label", { class: "field full", for: id }, label, ta));
        } else {
          const inp = h("input", { type: "text", id, value: item[f] || "", placeholder: "Not provided", oninput: () => { item[f] = inp.value.trim() || null; markDirty(); } });
          grid.append(h("label", { class: "field", for: id }, label, inp));
        }
      }
      wrap.append(h("div", { class: `fact ${item.status}`, style: { gridTemplateColumns: "1fr" } },
        h("div", { class: "row-between" }, h("div", { class: "row" }, badge(item.status), item.issues?.length ? h("span", { class: "issues" }, icon("alert", 12), " ", item.issues.join("; ")) : null),
          h("div", { class: "row" }, verifyToggle(item, spec.title),
            h("button", { class: "btn btn-ghost btn-sm", onclick: () => { items.splice(idx, 1); markDirty(); renderSections(); } }, icon("trash", 14), "Remove"))),
        grid));
    });
    wrap.append(h("div", null, h("button", { class: "btn btn-sm", onclick: () => { items.push({ ...structuredClone(spec.blank), status: "unverified", id: `${key.slice(0, 3)}_${Math.random().toString(36).slice(2, 10)}` }); markDirty(); renderSections(); } },
      icon("plus", 14), `Add ${spec.title.toLowerCase().replace(/s$/, "")}`)));
    return wrap;
  }
  function sectionBox(title, inner, open = true) {
    return h("details", { class: "card review-sec", open }, h("summary", null, h("h3", null, title), icon("chevronDown", 16)), h("div", { class: "review-body" }, inner));
  }
  function renderSections() {
    const scroll = window.scrollY;
    mount(body, sectionBox("Contact", basicsEditor()),
      ...["skills", "experience", "education", "projects", "links"].map((k) => sectionBox(`${LISTS[k].title} (${data[k].length})`, listEditor(k))),
      ...["certifications", "achievements"].map((k) => sectionBox(`${LISTS[k].title} (${data[k].length})`, listEditor(k), data[k].length > 0)));
    updateCounter();
    window.scrollTo(0, scroll);
  }
  async function save() {
    const payload = structuredClone(data);
    const strip = (o) => { if (o && typeof o === "object") { delete o._orig; Object.values(o).forEach(strip); } };
    strip(payload);
    await put(`/api/profile/versions/${draft.id}`, { data: payload });
    dirty = false; updateCounter();
  }
  const confirmAllClear = () => {
    let n = 0;
    for (const [k] of BASICS) if (data.basics[k].value && data.basics[k].status === "unverified") { data.basics[k]._orig = "unverified"; data.basics[k].status = "verified"; n++; }
    for (const k of Object.keys(LISTS)) for (const i of data[k]) if (i.status === "unverified") { i._orig = "unverified"; i.status = "verified"; n++; }
    markDirty(); renderSections();
    toast(`${n} item(s) confirmed. Uncertain items still need your review.`, "info");
  };
  const confirmBtn = h("button", { class: "btn btn-primary", onclick: (e) => withBusy(e.currentTarget, async () => {
    try {
      clearTimeout(autosave);
      await save();
      if (!data.basics.name.value || data.basics.name.status !== "verified") { toast("Please confirm your name.", "error"); document.getElementById("b-name")?.focus(); return; }
      if (!Object.keys(LISTS).some((k) => data[k].some((i) => i.status === "verified"))) { toast("Confirm at least one skill, position, education or project.", "error"); return; }
      const r = await post(`/api/profile/versions/${draft.id}/confirm`);
      dirty = false;
      onConfirmed?.(r.version);
    } catch (er) { toast(er.message, "error"); }
  }) }, icon("check", 16), confirmLabel);
  const el = h("div", { class: "stack" },
    warnings.length ? callout("warn", h("div", null, h("strong", null, "Extraction notes"), h("ul", { class: "evidence-list" }, warnings.map((w) => h("li", null, w))))) : null,
    h("div", { class: "card card-pad review-bar" }, h("div", { class: "row-between wrap" }, h("div", { class: "stack", style: { gap: "2px" } }, counter, savedNote),
      h("div", { class: "row wrap" },
        showDiscard ? h("button", { class: "btn btn-ghost", onclick: async () => {
          if (await confirmDialog({ title: "Discard these edits?", message: "This draft will be removed. Your original uploaded file and confirmed profile are kept.", confirmLabel: "Discard", danger: true })) {
            clearTimeout(autosave); await del(`/api/profile/versions/${draft.id}`); dirty = false; onDiscarded?.();
          } } }, "Discard") : null,
        h("button", { class: "btn", onclick: confirmAllClear, title: "Confirms items that aren't flagged as uncertain" }, "Confirm all clear items"),
        confirmBtn))),
    body);
  renderSections();
  return { el, isDirty: () => dirty, save };
}

export async function loadLatestDraft() {
  const p = await get("/api/profile");
  return p;
}
export { loading };
