-- Additive only: per-session "remember me" and recent re-authentication (used for
-- sensitive actions such as deleting a Google-only account). Existing sessions keep
-- the previous behaviour (remembered, no recent re-auth).
ALTER TABLE sessions ADD COLUMN remember INTEGER NOT NULL DEFAULT 1;
ALTER TABLE sessions ADD COLUMN reauth_at TEXT;
