-- 006: hybrid job search. Records how a discovered job was found: 'keyword' (title matched the user's role keywords)
-- or 'ai' (AI judged the title relevant; found_reason holds its short explanation). Additive only.
ALTER TABLE jobs ADD COLUMN found_by TEXT;
ALTER TABLE jobs ADD COLUMN found_reason TEXT;
