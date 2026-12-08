import { h, icon, mount } from "../../ui/dom.js";
import { api, post } from "../../api.js";
import { callout, withBusy } from "../../ui/components.js";
import { codeInput, countdown, missingList, passwordHint, passwordMissing, turnstile, waitNotice } from "../../ui/security.js";
import { openContact, page } from "./_layout.js";

const ERRORS = {
  oauth_state: "Google sign-in expired. Please try again.", oauth_failed: "Google sign-in failed. Please try again.",
  email_unverified: "Your Google email address isn't verified, so it can't be used to sign in.", suspended: "This account is suspended. Contact support if you think this is a mistake.",
  registration_closed: "New registrations are currently closed. Existing users can still sign in.", rate_limited: "Too many sign-in attempts. Please wait a few minutes and try again.",
};
const EMAIL_RE = /^[^@\s]{1,64}@[^@\s]+\.[A-Za-z]{2,}$/;

/** Labelled input with an inline error slot wired up via aria-describedby. */
function field(id, label, type = "text", attrs = {}) {
  const { hint, after, ...rest } = attrs;
  const err = h("span", { class: "field-error", id: `${id}-err`, role: "alert" });
  const hintEl = hint ? (typeof hint === "string" ? h("span", { class: "hint", id: `${id}-hint` }, hint) : hint) : null;
  const input = h("input", { id, name: id, type, "aria-describedby": [hint ? `${id}-hint` : null, `${id}-err`].filter(Boolean).join(" "), ...rest });
  const wrap = h("label", { class: "field", for: id }, label, after || input, hintEl, err);
  const setError = (msg) => { if (msg) mount(err, msg); else mount(err); if (msg) input.setAttribute("aria-invalid", "true"); else input.removeAttribute("aria-invalid"); };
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
    const email = field("email", "Email", "email", { autocomplete: "username email", required: true, inputmode: "email" });
    const pw = field("pw", "Password", "password", { autocomplete: "current-password", required: true });
    const remember = h("input", { type: "checkbox", id: "remember" });
    const captchaBox = h("div", { class: "captcha-box" });
    const btn = h("button", { class: "btn btn-primary btn-block", type: "submit" }, "Sign in");
    let captchaToken = null;
    let lockedUntil = 0;
    // Keep the button disabled for the server-provided wait (after withBusy's own re-enable has run).
    const lock = (secs) => { lockedUntil = Date.now() + secs * 1000; setTimeout(() => { btn.disabled = true; }, 0);
      setTimeout(() => { if (Date.now() >= lockedUntil) btn.disabled = false; }, secs * 1000 + 50); };
    const submit = () => withBusy(btn, async () => {
      const em = email.input.value.trim();
      try {
        const r = await post("/api/auth/login", { email: em, password: pw.input.value, remember: remember.checked, captcha_token: captchaToken });
        goNext(r.is_staff);
      } catch (er) {
        captchaToken = null;
        const code = er.data?.code;
        if (code === "captcha_required" && er.data.site_key) {
          mount(out, callout("info", "Please complete the quick check below, then we'll sign you in."));
          mount(captchaBox);
          const tok = await turnstile(captchaBox, er.data.site_key);
          if (tok) { captchaToken = tok; mount(captchaBox); submit(); } else mount(out, callout("danger", "The verification check couldn't load. Please try again."));
        } else if (code === "rate_limited") {
          lock(er.data.retry_after);
          mount(out, waitNotice(er.data.retry_after, () => mount(out)), recoverHint());
        } else if (code === "password_reset_required") {
          mount(out, callout("warn", h("span", null, er.message, " ", h("a", { href: "/forgot-password" }, "Reset your password"))));
        } else {
          fail(er);
          if (er.data?.retry_after) { lock(er.data.retry_after); mount(out, callout("danger", "Incorrect email or password."), waitNotice(er.data.retry_after, () => mount(out))); }
          pw.input.select();
        }
      }
    });
    card = h("form", { class: "card auth-card stack", novalidate: true, onsubmit: (e) => { e.preventDefault();
      let bad = false;
      if (!EMAIL_RE.test(email.input.value.trim())) { email.setError("Enter a valid email address."); bad = true; }
      if (!pw.input.value) { pw.setError("Enter your password."); bad = true; }
      if (!bad) submit(); } },
    ...authHead("Welcome back", "Sign in to continue your job search."),
    (() => { const n = sessionStorage.getItem("jp-login-notice"); if (!n) return null; sessionStorage.removeItem("jp-login-notice"); return callout("info", n); })(),
    ctx.query.get("error") ? callout("danger", ERRORS[ctx.query.get("error")] || "Sign-in failed. Please try again.") : null,
    ctx.query.get("reset") === "1" ? callout("success", "Password updated and all devices signed out. Sign in with your new password.") : null,
    ctx.query.get("email_changed") === "1" ? callout("success", "Email address updated. Sign in with your new address.") : null,
    ...googleBtn("Continue with Google"), email.wrap, pw.wrap,
    h("div", { class: "row-between small" }, h("label", { class: "check", for: "remember" }, remember, "Remember me for 30 days"), h("a", { href: "/forgot-password" }, "Forgot password?")),
    captchaBox, out, btn,
    cfg.registration_open ? h("p", { class: "small auth-switch" }, "New to JobPilot? ", h("a", { href: "/register" }, "Create an account")) : null);
  } else if (mode === "register") {
    ctx.setTitle("Create account");
    if (!cfg.registration_open) {
      card = h("div", { class: "card auth-card stack" }, ...authHead("Sign-ups are paused", "New accounts aren't being accepted right now. If you already have an account, you can sign in as usual."),
        h("a", { class: "btn btn-primary btn-block", href: "/login" }, "Sign in"), cfg.demo_enabled ? h("a", { class: "btn btn-block", href: "/demo" }, "Explore the demo") : null);
    } else {
      const name = field("name", "Full name", "text", { autocomplete: "name", required: true, maxlength: 120 });
      const email = field("email", "Email", "email", { autocomplete: "email", required: true, inputmode: "email" });
      const dial = h("select", { id: "phone-cc", "aria-label": "Country code", autocomplete: "tel-country-code" },
        Object.entries(cfg.dial_codes || { "+91": "India" }).map(([c, n]) => h("option", { value: c, selected: c === "+91" }, `${c} ${n}`)));
      const phoneInput = h("input", { id: "phone", type: "tel", inputmode: "tel", autocomplete: "tel-national", required: true, placeholder: "98765 43210", "aria-describedby": "phone-hint phone-err" });
      const phone = field("phone", "Phone number", "tel", { after: h("div", { class: "phone-row" }, dial, phoneInput),
        hint: "Used to help you recover your account later. Verification is optional." });
      const phoneErr = phone.wrap.querySelector(".field-error");
      phone.input = phoneInput;
      phone.setError = (msg) => { if (msg) { mount(phoneErr, msg); phoneInput.setAttribute("aria-invalid", "true"); } else { mount(phoneErr); phoneInput.removeAttribute("aria-invalid"); } };
      phoneInput.addEventListener("input", () => phone.setError(""));
      const pw = field("pw", "Password", "password", { autocomplete: "new-password", required: true, hint: passwordHint("pw-hint") });
      const pw2 = field("pw2", "Confirm password", "password", { autocomplete: "new-password", required: true });
      const terms = h("input", { type: "checkbox", id: "terms" });
      const termsErr = h("span", { class: "field-error", role: "alert" });
      terms.addEventListener("change", () => { termsErr.textContent = ""; });
      const btn = h("button", { class: "btn btn-accent btn-block", type: "submit" }, "Create account");
      const fullPhone = () => { const v = phoneInput.value.trim(); return v.startsWith("+") || v.startsWith("00") ? v : `${dial.value} ${v}`; };
      card = h("form", { class: "card auth-card stack", novalidate: true, onsubmit: (e) => { e.preventDefault();
        const vals = { name: name.input.value.trim(), email: email.input.value.trim(), phone: fullPhone(), password: pw.input.value,
          confirm_password: pw2.input.value, accept_terms: terms.checked };
        const missing = passwordMissing(vals.password);
        const digits = phoneInput.value.replace(/\D/g, "");
        const checks = [[name, !vals.name && "Enter your full name."], [email, !EMAIL_RE.test(vals.email) && "Enter a valid email address."],
          [phone, !digits ? "Enter your phone number." : digits.length < 6 ? "Enter a valid phone number." : null],
          [pw, missing.length ? missingList(missing) : null], [pw2, vals.password !== vals.confirm_password && "Passwords don't match."]];
        let first = null;
        for (const [f, msg] of checks) { f.setError(msg || ""); if (msg && !first) first = f; }
        if (!vals.accept_terms) termsErr.textContent = "Please accept the terms and privacy policy.";
        if (first) { first.input.focus(); return; }
        if (!vals.accept_terms) { terms.focus(); return; }
        withBusy(btn, async () => {
          try { const r = await post("/api/auth/register", vals); location.href = r.next || "/app/setup"; }
          catch (er) {
            const d = er.data || {};
            if (d.code === "email_exists") {
              mount(out, callout("danger", h("span", null, er.message, " ", h("a", { href: `/login` }, "Sign in"), " or ", h("a", { href: "/forgot-password" }, "reset your password"), ".")));
              email.input.setAttribute("aria-invalid", "true"); email.input.focus();
            } else if (d.errors) {
              const map = { name, email, phone, password: pw, confirm_password: pw2 };
              for (const [k, msg] of Object.entries(d.errors)) {
                if (k === "terms") termsErr.textContent = msg;
                else if (k === "password" && d.password_problems?.length) map.password.setError(missingList(d.password_problems));
                else map[k]?.setError(msg);
              }
              mount(out);
            } else if (d.code === "rate_limited") mount(out, waitNotice(d.retry_after));
            else fail(er);
          }
        }); } },
      ...authHead("Create your account", `Free to start. Your ${cfg.trial_days}-day ${cfg.trial_plan || "Pro"} trial begins after you set up your profile.`),
      ...googleBtn("Sign up with Google"), name.wrap, email.wrap, phone.wrap, pw.wrap, pw2.wrap,
      h("div", null, h("label", { class: "check", for: "terms" }, terms, h("span", null, "I agree to the ", h("a", { href: "/terms", target: "_blank" }, "terms"), " and ", h("a", { href: "/privacy", target: "_blank" }, "privacy policy"))), termsErr),
      out, btn, h("p", { class: "small auth-switch" }, "Already have an account? ", h("a", { href: "/login" }, "Sign in")));
    }
  } else if (mode === "forgot-password") {
    ctx.setTitle("Reset password");
    card = h("div", { class: "card auth-card stack" });
    const alt = () => h("details", { class: "recover-alt small" }, h("summary", null, "Can't access your email?"),
      h("div", { class: "stack mt-2" },
        cfg.sms_enabled ? h("p", null, "You can recover with a code sent to your verified phone number.") : h("p", { class: "text-2" }, "SMS recovery isn't available yet."),
        h("p", { class: "text-2" }, "Contact support. We'll verify your identity before helping, and you'll get an email alert when a recovery link is issued."),
        h("button", { class: "btn btn-sm", type: "button", style: { alignSelf: "flex-start" }, onclick: () => openContact(cfg, { subject: "Account recovery: can't access my email" }) }, icon("mail", 14), "Contact support")));
    const stepEmail = (prefill = "") => {
      const email = field("email", "Email", "email", { autocomplete: "email", inputmode: "email", value: prefill });
      const btn = h("button", { class: "btn btn-primary btn-block", type: "submit" }, "Send code");
      const o = h("div", { role: "alert" });
      mount(card, h("form", { class: "stack", novalidate: true, onsubmit: (e) => { e.preventDefault();
        const em = email.input.value.trim();
        if (!EMAIL_RE.test(em)) { email.setError("Enter a valid email address."); return; }
        withBusy(btn, async () => {
          try {
            const r = await post("/api/auth/forgot-password", { email: em });
            if (!r.email_enabled) { mount(o, callout("info", r.message)); return; }
            stepCode(em, r.message, r.resend_after);
          } catch (er) { mount(o, er.data?.retry_after ? waitNotice(er.data.retry_after) : callout("danger", er.message)); }
        }); } },
      ...authHead("Forgot your password?", "We'll email a 6-digit code to your registered address."), email.wrap, o, btn,
      alt(), h("a", { class: "small", href: "/login" }, "Back to sign in")));
      email.input.focus();
    };
    const stepCode = (em, message, resendAfter) => {
      const code = codeInput("reset-code");
      const btn = h("button", { class: "btn btn-primary btn-block", type: "submit" }, "Verify code");
      const resend = h("button", { class: "btn btn-ghost btn-sm", type: "button" }, "Resend code");
      const o = h("div", { role: "alert" });
      resend.addEventListener("click", () => withBusy(resend, async () => {
        try { const r = await post("/api/auth/forgot-password", { email: em }); mount(o, callout("success", "A new code is on its way. Earlier codes no longer work.")); countdown(resend, r.resend_after || 60, "Resend code"); }
        catch (er) { if (er.data?.retry_after) countdown(resend, er.data.retry_after, "Resend code"); mount(o, callout("danger", er.message)); }
      }));
      mount(card, h("form", { class: "stack", novalidate: true, onsubmit: (e) => { e.preventDefault();
        if (code.value.length !== 6) { mount(o, callout("danger", "Enter the 6-digit code from the email.")); return; }
        withBusy(btn, async () => {
          try { const r = await post("/api/auth/forgot-password/verify", { email: em, code: code.value }); stepPassword(r.reset_token); }
          catch (er) { mount(o, er.data?.retry_after ? waitNotice(er.data.retry_after) : callout("danger", er.message)); code.select(); }
        }); } },
      ...authHead("Check your email", message), h("label", { class: "field", for: "reset-code" }, "6-digit code", code), o, btn,
      h("div", { class: "row-between small" }, resend, h("button", { class: "btn btn-ghost btn-sm", type: "button", onclick: () => stepEmail(em) }, "Use a different email")), alt()));
      countdown(resend, resendAfter || 60, "Resend code");
      code.focus();
    };
    const stepPassword = (token) => { mount(card, newPasswordForm(token, "Choose a new password", "You'll be signed out on all devices and asked to sign in again.")); card.querySelector("input")?.focus(); };
    stepEmail();
  } else if (mode === "reset-password") {
    ctx.setTitle("Choose a new password");
    const token = ctx.query.get("token") || "";
    card = h("div", { class: "card auth-card stack" }, token ? newPasswordForm(token, "Choose a new password", "This single-use link was issued by JobPilot support.")
      : callout("danger", h("span", null, "This reset link is incomplete. ", h("a", { href: "/forgot-password" }, "Start again"))));
  } else if (mode === "verify-email") {
    ctx.setTitle("Verify email");
    card = h("div", { class: "card auth-card stack" }, ...authHead("Verifying your email…"), out);
    api("/api/auth/verify-email", { method: "POST", body: { token: ctx.query.get("token") || "" } })
      .then(() => mount(out, callout("success", h("span", null, "Email verified. ", h("a", { href: "/app" }, "Continue to JobPilot")))))
      .catch((er) => mount(out, callout("danger", h("span", null, er.message, " You can request a new code from your dashboard."))));
  } else {
    ctx.setTitle("Owner setup");
    if (cfg.owner_exists) {
      card = h("div", { class: "card auth-card stack" }, ...authHead("Setup complete", "The owner account already exists."), h("a", { class: "btn btn-primary", href: "/login" }, "Sign in"));
    } else {
      const secret = field("secret", "Owner setup secret", "password", { autocomplete: "off", hint: "The value of OWNER_SETUP_TOKEN (or JOBPILOT_PASSWORD) set in your hosting environment" });
      const name = field("name", "Your name", "text");
      const email = field("email", "Owner email", "email", { autocomplete: "email" });
      const pw = field("pw", "Owner password", "password", { autocomplete: "new-password", hint: passwordHint("owner-pw-hint") });
      const btn = h("button", { class: "btn btn-primary", type: "submit" }, "Create owner account");
      card = h("form", { class: "card auth-card stack", novalidate: true, onsubmit: (e) => { e.preventDefault();
        const missing = passwordMissing(pw.input.value);
        if (missing.length) { pw.setError(missingList(missing)); return; }
        withBusy(btn, async () => {
          try { await post("/api/auth/bootstrap-owner", { setup_secret: secret.input.value, name: name.input.value.trim(), email: email.input.value.trim(), password: pw.input.value }); location.href = "/admin"; }
          catch (er) { fail(er); }
        }); } }, ...authHead("Create the owner account", "One-time setup. The owner is the only account with unrestricted admin access. Two-factor authentication is set up next."),
      secret.wrap, name.wrap, email.wrap, pw.wrap, out, btn);
    }
  }
  mount(ctx.root, page(ctx.session, h("main", { class: "auth-wrap", id: "main" }, card)));
  card.querySelector("input:not([type=checkbox])")?.focus();
}

