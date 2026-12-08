import { h, icon, mount, fmt } from "../ui/dom.js";
import { api, del, get, patch, post, put } from "../api.js";
import { badge, callout, confirmDialog, errorState, loading, modal, toast, withBusy } from "../ui/components.js";
import { codeInput, countdown, missingList, passwordHint, passwordMissing, stepUp, waitNotice, withStepUp } from "../ui/security.js";
import { pageHead, section } from "./_common.js";

/** Email verification by 6-digit code (used by the account page and the in-app reminder banner). */
export function verifyEmailDialog(onDone) {
  const code = codeInput("ve-code");
  const out = h("div", { role: "alert" });
  const resend = h("button", { class: "btn btn-ghost btn-sm" }, "Send a new code");
  const ok = h("button", { class: "btn btn-primary" }, "Verify");
  const m = modal({ title: "Verify your email", body: h("div", { class: "stack" },
    h("p", { class: "small text-2" }, "Enter the 6-digit code we emailed you. Codes expire after 10 minutes, and a new code replaces the old one."),
    h("label", { class: "field", for: "ve-code" }, "6-digit code", code), out, h("div", null, resend)),
  footer: [h("button", { class: "btn", onclick: () => m.close() }, "Later"), ok] });
  const send = () => withBusy(resend, async () => {
    try { const r = await post("/api/auth/verify-email/send");
      if (r.already_verified) { m.close(); toast("Your email is already verified", "success"); onDone?.(); return; }
      mount(out, callout("info", `Code sent to ${r.to}.`)); countdown(resend, r.resend_after || 60, "Send a new code"); }
    catch (e) { if (e.data?.retry_after) countdown(resend, e.data.retry_after, "Send a new code"); mount(out, callout(e.data?.code === "otp_cooldown" ? "info" : "danger", e.message)); }
  });
  resend.addEventListener("click", send);
  ok.addEventListener("click", () => withBusy(ok, async () => {
    if (code.value.length !== 6) { mount(out, callout("danger", "Enter the 6-digit code.")); return; }
    try { await post("/api/auth/verify-email/confirm", { code: code.value }); m.close(); toast("Email verified", "success"); onDone?.(); }
    catch (e) { mount(out, callout("danger", e.message)); code.select(); }
  }));
  send();
  code.focus();
}

/** Generic code-entry dialog. Resolves with the code or null. */
function askCode(title, text) {
  return new Promise((resolve) => {
    const code = codeInput("ac-code");
    const out = h("div", { role: "alert" });
    let settled = false;
    const done = (v) => { if (!settled) { settled = true; resolve(v); } };
    const go = h("button", { class: "btn btn-primary" }, "Confirm");
    const m = modal({ title, onClose: () => done(null), body: h("div", { class: "stack" }, h("p", { class: "small text-2" }, text),
      h("label", { class: "field", for: "ac-code" }, "6-digit code", code), out),
    footer: [h("button", { class: "btn", onclick: () => m.close() }, "Cancel"), go] });
    go.addEventListener("click", () => { if (code.value.length !== 6) { mount(out, callout("danger", "Enter the 6-digit code.")); return; } done(code.value); m.close(); });
    code.addEventListener("keydown", (e) => { if (e.key === "Enter") go.click(); });
    code.focus();
  });
}

async function downloadSensitive(url, filename, opts) {
  const fetchIt = async () => {
    const res = await fetch(url, { credentials: "same-origin" });
    if ((res.headers.get("content-type") || "").includes("application/json") && !res.ok) {
      const d = await res.json(); const err = new Error(d.detail || "Download failed"); err.data = d; throw err;
    }
    if (!res.ok) throw new Error(`Download failed (${res.status})`);
    return res.blob();
  };
  const blob = await withStepUp(fetchIt, opts);
  if (!blob) return;
  const a = h("a", { href: URL.createObjectURL(blob), download: filename });
  document.body.append(a); a.click(); a.remove();
}

