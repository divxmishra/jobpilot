import { h, icon, mount } from "../../ui/dom.js";
import { api, post } from "../../api.js";
import { callout, withBusy } from "../../ui/components.js";
import { page } from "./_layout.js";

const ERRORS = {
  oauth_state: "Google sign-in expired. Please try again.", oauth_failed: "Google sign-in failed. Please try again.",
  email_unverified: "Your Google email address isn't verified, so it can't be used to sign in.", suspended: "This account is suspended. Contact support if you think this is a mistake.",
  registration_closed: "New registrations are currently closed. Existing users can still sign in.", rate_limited: "Too many sign-in attempts. Please wait a few minutes and try again.",
};
const EMAIL_RE = /^[^@\s]{1,64}@[^@\s]+\.[A-Za-z]{2,}$/;

function passwordProblem(pw, email = "") {
  if (pw.length < 10) return "Use at least 10 characters.";
  if (/^\d+$/.test(pw) || /^[A-Za-z]+$/.test(pw)) return "Mix letters with numbers or symbols.";
  if (email && pw.toLowerCase() === email.toLowerCase()) return "Don't use your email as your password.";
  return null;
}

/** Labelled input with an inline error slot wired up via aria-describedby. */
function field(id, label, type = "text", attrs = {}) {
  const { hint, ...rest } = attrs;
  const err = h("span", { class: "field-error", id: `${id}-err`, role: "alert" });
  const hintEl = hint ? h("span", { class: "hint", id: `${id}-hint` }, hint) : null;
  const input = h("input", { id, name: id, type, "aria-describedby": [hint ? `${id}-hint` : null, `${id}-err`].filter(Boolean).join(" "), ...rest });
  const wrap = h("label", { class: "field", for: id }, label, input, hintEl, err);
  const setError = (msg) => { err.textContent = msg || ""; input.toggleAttribute("aria-invalid", !!msg); if (msg) input.setAttribute("aria-invalid", "true"); };
  input.addEventListener("input", () => setError(""));
  return { wrap, input, setError };
}

const authHead = (title, sub) => [h("span", { class: "auth-kicker mono" }, "JobPilot"), h("h1", null, title), sub ? h("p", { class: "text-2 small" }, sub) : null];

