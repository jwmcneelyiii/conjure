-- App-managed pages have no destination-tenant author. The page comes
-- from the publisher's app bundle and belongs to the app, not to a user
-- on the destination tenant. Relax pages.user_id to allow NULL for that
-- case; user-authored pages still set it as before.

ALTER TABLE public.pages
    ALTER COLUMN user_id DROP NOT NULL;
