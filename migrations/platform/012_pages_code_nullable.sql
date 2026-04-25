-- Allow draft pages to exist before first Build.
-- A draft page (clicked + New, never generated) honestly has no code yet.
-- NULL beats an empty-string sentinel.

ALTER TABLE pages ALTER COLUMN code DROP NOT NULL;
