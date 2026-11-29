-- Account security (additive only; existing users, passwords and data are untouched).
-- Rollback: the new columns are ignored by older code and the new tables can be dropped
-- (DROP TABLE otp_codes; DROP TABLE login_history; DROP TABLE security_events;) after a backup.

ALTER TABLE users ADD COLUMN phone TEXT;                                   -- E.164, e.g. +919876543210
ALTER TABLE users ADD COLUMN phone_verified INTEGER NOT NULL DEFAULT 0;    -- only verified numbers may ever be used for recovery
ALTER TABLE users ADD COLUMN password_changed_at TEXT;
ALTER TABLE users ADD COLUMN must_reset_password INTEGER NOT NULL DEFAULT 0;  -- set when compromise is confirmed
ALTER TABLE users ADD COLUMN security_hold_until TEXT;                     -- suspected compromise: sensitive actions paused

-- One-time codes (email verification, password recovery, step-up, email/phone change).
-- Only an HMAC of the code is stored; a new code invalidates the previous one for the same purpose.
CREATE TABLE IF NOT EXISTS otp_codes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    purpose TEXT NOT NULL,
    target TEXT,                               -- e.g. the new email / phone being verified
    code_hash TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL,
    expires_at TEXT NOT NULL,
    used_at TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_otp_user_purpose ON otp_codes(user_id, purpose, created_at);

-- Login history (90-day retention, cleaned automatically). No precise location is stored.
CREATE TABLE IF NOT EXISTS login_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    at TEXT NOT NULL,
    success INTEGER NOT NULL,
    method TEXT,                               -- password | google
    browser TEXT,
    os TEXT,
    country TEXT,                              -- only when the edge provides it (two-letter code)
    ip_hash TEXT,
    reason TEXT                                -- failure category, never the submitted password
);
CREATE INDEX IF NOT EXISTS idx_login_history_user ON login_history(user_id, at);

-- Security audit events (365-day retention), separate from login history.
CREATE TABLE IF NOT EXISTS security_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
    at TEXT NOT NULL,
    type TEXT NOT NULL,
    detail TEXT,
    browser TEXT,
    os TEXT,
    ip_hash TEXT,
    alerted INTEGER NOT NULL DEFAULT 0         -- 1 if an email alert was sent
);
CREATE INDEX IF NOT EXISTS idx_security_events_user ON security_events(user_id, at);
