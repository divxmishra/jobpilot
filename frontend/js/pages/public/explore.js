// Explore mode: a read-only tour of the real app (same shell, five sections) with clearly labelled SAMPLE data.
// Makes no API calls for user data and changes nothing. Every action asks the visitor to sign in or create an account.
import { h, icon, mount } from "../../ui/dom.js";
import { badge, meter, modal, scoreLabel, scorePill } from "../../ui/components.js";
import { themeButton } from "../../main.js";

const SECTIONS = [["dashboard", "Dashboard", "dashboard"], ["resumes", "Resume Studio", "file"], ["applications", "Applications", "briefcase"],
  ["profile", "Profile", "user"], ["settings", "Settings", "settings"]];

const JOBS = [
  { t: "Senior Backend Engineer", c: "Sample Fintech", l: "Bengaluru, India", mode: "Hybrid", type: "Full-time", posted: "2 days ago", sal: "18 - 26 LPA", s: 91, status: "qualified", how: "keyword",
    matched: ["Python", "FastAPI", "PostgreSQL", "Docker", "AWS", "CI/CD", "Redis"], missing: ["Kubernetes"],
    gates: [["pass", "Posting is open", "Listed on the company's official job board"], ["pass", "At least 4 years' experience", "Your confirmed experience: 6.2 years"],
      ["pass", "Requires bachelor's degree", "Your highest confirmed qualification: bachelor's degree"], ["pass", "Work mode preference", "Job is hybrid"]] },
  { t: "API Platform Developer", c: "Sample Analytics Co.", l: "Remote (India)", mode: "Remote", type: "Full-time", posted: "4 days ago", sal: null, s: 84, status: "qualified", how: "ai",
    why: "Builds backend APIs — close to your target role", matched: ["Python", "REST APIs", "PostgreSQL", "Git"], missing: ["GraphQL"],
    gates: [["pass", "Posting is open", "Listed on the company's official job board"], ["pass", "Remote work from India allowed", "Location: India (remote)"]] },
  { t: "Platform Engineer", c: "Demo Cloud Ltd.", l: "Pune, India", mode: "On-site", type: "Full-time", posted: "1 day ago", sal: null, s: 72, status: "needs_review",
    matched: ["Docker", "AWS", "Linux"], missing: ["Terraform", "Kubernetes"],
    gates: [["needs_verification", "Employer identified", "The employer couldn't be verified from the posting"]] },
];
const APPS = [
  ["Sample Fintech", "Senior Backend Engineer", "interview", "Interview", "Applied 9 Dec"], ["Sample Analytics Co.", "API Platform Developer", "applied", "Applied", "Applied 12 Dec"],
  ["Example Retail Tech", "Python Developer", "assessment", "Assessment", "Applied 3 Dec"], ["Demo Payments", "Backend Developer", "prepared", "Application Started", "Not submitted yet"],
  ["Acme Software", "Software Engineer", "rejected", "Rejected", "Applied 20 Nov"]];

