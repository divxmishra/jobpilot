import { h, icon, mount, fmt } from "../ui/dom.js";
import { api, del, get, patch, post } from "../api.js";
import { callout, confirmDialog, errorState, loading, toast, withBusy } from "../ui/components.js";
import { pageHead, section } from "./_common.js";

export async function render(ctx) {
  ctx.setTitle("Account & privacy");
  mount(ctx.root, loading(3));
  let a;
  try { a = await get("/api/account"); } catch (e) { mount(ctx.root, errorState(e)); return; }
  const u = a.user;
  const reauth = ctx.query.get("reauth");
  const reauthBtn = (label) => h("a", { class: "btn", href: "/api/auth/google/start?intent=reauth", style: { alignSelf: "flex-start" } }, icon("shield", 16), label);
  const sessionsEl = h("div", null, loading(2));
  async function loadSessions() {
    let r;
    try { r = await get("/api/account/sessions"); } catch (e) { mount(sessionsEl, errorState(e, loadSessions)); return; }
    const others = r.sessions.filter((s) => !s.current);
    mount(sessionsEl, h("div", { class: "stack" },
      h("ul", { class: "session-list" }, r.sessions.map((s) => h("li", null,
        h("div", null, h("strong", { class: "small" }, s.device), s.current ? h("span", { class: "badge b-success", style: { marginLeft: "8px" } }, "This device") : null,
          h("div", { class: "xs muted" }, `Signed in ${fmt.date(s.created_at)} · active ${fmt.ago(s.last_seen_at)}${s.remembered ? "" : " · ends when the browser closes"}`)),
        s.current ? null : h("button", { class: "btn btn-sm", onclick: (e) => withBusy(e.currentTarget, async () => {
          try { await del(`/api/account/sessions/${s.ref}`); toast("Session signed out", "success"); loadSessions(); } catch (er) { toast(er.message, "error"); } }) }, "Sign out")))),
      others.length ? h("button", { class: "btn", style: { alignSelf: "flex-start" }, onclick: (e) => withBusy(e.currentTarget, async () => {
        try { const x = await post("/api/account/sessions/revoke-others"); toast(`Signed out ${x.revoked} other session(s)`, "success"); loadSessions(); } catch (er) { toast(er.message, "error"); } }) },
      icon("logout", 16), "Sign out of all other devices") : h("p", { class: "xs muted" }, "No other active sessions.")));
  }
  const name = h("input", { type: "text", id: "a-name", value: u.name || "" });
  const optOut = h("input", { type: "checkbox", id: "a-opt", checked: !!u.analytics_opt_out });
  const cur = h("input", { type: "password", id: "a-cur", autocomplete: "current-password" });
  const nw = h("input", { type: "password", id: "a-new", autocomplete: "new-password" });
  const pwOut = h("div", { role: "alert" });
  mount(ctx.root, pageHead({ title: "Account & privacy", desc: "Your account details, password, analytics choices, data export and deletion." }),
    h("div", { class: "split" },
      section("Account", h("div", { class: "stack" },
        h("div", { class: "small" }, h("strong", null, "Email: "), u.email, " ", u.email_verified ? h("span", { class: "badge b-success" }, "verified") : h("span", { class: "badge b-neutral" }, a.email_enabled ? "not verified" : "verification unavailable")),
        !u.email_verified && a.email_enabled ? h("button", { class: "btn btn-sm", style: { alignSelf: "flex-start" }, onclick: (e) => withBusy(e.currentTarget, async () => {
          try { await post("/api/auth/resend-verification"); toast("Verification email sent. Check your inbox.", "success"); } catch (er) { toast(er.message, "error"); } }) }, icon("mail", 14), "Resend verification email") : null,
        h("div", { class: "small" }, h("strong", null, "Member since: "), fmt.date(u.created_at), u.google_linked ? " · Google sign-in linked" : ""),
        h("label", { class: "field", for: "a-name" }, "Name", name),
        h("button", { class: "btn btn-primary", style: { alignSelf: "flex-start" }, onclick: (e) => withBusy(e.currentTarget, async () => {
          try { await patch("/api/account", { name: name.value }); toast("Saved", "success"); await ctx.refreshSession(); } catch (er) { toast(er.message, "error"); } }) }, "Save"))),
      section("Password", h("div", { class: "stack" },
        u.has_password ? h("label", { class: "field", for: "a-cur" }, "Current password", cur)
          : h("div", { class: "stack" }, h("p", { class: "small text-2" }, "You sign in with Google. To also set a password, confirm it's you with Google first."), reauth === "ok" ? callout("success", "Identity confirmed for 10 minutes.") : reauthBtn("Confirm with Google")),
        h("label", { class: "field", for: "a-new" }, "New password", h("span", { class: "hint" }, "At least 10 characters; other devices will be signed out"), nw), pwOut,
        h("button", { class: "btn", style: { alignSelf: "flex-start" }, onclick: (e) => withBusy(e.currentTarget, async () => {
          try { await post("/api/account/password", { current_password: cur.value || null, new_password: nw.value }); cur.value = nw.value = ""; mount(pwOut, callout("success", "Password changed")); }
          catch (er) { mount(pwOut, callout("danger", er.message)); } }) }, "Change password"))),
      section("Signed-in devices", h("div", { class: "stack" }, h("p", { class: "small text-2" }, "Sessions where your account is signed in. Sign out any you don't recognise, then change your password."), sessionsEl)),
      section("Analytics & privacy", h("div", { class: "stack" },
        h("p", { class: "small text-2" }, "JobPilot records privacy-conscious usage events (never resume text, answers, messages or keystrokes). ", h("a", { href: "/privacy" }, "Read the disclosure")),
        h("label", { class: "check", for: "a-opt" }, optOut, "Opt out of non-essential usage analytics"),
        h("button", { class: "btn", style: { alignSelf: "flex-start" }, onclick: (e) => withBusy(e.currentTarget, async () => {
          try { await patch("/api/account", { analytics_opt_out: optOut.checked }); toast("Privacy preference saved", "success"); } catch (er) { toast(er.message, "error"); } }) }, "Save preference"))),
      section("Your data", h("div", { class: "stack" },
        h("a", { class: "btn", href: "/api/data/export", download: "", style: { alignSelf: "flex-start" } }, icon("download", 16), "Export all my data"),
        h("hr", { style: { border: 0, borderTop: "1px solid var(--border)", width: "100%" } }),
        h("p", { class: "small text-2" }, "Delete your account and all personal data: profile, resumes, uploaded files, jobs, applications, contacts, settings and sessions. Payment records (if any) are kept without your name for accounting. This cannot be undone."),
        !u.has_password && reauth !== "ok" ? h("div", { class: "stack" }, h("p", { class: "small text-2" }, "Google accounts must confirm their identity before deletion."), reauthBtn("Confirm with Google to continue")) : null,
        reauth === "failed" ? callout("danger", "That Google account doesn't match this JobPilot account.") : null,
        h("button", { class: "btn btn-danger", style: { alignSelf: "flex-start" }, onclick: async () => {
          const ok = await confirmDialog({ title: "Delete your account?", message: "Everything in your account is permanently deleted. Export first if you want a copy.", confirmLabel: "Delete my account", danger: true, typed: "DELETE MY ACCOUNT" });
          if (!ok) return;
          const pw = u.has_password ? await prompt_password() : null;
          if (u.has_password && pw === null) return;
          try { await api("/api/account/delete", { method: "POST", body: { confirm: "DELETE MY ACCOUNT", password: pw } }); location.href = "/?deleted=1"; } catch (er) { toast(er.message, "error"); }
        } }, icon("trash", 16), "Delete account")))));

  loadSessions();

  function prompt_password() {
    return new Promise((resolve) => {
      const pw = h("input", { type: "password", autocomplete: "current-password", "aria-label": "Password" });
      const dlg = h("dialog", { class: "" }, h("div", { class: "modal" }, h("div", { class: "modal-head" }, h("h2", { style: { fontSize: "18px" } }, "Confirm with your password")),
        h("div", { class: "modal-body" }, pw), h("div", { class: "modal-foot" }, h("button", { class: "btn", onclick: () => { dlg.close(); resolve(null); } }, "Cancel"),
          h("button", { class: "btn btn-danger", onclick: () => { dlg.close(); resolve(pw.value); } }, "Delete permanently"))));
      document.body.append(dlg); dlg.showModal(); pw.focus();
      dlg.addEventListener("close", () => dlg.remove());
    });
  }
}
