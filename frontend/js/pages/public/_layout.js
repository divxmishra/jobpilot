import { h, icon, mount } from "../../ui/dom.js";
import { post } from "../../api.js";
import { callout, modal, withBusy } from "../../ui/components.js";
import { themeButton } from "../../main.js";

export function brand() {
  return h("a", { class: "brand site-brand", href: "/", "aria-label": "JobPilot home" },
    h("span", { class: "brand-mark" }, icon("check", 16)), h("span", null, "JobPilot"));
}

const SECTIONS = [["/#product", "Product"], ["/#how", "How It Works"], ["/#pricing", "Pricing"]];

export function siteNav(session) {
  const authed = session?.authenticated;
  const menu = h("div", { class: "nav-menu", id: "site-menu" },
    h("nav", { class: "links", "aria-label": "Site" }, SECTIONS.map(([href, label]) => h("a", { href, onclick: () => setOpen(false) }, label))),
    h("div", { class: "nav-auth" }, authed ? null : h("a", { class: "nav-login", href: "/login", onclick: () => setOpen(false) }, "Login")));
  const toggle = h("button", { class: "btn btn-ghost btn-icon nav-toggle", "aria-label": "Open menu", "aria-expanded": "false", "aria-controls": "site-menu",
    onclick: () => setOpen(toggle.getAttribute("aria-expanded") !== "true") }, icon("menu", 20));
  const header = h("header", { class: "site-nav" }, h("div", { class: "inner" },
    brand(), menu,
    h("div", { class: "cta" }, themeButton(),
      authed ? h("a", { class: "btn btn-primary", href: "/app" }, "Open app") : h("a", { class: "btn btn-accent", href: "/register" }, "Get Started"),
      toggle)));
  function setOpen(open) {
    header.classList.toggle("open", open);
    toggle.setAttribute("aria-expanded", String(open));
    toggle.setAttribute("aria-label", open ? "Close menu" : "Open menu");
    mount(toggle, icon(open ? "x" : "menu", 20));
  }
  header.addEventListener("keydown", (e) => { if (e.key === "Escape" && header.classList.contains("open")) { setOpen(false); toggle.focus(); } });
  return header;
}

export function openContact(cfg = {}, { subject: presetSubject = "" } = {}) {
  const email = h("input", { type: "email", id: "c-email", required: true, autocomplete: "email" });
  const subject = h("input", { type: "text", id: "c-subject", required: true, value: presetSubject });
  const msg = h("textarea", { id: "c-msg", required: true, rows: 4 });
  const out = h("div", { role: "status" });
  const btn = h("button", { class: "btn btn-primary" }, "Send message");
  const m = modal({ title: "Contact JobPilot", body: h("div", { class: "stack" },
    h("label", { class: "field", for: "c-email" }, "Your email", email), h("label", { class: "field", for: "c-subject" }, "Subject", subject),
    h("label", { class: "field", for: "c-msg" }, "Message", msg), out,
    cfg.support_email ? h("p", { class: "xs muted" }, "Or email ", h("a", { href: `mailto:${cfg.support_email}` }, cfg.support_email)) : null),
  footer: [h("button", { class: "btn", onclick: () => m.close() }, "Cancel"), btn] });
  btn.addEventListener("click", () => withBusy(btn, async () => {
    try { const r = await post("/api/public/contact", { email: email.value.trim(), subject: subject.value.trim(), message: msg.value.trim() }); mount(out, callout("success", r.message)); btn.disabled = true; }
    catch (er) { mount(out, callout("danger", er.message)); }
  }));
  email.focus();
}

export function siteFooter(cfg = {}) {
  return h("footer", { class: "site-footer" }, h("div", { class: "inner" },
    h("div", { class: "foot-brand" }, brand(), h("p", { class: "xs" }, "JobPilot never submits applications or sends messages for you.")),
    h("nav", { class: "foot-links", "aria-label": "Footer" },
      ...SECTIONS.map(([href, label]) => h("a", { href }, label)), h("a", { href: "/demo" }, "Demo"),
      h("a", { href: "/privacy" }, "Privacy"), h("a", { href: "/terms" }, "Terms"),
      h("button", { class: "linklike", onclick: () => openContact(cfg) }, "Contact")),
    h("span", { class: "foot-copy xs mono" }, `© ${new Date().getFullYear()} JobPilot`)));
}

export function page(session, ...children) {
  return h("div", { class: "site" }, siteNav(session), ...children, siteFooter(session?.config));
}

export function formatPrice(p) {
  if (p.is_free_default || p.monthly_price === 0) return { main: "₹0", sub: "forever" };
  if (!p.price_set) return { main: "To be announced", sub: "pricing not set yet" };
  const v = p.effective_monthly_price ?? p.monthly_price;
  return { main: `₹${Number(v).toLocaleString("en-IN")}`, sub: "per month" + (p.discount_pct ? ` (${p.discount_pct}% off)` : "") };
}