export async function render(ctx) {
  const section = (ctx.path.split("/")[2] || "dashboard");
  const current = SECTIONS.some(([k]) => k === section) ? section : "dashboard";
  ctx.setTitle(`Explore · ${SECTIONS.find(([k]) => k === current)[1]}`);

  const loginGate = (what) => {
    const m = modal({ title: "Sign in to use this", body: h("div", { class: "stack" },
      h("p", null, `${what} works with your own resume and account. You're exploring with sample data, so nothing here can be changed.`),
      h("p", { class: "small text-2" }, "Creating an account is free. Sign in to use every feature with your own data.")),
      footer: [h("button", { class: "btn", onclick: () => m.close() }, "Keep exploring"),
        h("a", { class: "btn", href: "/login" }, "Sign in"), h("a", { class: "btn btn-primary", href: "/register" }, "Create account")] });
  };
  const act = (label, what, opts = {}) => h("button", { class: `btn btn-sm ${opts.primary ? "btn-primary" : opts.ghost ? "btn-ghost" : ""}`, onclick: () => loginGate(what || label) },
    opts.icon ? icon(opts.icon, 14) : null, label);

  const nav = h("nav", { class: "nav", "aria-label": "Explore sections" }, SECTIONS.map(([k, l, ic]) =>
    h("a", { href: `/explore/${k}`, "aria-current": k === current ? "page" : null, onclick: () => shell.classList.remove("nav-open") }, icon(ic, 18), h("span", { class: "nav-label" }, l))));
  const content = h("main", { class: "content", id: "main" });
  const shell = h("div", { class: "shell explore" },
    h("aside", { class: "sidebar", id: "sidebar" },
      h("a", { class: "brand", href: "/" }, h("span", { class: "brand-mark" }, icon("check", 16)), h("span", { class: "brand-name" }, "JobPilot")), nav,
      h("div", { class: "sidebar-foot" }, h("div", { class: "side-user" }, h("div", { class: "avatar" }, "SU"),
        h("div", { class: "side-user-text" }, h("div", { class: "small strong" }, "Sample user"), h("div", { class: "xs side-muted" }, "Explore mode"))))),
    h("div", { class: "main-col" },
      h("div", { class: "explore-banner", role: "status" }, icon("info", 16),
        h("span", { class: "grow" }, h("strong", null, "Explore mode — sample data. "), "Sign in to use JobPilot with your own resume."),
        h("a", { class: "btn btn-sm", href: "/login" }, "Sign in"), h("a", { class: "btn btn-sm btn-primary", href: "/register" }, "Create account")),
      h("header", { class: "header" },
        h("button", { class: "btn btn-ghost btn-icon mobile-only", "aria-label": "Open navigation", onclick: () => shell.classList.add("nav-open") }, icon("menu")),
        h("span", { class: "grow" }),
        h("div", { class: "header-actions" },
          h("button", { class: "btn btn-sm topbar-btn", "aria-label": "Paste Job URL", onclick: () => loginGate("Analysing a job link") }, icon("link", 16), h("span", { class: "btn-label" }, "Paste Job URL")),
          h("button", { class: "btn btn-primary btn-sm topbar-btn", "aria-label": "Run Discovery", onclick: () => loginGate("Job discovery") }, icon("search", 16), h("span", { class: "btn-label" }, "Run Discovery")),
          themeButton())),
      content));
  shell.addEventListener("click", (e) => { if (shell.classList.contains("nav-open") && !e.target.closest(".sidebar") && !e.target.closest("[aria-label='Open navigation']")) shell.classList.remove("nav-open"); });
  mount(ctx.root, shell);

  const head = (title, sub) => h("div", { class: "page-head compact" }, h("div", null, h("h1", null, title), sub ? h("p", { class: "muted small" }, sub) : null));
  const card = (title, ...body) => h("section", { class: "card card-pad stack" }, title ? h("h2", { class: "h3" }, title) : null, ...body);

  // ---------------------------------------------------------------- sections
  function dashboard() {
    const stat = (n, label, ic, sub, big) => h("button", { class: `stat-card ${big ? "big" : "small"}`, onclick: () => loginGate("Filtering your jobs") },
      h("span", { class: "stat-icon" }, icon(ic, big ? 20 : 16)), h("span", { class: "stat-num" }, String(n)), h("span", { class: "stat-label" }, label), big ? h("span", { class: "stat-sub" }, sub) : null);
    const jobCard = (j) => {
      const details = h("div", { class: "jc-details", hidden: true },
        h("div", { class: "jc-grid" },
          h("div", null, h("h4", null, "Skills"), h("div", { class: "xs muted" }, "Matched"), h("div", { class: "tags" }, j.matched.map((s) => h("span", { class: "tag ok" }, s))),
            h("div", { class: "xs muted mt-2" }, "Missing"), h("div", { class: "tags" }, j.missing.map((s) => h("span", { class: "tag bad" }, s)))),
          h("div", null, h("h4", null, "Eligibility"), h("ul", { class: "gate-list" }, j.gates.map(([r, l, d]) => h("li", null, badge(r), h("span", { class: "small" }, ` ${l}: ${d}`)))))),
        h("div", { class: "jc-actions" }, act("Save", "Saving jobs", { icon: "bookmark" }), act("Dismiss", "Dismissing jobs", { ghost: true }), h("span", { class: "grow" }),
          act("Tailor Resume", "Truthful resume tailoring", { icon: "sparkle" }), act("Apply", "Applying", { icon: "external", primary: true })));
      const toggle = h("button", { class: "btn btn-ghost btn-sm jc-toggle", "aria-expanded": "false", onclick: () => {
        details.hidden = !details.hidden; toggle.setAttribute("aria-expanded", String(!details.hidden)); } }, "Details", icon("chevronDown", 14));
      return h("article", { class: "card jc" }, h("div", { class: "jc-main" }, scorePill(j.s),
        h("div", { class: "jc-body" }, h("div", { class: "jc-title" }, h("strong", null, j.t), h("span", { class: "muted" }, ` · ${j.c}`)),
          h("div", { class: "jc-meta" }, h("span", null, icon("map", 13), j.l), h("span", null, j.mode), h("span", null, j.type), h("span", null, icon("clock", 13), `Posted ${j.posted}`),
            h("span", null, icon("rupee", 13), j.sal || "Salary Not Disclosed")),
          h("div", { class: "jc-tags" }, h("span", { class: "small strong" }, scoreLabel(j.s)), badge(j.status),
            j.status === "qualified" ? h("span", { class: "badge b-success" }, icon("shield", 12), "Verified") : h("span", { class: "badge b-warning" }, icon("help", 12), "Verification pending"),
            j.how === "ai" ? h("span", { class: "badge b-outline", title: j.why }, icon("sparkle", 12), "Found by AI") : null)), toggle), details);
    };
    return [head("Hello, Sample user", "Jobs where you actually fit — verified, explained and ranked."),
      h("div", { class: "card disc-card" }, h("div", { class: "disc-last" }, icon("checkCircle", 16), h("span", null, "Last discovery 3 hours ago: 14 new, 6 recommended"),
        h("span", { class: "xs muted" }, "Search: hybrid (keywords + AI) · runs automatically every 24 hours"))),
      h("div", { class: "dash-cards" },
        h("div", { class: "stat-row primary" }, stat(6, "Recommended Jobs", "checkCircle", "Eligible, verified, 4.0+/10", true), stat(2, "Pending Verification", "help", "Needs evidence before you apply", true),
          stat(1, "Documents Awaiting Review", "file", "Tailored resumes to approve", true)),
        h("div", { class: "stat-row secondary" }, stat(4, "Submitted by You", "briefcase"), stat(2, "Shortlisted", "bookmark"), stat(3, "Near Match", "target"), stat(5, "Rejected / Not Eligible", "xCircle"))),
      h("div", { class: "list-head" }, h("h2", null, "Recommended Jobs", h("span", { class: "count-chip" }, "6"))),
      h("div", { class: "stack" }, JOBS.map(jobCard))];
  }

  function resumes() {
    const gaps = [["Kubernetes", "High", "required in 3 of your recent jobs", "Kubernetes basics tutorial", "https://kubernetes.io/docs/tutorials/kubernetes-basics/"],
      ["Terraform", "Medium", "preferred in 2 recent jobs", "Terraform tutorials (HashiCorp)", "https://developer.hashicorp.com/terraform/tutorials"],
      ["GraphQL", "Low", "mentioned in 1 recent job", "Learn GraphQL (graphql.org)", "https://graphql.org/learn/"]];
    return [head("Resume Studio", "Your original resume, truthful tailored versions and the skills worth learning next."),
      h("div", { class: "studio-grid" },
        h("div", { class: "stack" },
          card("Tailored resumes", ...[["Senior Backend Engineer — Sample Fintech", "approved", "Generated 9 Dec"], ["API Platform Developer — Sample Analytics Co.", "draft", "Generated 12 Dec"]]
            .map(([n, st, d]) => h("div", { class: "res-row" }, h("div", { class: "res-icon" }, icon("file", 18)),
              h("div", { class: "grow" }, h("div", { class: "strong" }, n), h("div", { class: "xs muted" }, d)), badge(st), act(st === "draft" ? "Review" : "Open", "Reviewing tailored resumes"),
              act("PDF", "Downloading resumes", { ghost: true })))),
          card("Skill gaps & learning roadmap", h("p", { class: "xs muted" }, "Based on the requirements of your recent jobs. Missing skills are never added to your resume."),
            ...gaps.map(([s, p, why, rt, url]) => h("div", { class: "gap-row" }, h("div", { class: "row", style: { gap: "6px" } }, h("strong", null, s),
              h("span", { class: `badge ${p === "High" ? "b-danger" : p === "Medium" ? "b-warning" : "b-neutral"}` }, `${p} priority`)),
              h("div", { class: "xs muted" }, `${s} is ${why}.`), h("a", { class: "xs", href: url, target: "_blank", rel: "noopener noreferrer" }, icon("external", 11), ` ${rt} (free)`))))),
        h("div", { class: "stack" },
          card("Original resume", h("div", { class: "res-row" }, h("div", { class: "res-icon" }, icon("lock", 16)),
            h("div", { class: "grow" }, h("div", { class: "strong" }, "sample_resume.pdf"), h("div", { class: "xs muted" }, "Uploaded 1 Dec · never modified")), act("View", "Viewing your resume"))),
          card("How tailoring works", h("ul", { class: "evidence-list small" }, h("li", null, "Available for recommended jobs scoring above 8.0/10."),
            h("li", null, "Uses only details you confirmed. Facts never change."), h("li", null, "Every version waits for your approval."))))) ];
  }

  function applications() {
    return [h("div", { class: "page-head compact row-between wrap" }, h("div", null, h("h1", null, "Applications"),
      h("p", { class: "muted small" }, "Everything you've applied to — from JobPilot or added yourself. JobPilot never submits for you.")),
      act("Add application", "Adding applications", { icon: "plus", primary: true })),
      card(null, h("div", { class: "row wrap", style: { gap: "6px" } }, ["All 5", "Application Started 1", "Applied 1", "Assessment 1", "Interview 1", "Rejected 1", "Archived 0"]
        .map((l, i) => h("button", { class: `fchip ${i === 0 ? "active" : ""}`, onclick: () => loginGate("Filtering applications") }, l))),
        h("div", { class: "app-list" }, APPS.map(([co, t, st, label, when]) => h("button", { class: "app-row", onclick: () => loginGate("Tracking applications, notes, reminders and attachments") },
          h("div", { class: "grow", style: { textAlign: "left" } }, h("div", { class: "strong" }, t), h("div", { class: "xs muted" }, `${co} · ${when}`)), badge(st, label), icon("chevronRight", 16)))))];
  }

  function profile() {
    return [h("div", { class: "page-head compact row-between wrap" }, h("div", null, h("h1", null, "Profile"), h("p", { class: "muted small" }, "Confirmed from the uploaded resume")),
      act("Edit profile", "Editing your profile", { icon: "edit", primary: true })),
      h("div", { class: "prof-grid" },
        h("div", { class: "stack" },
          card("Personal", h("dl", { class: "kv" }, h("dt", null, "Name"), h("dd", null, "Sample user"), h("dt", null, "Email"), h("dd", null, "sample@example.com"),
            h("dt", null, "Location"), h("dd", null, "Bengaluru, India"))),
          card("Skills", h("div", { class: "tags" }, ["Python", "FastAPI", "Django", "PostgreSQL", "Docker", "AWS", "Redis", "Git", "CI/CD", "REST APIs"].map((s) => h("span", { class: "tag ok" }, s)))),
          card("Experience", h("div", null, h("strong", null, "Senior Software Engineer · Example Tech Pvt Ltd"), h("div", { class: "xs muted" }, "2021-01 – present"),
            h("ul", { class: "evidence-list small" }, h("li", null, "Designed REST APIs in Python and FastAPI"), h("li", null, "Migrated reporting workloads to PostgreSQL"))))),
        h("div", { class: "stack" }, card("Profile completeness", h("div", { class: "row" }, h("span", { class: "an-num" }, "88%"), h("div", { class: "grow" }, meter(88, 100, "ok"))),
          h("p", { class: "xs muted" }, "Missing: Summary")), card("Resume", h("p", { class: "small text-2" }, "Upload a newer resume and review what changes before anything is applied."),
          act("Upload resume", "Uploading a resume", { icon: "upload" }))))];
  }

  function settings() {
    const items = [["target", "Preferences & Criteria", "Target roles, locations, work modes, employment types, seniority, fresher"], ["shield", "Account Security", "Password, devices, login history"],
      ["download", "Data Export", "JSON, YAML, ZIP, profile PDF/DOCX"], ["layers", "Backup Status", "Encrypted automatic backups"], ["user", "Account Management", "Privacy and account deletion"],
      ["sun", "Theme", "Light, Dark or System"]];
    return [head("Settings"), h("div", { class: "stack" }, items.map(([ic, t, d]) => h("button", { class: "card card-pad explore-setting", onclick: () => loginGate(t) },
      h("span", { class: "stat-icon" }, icon(ic, 18)), h("span", { class: "grow", style: { textAlign: "left" } }, h("strong", null, t), h("span", { class: "xs muted", style: { display: "block" } }, d)),
      icon("lock", 14))))];
  }

  mount(content, ...({ dashboard, resumes, applications, profile, settings })[current]());
}
