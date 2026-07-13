-- Portal landing page: where sign-in lands when the visitor came straight
-- to the front door (no ?next= return path). NULL = site home ('/').
-- Application logic falls back gracefully if the page is later deleted.

ALTER TABLE public.portals ADD COLUMN IF NOT EXISTS home_page_id uuid;
