-- Canvas versioning: a Save Design row records a new wireframe with no new
-- code generated. That row needs code = NULL to say "no new code at this
-- version"; restore walks back to find the latest non-NULL code from an
-- earlier row. Symmetric to migration 012 on pages.code.
--
-- This drops only the NOT NULL constraint. The column, the data, and every
-- existing row's code are completely untouched.

ALTER TABLE page_versions ALTER COLUMN code DROP NOT NULL;
