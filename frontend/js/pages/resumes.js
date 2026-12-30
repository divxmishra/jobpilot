// Resume Studio (spec Part 11): original resume (view/download/replace, previous versions kept), tailored resumes
// (rename/edit/download/delete, review status, associated job, date) and the skill-gap roadmap with free resources.
import { h, icon, mount, fmt } from "../ui/dom.js";
import { del, get, put } from "../api.js";
import { badge, callout, confirmDialog, emptyState, errorState, loading, modal, toast, withBusy } from "../ui/components.js";
import { resumeUploader } from "./profile_editor.js";

export async function render(ctx) {
  ctx.setTitle("Resume Studio");
  const load = async () => {
    mount(ctx.root, loading(3));
    let rows, prof;
    try { [rows, prof] = await Promise.all([get("/api/resumes"), get("/api/profile")]); }
    catch (e) { mount(ctx.root, errorState(e, load)); return; }
    if (!ctx.isCurrent()) return;
    const originals = (prof.uploads || []).filter((u) => u.kind === "master_resume");
    const current = originals[0];
    const tailored = rows.filter((r) => r.status !== "superseded");
    const previous = rows.filter((r) => r.status === "superseded");

    const tailoredRow = (r) => h("div", { class: "res-row" },
      h("div", { class: "res-icon" }, icon("file", 18)),
      h("div", { class: "grow", style: { minWidth: 0 } }, h("a", { class: "strong", href: `/app/resumes/${r.id}` }, r.display_name),
        h("div", { class: "xs muted" }, `${r.title} · ${r.company} · generated ${fmt.date(r.created_at)}${r.edited ? " · edited" : ""}`)),
      badge(r.status, r.status_label),
      h("div", { class: "row res-actions" },
        h("a", { class: "btn btn-sm", href: `/app/resumes/${r.id}` }, r.status === "draft" ? "Review" : "Open"),
        h("a", { class: "btn btn-sm btn-ghost", href: `/api/resumes/${r.id}/download?format=pdf`, download: "", "aria-label": "Download PDF" }, "PDF"),
        h("a", { class: "btn btn-sm btn-ghost", href: `/api/resumes/${r.id}/download?format=docx`, download: "", "aria-label": "Download DOCX" }, "DOCX"),
        h("button", { class: "btn btn-sm btn-ghost btn-icon", "aria-label": `Rename ${r.display_name}`, title: "Rename", onclick: () => rename(r) }, icon("edit", 14)),
        h("button", { class: "btn btn-sm btn-ghost btn-icon danger-text", "aria-label": `Delete ${r.display_name}`, title: "Delete", onclick: () => remove(r) }, icon("trash", 14))));

    function rename(r) {
      const inp = h("input", { id: "rn", value: r.display_name, maxlength: 120 });
      const m = modal({ title: "Rename resume", body: h("label", { class: "field", for: "rn" }, "Name", inp),
        footer: [h("button", { class: "btn", onclick: () => m.close() }, "Cancel"), h("button", { class: "btn btn-primary", onclick: (e) => withBusy(e.currentTarget, async () => {
          if (!inp.value.trim()) return; await put(`/api/resumes/${r.id}/name`, { name: inp.value.trim() }); m.close(); toast("Renamed", "success"); load();
        }) }, "Save")] });
      inp.focus(); inp.select();
    }
    async function remove(r) {
      if (!(await confirmDialog({ title: "Delete this tailored resume?", message: `"${r.display_name}" and its PDF/DOCX are deleted permanently. Your original resume is not affected.`, confirmLabel: "Delete", danger: true }))) return;
      await del(`/api/resumes/${r.id}`); toast("Deleted", "info"); load();
    }

    const skillsEl = h("div", { class: "stack" }, loading(2));
    mount(ctx.root, h("div", { class: "page" },
      h("div", { class: "page-head compact" }, h("div", null, h("h1", null, "Resume Studio"),
        h("p", { class: "muted small" }, "Your original resume, truthful tailored versions and the skills worth learning next."))),
      h("div", { class: "studio-grid" },
        h("div", { class: "stack" },
          h("section", { class: "card card-pad stack" }, h("div", { class: "row-between" }, h("h2", { class: "h3" }, "Tailored resumes"), h("span", { class: "count-chip" }, String(tailored.length))),
            tailored.length ? h("div", { class: "res-list" }, tailored.map(tailoredRow)) :
              emptyState({ icon: "file", title: "No tailored resumes yet", body: "Open any Recommended job on the Dashboard and choose Tailor Resume." }),
            previous.length ? h("details", { class: "small" }, h("summary", null, `Previous versions (${previous.length})`), h("div", { class: "res-list" }, previous.map(tailoredRow))) : null),
          h("section", { class: "card card-pad stack", id: "skills" }, h("h2", { class: "h3" }, "Skill gaps & learning roadmap"), skillsEl)),
        h("div", { class: "stack" },
          h("section", { class: "card card-pad stack" }, h("h2", { class: "h3" }, "Original resume"),
            current ? h("div", { class: "res-row" }, h("div", { class: "res-icon" }, icon("lock", 16)),
              h("div", { class: "grow", style: { minWidth: 0 } }, h("div", { class: "strong truncate" }, current.filename), h("div", { class: "xs muted" }, `Uploaded ${fmt.date(current.created_at)} · ${(current.size / 1024).toFixed(0)} KB · never modified`)),
              h("a", { class: "btn btn-sm", href: `/api/profile/uploads/${current.id}/download`, target: "_blank", rel: "noopener" }, "View"),
              h("a", { class: "btn btn-sm btn-ghost", href: `/api/profile/uploads/${current.id}/download`, download: "" }, icon("download", 14)))
              : h("p", { class: "small muted" }, "No resume uploaded yet."),
            resumeUploader({ label: "Upload a replacement", onDone: () => { toast("Review the changes on your Profile before they're applied.", "info", { timeout: 7000 }); ctx.navigate("/app/profile"); } }),
            originals.length > 1 ? h("details", { class: "small" }, h("summary", null, `Previous uploads (${originals.length - 1})`),
              h("ul", { class: "src-list" }, originals.slice(1).map((u) => h("li", null, h("a", { href: `/api/profile/uploads/${u.id}/download` }, u.filename), h("span", { class: "xs muted" }, ` · ${fmt.date(u.created_at)}`))))) : null),
          h("section", { class: "card card-pad" }, h("h3", null, "How tailoring works"), h("ul", { class: "evidence-list small" },
            h("li", null, "Available for every Recommended job (eligible, verified, 4.0/10 or more)."),
            h("li", null, "Uses only details you confirmed. Wording improves; facts never change."),
            h("li", null, "Every new version starts as Awaiting Review and is used only after you approve it."),
            h("li", null, "Single-column ATS-friendly layout, PDF and DOCX.")))))));

    function paintSkills(rm) {
      const gaps = rm?.skills || [];
      mount(skillsEl, h("p", { class: "xs muted" }, `Based on the requirements of your last ${rm?.jobs_analyzed ?? "few"} relevant jobs. Missing skills are never added to your resume.`),
        gaps.length ? h("div", { class: "gap-table" }, gaps.slice(0, 12).map((g) => h("div", { class: "gap-row" },
              h("div", { class: "grow" }, h("div", { class: "row", style: { gap: "6px" } }, h("strong", null, g.skill),
                h("span", { class: `badge ${g.priority === "High" ? "b-danger" : g.priority === "Medium" ? "b-warning" : "b-neutral"}` }, `${g.priority} priority`),
                g.classification === "transferable" ? h("span", { class: "badge b-outline" }, `related: ${g.transferable_via}`) : h("span", { class: "badge b-outline" }, "need to learn")),
                h("div", { class: "xs muted" }, g.why),
                h("div", { class: "xs" }, (g.resources || []).length ? g.resources.map((r) => h("a", { href: r.url, target: "_blank", rel: "noopener noreferrer" }, icon("external", 11), ` ${r.title} (free)`))
                  : h("span", { class: "muted" }, "No official free resource on file — search the tool's official documentation."), h("span", { class: "muted" }, ` · ${g.effort_estimate} (rough estimate)`))))))
              : callout("info", "Skill gaps appear once a few jobs have been evaluated against your profile."),
            prof.active ? h("div", { class: "xs muted" }, "Skills you already have: ", (prof.active.data.skills || []).filter((s) => s.status === "verified").map((s) => s.name).slice(0, 20).join(", ") || "none confirmed") : null);
    }
    get("/api/roadmap").then(paintSkills).catch(() => paintSkills(null));
    if (location.hash === "#skills") document.getElementById("skills")?.scrollIntoView();
  };
  await load();
}