export async function render(ctx) {
  const mode = ctx.match[1];
  const cfg = ctx.session.config;
  const next = ctx.query.get("next");
  const safeNext = next && next.startsWith("/") && !next.startsWith("//") ? next : null;
  const goNext = (staff) => { location.href = safeNext || (staff && mode === "setup-owner" ? "/admin" : "/app"); };
  if (ctx.session.authenticated && ["login", "register"].includes(mode)) { ctx.navigate(safeNext || "/app", { replace: true }); return; }
  const out = h("div", { role: "alert", "aria-live": "assertive" });
  const fail = (e) => mount(out, callout("danger", e.status === 0 ? "Can't reach JobPilot. Check your connection and try again." : e.message));
  const googleBtn = (label) => cfg.google_login ? [h("a", { class: "btn google-btn", href: "/api/auth/google/start" }, googleIcon(), label),
    h("div", { class: "divider" }, "or use email")] : [];
  let card;

  if (mode === "login") {
    ctx.setTitle("Sign in");
    const email = field("email", "Email", "email", { autocomplete: "email", required: true, inputmode: "email" });
    const pw = field("pw", "Password", "password", { autocomplete: "current-password", required: true });
    const remember = h("input", { type: "checkbox", id: "remember", checked: true });
    const btn = h("button", { class: "btn btn-primary btn-block", type: "submit" }, "Sign in");
    card = h("form", { class: "card auth-card stack", novalidate: true, onsubmit: (e) => { e.preventDefault();
      const em = email.input.value.trim();
      let bad = false;
      if (!EMAIL_RE.test(em)) { email.setError("Enter a valid email address."); bad = true; }
      if (!pw.input.value) { pw.setError("Enter your password."); bad = true; }
      if (bad) return;
      withBusy(btn, async () => {
        try { const r = await post("/api/auth/login", { email: em, password: pw.input.value, remember: remember.checked }); goNext(r.is_staff); }
        catch (er) { fail(er); pw.input.select(); }
      }); } },
    ...authHead("Welcome back", "Sign in to continue your job search."),
    ctx.query.get("error") ? callout("danger", ERRORS[ctx.query.get("error")] || "Sign-in failed. Please try again.") : null,
    ctx.query.get("reset") === "1" ? callout("success", "Password updated. Sign in with your new password.") : null,
    ...googleBtn("Continue with Google"), email.wrap, pw.wrap,
    h("div", { class: "row-between small" }, h("label", { class: "check", for: "remember" }, remember, "Keep me signed in"), h("a", { href: "/forgot-password" }, "Forgot password?")),
    out, btn,
    cfg.registration_open ? h("p", { class: "small auth-switch" }, "New to JobPilot? ", h("a", { href: "/register" }, "Create an account")) : null);
  } else if (mode === "register") {
    ctx.setTitle("Create account");
    if (!cfg.registration_open) {
      card = h("div", { class: "card auth-card stack" }, ...authHead("Sign-ups are paused", "New accounts aren't being accepted right now. If you already have an account, you can sign in as usual."),
        h("a", { class: "btn btn-primary btn-block", href: "/login" }, "Sign in"), cfg.demo_enabled ? h("a", { class: "btn btn-block", href: "/demo" }, "Explore the demo") : null);
    } else {
      const name = field("name", "Full name", "text", { autocomplete: "name", required: true, maxlength: 120 });
      const email = field("email", "Email", "email", { autocomplete: "email", required: true, inputmode: "email" });
      const pw = field("pw", "Password", "password", { autocomplete: "new-password", required: true, hint: "At least 10 characters, mixing letters with numbers or symbols." });
      const pw2 = field("pw2", "Confirm password", "password", { autocomplete: "new-password", required: true });
      const terms = h("input", { type: "checkbox", id: "terms" });
      const termsErr = h("span", { class: "field-error", role: "alert" });
      terms.addEventListener("change", () => { termsErr.textContent = ""; });
      const btn = h("button", { class: "btn btn-accent btn-block", type: "submit" }, "Create account");
      card = h("form", { class: "card auth-card stack", novalidate: true, onsubmit: (e) => { e.preventDefault();
        const vals = { name: name.input.value.trim(), email: email.input.value.trim(), password: pw.input.value, confirm_password: pw2.input.value, accept_terms: terms.checked };
        const checks = [[name, !vals.name && "Enter your full name."], [email, !EMAIL_RE.test(vals.email) && "Enter a valid email address."],
          [pw, passwordProblem(vals.password, vals.email)], [pw2, vals.password !== vals.confirm_password && "Passwords don't match."]];
        let first = null;
        for (const [f, msg] of checks) { f.setError(msg || ""); if (msg && !first) first = f; }
        if (!vals.accept_terms) termsErr.textContent = "Please accept the terms and privacy policy.";
        if (first) { first.input.focus(); return; }
        if (!vals.accept_terms) { terms.focus(); return; }
        withBusy(btn, async () => {
          try { const r = await post("/api/auth/register", vals); location.href = r.next || "/app/setup"; }
          catch (er) {
            if (er.data?.code === "email_exists") {
              mount(out, callout("danger", h("span", null, er.message, " ", h("a", { href: `/login` }, "Sign in"), " or ", h("a", { href: "/forgot-password" }, "reset your password"), ".")));
              email.setError(" "); email.input.focus();
            } else fail(er);
          }
        }); } },
      ...authHead("Create your account", `Free to start. Your ${cfg.trial_days}-day ${cfg.trial_plan || "Pro"} trial begins after you set up your profile.`),
      ...googleBtn("Sign up with Google"), name.wrap, email.wrap, pw.wrap, pw2.wrap,
      h("div", null, h("label", { class: "check", for: "terms" }, terms, h("span", null, "I agree to the ", h("a", { href: "/terms", target: "_blank" }, "terms"), " and ", h("a", { href: "/privacy", target: "_blank" }, "privacy policy"))), termsErr),
      out, btn, h("p", { class: "small auth-switch" }, "Already have an account? ", h("a", { href: "/login" }, "Sign in")));
    }
  } else if (mode === "forgot-password") {
    ctx.setTitle("Reset password");
    const email = field("email", "Email", "email", { autocomplete: "email", inputmode: "email" });
    const btn = h("button", { class: "btn btn-primary btn-block", type: "submit" }, "Send reset link");
    card = h("form", { class: "card auth-card stack", novalidate: true, onsubmit: (e) => { e.preventDefault();
      if (!EMAIL_RE.test(email.input.value.trim())) { email.setError("Enter a valid email address."); return; }
      withBusy(btn, async () => {
        try { const r = await post("/api/auth/forgot-password", { email: email.input.value.trim() }); mount(out, callout(r.email_enabled ? "success" : "info", r.message)); } catch (er) { fail(er); }
      }); } }, ...authHead("Forgot your password?", "Enter your email and we'll send a single-use reset link if an account exists."), email.wrap, out, btn,
    h("a", { class: "small", href: "/login" }, "Back to sign in"));
  } else if (mode === "reset-password") {
    ctx.setTitle("Choose a new password");
    const token = ctx.query.get("token") || "";
    const pw = field("pw", "New password", "password", { autocomplete: "new-password", hint: "At least 10 characters, mixing letters with numbers or symbols." });
    const pw2 = field("pw2", "Confirm new password", "password", { autocomplete: "new-password" });
    const btn = h("button", { class: "btn btn-primary btn-block", type: "submit" }, "Update password");
    card = h("form", { class: "card auth-card stack", novalidate: true, onsubmit: (e) => { e.preventDefault();
      const p1 = pw.input.value, p2 = pw2.input.value;
      const prob = passwordProblem(p1); pw.setError(prob || ""); pw2.setError(p1 !== p2 ? "Passwords don't match." : "");
      if (prob || p1 !== p2) return;
      withBusy(btn, async () => {
        try { await post("/api/auth/reset-password", { token, password: p1, confirm_password: p2 }); location.href = "/login?reset=1"; }
        catch (er) { fail(er); }
      }); } }, ...authHead("Choose a new password", "You'll be signed out on all devices and asked to sign in again."),
    token ? null : callout("danger", "This reset link is incomplete. Request a new one."), pw.wrap, pw2.wrap, out, btn, h("a", { class: "small", href: "/forgot-password" }, "Request a new link"));
  } else if (mode === "verify-email") {
    ctx.setTitle("Verify email");
    card = h("div", { class: "card auth-card stack" }, ...authHead("Verifying your email…"), out);
    api("/api/auth/verify-email", { method: "POST", body: { token: ctx.query.get("token") || "" } })
      .then(() => mount(out, callout("success", h("span", null, "Email verified. ", h("a", { href: "/app" }, "Continue to JobPilot")))))
      .catch((er) => mount(out, callout("danger", h("span", null, er.message, " You can request a new link from your dashboard."))));
  } else {
    ctx.setTitle("Owner setup");
    if (cfg.owner_exists) {
      card = h("div", { class: "card auth-card stack" }, ...authHead("Setup complete", "The owner account already exists."), h("a", { class: "btn btn-primary", href: "/login" }, "Sign in"));
    } else {
      const secret = field("secret", "Owner setup secret", "password", { autocomplete: "off", hint: "The value of OWNER_SETUP_TOKEN (or JOBPILOT_PASSWORD) set in your hosting environment" });
      const name = field("name", "Your name", "text");
      const email = field("email", "Owner email", "email", { autocomplete: "email" });
      const pw = field("pw", "Owner password", "password", { autocomplete: "new-password", hint: "At least 10 characters" });
      const btn = h("button", { class: "btn btn-primary", type: "submit" }, "Create owner account");
      card = h("form", { class: "card auth-card stack", novalidate: true, onsubmit: (e) => { e.preventDefault(); withBusy(btn, async () => {
        try { await post("/api/auth/bootstrap-owner", { setup_secret: secret.input.value, name: name.input.value.trim(), email: email.input.value.trim(), password: pw.input.value }); location.href = "/admin"; }
        catch (er) { fail(er); }
      }); } }, ...authHead("Create the owner account", "One-time setup. The owner is the only account with unrestricted admin access. Two-factor authentication is set up next."),
      secret.wrap, name.wrap, email.wrap, pw.wrap, out, btn);
    }
  }
  mount(ctx.root, page(ctx.session, h("main", { class: "auth-wrap", id: "main" }, card)));
  card.querySelector("input:not([type=checkbox])")?.focus();
}

