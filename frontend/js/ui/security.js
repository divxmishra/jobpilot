// Shared account-security UI: password rules (mirror of the server policy), one-time-code input,
// resend countdowns, server-driven rate-limit countdowns, step-up verification and Turnstile.
import { h, mount } from "./dom.js";
import { post } from "../api.js";
import { callout, modal } from "./components.js";

export const PASSWORD_RULES = [
  [(p) => p.length >= 8, "At least 8 characters"],
  [(p) => /[A-Z]/.test(p), "At least one uppercase letter (A–Z)"],
  [(p) => /[a-z]/.test(p), "At least one lowercase letter (a–z)"],
  [(p) => /\d/.test(p), "At least one number (0–9)"],
  [(p) => /[^A-Za-z0-9]/.test(p), "At least one special character (e.g. ! @ # $ %)"],
];

/** Unmet rules for a password (same five rules the server enforces; the server also rejects common/breached passwords). */
export function passwordMissing(pw) {
  const missing = PASSWORD_RULES.filter(([ok]) => !ok(pw || "")).map(([, label]) => label);
  if ((pw || "").length > 256) missing.push("At most 256 characters");
  return missing;
}

/** Static requirement list (no live strength meter, by design). */
export function passwordHint(id) {
  return h("ul", { class: "pw-rules", id }, PASSWORD_RULES.map(([, label]) => h("li", null, label)));
}

export function missingList(items) {
  return h("span", null, "Your password needs:", h("ul", { class: "pw-missing" }, items.map((t) => h("li", null, t))));
}

/** 6-digit code input: numeric keyboard on mobile, autofill from SMS/email where the platform supports it. */
export function codeInput(id = "otp") {
  const inp = h("input", { id, type: "text", inputmode: "numeric", autocomplete: "one-time-code", pattern: "[0-9]*", maxlength: 6,
    class: "otp-input", "aria-label": "6-digit code", placeholder: "••••••" });
  inp.addEventListener("input", () => { inp.value = inp.value.replace(/\D/g, "").slice(0, 6); });
  return inp;
}

/** Disable a button for `seconds`, showing the remaining time. Uses the server's value, never a guess. */
export function countdown(btn, seconds, label) {
  clearInterval(btn._cd);
  const end = Date.now() + seconds * 1000;
  const tick = () => {
    const left = Math.max(0, Math.ceil((end - Date.now()) / 1000));
    if (!left) { clearInterval(btn._cd); btn.disabled = false; btn.textContent = label; return; }
    btn.disabled = true;
    btn.textContent = `${label} (${left >= 60 ? `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}` : `${left}s`})`;
  };
  tick();
  btn._cd = setInterval(tick, 1000);
}

/** Live "try again in m:ss" message for rate-limited responses. */
export function waitNotice(seconds, onDone) {
  const span = h("span");
  const el = callout("warn", h("span", null, "Too many attempts. You can try again in ", span, ". This limit is enforced by the server, so refreshing won't skip it."));
  const end = Date.now() + seconds * 1000;
  const tick = () => {
    const left = Math.max(0, Math.ceil((end - Date.now()) / 1000));
    span.textContent = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}`;
    if (!left) { clearInterval(t); onDone?.(); }
  };
  const t = setInterval(tick, 1000);
  tick();
  return el;
}

/** Load Cloudflare Turnstile only when the server says a check is needed; resolves with a token. */
export function turnstile(container, siteKey) {
  return new Promise((resolve) => {
    const render = () => window.turnstile.render(container, { sitekey: siteKey, callback: resolve, "error-callback": () => resolve(null) });
    if (window.turnstile) { render(); return; }
    const s = document.createElement("script");
    s.src = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";
    s.async = true; s.onload = render; s.onerror = () => resolve(null);
    document.head.append(s);
  });
}

/**
 * Step-up verification for sensitive actions: current password (or Google), then an email code.
 * Resolves true when the server has marked this session as recently verified.
 */
export function stepUp({ hasPassword = true, reason = "This is a sensitive action." } = {}) {
  return new Promise((resolve) => {
    let done = false;
    const finish = (ok) => { if (!done) { done = true; resolve(ok); } };
    const out = h("div", { role: "alert" });
    const pw = h("input", { type: "password", id: "su-pw", autocomplete: "current-password" });
    const code = codeInput("su-code");
    const codeWrap = h("label", { class: "field", for: "su-code", hidden: true }, "6-digit code from your email", code);
    const next = h("button", { class: "btn btn-primary" }, hasPassword ? "Continue" : "Continue with Google");
    const m = modal({
      title: "Confirm it's you", onClose: () => finish(false),
      body: h("div", { class: "stack" }, h("p", { class: "small text-2" }, reason, " We'll check your password and email you a one-time code."),
        hasPassword ? h("label", { class: "field", for: "su-pw" }, "Current password", pw) : h("p", { class: "small" }, "You sign in with Google, so confirm with Google first."),
        codeWrap, out),
      footer: [h("button", { class: "btn", onclick: () => m.close() }, "Cancel"), next],
    });
    let stage = "password";
    const submit = async () => {
      if (next.disabled) return;
      next.disabled = true;
      try {
        if (!hasPassword) { location.href = "/api/auth/google/start?intent=reauth"; return; }
        if (stage === "password") {
          if (!pw.value) { mount(out, callout("danger", "Enter your current password.")); return; }
          const r = await post("/api/account/step-up/start", { password: pw.value });
          if (!r.otp_required) { m.close(); finish(true); return; }
          stage = "code"; codeWrap.hidden = false; pw.closest("label").hidden = true;
          mount(out, callout("info", `We sent a code to ${r.to}. It expires in ${r.expires_minutes} minutes.`));
          next.textContent = "Verify"; code.focus();
        } else {
          if (code.value.length !== 6) { mount(out, callout("danger", "Enter the 6-digit code.")); return; }
          await post("/api/account/step-up/verify", { code: code.value });
          m.close(); finish(true);
        }
      } catch (e) {
        mount(out, e.data?.retry_after ? waitNotice(e.data.retry_after) : callout("danger", e.message));
      } finally { next.disabled = false; }
    };
    next.addEventListener("click", submit);
    [pw, code].forEach((i) => i.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); submit(); } }));
    (hasPassword ? pw : next).focus();
  });
}

/** Run a sensitive request; if the server asks for step-up, verify and retry once. */
export async function withStepUp(fn, opts) {
  try { return await fn(); } catch (e) {
    if (e.data?.code !== "step_up_required") throw e;
    if (!(await stepUp(opts))) return null;
    return fn();
  }
}
