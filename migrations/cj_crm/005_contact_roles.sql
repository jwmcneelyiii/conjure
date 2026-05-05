-- ============================================================
-- module_cj_crm: contact roles
-- Adds role text column on contacts and a contact_roles lookup
-- table to drive a dropdown. No FK; role is stored as text.
-- Idempotent.
-- ============================================================

-- ------------------------------------------------------------
-- contacts.role
-- ------------------------------------------------------------
ALTER TABLE module_cj_crm.contacts
    ADD COLUMN IF NOT EXISTS role text;

-- ------------------------------------------------------------
-- contact_roles (dropdown source)
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS module_cj_crm.contact_roles (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name        text,
    sort_order  integer DEFAULT 0,
    created_at  timestamptz DEFAULT now()
);

-- ------------------------------------------------------------
-- seed (only if empty)
-- ------------------------------------------------------------
INSERT INTO module_cj_crm.contact_roles (name, sort_order)
SELECT * FROM (VALUES
    ('Champion',       10),
    ('Decision Maker', 20),
    ('Influencer',     30),
    ('User',           40),
    ('Gatekeeper',     50),
    ('Blocker',        60)
) AS s(name, sort_order)
WHERE NOT EXISTS (SELECT 1 FROM module_cj_crm.contact_roles);
