// Profile (spec Part 15): personal + professional details, completeness, edit, resume upload/replace.
// Application history is not shown here. Changes mark job scores as possibly outdated (recalculated on next discovery).
import { h, icon, mount, fmt } from "../ui/dom.js";
import { get, post } from "../api.js";
import { callout, errorState, loading, meter, toast, withBusy } from "../ui/components.js";
import { comparisonView, resumeUploader, reviewEditor } from "./profile_editor.js";

function completeness(d, user) {
  const ver = (k) => (d?.[k] || []).filter((i) => i.status === "verified").length;
  const b = d?.basics || {};
  const checks = [
    ["Name", !!(b.name?.status === "verified" && b.name.value)], ["Email", !!(user?.email)], ["Phone", !!(user?.phone || b.phone?.value)],
    ["Skills", ver("skills") >= 3], ["Experience or projects", ver("experience") + ver("projects") > 0], ["Education", ver("education") > 0],
    ["Links", ver("links") > 0], ["Summary", d?.summary?.status === "verified"]];
  return { pct: Math.round((100 * checks.filter((c) => c[1]).length) / checks.length), missing: checks.filter((c) => !c[1]).map((c) => c[0]) };
}

export async function render(ctx) {
  ctx.setTitle("Profile");
  let editor = null;
  const onBeforeUnload = (e) => { if (editor?.isDirty()) { e.preventDefault(); e.returnValue = ""; } };
  window.addEventListener("beforeunload", onBeforeUnload);

  async function load(comparison) {
    mount(ctx.root, loading(4));
    let p;
    try { p = await get("/api/profile"); } catch (e) { mount(ctx.root, errorState(e, () => load())); return; }
    if (!ctx.isCurrent()) return;
    if (p.draft) return renderEdit(p, comparison);
    return renderView(p);
  }

  function renderEdit(p, comparison) {
    editor = reviewEditor({ draft: p.draft, confirmLabel: "Save profile", showDiscard: true,
      onConfirmed: () => { toast("Profile saved. Job scores will update on the next discovery run.", "success"); load(); },
      onDiscarded: () => { toast("Edits discarded.", "info"); load(); } });
    mount(ctx.root, h("div", { class: "page" },
      h("div", { class: "page-head compact" }, h("div", null, h("h1", null, p.active ? "Edit profile" : "Your profile"),
        h("p", { class: "muted small" }, "Edit anything that's wrong. Only confirmed details are used. Nothing changes until you save."))),
      comparison ? comparisonView(comparison) : null, editor.el));
  }

  function renderView(p) {
    const u = ctx.session.user || {};
    const d = p.active?.data;
    if (!d) {
      mount(ctx.root, h("div", { class: "page" }, h("div", { class: "page-head compact" }, h("h1", null, "Profile")),
        h("div", { class: "card card-pad stack" }, h("p", null, "Add your resume to build your profile. You can also enter details manually."),
          resumeUploader({ onDone: (r) => load(r.comparison) }),
          h("button", { class: "btn btn-ghost", onclick: (e) => withBusy(e.currentTarget, async () => { await post("/api/profile/blank"); load(); }) }, icon("edit", 16), "Enter details manually"))));
      return;
    }
    const c = completeness(d, u);
    const ver = (k) => (d[k] || []).filter((i) => i.status === "verified");
    const b = d.basics || {};
    const val = (k) => (b[k]?.status === "verified" ? b[k].value : null);
    const edit = h("button", { class: "btn btn-primary", onclick: (e) => withBusy(e.currentTarget, async () => { await post("/api/profile/update"); load(); }) }, icon("edit", 16), "Edit profile");
    const sec = (title, items, render) => h("section", { class: "card card-pad prof-sec" }, h("h3", null, title, h("span", { class: "count-chip" }, String(items.length))),
      items.length ? render(items) : h("p", { class: "xs muted" }, "Not provided"));
    mount(ctx.root, h("div", { class: "page" },
      h("div", { class: "page-head compact row-between wrap" }, h("div", null, h("h1", null, "Profile"), h("p", { class: "muted small" }, `Confirmed version ${p.active.version} · updated ${fmt.date(p.active.confirmed_at)}`)), edit),
      h("div", { class: "prof-grid" },
        h("div", { class: "stack" },
          h("section", { class: "card card-pad" }, h("h3", null, "Personal"),
            h("dl", { class: "kv" }, h("dt", null, "Name"), h("dd", null, val("name") || u.name || "Not provided"), h("dt", null, "Email"), h("dd", null, u.email || "Not provided"),
              h("dt", null, "Phone"), h("dd", null, u.phone || val("phone") || "Not provided", u.phone ? h("span", { class: "xs muted" }, u.phone_verified ? " · verified" : " · unverified") : null),
              h("dt", null, "Location"), h("dd", null, val("location") || "Not provided")),
            h("p", { class: "xs muted" }, "Change your sign-in email or phone in ", h("a", { href: "/app/settings#security" }, "Settings → Account security"), ".")),
          sec("Skills", ver("skills"), (xs) => h("div", { class: "tags" }, xs.map((s) => h("span", { class: "tag ok" }, s.name)))),
          sec("Experience", ver("experience"), (xs) => h("div", { class: "stack" }, xs.map((e) => h("div", null, h("strong", null, `${e.title || ""}${e.company ? " · " + e.company : ""}`),
            h("div", { class: "xs muted" }, `${e.start || "?"} – ${e.end || "?"}${e.is_internship ? " · internship" : ""}`),
            (e.bullets || []).length ? h("ul", { class: "evidence-list small" }, e.bullets.map((x) => h("li", null, x))) : null)))),
          sec("Education", ver("education"), (xs) => h("div", { class: "stack" }, xs.map((e) => h("div", { class: "small" }, h("strong", null, e.degree || "Degree"), e.field ? ` in ${e.field}` : "", e.institution ? ` · ${e.institution}` : "", e.end ? ` (${e.end})` : "")))),
          sec("Projects", ver("projects"), (xs) => h("div", { class: "stack" }, xs.map((x) => h("div", { class: "small" }, h("strong", null, x.name), (x.bullets || []).length ? ` — ${x.bullets.join(" ")}` : "")))),
          sec("Links", ver("links"), (xs) => h("ul", { class: "src-list" }, xs.map((l) => h("li", null, h("a", { href: l.url, target: "_blank", rel: "noopener noreferrer" }, icon("external", 12), `${l.label || "Link"}: ${l.url}`)))))),
        h("div", { class: "stack" },
          h("section", { class: "card card-pad" }, h("h3", null, "Profile completeness"), h("div", { class: "row" }, h("span", { class: "an-num" }, `${c.pct}%`), h("div", { class: "grow" }, meter(c.pct, 100, c.pct >= 75 ? "ok" : "warn"))),
            c.missing.length ? h("p", { class: "xs muted" }, "Missing: ", c.missing.join(", ")) : h("p", { class: "xs muted" }, "Complete.")),
          h("section", { class: "card card-pad stack" }, h("h3", null, "Resume"),
            h("p", { class: "small text-2" }, "Upload a newer resume. We'll show what it adds, changes or leaves out, and nothing changes until you confirm."),
            resumeUploader({ label: "Upload a replacement resume", onDone: (r) => load(r.comparison) }),
            h("a", { class: "small", href: "/app/resumes" }, "See original and previous versions in Resume Studio")),
          callout("info", "When your profile changes, job scores are marked as possibly outdated and recalculated on the next discovery run.")))));
  }

  await load();
  return () => window.removeEventListener("beforeunload", onBeforeUnload);
}