export async function render(ctx) {
  ctx.setTitle("Account & security");
  mount(ctx.root, loading(3));
  let a;
  try { a = await get("/api/account"); } catch (e) { mount(ctx.root, errorState(e)); return; }
  const u = a.user;
  const suOpts = { hasPassword: u.has_password };
  const reauth = ctx.query.get("reauth");
  if (reauth === "ok") toast("Identity confirmed for 10 minutes", "success");
  if (reauth === "failed") toast("That Google account doesn't match this JobPilot account", "error");
  if (ctx.query.get("stepup") === "otp") {
    askCode("Enter your email code", "We emailed you a 6-digit code to finish confirming it's you.").then(async (c) => {
      if (!c) return;
      try { await post("/api/account/step-up/verify", { code: c }); toast("Identity confirmed for 10 minutes", "success"); } catch (e) { toast(e.message, "error"); }
    });
  }

  // ---------------------------------------------------------------- profile & contact
  const name = h("input", { type: "text", id: "a-name", value: u.name || "", autocomplete: "name" });
  const emailRow = h("div", { class: "stack" },
    h("div", { class: "row" }, h("strong", { class: "small" }, "Email"), h("span", { class: "small" }, u.email),
      u.email_verified ? badge("verified") : h("span", { class: "badge b-warning" }, icon("alert", 12), "Not verified")),
    h("div", { class: "row" },
      !u.email_verified && a.email_enabled ? h("button", { class: "btn btn-sm", onclick: () => verifyEmailDialog(() => render(ctx)) }, icon("mail", 14), "Verify email") : null,
      a.email_enabled ? h("button", { class: "btn btn-sm", onclick: () => changeEmail() }, "Change email") : h("span", { class: "xs muted" }, "Email changes and codes need email delivery, which isn't configured yet.")));
  const phoneRow = h("div", { class: "stack" },
    h("div", { class: "row" }, h("strong", { class: "small" }, "Phone"), h("span", { class: "small" }, u.phone || "Not set"),
      u.phone ? (u.phone_verified ? badge("verified") : h("span", { class: "badge b-neutral" }, "Unverified")) : null),
    h("div", { class: "row" }, h("button", { class: "btn btn-sm", onclick: () => changePhone() }, u.phone ? "Change number" : "Add number"),
      u.phone && !u.phone_verified && a.sms_enabled ? h("button", { class: "btn btn-sm", onclick: () => verifyPhone() }, "Verify by SMS") : null),
    !a.sms_enabled ? h("p", { class: "xs muted" }, "SMS verification isn't available yet. Unverified numbers are never used for account recovery.") : null);

  async function changeEmail() {
    const ok = await withStepUp(async () => {
      const r = await get("/api/account"); if (!r.step_up_active) { const e = new Error("step"); e.data = { code: "step_up_required" }; throw e; } return true;
    }, { ...suOpts, reason: "Changing your sign-in email is a sensitive action." });
    if (!ok) return;
    const input = h("input", { type: "email", id: "ce-email", autocomplete: "email", inputmode: "email" });
    const out = h("div", { role: "alert" });
    const go = h("button", { class: "btn btn-primary" }, "Send code to new email");
    const m = modal({ title: "Change email address", body: h("div", { class: "stack" },
      h("p", { class: "small text-2" }, "We'll send a code to the new address. Nothing changes until you enter it; then every device is signed out and both addresses get a notice."),
      h("label", { class: "field", for: "ce-email" }, "New email address", input), out),
    footer: [h("button", { class: "btn", onclick: () => m.close() }, "Cancel"), go] });
    go.addEventListener("click", () => withBusy(go, async () => {
      try {
        const r = await post("/api/account/email/start", { new_email: input.value.trim() });
        m.close();
        const c = await askCode("Confirm your new email", `Enter the code we sent to ${r.to}.`);
        if (!c) return;
        const res = await post("/api/account/email/confirm", { code: c });
        location.href = res.next || "/login?email_changed=1";
      } catch (e) { (document.body.contains(out) ? mount(out, callout("danger", e.message)) : toast(e.message, "error")); }
    }));
    input.focus();
  }

  async function changePhone() {
    const cc = h("input", { type: "tel", id: "cp-phone", autocomplete: "tel", inputmode: "tel", placeholder: "+91 98765 43210", value: u.phone || "" });
    const out = h("div", { role: "alert" });
    const go = h("button", { class: "btn btn-primary" }, "Save number");
    const m = modal({ title: u.phone ? "Change phone number" : "Add phone number", body: h("div", { class: "stack" },
      h("label", { class: "field", for: "cp-phone" }, "Phone number with country code", cc), out),
    footer: [h("button", { class: "btn", onclick: () => m.close() }, "Cancel"), go] });
    go.addEventListener("click", () => withBusy(go, async () => {
      try {
        const r = await withStepUp(() => put("/api/account/phone", { phone: cc.value.trim() }), { ...suOpts, reason: "Changing your phone number is a sensitive action." });
        if (!r) return;
        m.close();
        if (r.otp_sent) {
          const c = await askCode("Verify your new number", `Enter the code we texted to ${r.to}. The number is saved only after it's verified.`);
          if (c) { await post("/api/account/phone/verify", { code: c }); toast("Phone number verified and saved", "success"); }
        } else toast("Number saved (unverified)", "success");
        render(ctx);
      } catch (e) { document.body.contains(out) ? mount(out, callout("danger", e.message)) : toast(e.message, "error"); }
    }));
    cc.focus();
  }

  async function verifyPhone() {
    try {
      const r = await post("/api/account/phone/send-code");
      const c = await askCode("Verify your phone", `Enter the code we texted to ${r.to}. It expires in 5 minutes.`);
      if (!c) return;
      await post("/api/account/phone/verify", { code: c }); toast("Phone verified", "success"); render(ctx);
    } catch (e) { toast(e.message, "error"); }
  }

  // ---------------------------------------------------------------- password
  const cur = h("input", { type: "password", id: "a-cur", autocomplete: "current-password" });
  const nw = h("input", { type: "password", id: "a-new", autocomplete: "new-password", "aria-describedby": "a-new-hint" });
  const nw2 = h("input", { type: "password", id: "a-new2", autocomplete: "new-password" });
  const pwOut = h("div", { role: "alert" });
  const pwBtn = h("button", { class: "btn", style: { alignSelf: "flex-start" } }, "Change password");
  pwBtn.addEventListener("click", () => {
    const missing = passwordMissing(nw.value);
    if (u.has_password && !cur.value) { mount(pwOut, callout("danger", "Enter your current password.")); return; }
    if (missing.length) { mount(pwOut, callout("danger", missingList(missing))); return; }
    if (nw.value !== nw2.value) { mount(pwOut, callout("danger", "Passwords don't match.")); return; }
    withBusy(pwBtn, async () => {
      try { const r = await post("/api/account/password", { current_password: cur.value || null, new_password: nw.value, confirm_password: nw2.value });
        cur.value = nw.value = nw2.value = ""; mount(pwOut, callout("success", `Password changed. ${r.revoked} other session(s) signed out.`)); loadSessions(); }
      catch (e) { mount(pwOut, e.data?.retry_after ? waitNotice(e.data.retry_after) : callout("danger", e.data?.password_problems ? missingList(e.data.password_problems) : e.message)); }
    });
  });

  // ---------------------------------------------------------------- sessions & history
  const sessionsEl = h("div", null, loading(2));
  async function loadSessions() {
    let r;
    try { r = await get("/api/account/sessions"); } catch (e) { mount(sessionsEl, errorState(e, loadSessions)); return; }
    const others = r.sessions.filter((s) => !s.current);
    mount(sessionsEl, h("div", { class: "stack" },
      h("ul", { class: "session-list" }, r.sessions.map((s) => h("li", null,
        h("div", null, h("strong", { class: "small" }, s.device), s.current ? h("span", { class: "badge b-success", style: { marginLeft: "8px" } }, "This device") : null,
          h("div", { class: "xs muted" }, `Signed in ${fmt.dateTime(s.created_at)} · active ${fmt.ago(s.last_seen_at)} · ${s.remembered ? "remembered 30 days" : "24-hour session"}`)),
        s.current ? null : h("button", { class: "btn btn-sm", onclick: (e) => withBusy(e.currentTarget, async () => {
          try { await del(`/api/account/sessions/${s.ref}`); toast("Session signed out", "success"); loadSessions(); } catch (er) { toast(er.message, "error"); } }) }, "Sign out")))),
      others.length ? h("button", { class: "btn", style: { alignSelf: "flex-start" }, onclick: (e) => withBusy(e.currentTarget, async () => {
        try { const x = await withStepUp(() => post("/api/account/sessions/revoke-others"), { ...suOpts, reason: "Signing out all other devices is a sensitive action." });
          if (x) { toast(`Signed out ${x.revoked} other session(s)`, "success"); loadSessions(); } } catch (er) { toast(er.message, "error"); } }) },
      icon("logout", 16), "Sign out of all other devices") : h("p", { class: "xs muted" }, "No other active sessions.")));
  }
  const historyEl = h("div", null, loading(2));
  async function loadHistory() {
    let r;
    try { r = await get("/api/account/login-history"); } catch (e) { mount(historyEl, errorState(e, loadHistory)); return; }
    mount(historyEl, r.entries.length ? h("div", { class: "table-wrap" }, h("table", { class: "table responsive" },
      h("thead", null, h("tr", null, ["When", "Device", "Location", "Result"].map((t) => h("th", null, t)))),
      h("tbody", null, r.entries.slice(0, 50).map((e) => h("tr", null,
        h("td", { "data-label": "When" }, fmt.dateTime(e.at)), h("td", { "data-label": "Device" }, `${e.browser || "Unknown browser"} on ${e.os || "unknown device"}`),
        h("td", { "data-label": "Location" }, e.country || "Not available"),
        h("td", { "data-label": "Result" }, e.success ? badge("pass", e.method === "register" ? "Account created" : e.method === "google" ? "Signed in (Google)" : "Signed in")
          : badge("fail", { wrong_password: "Wrong password", suspended: "Blocked: suspended", reset_required: "Blocked: reset required" }[e.reason] || "Failed")))))))
      : h("p", { class: "muted small" }, "No sign-ins recorded yet."), h("p", { class: "xs muted" }, `Kept for ${r.retention_days} days. Location is shown only when the network provides a country.`));
  }

  // ---------------------------------------------------------------- render
  const optOut = h("input", { type: "checkbox", id: "a-opt", checked: !!u.analytics_opt_out });
  const fmtBtn = (label, url, file, reason) => h("button", { class: "btn btn-sm", onclick: (e) => withBusy(e.currentTarget, async () => {
    try { await downloadSensitive(url, file, { ...suOpts, reason }); } catch (er) { toast(er.message, "error"); } }) }, icon("download", 14), label);
  const parts = {
    security: [
      a.on_hold ? callout("warn", h("span", null, h("strong", null, "Sensitive actions are paused. "), `After an unusual sign-in we paused email/phone changes, exports and deletion until ${fmt.dateTime(a.hold_until)}. `,
        h("a", { href: "/forgot-password" }, "Reset your password"), " to lift this now.")) : null,
      h("div", { class: "split" },
        section("Account details", h("div", { class: "stack" },
          h("label", { class: "field", for: "a-name" }, "Full name", name),
          h("button", { class: "btn btn-primary", style: { alignSelf: "flex-start" }, onclick: (e) => withBusy(e.currentTarget, async () => {
            try { await patch("/api/account", { name: name.value }); toast("Saved", "success"); await ctx.refreshSession(); } catch (er) { toast(er.message, "error"); } }) }, "Save"),
          h("hr", { class: "sep" }), emailRow, h("hr", { class: "sep" }), phoneRow,
          h("div", { class: "xs muted" }, `Member since ${fmt.date(u.created_at)}${u.google_linked ? " · Google sign-in linked" : ""}`))),
        section(u.has_password ? "Password" : "Set a password", h("div", { class: "stack" },
          u.has_password ? h("label", { class: "field", for: "a-cur" }, "Current password", cur)
            : h("div", { class: "stack" }, h("p", { class: "small text-2" }, "You sign in with Google. To also set a password, confirm it's you with Google first."),
              h("a", { class: "btn btn-sm", href: "/api/auth/google/start?intent=reauth", style: { alignSelf: "flex-start" } }, icon("shield", 14), "Confirm with Google")),
          h("label", { class: "field", for: "a-new" }, "New password", nw, passwordHint("a-new-hint")),
          h("label", { class: "field", for: "a-new2" }, "Confirm new password", nw2), pwOut,
          h("p", { class: "xs muted" }, "Other devices are signed out and you'll get an email notice."), pwBtn)),
        section("Signed-in devices", h("div", { class: "stack" }, h("p", { class: "small text-2" }, "Sign out any session you don't recognise, then change your password."), sessionsEl)),
        section("Login history", historyEl),
        section("Security", h("div", { class: "stack" },
          h("p", { class: "small text-2" }, "Download your login history, sessions and security events (never passwords, codes or tokens)."),
          h("button", { class: "btn", style: { alignSelf: "flex-start" }, onclick: (e) => withBusy(e.currentTarget, async () => {
            try { await downloadSensitive("/api/account/security-export", "jobpilot-security-export.json", { ...suOpts, reason: "Exporting security data is a sensitive action." }); }
            catch (er) { toast(er.message, "error"); } }) }, icon("download", 16), "Download security data"),
          h("hr", { class: "sep" }),
          h("p", { class: "small text-2" }, "Think someone else used your account? Secure it: every device is signed out and a password reset is required. Your resumes, jobs and applications stay safe."),
          h("button", { class: "btn btn-danger", style: { alignSelf: "flex-start" }, onclick: async () => {
            if (!(await confirmDialog({ title: "Secure your account?", message: "All devices, including this one, will be signed out. You'll need to reset your password by email before signing in again.", confirmLabel: "Secure my account", danger: true }))) return;
            try { const r = await post("/api/account/secure"); location.href = r.next; } catch (er) { toast(er.message, "error"); }
          } }, icon("shield", 16), "This wasn't me: secure my account"))))],
    data: [section("Export your data", h("div", { class: "stack" },
      h("p", { class: "small text-2" }, "Exports never include passwords, session tokens, API keys or other secrets. You'll confirm it's you first."),
      h("div", { class: "row wrap" },
        fmtBtn("Everything (ZIP with files)", "/api/data/export?format=zip", "jobpilot-export.zip", "Exporting your personal data is a sensitive action."),
        fmtBtn("Records (JSON)", "/api/data/export?format=json", "jobpilot-export.json", "Exporting your personal data is a sensitive action."),
        fmtBtn("Records (YAML)", "/api/data/export?format=yaml", "jobpilot-export.yaml", "Exporting your personal data is a sensitive action.")),
      h("div", { class: "row wrap" }, h("a", { class: "btn btn-sm", href: "/api/profile/export?format=pdf", download: "" }, icon("download", 14), "Profile (PDF)"),
        h("a", { class: "btn btn-sm", href: "/api/profile/export?format=docx", download: "" }, icon("download", 14), "Profile (DOCX)")),
      h("p", { class: "xs muted" }, "Tailored resumes download as PDF/DOCX from Resume Studio.")))],
    manage: [
      section("Analytics & privacy", h("div", { class: "stack" },
        h("p", { class: "small text-2" }, "JobPilot records privacy-conscious usage events (never resume text, answers, messages or keystrokes). ", h("a", { href: "/privacy" }, "Read the disclosure")),
        h("label", { class: "check", for: "a-opt" }, optOut, "Opt out of non-essential usage analytics"),
        h("button", { class: "btn", style: { alignSelf: "flex-start" }, onclick: (e) => withBusy(e.currentTarget, async () => {
          try { await patch("/api/account", { analytics_opt_out: optOut.checked }); toast("Privacy preference saved", "success"); } catch (er) { toast(er.message, "error"); } }) }, "Save preference"))),
      section("Delete account", h("div", { class: "stack" },
        h("p", { class: "small" }, h("strong", null, "What is deleted: "), "your profile, original and tailored resumes, uploaded files and attachments, jobs, applications, notes, reminders, contacts, settings, login history and sessions."),
        h("p", { class: "small text-2" }, h("strong", null, "Backups: "), "encrypted backup copies made before deletion can't be edited, so your data may remain inside them until they are replaced. JobPilot keeps the 14 most recent backups and makes one at least every 6 hours, so these copies are removed within about 3.5 days. They are encrypted and only the owner can restore them."),
        h("p", { class: "small text-2" }, "Payment records (if any) are kept without your name for accounting. This cannot be undone — export your data first if you want a copy."),
        h("button", { class: "btn btn-danger", style: { alignSelf: "flex-start" }, onclick: async () => {
          if (!(await stepUp({ ...suOpts, reason: "Deleting your account is permanent." }))) return;
          const ok = await confirmDialog({ title: "Delete your account permanently?", message: "This is the final step. Everything listed above is deleted now and can't be recovered.", confirmLabel: "Delete my account", danger: true, typed: "DELETE MY ACCOUNT" });
          if (!ok) return;
          try { const r = await withStepUp(() => api("/api/account/delete", { method: "POST", body: { confirm: "DELETE MY ACCOUNT" } }), { ...suOpts, reason: "Deleting your account is permanent." });
            if (r) location.href = "/?deleted=1"; } catch (er) { toast(er.message, "error"); }
        } }, icon("trash", 16), "Delete my account")))],
  };
  const only = ctx.part;
  if (only) mount(ctx.root, ...parts[only]);
  else mount(ctx.root, pageHead({ title: "Account & security", desc: "Your details, sign-in security, devices, login history, data export and deletion." }), ...parts.security, ...parts.data, ...parts.manage);
  loadSessions();
  loadHistory();
  void stepUp;
}
