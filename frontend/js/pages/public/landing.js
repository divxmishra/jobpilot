// Public landing page. Product visuals are built from the app's real UI components
// (score ring, gates list, badges, meters, job cards) fed with the demo's clearly
// labelled synthetic sample data — no invented customers, numbers or integrations.
import { h, icon, mount } from "../../ui/dom.js";
import { get } from "../../api.js";
import { badge, callout, gatesList, jobCard, meter, scoreRing } from "../../ui/components.js";
import { formatPrice, page } from "./_layout.js";
import { SAMPLE_GATES, SAMPLE_JOBS, SAMPLE_MATCH } from "./demo.js";

const sampleTag = () => h("span", { class: "sample-tag mono" }, "sample data");

function appWindow(path, ...body) {
  return h("div", { class: "app-window" },
    h("div", { class: "aw-bar" }, h("span", { class: "dots", "aria-hidden": "true" }, h("i"), h("i"), h("i")), h("span", { class: "aw-path mono" }, path), sampleTag()),
    h("div", { class: "aw-body" }, ...body));
}

function heroPreview() {
  const job = SAMPLE_JOBS[0];
  const nav = [["dashboard", "Dashboard"], ["search", "Discover Jobs", true], ["file", "Resume Studio"], ["briefcase", "Applications"], ["target", "Career Roadmap"]];
  return h("div", { class: "hero-preview", role: "img", "aria-label": "JobPilot job evaluation screen showing sample data: 91.6% match, all eligibility gates passed" },
    appWindow("jobpilot › discover › backend-engineer",
      h("div", { class: "aw-grid" },
        h("aside", { class: "aw-side", "aria-hidden": "true" }, nav.map(([ic, l, on]) => h("span", { class: on ? "on" : "" }, icon(ic, 14), h("em", null, l)))),
        h("div", { class: "aw-main", inert: "" },
          h("div", { class: "aw-head" },
            h("div", null, badge(job.status), h("div", { class: "aw-title" }, job.title), h("div", { class: "xs text-2" }, `${job.company} · ${job.location} · Hybrid`)),
            scoreRing(job.match_score, { size: "lg" })),
          h("div", { class: "aw-cols" },
            h("div", { class: "aw-card" }, h("div", { class: "aw-label mono" }, "Eligibility gates"), gatesList(SAMPLE_GATES.slice(1, 4).map((g) => ({ ...g, evidence: null, detail: null })))),
            h("div", { class: "aw-card" }, h("div", { class: "aw-label mono" }, "Score breakdown"),
              h("div", { class: "mini-bars" }, SAMPLE_MATCH.components.slice(0, 5).map((c) => h("div", { class: "mb-row" },
                h("span", { class: "xs" }, c.label.replace(" & keyword relevance", "")), meter(c.points, c.weight, c.points / c.weight >= .85 ? "ok" : "warn"),
                h("span", { class: "xs mono" }, `${+c.points.toFixed(1)}/${c.weight}`))))))))),
    h("div", { class: "float-chip chip-a", "aria-hidden": "true" }, icon("shield", 14), h("span", null, h("strong", null, "0"), " unverified claims added")),
    h("div", { class: "float-chip chip-b", "aria-hidden": "true" }, icon("check", 14), h("span", null, "You click ", h("strong", null, "Submit"), ", not JobPilot")));
}

function tile(cls, label, title, line, visual) {
  return h("article", { class: `tile ${cls} reveal` }, h("div", { class: "tile-visual", inert: "" }, visual),
    h("div", { class: "tile-copy" }, h("span", { class: "tile-label mono" }, label), h("h3", null, title), h("p", null, line)));
}

const STEPS = [
  ["search", "Discover", "Paste a job link or follow company job boards."],
  ["target", "Match", "Every hard requirement checked first, then scored."],
  ["file", "Tailor", "A resume built only from facts you verified."],
  ["checkCircle", "Review", "You approve, you apply, you track the outcome."],
];