function googleIcon() {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 18 18"); svg.setAttribute("width", "18"); svg.setAttribute("height", "18"); svg.setAttribute("aria-hidden", "true");
  [["#4285F4", "M17.64 9.2c0-.64-.06-1.25-.16-1.84H9v3.48h4.84a4.14 4.14 0 0 1-1.8 2.72v2.26h2.92c1.7-1.57 2.68-3.88 2.68-6.62z"],
    ["#34A853", "M9 18c2.43 0 4.47-.8 5.96-2.18l-2.92-2.26c-.8.54-1.84.86-3.04.86-2.34 0-4.32-1.58-5.03-3.7H.96v2.33A9 9 0 0 0 9 18z"],
    ["#FBBC05", "M3.97 10.72A5.4 5.4 0 0 1 3.68 9c0-.6.1-1.18.29-1.72V4.95H.96A9 9 0 0 0 0 9c0 1.45.35 2.83.96 4.05l3.01-2.33z"],
    ["#EA4335", "M9 3.58c1.32 0 2.5.45 3.44 1.35l2.58-2.58A9 9 0 0 0 .96 4.95l3.01 2.33C4.68 5.16 6.66 3.58 9 3.58z"]]
    .forEach(([fill, d]) => { const p = document.createElementNS(ns, "path"); p.setAttribute("fill", fill); p.setAttribute("d", d); svg.append(p); });
  return svg;
}
