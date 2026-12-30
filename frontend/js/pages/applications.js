// Applications (spec Part 13): one unified list with in-page filters; manual applications; status updates;
// attachments (PDF/DOCX), private notes, follow-up reminders (suggestions need approval), archive/restore.
import { h, icon, mount, clear, fmt } from "../ui/dom.js";
import { del, get, patch, post, upload } from "../api.js";
import { badge, callout, confirmDialog, copyButton, emptyState, errorState, loading, modal, toast, withBusy } from "../ui/components.js";
import { notesPanel } from "./dashboard.js";

// Today's date in the user's own time zone (toISOString() is UTC, which shows yesterday in India before 5:30 am).
function localToday() { const d = new Date(); return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10); }

const ORDER = ["prepared", "applied", "assessment", "interview", "shortlisted", "offer", "rejected", "withdrawn"];

export async function render(ctx) {
  ctx.setTitle("Applications");
  let filter = ctx.query.get("status") || "";
  let archived = ctx.query.get("archived") === "1";
  let q = "";
  let data;
  const listEl = h("div", { class: "stack" });
  const chipsEl = h("div", { class: "row wrap", style: { gap: "6px" } });
  const search = h("input", { type: "search", id: "app-q", placeholder: "Search company or role…", "aria-label": "Search applications" });
  search.addEventListener("input", () => { q = search.value.trim(); load(); });

  mount(ctx.root, h("div", { class: "page" },
    h("div", { class: "page-head compact row-between wrap" }, h("div", null, h("h1", null, "Applications"),
      h("p", { class: "muted small" }, "Everything you've applied to — from JobPilot or added yourself. JobPilot never submits for you.")),
      h("button", { class: "btn btn-primary", onclick: () => addManual() }, icon("plus", 16), "Add application")),
    h("div", { class: "card card-pad stack" }, h("div", { class: "app-search" }, search), chipsEl, listEl)));

  async function load() {
    mount(listEl, loading(2));
    try {
      const qs = new URLSearchParams({ status: filter, q, archived: archived ? "true" : "false" });
      data = await get(`/api/applications?${qs}`);
    } catch (e) { mount(listEl, errorState(e, load)); return; }
    if (!ctx.isCurrent()) return;
    paintChips(); paintList();
  }
  function paintChips() {
    const c = data.counts || {};
    const total = ORDER.reduce((n, s) => n + (c[s] || 0), 0);
    const chip = (key, label, n, onClick, active) => h("button", { class: `fchip ${active ? "active" : ""}`, onclick: onClick }, label, n != null ? h("span", { class: "xs", style: { marginLeft: "4px", opacity: .8 } }, String(n)) : null);
    mount(chipsEl, chip("", "All", total, () => { filter = ""; archived = false; load(); }, !filter && !archived),
      ...ORDER.map((s) => chip(s, data.statuses[s], c[s] || 0, () => { filter = s; archived = false; load(); }, filter === s && !archived)),
      chip("archived", "Archived", c.archived || 0, () => { filter = ""; archived = true; load(); }, archived));
  }
  function paintList() {
    if (!data.items.length) {
      mount(listEl, emptyState({ icon: "briefcase", title: archived ? "No archived applications" : "No applications here",
        body: archived ? "Archived applications appear here and can be restored." : "Start one from a recommended job, or add one you applied to elsewhere.",
        action: archived ? null : h("button", { class: "btn", onclick: () => addManual() }, icon("plus", 14), "Add application") }));
      return;
    }
    mount(listEl, h("div", { class: "app-list" }, data.items.map((a) => h("button", { class: "app-row", onclick: () => openApp(a.id) },
      h("div", { class: "grow", style: { minWidth: 0, textAlign: "left" } }, h("div", { class: "strong truncate" }, a.title || "Untitled role"),
        h("div", { class: "xs muted truncate" }, a.company || "", a.manual ? " · added by you" : "", a.applied_on ? ` · applied ${fmt.date(a.applied_on)}` : "")),
      a.next_reminder ? h("span", { class: "badge b-outline", title: "Next follow-up" }, icon("calendar", 12), fmt.date(a.next_reminder)) : null,
      a.attachment_count ? h("span", { class: "badge b-outline" }, icon("paperclip", 12), String(a.attachment_count)) : null,
      badge(a.status, a.status_label), icon("chevronRight", 16)))));
  }

  function addManual() {
    const f = { company: h("input", { id: "ma-co", required: true, maxlength: 200 }), title: h("input", { id: "ma-ti", required: true, maxlength: 200 }),
      url: h("input", { id: "ma-url", type: "url", placeholder: "https://", maxlength: 2000 }), date: h("input", { id: "ma-date", type: "date", value: localToday() }),
      status: h("select", { id: "ma-st" }, ORDER.map((s) => h("option", { value: s, selected: s === "applied" }, (data?.statuses || {})[s] || s))) };
    const err = h("div", { role: "alert" });
    const m = modal({ title: "Add application", body: h("div", { class: "stack" },
      h("div", { class: "form-grid" }, h("label", { class: "field", for: "ma-co" }, "Company name", f.company), h("label", { class: "field", for: "ma-ti" }, "Job title", f.title),
        h("label", { class: "field full", for: "ma-url" }, "Job URL (optional)", f.url), h("label", { class: "field", for: "ma-date" }, "Application date", f.date),
        h("label", { class: "field", for: "ma-st" }, "Status", f.status)), err),
      footer: [h("button", { class: "btn", onclick: () => m.close() }, "Cancel"), h("button", { class: "btn btn-primary", onclick: (e) => withBusy(e.currentTarget, async () => {
        if (!f.company.value.trim() || !f.title.value.trim()) { mount(err, callout("danger", "Company name and job title are required.")); return; }
        try {
          const a = await post("/api/applications/manual", { company: f.company.value.trim(), title: f.title.value.trim(), job_url: f.url.value.trim() || null,
            applied_on: f.date.value || null, status: f.status.value });
          m.close(); toast("Application added", "success"); await load(); openApp(a.id);
        } catch (er) { mount(err, callout("danger", er.message)); }
      }) }, "Add")] });
    f.company.focus();
  }

  let browserOk = false;
  get("/api/browser/status").then((r) => { browserOk = !!r.available; }).catch(() => {});

  async function openApp(id) {
    const body = h("div", { class: "stack" }, loading(3));
    const m = modal({ title: "Application", body, wide: true, drawer: true, onClose: () => { history.replaceState({}, "", "/app/applications"); load(); } });
    history.replaceState({}, "", `/app/applications?open=${id}`);
    const paint = async () => {
      let a;
      try { a = await get(`/api/applications/${id}`); } catch (e) { mount(body, errorState(e)); return; }
      const status = h("select", { id: "ap-st", "aria-label": "Status" }, ORDER.map((s) => h("option", { value: s, selected: s === a.status }, (data?.statuses || {})[s] || s)));
      status.addEventListener("change", async () => {
        try { await patch(`/api/applications/${id}`, { status: status.value }); toast("Status updated", "success"); paint(); } catch (e) { toast(e.message, "error"); }
      });
      const fileIn = h("input", { type: "file", accept: ".pdf,.docx", class: "sr-only", id: "ap-file" });
      fileIn.addEventListener("change", async () => {
        const file = fileIn.files[0]; fileIn.value = "";
        if (!file) return;
        if (file.size > 10 * 1024 * 1024) { toast("Attachments can be at most 10 MB.", "warning"); return; }
        try { await upload(`/api/applications/${id}/attachments`, file); toast("Attached", "success"); paint(); } catch (e) { toast(e.message, "error"); }
      });
      const remDate = h("input", { type: "date", id: "rm-date", "aria-label": "Reminder date" });
      const remNote = h("input", { id: "rm-note", placeholder: "e.g. Follow up with recruiter", "aria-label": "Reminder note", maxlength: 300 });
      const reminders = (a.reminders || []).map((r) => h("div", { class: `rem ${r.status}` }, icon("calendar", 14),
        h("div", { class: "grow" }, h("strong", { class: "small" }, fmt.date(r.due_on)), h("span", { class: "small" }, ` — ${r.note || "Follow up"}`),
          r.status === "suggested" ? h("div", { class: "xs muted" }, "Suggested — needs your approval. Nothing is sent to anyone.") : null),
        r.status === "suggested" ? h("button", { class: "btn btn-sm btn-primary", onclick: async () => { await patch(`/api/reminders/${r.id}`, { action: "approve" }); paint(); } }, "Approve") : null,
        r.status === "pending" ? h("button", { class: "btn btn-sm", onclick: async () => { await patch(`/api/reminders/${r.id}`, { action: "done" }); paint(); } }, "Done") : null,
        h("button", { class: "btn btn-sm btn-ghost", onclick: async () => { await patch(`/api/reminders/${r.id}`, { action: "dismiss" }); paint(); } }, "Dismiss")));
      const canSuggest = ["applied", "assessment", "interview"].includes(a.status);
      mount(body,
        h("div", { class: "row-between wrap" }, h("div", null, h("h2", { class: "h3" }, a.title || "Untitled role"), h("div", { class: "small muted" }, a.company || "", a.manual ? " · added by you" : "")),
          badge(a.status, a.status_label)),
        a.status === "prepared" ? callout("info", h("div", { class: "stack" }, h("span", null, "After you submit on the employer's site, confirm it here. Until then this stays as Application Started."),
          h("div", { class: "row wrap" }, a.official_link ? h("a", { class: "btn btn-sm", href: a.official_link, target: "_blank", rel: "noopener noreferrer" }, icon("external", 14), "Open official application page") : h("span", { class: "badge b-neutral" }, "No Application Link"),
            a.job_id && browserOk ? h("button", { class: "btn btn-sm", title: "Runs only when JobPilot is on your own computer. Fills supported fields, pauses for your review, never submits.",
              onclick: (e) => withBusy(e.currentTarget, async () => { await patch(`/api/applications/${id}`, { reviewed: true }); await post(`/api/applications/${id}/launch-browser`); toast("Opened in your local browser. Review everything, then submit yourself.", "info", { timeout: 8000 }); }) }, icon("play", 14), "Autofill in local browser") : null,
            h("button", { class: "btn btn-sm btn-primary", onclick: (e) => withBusy(e.currentTarget, async () => { await patch(`/api/applications/${id}`, { status: "applied" }); toast("Marked as Applied", "success"); paint(); }) }, "I have submitted this application")))) : null,
        h("div", { class: "form-grid" },
          h("label", { class: "field", for: "ap-st" }, "Status", status),
          h("div", { class: "field" }, h("span", null, "Applied on"), h("span", { class: "small" }, a.applied_on ? fmt.date(a.applied_on) : "—")),
          a.official_link && a.status !== "prepared" ? h("div", { class: "field full" }, h("span", null, "Job link"), h("a", { class: "small", href: a.official_link, target: "_blank", rel: "noopener noreferrer" }, icon("external", 12), " ", a.official_link)) : null),
        a.job_id && a.status === "prepared" ? copyDetails(id) : null,
        h("section", { class: "stack" }, h("div", { class: "row-between" }, h("h4", null, icon("paperclip", 14), " Attachments"),
          h("label", { class: "btn btn-sm", for: "ap-file", tabindex: "0" }, icon("upload", 14), "Add PDF/DOCX")), fileIn,
          (a.attachments || []).length ? h("ul", { class: "att-list" }, a.attachments.map((t) => h("li", null, icon("file", 14),
            h("span", { class: "grow truncate small" }, t.filename, h("span", { class: "xs muted" }, ` · ${(t.size / 1024).toFixed(0)} KB`)),
            t.mime === "application/pdf" ? h("a", { class: "btn btn-sm btn-ghost", href: `/api/applications/${id}/attachments/${t.id}?inline=true`, target: "_blank", rel: "noopener" }, "View") : null,
            h("a", { class: "btn btn-sm btn-ghost", href: `/api/applications/${id}/attachments/${t.id}`, download: "" }, icon("download", 14)),
            h("button", { class: "btn btn-sm btn-ghost btn-icon", "aria-label": `Remove ${t.filename}`, onclick: async () => {
              if (await confirmDialog({ title: "Remove attachment?", message: `"${t.filename}" will be deleted.`, confirmLabel: "Remove", danger: true })) { await del(`/api/applications/${id}/attachments/${t.id}`); paint(); }
            } }, icon("trash", 14))))) : h("p", { class: "xs muted" }, "No attachments.")),
        h("section", { class: "stack" }, h("div", { class: "row-between" }, h("h4", null, icon("calendar", 14), " Follow-up reminders"),
          canSuggest ? h("button", { class: "btn btn-sm btn-ghost", onclick: (e) => withBusy(e.currentTarget, async () => { await post(`/api/applications/${id}/reminders/suggest`); paint(); }) }, icon("sparkle", 14), "Suggest a date") : null),
          reminders.length ? h("div", { class: "stack" }, reminders) : h("p", { class: "xs muted" }, "No reminders. They show up as in-app notifications when due."),
          h("div", { class: "row wrap" }, remDate, h("div", { class: "grow" }, remNote), h("button", { class: "btn btn-sm", onclick: (e) => withBusy(e.currentTarget, async () => {
            if (!remDate.value) { toast("Pick a date", "warning"); return; }
            await post(`/api/applications/${id}/reminders`, { due_on: remDate.value, note: remNote.value.trim() || null }); paint();
          }) }, "Add reminder"))),
        notesPanel("application", id),
        a.job_id ? h("p", { class: "small" }, h("a", { href: `/app/jobs/${a.job_id}` }, "Job details"), " · ", h("a", { href: `/app/contacts?job=${a.job_id}` }, "Contacts & outreach")) : null,
        (a.history || []).length ? h("details", { class: "small" }, h("summary", null, "History"), h("ul", { class: "timeline" }, a.history.map((x) => h("li", null, h("span", { class: "when" }, fmt.dateTime(x.at)),
          h("span", null, `${(data?.statuses || {})[x.to_status] || x.to_status}${x.note ? " — " + x.note : ""}`))))) : null,
        h("div", { class: "row-between wrap", style: { borderTop: "1px solid var(--border)", paddingTop: "12px" } },
          a.archived_at ? h("button", { class: "btn", onclick: (e) => withBusy(e.currentTarget, async () => { await post(`/api/applications/${id}/restore`); toast("Restored", "success"); paint(); }) }, icon("refresh", 14), "Restore")
            : h("button", { class: "btn", onclick: (e) => withBusy(e.currentTarget, async () => { await post(`/api/applications/${id}/archive`); toast("Archived", "info"); m.close(); }) }, icon("archive", 14), "Archive"),
          h("button", { class: "btn btn-ghost danger-text", onclick: async () => {
            if (await confirmDialog({ title: "Delete this application?", message: "The record, its notes, reminders and attachments are deleted permanently. Archive it instead if you may need it later.", confirmLabel: "Delete", danger: true })) {
              await del(`/api/applications/${id}`); toast("Deleted", "info"); m.close();
            } } }, icon("trash", 14), "Delete")));
    };
    paint();
  }

  function copyDetails(id) {
    const box = h("details", { class: "notes-panel" }, h("summary", { class: "small" }, icon("copy", 14), " Your confirmed details to copy into the form"));
    get(`/api/applications/${id}/copy-details`).then((r) => box.append(Object.keys(r.values || {}).length ? h("div", { class: "copy-grid" },
      Object.entries(r.values).map(([k, v]) => h("div", { class: "copy-row" }, h("span", { class: "xs muted" }, fmt.cap(k.replace(/_/g, " "))), h("span", { class: "small mono truncate" }, v), copyButton(() => v, ""))))
      : h("p", { class: "xs muted" }, r.message || "No confirmed details."))).catch(() => {});
    return box;
  }

  await load();
  const open = ctx.query.get("open");
  if (open) openApp(Number(open));
}