export async function render(ctx) {
  ctx.setTitle("");
  const cfg = ctx.session.config;
  const authed = ctx.session.authenticated;
  let plans = { plans: [] }, anns = [];
  try { [plans, anns] = await Promise.all([get("/api/public/plans"), get("/api/public/announcements")]); } catch { /* pricing shows a fallback */ }
  const trialPlan = cfg.trial_plan || "Pro";
  const primary = authed ? h("a", { class: "btn btn-accent btn-lg", href: "/app" }, "Open your dashboard", icon("chevronRight", 16))
    : h("a", { class: "btn btn-accent btn-lg", href: "/register" }, "Get Started", icon("chevronRight", 16));
  const secondary = authed ? null : h("a", { class: "btn btn-lg btn-on-ink", href: "/login" }, "Login");

  const priceCards = plans.plans.length ? plans.plans.map((p) => {
    const price = formatPrice(p);
    const featured = p.trial_eligible;
    return h("article", { class: `price-card plan ${featured ? "featured" : ""}` },
      h("div", { class: "plan-top" }, h("h3", null, p.name), featured ? h("span", { class: "plan-flag mono" }, `${cfg.trial_days}-day trial`) : null),
      h("div", { class: "price" }, price.main, h("small", null, price.sub)),
      p.promo_label ? h("span", { class: "badge b-accent" }, p.promo_label) : null,
      h("ul", null, p.features.slice(0, 5).map((f) => h("li", null, icon("check", 14), f))),
      h("span", { class: "grow" }),
      h("a", { class: `btn btn-block ${featured ? "btn-accent" : ""}`, href: authed ? "/app/subscription" : "/register" },
        p.is_free_default ? "Start free" : featured ? "Start free trial" : `Choose ${p.name}`));
  }) : [callout("info", "Plans are being set up. Please check back soon.")];

  const root = page(ctx.session,
    cfg.maintenance ? h("div", { class: "announcement warning" }, icon("alert", 16), cfg.maintenance_message) : null,
    ctx.query.get("deleted") ? h("div", { class: "announcement success", role: "status" }, icon("check", 16), "Your account and personal data were deleted.") : null,
    anns.map((a) => h("div", { class: `announcement ${a.level}`, role: "status" }, icon(a.level === "warning" ? "alert" : "info", 16), h("strong", null, a.title), a.body ? h("span", null, " — ", a.body) : null)),
    h("main", { id: "main", class: "landing" },
      // ---------------------------------------------------------------- hero
      h("section", { class: "l-hero ink" }, h("div", { class: "wrap hero-grid" },
        h("div", { class: "hero-copy" },
          h("span", { class: "eyebrow mono" }, h("i", { class: "pulse", "aria-hidden": "true" }), "Job search, verified"),
          h("h1", { class: "display" }, "Apply where you ", h("em", null, "actually"), " fit."),
          h("p", { class: "lead" }, "JobPilot checks each job against your verified resume, then tailors an honest, ATS-friendly resume for the ones you qualify for."),
          h("div", { class: "hero-ctas" }, primary, secondary),
          h("ul", { class: "hero-meta mono", "aria-label": "Highlights" },
            h("li", null, "85% match threshold"), h("li", null, "No card required"), h("li", null, "You always submit")),
          cfg.demo_enabled ? h("a", { class: "demo-link", href: "/demo" }, icon("play", 14), "Explore the interactive demo") : null),
        heroPreview())),

      // ---------------------------------------------------------------- product
      h("section", { class: "l-section paper", id: "product", "aria-labelledby": "product-h" }, h("div", { class: "wrap" },
        h("div", { class: "section-head reveal" }, h("span", { class: "eyebrow mono" }, "01 — Product"),
          h("h2", { class: "display", id: "product-h" }, "Built to tell you the ", h("em", null, "truth"), " about every job.")),
        h("div", { class: "bento" },
          tile("t-gates", "Eligibility", "Hard requirements first", "Experience, location, notice period and pay are checked before any score.",
            gatesList(SAMPLE_GATES.slice(1, 4).map((g) => ({ ...g, evidence: null, detail: null })))),
          tile("t-score", "Match score", "Evidence behind every %", "A documented rubric, never rounded up.",
            h("div", { class: "score-vis" }, scoreRing(SAMPLE_MATCH.score, { size: "lg" }),
              h("div", { class: "mini-bars" }, SAMPLE_MATCH.components.slice(0, 3).map((c) => h("div", { class: "mb-row" }, h("span", { class: "xs" }, c.label.split(" ")[0]), meter(c.points, c.weight, c.points / c.weight >= .85 ? "ok" : "warn")))))),
          tile("t-ats", "Resumes", "Tailored, never invented", "Gaps stay gaps. If 95+ isn't honest, you'll see why.",
            h("div", { class: "ats-vis" }, h("div", { class: "ats-num" }, "92.7", h("small", null, "/100")), h("span", { class: "badge b-warning" }, icon("alert", 12), "Below 95 target – truthful version"),
              h("div", { class: "xs text-2 mono" }, "kubernetes → skill gap, not added"))),
          tile("t-road", "Career Roadmap", "Know what to learn next", "Recurring gaps across your recent jobs, ranked.",
            h("ol", { class: "road-vis" }, [["Kubernetes", "High"], ["Terraform", "Medium"], ["GraphQL", "Low"]].map(([s, p], i) => h("li", null, h("span", { class: "mono xs" }, `0${i + 1}`), h("strong", null, s), h("span", { class: `badge prio-${p}` }, p))))))),
      ),

      // ---------------------------------------------------------------- how it works
      h("section", { class: "l-section ink", id: "how", "aria-labelledby": "how-h" }, h("div", { class: "wrap" },
        h("div", { class: "section-head reveal" }, h("span", { class: "eyebrow mono" }, "02 — How it works"),
          h("h2", { class: "display", id: "how-h" }, "Discover. Match. Tailor. ", h("em", null, "Review.")),
          h("p", { class: "lead" }, `Upload your resume once and confirm the facts. Your ${cfg.trial_days}-day ${trialPlan} trial starts when your profile is ready.`)),
        h("ol", { class: "flow" }, STEPS.map(([ic, t, d], i) => h("li", { class: "flow-step reveal", style: `--d: ${i * 80}ms` },
          h("div", { class: "flow-top" }, h("span", { class: "flow-n mono" }, `0${i + 1}`), h("span", { class: "flow-ic" }, icon(ic, 18))),
          h("h3", null, t), h("p", null, d)))),
        h("div", { class: "preview-wide reveal", inert: "" }, appWindow("jobpilot › dashboard",
          h("div", { class: "dash-stats" }, [["Recommended", 2, "checkCircle"], ["Needs verification", 1, "help"], ["Awaiting review", 1, "file"], ["Submitted by you", 3, "briefcase"]]
            .map(([l, v, ic]) => h("div", { class: "card stat" }, h("span", { class: "label" }, icon(ic, 14), l), h("span", { class: "value" }, v)))),
          h("div", { class: "job-list" }, SAMPLE_JOBS.slice(0, 2).map((j) => jobCard(j, { navigate: () => {} }))))))),

      // ---------------------------------------------------------------- pricing
      h("section", { class: "l-section paper", id: "pricing", "aria-labelledby": "pricing-h" }, h("div", { class: "wrap" },
        h("div", { class: "section-head reveal" }, h("span", { class: "eyebrow mono" }, "03 — Pricing"),
          h("h2", { class: "display", id: "pricing-h" }, "Start free. ", h("em", null, "Upgrade"), " when it helps."),
          h("p", { class: "lead" }, "Online payments aren't enabled yet, so nobody is charged. After the trial you move to Free and keep your data.")),
        h("div", { class: "plans" }, priceCards))),

      // ---------------------------------------------------------------- final CTA
      h("section", { class: "l-cta ink" }, h("div", { class: "wrap cta-inner reveal" },
        h("h2", { class: "display" }, "Your next application should be one you ", h("em", null, "qualify"), " for."),
        h("div", { class: "hero-ctas" }, primary.cloneNode(true), secondary ? secondary.cloneNode(true) : null)))));

  mount(ctx.root, root);
  revealOnScroll(ctx.root);
}

function revealOnScroll(root) {
  const els = root.querySelectorAll(".reveal");
  if (!("IntersectionObserver" in window) || matchMedia("(prefers-reduced-motion: reduce)").matches) { els.forEach((e) => e.classList.add("in")); return; }
  const io = new IntersectionObserver((entries) => entries.forEach((en) => { if (en.isIntersecting) { en.target.classList.add("in"); io.unobserve(en.target); } }), { rootMargin: "0px 0px -8% 0px" });
  els.forEach((e) => io.observe(e));
}