function recoverHint() {
  return h("p", { class: "small text-2" }, "Didn't make these attempts? ", h("a", { href: "/forgot-password" }, "Reset your password"), " to secure your account.");
}

function newPasswordForm(token, title, sub) {
  const pw = field("pw", "New password", "password", { autocomplete: "new-password", hint: passwordHint("np-hint") });
  const pw2 = field("pw2", "Confirm new password", "password", { autocomplete: "new-password" });
  const btn = h("button", { class: "btn btn-primary btn-block", type: "submit" }, "Update password");
  const o = h("div", { role: "alert" });
  return h("form", { class: "stack", novalidate: true, onsubmit: (e) => { e.preventDefault();
    const p1 = pw.input.value, p2 = pw2.input.value, missing = passwordMissing(p1);
    pw.setError(missing.length ? missingList(missing) : ""); pw2.setError(p1 !== p2 ? "Passwords don't match." : "");
    if (missing.length || p1 !== p2) return;
    withBusy(btn, async () => {
      try { const r = await post("/api/auth/reset-password", { token, password: p1, confirm_password: p2 }); location.href = r.next || "/login?reset=1"; }
      catch (er) { if (er.data?.password_problems) pw.setError(missingList(er.data.password_problems)); else mount(o, callout("danger", er.message)); }
    }); } }, ...authHead(title, sub), pw.wrap, pw2.wrap, o, btn, h("a", { class: "small", href: "/login" }, "Back to sign in"));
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
