-- ============================================================
-- module_cj_crm seed: default pipeline stages
-- Idempotent: only inserts if deal_stages is empty.
-- ============================================================

INSERT INTO module_cj_crm.deal_stages (name, sort_order, color, is_terminal)
SELECT * FROM (VALUES
    ('Lead',         10, '#9ca3af', false),
    ('Qualified',    20, '#3b82f6', false),
    ('Demo',         30, '#6366f1', false),
    ('Proposal',     40, '#8b5cf6', false),
    ('Negotiation',  50, '#f59e0b', false),
    ('Won',          60, '#10b981', true),
    ('Lost',         70, '#ef4444', true)
) AS s(name, sort_order, color, is_terminal)
WHERE NOT EXISTS (SELECT 1 FROM module_cj_crm.deal_stages);
