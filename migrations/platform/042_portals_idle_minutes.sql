-- Per-portal inactivity timeout (patient-portal style). Minutes of no
-- interaction on a portal page before the shell signs the visitor out and
-- returns them to the front door. NULL/0 = no timeout. Enforced client-side
-- by public.html (iframe posts throttled activity pings; expiry does a real
-- POST /conjure/logout, so the cookie actually dies). Deliberately no
-- absolute session cap — active use is the opposite of the threat.

ALTER TABLE public.portals ADD COLUMN IF NOT EXISTS idle_minutes integer;
