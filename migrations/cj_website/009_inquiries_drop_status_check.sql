-- 009_inquiries_drop_status_check.sql
-- Drop the inquiries.status CHECK constraint and NOT NULL.
-- Status values are an app-level concern; the DB shouldn't gate them.

ALTER TABLE module_cj_website.inquiries
    DROP CONSTRAINT IF EXISTS inquiries_status_check;

ALTER TABLE module_cj_website.inquiries
    ALTER COLUMN status DROP NOT NULL;
