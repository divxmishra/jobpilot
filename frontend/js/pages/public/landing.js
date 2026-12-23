// Public landing (spec Part 3): one 100vh screen on desktop — logo, headline, one Start button, a non-interactive
// dashboard preview built from real UI styles with clearly-sample data, and the author card bottom-left.
import { h, icon, mount } from "../../ui/dom.js";
import { homeFor, themeButton } from "../../main.js";

const LINKEDIN = "https://www.linkedin.com/in/divyanshu-mishra-a3ab70279/";
const PHOTO = "/static/assets/profile.jpg";   // provided by the owner; initials are shown until it exists

const SAMPLE = [
  { t: "Backend Engineer", c: "Sample Fintech", l: "Bengaluru · Hybrid", s: 9.1, lab: "Strong match" },
  { t: "Python Developer", c: "Sample Analytics", l: "Remote (India)", s: 8.7, lab: "Strong match" },
  { t: "Platform Engineer", c: "Demo Cloud", l: "Pune · On-site", s: 7.2, lab: "Good match" },
];

function pill(s) {
  return h("div", { class: `score-pill ${s >= 8 ? "sp-strong" : "sp-good"}` }, h("span", { class: "sp-num" }, s.toFixed(1)), h("span", { class: "sp-den" }, "/10"));
}

function desktopPreview() {
  const stat = (n, l, cls) => h("div", { class: `pv-stat ${cls || ""}` }, h("span", { class: "pv-num" }, n), h("span", { class: "pv-lab" }, l));
  return h("div", { class: "lp-preview", "aria-hidden": "true", inert: "" },
    h("div", { class: "pv-window" },
      h("div", { class: "pv-side" }, h("div", { class: "pv-brand" }, h("span", { class: "brand-mark" }, icon("check", 12)), "JobPilot"),
        ["Dashboard", "Resume Studio", "Applications", "Profile", "Settings"].map((x, i) => h("div", { class: `pv-nav ${i === 0 ? "on" : ""}` }, x))),
      h("div", { class: "pv-main" },
        h("div", { class: "pv-top" }, h("span", { class: "pv-search" }), h("span", { class: "pv-btn" }, "Paste Job URL"), h("span", { class: "pv-btn primary" }, "Run Discovery")),
        h("div", { class: "pv-stats" }, stat("12", "Recommended Jobs", "g"), stat("3", "Pending Verification", "w"), stat("2", "Documents Awaiting Review", "c")),
        h("div", { class: "pv-jobs" }, SAMPLE.map((j) => h("div", { class: "pv-job" }, pill(j.s),
          h("div", { class: "pv-job-body" }, h("strong", null, j.t, h("span", { class: "muted" }, ` · ${j.c}`)), h("span", { class: "xs muted" }, `${j.l} · Salary Not Disclosed`),
            h("span", { class: "pv-tags" }, h("b", null, j.lab), h("span", { class: "badge b-success" }, "Recommended"), h("span", { class: "badge b-success" }, "Verified")))))))),
    h("span", { class: "pv-note" }, "Sample data"));
}

function mobilePreview() {
  const j = SAMPLE[0];
  return h("div", { class: "lp-mobile-preview", "aria-hidden": "true", inert: "" },
    h("div", { class: "pv-mstats" }, h("div", { class: "pv-stat g" }, h("span", { class: "pv-num" }, "12"), h("span", { class: "pv-lab" }, "Recommended")),
      h("div", { class: "pv-stat w" }, h("span", { class: "pv-num" }, "3"), h("span", { class: "pv-lab" }, "Pending"))),
    h("div", { class: "pv-job" }, pill(j.s), h("div", { class: "pv-job-body" }, h("strong", null, j.t), h("span", { class: "xs muted" }, `${j.c} · ${j.l}`),
      h("span", { class: "pv-tags" }, h("b", null, j.lab), h("span", { class: "badge b-success" }, "Verified")))),
    h("span", { class: "pv-note" }, "Sample data"));
}

function authorCard() {
  const img = h("img", { src: PHOTO, alt: "Divyanshu Mishra", width: 54, height: 54 });
  const avatar = h("span", { class: "lp-avatar" }, img);
  img.addEventListener("error", () => { img.remove(); avatar.textContent = "DM"; avatar.classList.add("initials"); });
  return h("div", { class: "lp-author" }, avatar,
    h("div", null, h("div", { class: "lp-author-name" }, "Divyanshu Mishra · AI Engineer"),
      h("div", { class: "lp-author-tag" }, "Replacing resume spam with verified job matching."),
      h("a", { class: "lp-author-link", href: LINKEDIN, target: "_blank", rel: "noopener noreferrer" }, icon("linkedin", 13), "LinkedIn")));
}

export async function render(ctx) {
  ctx.setTitle("");
  const authed = ctx.session?.authenticated;
  const start = homeFor(ctx.session);
  document.body.classList.add("lp-body");
  mount(ctx.root, h("div", { class: "lp" },
    h("header", { class: "lp-top" },
      h("a", { class: "lp-logo", href: authed ? "/app" : "/", "aria-label": authed ? "JobPilot dashboard" : "JobPilot home" },
        h("span", { class: "brand-mark" }, icon("check", 16)), h("span", null, "JobPilot")),
      h("div", { class: "row" }, themeButton(), authed ? null : h("a", { class: "lp-signin", href: "/login" }, "Sign in"))),
    h("main", { class: "lp-center" },
      h("h1", { class: "lp-h1" }, "Apply where you actually fit."),
      h("p", { class: "lp-sub" }, "JobPilot finds recent openings, checks that you're genuinely eligible, scores the match out of 10 and explains why — so you apply only where it counts."),
      h("div", { class: "lp-ctas" },
        h("a", { class: "btn lp-start", href: start }, "Start", icon("chevronRight", 18)),
        h("a", { class: "btn lp-explore", href: "/explore" }, "Explore the app")),
      mobilePreview()),
    desktopPreview(),
    h("footer", { class: "lp-foot" }, authorCard(),
      h("nav", { class: "lp-legal", "aria-label": "Legal" }, h("a", { href: "/privacy" }, "Privacy"), h("a", { href: "/terms" }, "Terms")))));
  return () => document.body.classList.remove("lp-body");
}
