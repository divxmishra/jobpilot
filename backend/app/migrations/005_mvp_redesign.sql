-- 005: MVP redesign (approved resolutions 3, 5, 6, 13.x). Additive; no records are deleted.
-- Rollback notes: new tables can be dropped; added columns are ignored by older code; the applications
-- rebuild only relaxes job_id to NULL-able and adds columns (all existing rows and ids are copied verbatim).

-- Jobs: ordering helpers (never part of the score).
ALTER TABLE jobs ADD COLUMN role_rank INTEGER NOT NULL DEFAULT 99;
ALTER TABLE jobs ADD COLUMN fresher_ok INTEGER NOT NULL DEFAULT 0;
-- Approved mapping: "Below Threshold" -> "Near Match" (these jobs had passed every hard gate).
UPDATE jobs SET status = 'near_match' WHERE status = 'below_threshold';

-- Applications: allow manual applications (no JobPilot job), archiving, manual dates.
PRAGMA foreign_keys = OFF;
BEGIN;
CREATE TABLE applications_new (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT REFERENCES jobs(id) ON DELETE SET NULL,
    resume_id INTEGER REFERENCES resumes(id),
    status TEXT NOT NULL,               -- prepared(=Application Started) | applied | assessment | interview | shortlisted | offer | rejected | withdrawn
    reviewed INTEGER NOT NULL DEFAULT 0,
    next_action TEXT,
    next_action_date TEXT,
    notes TEXT,
    answers TEXT,
    prefill_log TEXT,
    rejection_reason TEXT,
    submitted_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    user_id INTEGER REFERENCES users(id),
    outcome_source TEXT,
    company TEXT,                        -- manual applications (and a snapshot for JobPilot ones)
    title TEXT,
    job_url TEXT,
    applied_on TEXT,
    manual INTEGER NOT NULL DEFAULT 0,
    archived_at TEXT
);
INSERT INTO applications_new (id, job_id, resume_id, status, reviewed, next_action, next_action_date, notes, answers, prefill_log,
                              rejection_reason, submitted_at, created_at, updated_at, user_id, outcome_source, company, title, job_url, applied_on)
SELECT a.id, a.job_id, a.resume_id, a.status, a.reviewed, a.next_action, a.next_action_date, a.notes, a.answers, a.prefill_log,
       a.rejection_reason, a.submitted_at, a.created_at, a.updated_at, a.user_id, a.outcome_source,
       j.company, j.title, COALESCE(j.apply_url, j.source_url), substr(a.submitted_at, 1, 10)
FROM applications a LEFT JOIN jobs j ON j.id = a.job_id;
DROP TABLE applications;
ALTER TABLE applications_new RENAME TO applications;
CREATE INDEX IF NOT EXISTS idx_applications_user ON applications(user_id, archived_at);
COMMIT;
PRAGMA foreign_keys = ON;

-- Private notes on jobs and applications.
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    entity_type TEXT NOT NULL,          -- job | application
    entity_id TEXT NOT NULL,
    body TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_notes_entity ON notes(user_id, entity_type, entity_id);

-- Follow-up reminders (manual, or AI/rule-suggested and approved by the user). In-app only.
CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    application_id INTEGER REFERENCES applications(id) ON DELETE CASCADE,
    due_on TEXT NOT NULL,
    note TEXT,
    source TEXT NOT NULL DEFAULT 'manual', -- manual | suggested
    status TEXT NOT NULL DEFAULT 'pending', -- suggested | pending | done | dismissed
    notified_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_reminders_due ON reminders(status, due_on);

-- Application attachments (PDF/DOCX), stored privately like other uploads.
CREATE TABLE IF NOT EXISTS application_attachments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    application_id INTEGER NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
    filename TEXT NOT NULL,
    stored_path TEXT NOT NULL,
    mime TEXT,
    size INTEGER NOT NULL,
    sha256 TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_attach_app ON application_attachments(user_id, application_id);

-- Tailored resumes: user-facing name.
ALTER TABLE resumes ADD COLUMN name TEXT;

-- Accounts provisioned from environment variables (owner / shared access) skip onboarding.
ALTER TABLE users ADD COLUMN provisioned TEXT;   -- NULL | owner_env | shared_env
ALTER TABLE users ADD COLUMN onboarding_skipped_at TEXT;

-- Two-step onboarding completion (step 2 = criteria & preferences). Existing users who already finished the old
-- setup are treated as complete so nobody is pushed back into onboarding.
ALTER TABLE users ADD COLUMN onboarding_completed_at TEXT;
UPDATE users SET onboarding_completed_at = profile_completed_at WHERE profile_completed_at IS NOT NULL;
