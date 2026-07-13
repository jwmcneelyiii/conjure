-- Portals: named gated areas of a tenant's public website(s).
--
-- A portal is a group of web pages behind a shared front door (its
-- login page). The portal itself carries NO role — each member page
-- keeps its own target_role_id, which is what the serve-time check
-- enforces. login_page_id points at an ordinary web page holding the
-- built-in Login component; it is created automatically when the
-- portal is created but remains a normal, restylable page.
--
-- pages.portal_id: NULL = ordinary public web page (or internal/widget,
-- which never consult it). Set = page only serves to a logged-in user
-- holding the page's target role; anonymous visitors are redirected to
-- the portal's login page. Application code fails closed on a
-- portal_id that no longer resolves.

CREATE TABLE IF NOT EXISTS public.portals (
    id             uuid        DEFAULT gen_random_uuid() PRIMARY KEY,
    name           text,
    login_page_id  uuid,
    created_at     timestamptz DEFAULT now()
);

ALTER TABLE public.pages ADD COLUMN IF NOT EXISTS portal_id uuid;
