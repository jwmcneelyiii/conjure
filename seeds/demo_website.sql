--
-- Demo seed data for module_cj_website
-- Destructive: wipes module_cj_website.* and the website-module slice of
-- module_cj_core.contacts (those tagged with `source = 'demo_website_seed'`).
-- Safe to re-run.
--
-- psql -h <host> -U conjure_admin -d conjure_demo1 -f seeds/demo_website.sql
--
-- Pagination + nested-thread sizing:
--   - 12 posts (published, draft, scheduled mix)
--   - 6 categories, 10 tags, junctions
--   - 12 commenter contacts (in module_cj_core.contacts)
--   - ~60 comments, including ONE 3+ level deep tree on the flagship post
--     to exercise parent_comment_id self-references
--   - 50 inquiries across mixed statuses + a 60-day date range so the
--     "Inquiries Over Time" chart shows real shape and the table paginates
--

BEGIN;

-- ── Clean slate ──────────────────────────────────────────────────────────
-- TRUNCATE in dependency order; CASCADE on each clears downstream FKs.
TRUNCATE module_cj_website.comments        CASCADE;
TRUNCATE module_cj_website.post_tags       CASCADE;
TRUNCATE module_cj_website.post_categories CASCADE;
TRUNCATE module_cj_website.tags            CASCADE;
TRUNCATE module_cj_website.categories      CASCADE;
TRUNCATE module_cj_website.posts           CASCADE;
TRUNCATE module_cj_website.inquiries       CASCADE;
TRUNCATE module_cj_website.contacts_web    CASCADE;

-- core.contacts is shared across modules — only drop rows this seed owns.
DELETE FROM module_cj_core.contacts WHERE source = 'demo_website_seed';

-- ── Website ──────────────────────────────────────────────────────────────
INSERT INTO public.websites (id, domain, name) VALUES
  ('e0000000-0000-0000-0000-000000000001', 'demo.envisiondata.com', 'EnvisionData Demo Site')
ON CONFLICT (domain) DO NOTHING;

-- Resolve the (possibly pre-existing) website id once.
DO $$
DECLARE
  v_website_id uuid;
  v_author_id  uuid;
  v_moderator_id uuid;
BEGIN
  SELECT id INTO v_website_id FROM public.websites WHERE domain = 'demo.envisiondata.com';

  -- Use an existing user for author + moderator. ORDER BY created_at keeps
  -- this stable across re-runs.
  SELECT id INTO v_author_id    FROM public.users ORDER BY created_at LIMIT 1;
  SELECT id INTO v_moderator_id FROM public.users ORDER BY created_at LIMIT 1;

  IF v_author_id IS NULL THEN
    RAISE EXCEPTION 'demo_website seed needs at least one row in public.users';
  END IF;

  -- ── Core contacts (commenters) ───────────────────────────────────────
  INSERT INTO module_cj_core.contacts (id, first_name, last_name, email, source) VALUES
    ('ec000000-0000-0000-0000-000000000001', 'Amara',   'Okonkwo',   'amara@example.com',    'demo_website_seed'),
    ('ec000000-0000-0000-0000-000000000002', 'Diego',   'Martinez',  'diego@example.com',    'demo_website_seed'),
    ('ec000000-0000-0000-0000-000000000003', 'Yuki',    'Tanaka',    'yuki@example.com',     'demo_website_seed'),
    ('ec000000-0000-0000-0000-000000000004', 'Fatima',  'Al-Rashid', 'fatima@example.com',   'demo_website_seed'),
    ('ec000000-0000-0000-0000-000000000005', 'Erik',    'Lindqvist', 'erik@example.com',     'demo_website_seed'),
    ('ec000000-0000-0000-0000-000000000006', 'Mei',     'Zhang',     'mei@example.com',      'demo_website_seed'),
    ('ec000000-0000-0000-0000-000000000007', 'Kwame',   'Adjei',     'kwame@example.com',    'demo_website_seed'),
    ('ec000000-0000-0000-0000-000000000008', 'Sofia',   'Rossi',     'sofia@example.com',    'demo_website_seed'),
    ('ec000000-0000-0000-0000-000000000009', 'Rajesh',  'Iyer',      'rajesh@example.com',   'demo_website_seed'),
    ('ec000000-0000-0000-0000-000000000010', 'Hannah',  'Berg',      'hannah@example.com',   'demo_website_seed'),
    ('ec000000-0000-0000-0000-000000000011', 'Idris',   'Mohammed',  'idris@example.com',    'demo_website_seed'),
    ('ec000000-0000-0000-0000-000000000012', 'Camila',  'Souza',     'camila@example.com',   'demo_website_seed');

  -- contacts_web sidecar (per-website moderation state)
  INSERT INTO module_cj_website.contacts_web (contact_id, comment_count, last_commented_at) VALUES
    ('ec000000-0000-0000-0000-000000000001', 5, now() - interval '2 days'),
    ('ec000000-0000-0000-0000-000000000002', 8, now() - interval '1 day'),
    ('ec000000-0000-0000-0000-000000000003', 3, now() - interval '4 days'),
    ('ec000000-0000-0000-0000-000000000004', 7, now() - interval '6 hours'),
    ('ec000000-0000-0000-0000-000000000005', 2, now() - interval '10 days'),
    ('ec000000-0000-0000-0000-000000000006', 6, now() - interval '3 days'),
    ('ec000000-0000-0000-0000-000000000007', 4, now() - interval '5 days'),
    ('ec000000-0000-0000-0000-000000000008', 1, now() - interval '14 days'),
    ('ec000000-0000-0000-0000-000000000009', 9, now() - interval '12 hours'),
    ('ec000000-0000-0000-0000-000000000010', 0, NULL),
    ('ec000000-0000-0000-0000-000000000011', 3, now() - interval '7 days'),
    ('ec000000-0000-0000-0000-000000000012', 2, now() - interval '9 days');

  -- ── Categories ───────────────────────────────────────────────────────
  INSERT INTO module_cj_website.categories (id, website_id, slug, name, description, sort_order) VALUES
    ('e2000000-0000-0000-0000-000000000001', v_website_id, 'engineering',     'Engineering',     'Architecture, infrastructure, and lessons from production.', 1),
    ('e2000000-0000-0000-0000-000000000002', v_website_id, 'product',         'Product',         'Product updates and roadmap.',                                2),
    ('e2000000-0000-0000-0000-000000000003', v_website_id, 'company',         'Company News',    'Announcements about the team and the business.',              3),
    ('e2000000-0000-0000-0000-000000000004', v_website_id, 'tutorials',       'Tutorials',       'Hands-on guides for builders.',                               4),
    ('e2000000-0000-0000-0000-000000000005', v_website_id, 'customers',       'Customer Stories','How real teams use Conjure.',                                  5),
    ('e2000000-0000-0000-0000-000000000006', v_website_id, 'releases',        'Releases',        'Per-release changelogs and migration notes.',                 6);

  -- ── Tags ─────────────────────────────────────────────────────────────
  INSERT INTO module_cj_website.tags (id, website_id, slug, name) VALUES
    ('e3000000-0000-0000-0000-000000000001', v_website_id, 'react',        'React'),
    ('e3000000-0000-0000-0000-000000000002', v_website_id, 'postgres',     'Postgres'),
    ('e3000000-0000-0000-0000-000000000003', v_website_id, 'design',       'Design'),
    ('e3000000-0000-0000-0000-000000000004', v_website_id, 'performance',  'Performance'),
    ('e3000000-0000-0000-0000-000000000005', v_website_id, 'security',     'Security'),
    ('e3000000-0000-0000-0000-000000000006', v_website_id, 'remote-work',  'Remote Work'),
    ('e3000000-0000-0000-0000-000000000007', v_website_id, 'ai',           'AI'),
    ('e3000000-0000-0000-0000-000000000008', v_website_id, 'data',         'Data'),
    ('e3000000-0000-0000-0000-000000000009', v_website_id, 'javascript',   'JavaScript'),
    ('e3000000-0000-0000-0000-000000000010', v_website_id, 'open-source',  'Open Source');

  -- ── Posts ────────────────────────────────────────────────────────────
  -- 12 posts: mix of published / scheduled / draft. published_at is auto-stamped
  -- by the BEFORE INSERT trigger when published=true.
  INSERT INTO module_cj_website.posts
    (id, website_id, author_user_id, slug, title, excerpt, body_markdown, published, priority, created_at)
  VALUES
    ('e1000000-0000-0000-0000-000000000001', v_website_id, v_author_id,
     'welcome-to-the-new-platform',
     'Welcome to the new platform',
     'A note from the founders about why we rebuilt everything, and what comes next.',
     '# Welcome\n\nWe spent the last six months rebuilding the entire stack. Here is why it matters and what to expect.',
     true,  1, now() - interval '45 days'),

    ('e1000000-0000-0000-0000-000000000002', v_website_id, v_author_id,
     'roadmap-q3',
     'Roadmap: what we are building in Q3',
     'Live data connectors, embedded analytics, and a new permissions model.',
     '# Roadmap\n\nThe three big themes for Q3 are connectors, embedding, and permissions.',
     true,  2, now() - interval '30 days'),

    ('e1000000-0000-0000-0000-000000000003', v_website_id, v_author_id,
     'outage-postmortem-may-14',
     'Postmortem: 47-minute outage on May 14',
     'What happened, the timeline, and the four follow-ups we have already shipped.',
     '# Postmortem\n\nAt 14:03 UTC the primary database stopped accepting writes. Here is the full timeline.',
     true,  NULL, now() - interval '25 days'),

    ('e1000000-0000-0000-0000-000000000004', v_website_id, v_author_id,
     'tutorial-building-a-crm-in-30-minutes',
     'Tutorial: build a working CRM in 30 minutes',
     'From an empty workspace to a usable kanban + detail flow with no code.',
     '# Build a CRM\n\nFollow along — by the end you will have a working CRM bound to a real Postgres database.',
     true,  NULL, now() - interval '18 days'),

    ('e1000000-0000-0000-0000-000000000005', v_website_id, v_author_id,
     'why-we-chose-postgres-over-everything-else',
     'Why we chose Postgres over everything else',
     'A short list of capabilities that single-handedly justified the choice.',
     '# Why Postgres\n\nJSONB, full-text search, partial indexes, and listen/notify. We were not going to find that combination elsewhere.',
     true,  NULL, now() - interval '14 days'),

    ('e1000000-0000-0000-0000-000000000006', v_website_id, v_author_id,
     'how-velourian-cut-onboarding-time-in-half',
     'How Velourian cut onboarding time in half',
     'A short customer story about replacing four spreadsheets with one page.',
     '# Velourian\n\nThey did not have an engineering team. They had four spreadsheets and a problem.',
     true,  NULL, now() - interval '10 days'),

    ('e1000000-0000-0000-0000-000000000007', v_website_id, v_author_id,
     'release-notes-0-9',
     'Release notes — 0.9',
     'Multi-column joins, manual relationships, and a much faster page schema endpoint.',
     '# 0.9\n\nThis release lands the design-canvas changes that have been in flight for the last three weeks.',
     true,  NULL, now() - interval '4 days'),

    ('e1000000-0000-0000-0000-000000000008', v_website_id, v_author_id,
     'design-mode-internals',
     'Design Mode internals: how the canvas talks to the catalog',
     'A walkthrough of the page schema endpoint, the FieldPicker scope, and dotted refs.',
     '# Internals\n\nThe canvas only ever sees what the schema endpoint allows. Here is how that boundary works.',
     true,  NULL, now() - interval '2 days'),

    -- Scheduled (future-dated, draft state visualized differently)
    ('e1000000-0000-0000-0000-000000000009', v_website_id, v_author_id,
     'rfc-the-related-collection-picker',
     'RFC: the related-collection picker',
     'A proposed UI for to_many relationships, with examples and open questions.',
     '# RFC\n\nWe have a clean catalog story for to_one. to_many needs its own home.',
     false, NULL, now() - interval '1 day'),

    -- Drafts
    ('e1000000-0000-0000-0000-000000000010', v_website_id, v_author_id,
     'draft-internal-only-do-not-publish',
     'DRAFT: pricing experiments — internal only',
     NULL,
     '# Draft\n\nPlaceholder for the pricing-experiments writeup. Not for publication yet.',
     false, NULL, now() - interval '6 days'),

    ('e1000000-0000-0000-0000-000000000011', v_website_id, v_author_id,
     'draft-half-finished-essay',
     'DRAFT: thinking out loud about embeddings',
     'Rough notes that may or may not become an essay.',
     '# Draft\n\nEverything in this post is provisional.',
     false, NULL, now() - interval '20 days'),

    ('e1000000-0000-0000-0000-000000000012', v_website_id, v_author_id,
     'draft-untitled',
     NULL,
     NULL,
     '',
     false, NULL, now() - interval '1 hour');

  -- ── Junctions: post_categories ───────────────────────────────────────
  INSERT INTO module_cj_website.post_categories (post_id, category_id) VALUES
    ('e1000000-0000-0000-0000-000000000001', 'e2000000-0000-0000-0000-000000000003'), -- company
    ('e1000000-0000-0000-0000-000000000002', 'e2000000-0000-0000-0000-000000000002'), -- product
    ('e1000000-0000-0000-0000-000000000002', 'e2000000-0000-0000-0000-000000000003'), -- company
    ('e1000000-0000-0000-0000-000000000003', 'e2000000-0000-0000-0000-000000000001'), -- engineering
    ('e1000000-0000-0000-0000-000000000004', 'e2000000-0000-0000-0000-000000000004'), -- tutorials
    ('e1000000-0000-0000-0000-000000000005', 'e2000000-0000-0000-0000-000000000001'), -- engineering
    ('e1000000-0000-0000-0000-000000000006', 'e2000000-0000-0000-0000-000000000005'), -- customers
    ('e1000000-0000-0000-0000-000000000007', 'e2000000-0000-0000-0000-000000000006'), -- releases
    ('e1000000-0000-0000-0000-000000000008', 'e2000000-0000-0000-0000-000000000001'), -- engineering
    ('e1000000-0000-0000-0000-000000000008', 'e2000000-0000-0000-0000-000000000002'), -- product
    ('e1000000-0000-0000-0000-000000000009', 'e2000000-0000-0000-0000-000000000002'), -- product
    ('e1000000-0000-0000-0000-000000000010', 'e2000000-0000-0000-0000-000000000003'), -- company
    ('e1000000-0000-0000-0000-000000000011', 'e2000000-0000-0000-0000-000000000001'); -- engineering

  -- ── Junctions: post_tags ─────────────────────────────────────────────
  INSERT INTO module_cj_website.post_tags (post_id, tag_id) VALUES
    ('e1000000-0000-0000-0000-000000000001', 'e3000000-0000-0000-0000-000000000003'), -- design
    ('e1000000-0000-0000-0000-000000000001', 'e3000000-0000-0000-0000-000000000006'), -- remote-work
    ('e1000000-0000-0000-0000-000000000002', 'e3000000-0000-0000-0000-000000000003'), -- design
    ('e1000000-0000-0000-0000-000000000002', 'e3000000-0000-0000-0000-000000000005'), -- security
    ('e1000000-0000-0000-0000-000000000002', 'e3000000-0000-0000-0000-000000000008'), -- data
    ('e1000000-0000-0000-0000-000000000003', 'e3000000-0000-0000-0000-000000000002'), -- postgres
    ('e1000000-0000-0000-0000-000000000003', 'e3000000-0000-0000-0000-000000000004'), -- performance
    ('e1000000-0000-0000-0000-000000000004', 'e3000000-0000-0000-0000-000000000001'), -- react
    ('e1000000-0000-0000-0000-000000000004', 'e3000000-0000-0000-0000-000000000003'), -- design
    ('e1000000-0000-0000-0000-000000000005', 'e3000000-0000-0000-0000-000000000002'), -- postgres
    ('e1000000-0000-0000-0000-000000000005', 'e3000000-0000-0000-0000-000000000008'), -- data
    ('e1000000-0000-0000-0000-000000000005', 'e3000000-0000-0000-0000-000000000010'), -- open-source
    ('e1000000-0000-0000-0000-000000000006', 'e3000000-0000-0000-0000-000000000008'), -- data
    ('e1000000-0000-0000-0000-000000000007', 'e3000000-0000-0000-0000-000000000004'), -- performance
    ('e1000000-0000-0000-0000-000000000007', 'e3000000-0000-0000-0000-000000000008'), -- data
    ('e1000000-0000-0000-0000-000000000008', 'e3000000-0000-0000-0000-000000000001'), -- react
    ('e1000000-0000-0000-0000-000000000008', 'e3000000-0000-0000-0000-000000000009'), -- javascript
    ('e1000000-0000-0000-0000-000000000009', 'e3000000-0000-0000-0000-000000000003'), -- design
    ('e1000000-0000-0000-0000-000000000009', 'e3000000-0000-0000-0000-000000000008'), -- data
    ('e1000000-0000-0000-0000-000000000010', 'e3000000-0000-0000-0000-000000000005'), -- security
    ('e1000000-0000-0000-0000-000000000011', 'e3000000-0000-0000-0000-000000000007'); -- ai

  -- ── Comments ─────────────────────────────────────────────────────────
  -- FLAGSHIP THREAD on post 1: 3+ levels deep, multiple branches.
  -- Visual shape (root → reply → reply-to-reply → reply-to-reply-to-reply):
  --
  --   001 (Amara)
  --     ├─ 002 (Diego)
  --     │   ├─ 003 (Yuki)
  --     │   │   └─ 004 (Fatima)    ← level 4
  --     │   │       └─ 005 (Erik)  ← level 5
  --     │   └─ 006 (Mei)
  --     └─ 007 (Kwame)
  --         └─ 008 (Sofia)
  --             └─ 009 (Rajesh)    ← level 4
  --   010 (Hannah, second root)
  --     ├─ 011 (Idris)
  --     │   └─ 012 (Camila)
  --     │       └─ 013 (Amara)     ← level 4
  --     └─ 014 (Diego)
  --   015 (Yuki, third root)
  --     └─ 016 (Fatima)
  --
  -- + a handful of flat replies and an unmoderated submission to exercise status filters.

  INSERT INTO module_cj_website.comments
    (id, post_id, contact_id, parent_comment_id, body, status, moderated_by_user_id, moderated_at, created_at)
  VALUES
    -- Branch 1 (root: 001)
    ('e4000000-0000-0000-0000-000000000001', 'e1000000-0000-0000-0000-000000000001', 'ec000000-0000-0000-0000-000000000001',
     NULL, 'This is huge — congrats on the launch. Quick question: how does the new permissions model interact with our existing role exports?',
     'approved', v_moderator_id, now() - interval '44 days', now() - interval '44 days 2 hours'),

    ('e4000000-0000-0000-0000-000000000002', 'e1000000-0000-0000-0000-000000000001', 'ec000000-0000-0000-0000-000000000002',
     'e4000000-0000-0000-0000-000000000001', 'Same question over here. We have a CSV export job that runs nightly and we are worried about breakage.',
     'approved', v_moderator_id, now() - interval '44 days', now() - interval '44 days 1 hour'),

    ('e4000000-0000-0000-0000-000000000003', 'e1000000-0000-0000-0000-000000000001', 'ec000000-0000-0000-0000-000000000003',
     'e4000000-0000-0000-0000-000000000002', 'Have you seen the migration guide they linked? Sections 3 and 4 cover exactly this.',
     'approved', v_moderator_id, now() - interval '43 days', now() - interval '43 days 18 hours'),

    ('e4000000-0000-0000-0000-000000000004', 'e1000000-0000-0000-0000-000000000001', 'ec000000-0000-0000-0000-000000000004',
     'e4000000-0000-0000-0000-000000000003', 'I read section 3 but the example uses a single-role export. Ours is multi-role and that case is not covered.',
     'approved', v_moderator_id, now() - interval '43 days', now() - interval '43 days 12 hours'),

    ('e4000000-0000-0000-0000-000000000005', 'e1000000-0000-0000-0000-000000000001', 'ec000000-0000-0000-0000-000000000005',
     'e4000000-0000-0000-0000-000000000004', 'Multi-role is handled in the section 5 appendix. I can post a snippet here if it helps.',
     'approved', v_moderator_id, now() - interval '43 days', now() - interval '43 days 6 hours'),

    ('e4000000-0000-0000-0000-000000000006', 'e1000000-0000-0000-0000-000000000001', 'ec000000-0000-0000-0000-000000000006',
     'e4000000-0000-0000-0000-000000000002', 'For nightly jobs specifically — they are running a compatibility shim through the end of Q3. So you have time.',
     'approved', v_moderator_id, now() - interval '42 days', now() - interval '42 days 20 hours'),

    ('e4000000-0000-0000-0000-000000000007', 'e1000000-0000-0000-0000-000000000001', 'ec000000-0000-0000-0000-000000000007',
     'e4000000-0000-0000-0000-000000000001', 'Different angle: any plans to expose the permissions API for tooling? We would love to script some checks.',
     'approved', v_moderator_id, now() - interval '42 days', now() - interval '42 days 14 hours'),

    ('e4000000-0000-0000-0000-000000000008', 'e1000000-0000-0000-0000-000000000001', 'ec000000-0000-0000-0000-000000000008',
     'e4000000-0000-0000-0000-000000000007', 'There is a read-only endpoint listed in the appendix. Write-side is on the roadmap.',
     'approved', v_moderator_id, now() - interval '42 days', now() - interval '42 days 8 hours'),

    ('e4000000-0000-0000-0000-000000000009', 'e1000000-0000-0000-0000-000000000001', 'ec000000-0000-0000-0000-000000000009',
     'e4000000-0000-0000-0000-000000000008', 'Read-only is enough for what I want — compliance checks. Thank you both.',
     'approved', v_moderator_id, now() - interval '41 days', now() - interval '41 days 22 hours'),

    -- Branch 2 (root: 010)
    ('e4000000-0000-0000-0000-000000000010', 'e1000000-0000-0000-0000-000000000001', 'ec000000-0000-0000-0000-000000000010',
     NULL, 'The article buries the lede a bit — the bigger story for us is the new connector model. Will you cover that in a follow-up?',
     'approved', v_moderator_id, now() - interval '40 days', now() - interval '40 days 4 hours'),

    ('e4000000-0000-0000-0000-000000000011', 'e1000000-0000-0000-0000-000000000001', 'ec000000-0000-0000-0000-000000000011',
     'e4000000-0000-0000-0000-000000000010', 'Connector model is the biggest practical change for us too. We had two custom adapters and now we have zero.',
     'approved', v_moderator_id, now() - interval '40 days', now() - interval '40 days'),

    ('e4000000-0000-0000-0000-000000000012', 'e1000000-0000-0000-0000-000000000001', 'ec000000-0000-0000-0000-000000000012',
     'e4000000-0000-0000-0000-000000000011', 'Same here — although we kept one for a legacy SOAP endpoint. The script connector type is exactly what we needed.',
     'approved', v_moderator_id, now() - interval '39 days', now() - interval '39 days 18 hours'),

    ('e4000000-0000-0000-0000-000000000013', 'e1000000-0000-0000-0000-000000000001', 'ec000000-0000-0000-0000-000000000001',
     'e4000000-0000-0000-0000-000000000012', 'Script connector saved us as well. The introspection story is what sold our infra team.',
     'approved', v_moderator_id, now() - interval '39 days', now() - interval '39 days 10 hours'),

    ('e4000000-0000-0000-0000-000000000014', 'e1000000-0000-0000-0000-000000000001', 'ec000000-0000-0000-0000-000000000002',
     'e4000000-0000-0000-0000-000000000010', 'A follow-up post would be welcome. Even a short one on what the migration looks like.',
     'approved', v_moderator_id, now() - interval '38 days', now() - interval '38 days 22 hours'),

    -- Branch 3 (root: 015)
    ('e4000000-0000-0000-0000-000000000015', 'e1000000-0000-0000-0000-000000000001', 'ec000000-0000-0000-0000-000000000003',
     NULL, 'Loved the section on observability. We adopted the same approach internally last month.',
     'approved', v_moderator_id, now() - interval '37 days', now() - interval '37 days 6 hours'),

    ('e4000000-0000-0000-0000-000000000016', 'e1000000-0000-0000-0000-000000000001', 'ec000000-0000-0000-0000-000000000004',
     'e4000000-0000-0000-0000-000000000015', 'How is it going so far? We are mid-migration and would love to compare notes.',
     'approved', v_moderator_id, now() - interval '36 days', now() - interval '36 days 18 hours'),

    -- A flat reply at the top level + a still-pending comment for moderation testing
    ('e4000000-0000-0000-0000-000000000017', 'e1000000-0000-0000-0000-000000000001', 'ec000000-0000-0000-0000-000000000005',
     NULL, 'Bookmarking this for the team Friday meeting.',
     'approved', v_moderator_id, now() - interval '35 days', now() - interval '35 days 12 hours'),

    ('e4000000-0000-0000-0000-000000000018', 'e1000000-0000-0000-0000-000000000001', 'ec000000-0000-0000-0000-000000000006',
     NULL, 'Pending: any chance of getting the slides from the demo video as a download?',
     'pending', NULL, NULL, now() - interval '3 hours'),

    ('e4000000-0000-0000-0000-000000000019', 'e1000000-0000-0000-0000-000000000001', 'ec000000-0000-0000-0000-000000000007',
     NULL, 'Cool platform but unrelated -- need cheap watches click here http://spam.example',
     'spam', v_moderator_id, now() - interval '20 days', now() - interval '20 days'),

    -- ── Post 2: medium 2-level thread (~10 comments) ──────────────────────
    ('e4000000-0000-0000-0000-000000000020', 'e1000000-0000-0000-0000-000000000002', 'ec000000-0000-0000-0000-000000000001',
     NULL, 'Glad to see embedded analytics on the list. Any preview of the API shape?',
     'approved', v_moderator_id, now() - interval '29 days', now() - interval '29 days'),

    ('e4000000-0000-0000-0000-000000000021', 'e1000000-0000-0000-0000-000000000002', 'ec000000-0000-0000-0000-000000000002',
     'e4000000-0000-0000-0000-000000000020', 'There is an early sketch in the RFC issue — search for "embed RFC" in the public tracker.',
     'approved', v_moderator_id, now() - interval '29 days', now() - interval '29 days'),

    ('e4000000-0000-0000-0000-000000000022', 'e1000000-0000-0000-0000-000000000002', 'ec000000-0000-0000-0000-000000000003',
     NULL, 'Permissions model overhaul is great news. Our auditors keep flagging the current one.',
     'approved', v_moderator_id, now() - interval '28 days', now() - interval '28 days'),

    ('e4000000-0000-0000-0000-000000000023', 'e1000000-0000-0000-0000-000000000002', 'ec000000-0000-0000-0000-000000000004',
     'e4000000-0000-0000-0000-000000000022', 'Same here. Curious whether the new model supports row-level filters or only table-level.',
     'approved', v_moderator_id, now() - interval '28 days', now() - interval '28 days'),

    ('e4000000-0000-0000-0000-000000000024', 'e1000000-0000-0000-0000-000000000002', 'ec000000-0000-0000-0000-000000000005',
     'e4000000-0000-0000-0000-000000000023', 'Row-level is the headline change. There is a longer note about it in the design doc.',
     'approved', v_moderator_id, now() - interval '27 days', now() - interval '27 days'),

    ('e4000000-0000-0000-0000-000000000025', 'e1000000-0000-0000-0000-000000000002', 'ec000000-0000-0000-0000-000000000006',
     NULL, 'Live connectors are the one that matters most to us. Anything you can share about the supported sources?',
     'approved', v_moderator_id, now() - interval '26 days', now() - interval '26 days'),

    ('e4000000-0000-0000-0000-000000000026', 'e1000000-0000-0000-0000-000000000002', 'ec000000-0000-0000-0000-000000000007',
     'e4000000-0000-0000-0000-000000000025', 'Postgres and the script connector are landing first. REST API is right behind them.',
     'approved', v_moderator_id, now() - interval '26 days', now() - interval '26 days'),

    ('e4000000-0000-0000-0000-000000000027', 'e1000000-0000-0000-0000-000000000002', 'ec000000-0000-0000-0000-000000000008',
     NULL, 'Will the embedded analytics support our SSO setup? We had to build a custom shim for the old version.',
     'approved', v_moderator_id, now() - interval '25 days', now() - interval '25 days'),

    ('e4000000-0000-0000-0000-000000000028', 'e1000000-0000-0000-0000-000000000002', 'ec000000-0000-0000-0000-000000000009',
     NULL, 'Excited about all three. Going to start prototyping against the dev branch this week.',
     'approved', v_moderator_id, now() - interval '24 days', now() - interval '24 days'),

    ('e4000000-0000-0000-0000-000000000029', 'e1000000-0000-0000-0000-000000000002', 'ec000000-0000-0000-0000-000000000010',
     NULL, 'Pending feedback — submitted via web form, awaiting moderation.',
     'pending', NULL, NULL, now() - interval '2 days'),

    -- ── Post 3: flat list, 8 comments, no nesting ────────────────────────
    ('e4000000-0000-0000-0000-000000000030', 'e1000000-0000-0000-0000-000000000003', 'ec000000-0000-0000-0000-000000000001',
     NULL, 'Appreciate the honesty in the postmortem. Most companies hide the timeline.',
     'approved', v_moderator_id, now() - interval '24 days', now() - interval '24 days'),

    ('e4000000-0000-0000-0000-000000000031', 'e1000000-0000-0000-0000-000000000003', 'ec000000-0000-0000-0000-000000000002',
     NULL, 'Same. Saved this internally as a reference for our own postmortem template.',
     'approved', v_moderator_id, now() - interval '24 days', now() - interval '24 days'),

    ('e4000000-0000-0000-0000-000000000032', 'e1000000-0000-0000-0000-000000000003', 'ec000000-0000-0000-0000-000000000003',
     NULL, 'The four follow-ups look like the right ones. The autoscaler change especially.',
     'approved', v_moderator_id, now() - interval '23 days', now() - interval '23 days'),

    ('e4000000-0000-0000-0000-000000000033', 'e1000000-0000-0000-0000-000000000003', 'ec000000-0000-0000-0000-000000000004',
     NULL, 'How long did the postmortem itself take to write? It is more detailed than ours.',
     'approved', v_moderator_id, now() - interval '23 days', now() - interval '23 days'),

    ('e4000000-0000-0000-0000-000000000034', 'e1000000-0000-0000-0000-000000000003', 'ec000000-0000-0000-0000-000000000005',
     NULL, 'Sub-five minutes from page to first responder is impressive given the time of day.',
     'approved', v_moderator_id, now() - interval '22 days', now() - interval '22 days'),

    ('e4000000-0000-0000-0000-000000000035', 'e1000000-0000-0000-0000-000000000003', 'ec000000-0000-0000-0000-000000000006',
     NULL, 'Question — did you ever consider keeping a read-only replica online during the failure window?',
     'approved', v_moderator_id, now() - interval '22 days', now() - interval '22 days'),

    ('e4000000-0000-0000-0000-000000000036', 'e1000000-0000-0000-0000-000000000003', 'ec000000-0000-0000-0000-000000000007',
     NULL, 'Solid writeup. Thank you for the transparency.',
     'approved', v_moderator_id, now() - interval '21 days', now() - interval '21 days'),

    ('e4000000-0000-0000-0000-000000000037', 'e1000000-0000-0000-0000-000000000003', 'ec000000-0000-0000-0000-000000000008',
     NULL, 'Bookmarking. We are about to do a database upgrade and this is timely.',
     'approved', v_moderator_id, now() - interval '20 days', now() - interval '20 days'),

    -- ── Post 4-8: light comment coverage (1-3 comments each, some pending/spam) ──
    ('e4000000-0000-0000-0000-000000000038', 'e1000000-0000-0000-0000-000000000004', 'ec000000-0000-0000-0000-000000000009',
     NULL, 'Did this end-to-end in about 25 minutes including my coffee break. Great tutorial.',
     'approved', v_moderator_id, now() - interval '17 days', now() - interval '17 days'),

    ('e4000000-0000-0000-0000-000000000039', 'e1000000-0000-0000-0000-000000000004', 'ec000000-0000-0000-0000-000000000010',
     'e4000000-0000-0000-0000-000000000038', 'Glad it worked. Step 4 tripped a few people in our test group — happy to see it landed for you.',
     'approved', v_moderator_id, now() - interval '17 days', now() - interval '17 days'),

    ('e4000000-0000-0000-0000-000000000040', 'e1000000-0000-0000-0000-000000000004', 'ec000000-0000-0000-0000-000000000011',
     NULL, 'Followed along. Hit a snag on the kanban step but the dropdown told me what was wrong.',
     'approved', v_moderator_id, now() - interval '16 days', now() - interval '16 days'),

    ('e4000000-0000-0000-0000-000000000041', 'e1000000-0000-0000-0000-000000000005', 'ec000000-0000-0000-0000-000000000001',
     NULL, 'JSONB + listen/notify is a powerful combo. We use both for a similar reason.',
     'approved', v_moderator_id, now() - interval '13 days', now() - interval '13 days'),

    ('e4000000-0000-0000-0000-000000000042', 'e1000000-0000-0000-0000-000000000005', 'ec000000-0000-0000-0000-000000000002',
     'e4000000-0000-0000-0000-000000000041', 'Partial indexes are the unsung hero in there too. Saved us a 10x cost.',
     'approved', v_moderator_id, now() - interval '13 days', now() - interval '13 days'),

    ('e4000000-0000-0000-0000-000000000043', 'e1000000-0000-0000-0000-000000000005', 'ec000000-0000-0000-0000-000000000003',
     NULL, 'Curious if you tried Citus or Yugabyte. We are wrestling with the multi-region story.',
     'approved', v_moderator_id, now() - interval '12 days', now() - interval '12 days'),

    ('e4000000-0000-0000-0000-000000000044', 'e1000000-0000-0000-0000-000000000005', 'ec000000-0000-0000-0000-000000000004',
     NULL, 'Spam reply about a competing DB product, automatically rejected.',
     'rejected', v_moderator_id, now() - interval '11 days', now() - interval '11 days'),

    ('e4000000-0000-0000-0000-000000000045', 'e1000000-0000-0000-0000-000000000006', 'ec000000-0000-0000-0000-000000000005',
     NULL, 'Loved this story. The before/after spreadsheet screenshots really sold it.',
     'approved', v_moderator_id, now() - interval '9 days', now() - interval '9 days'),

    ('e4000000-0000-0000-0000-000000000046', 'e1000000-0000-0000-0000-000000000006', 'ec000000-0000-0000-0000-000000000006',
     'e4000000-0000-0000-0000-000000000045', 'Agree. The "one page" framing is going to stick with me.',
     'approved', v_moderator_id, now() - interval '9 days', now() - interval '9 days'),

    ('e4000000-0000-0000-0000-000000000047', 'e1000000-0000-0000-0000-000000000007', 'ec000000-0000-0000-0000-000000000007',
     NULL, 'Multi-column joins are a huge unlock. We have been waiting on this for a year.',
     'approved', v_moderator_id, now() - interval '3 days', now() - interval '3 days'),

    ('e4000000-0000-0000-0000-000000000048', 'e1000000-0000-0000-0000-000000000007', 'ec000000-0000-0000-0000-000000000008',
     'e4000000-0000-0000-0000-000000000047', 'Same. Already used them for a composite-key reference table.',
     'approved', v_moderator_id, now() - interval '2 days', now() - interval '2 days'),

    ('e4000000-0000-0000-0000-000000000049', 'e1000000-0000-0000-0000-000000000007', 'ec000000-0000-0000-0000-000000000009',
     NULL, 'Manual relationships saved me an afternoon today. Just felt better than working around the gap.',
     'approved', v_moderator_id, now() - interval '1 day', now() - interval '1 day'),

    ('e4000000-0000-0000-0000-000000000050', 'e1000000-0000-0000-0000-000000000008', 'ec000000-0000-0000-0000-000000000010',
     NULL, 'The internals post is exactly the level of detail I was looking for. Thank you.',
     'approved', v_moderator_id, now() - interval '1 day', now() - interval '1 day'),

    ('e4000000-0000-0000-0000-000000000051', 'e1000000-0000-0000-0000-000000000008', 'ec000000-0000-0000-0000-000000000011',
     NULL, 'Page schema endpoint diagram is great. Will you publish the source?',
     'pending', NULL, NULL, now() - interval '5 hours');

  -- Posts 9-12 intentionally have no comments — exercises the empty-state UI.

  -- ── Inquiries ────────────────────────────────────────────────────────
  -- 50 rows, mixed statuses, spread across 60 days for chart shape.
  -- Statuses use a mix of the new schema's free-form values so the
  -- "Inquiries by Status" donut shows variety.
  INSERT INTO module_cj_website.inquiries
    (id, website_id, full_name, email, phone, company, company_size, title, interest, message, status, spam_reason, created_at)
  VALUES
    -- Bulk new (most recent week)
    ('e5000000-0000-0000-0000-000000000001', v_website_id, 'Olivia Martinez',  'olivia.m@northwind.co',    '+1-555-0101', 'Northwind',         45,  'Director of Ops',       'Pricing',         'Looking for pricing for a 30-seat deployment.',                                       'new',         NULL, now() - interval '6 hours'),
    ('e5000000-0000-0000-0000-000000000002', v_website_id, 'Liam Foster',       'liam@bluewave.io',        '+1-555-0102', 'BlueWave Labs',     12,  'Engineering Lead',      'Demo',            'Can we book a demo this week? Specifically interested in the connector model.',       'new',         NULL, now() - interval '1 day'),
    ('e5000000-0000-0000-0000-000000000003', v_website_id, 'Aisha Patel',       'aisha@helix.dev',         '+1-555-0103', 'Helix Analytics',   200, 'VP Engineering',        'Enterprise',      'We are evaluating four platforms. Need a deep technical session with your team.',     'new',         NULL, now() - interval '1 day'),
    ('e5000000-0000-0000-0000-000000000004', v_website_id, 'Noah Becker',       'noah@kestrel.app',        '+1-555-0104', 'Kestrel',           8,   'Founder',               'Self-serve',      'Just signed up. Hit a wall on the connector setup, anywhere to get help?',            'new',         NULL, now() - interval '2 days'),
    ('e5000000-0000-0000-0000-000000000005', v_website_id, 'Sophia Klein',      'sophia@verdant.tech',     '+1-555-0105', 'Verdant',           60,  'Product Manager',       'Integrations',    'Do you support a Snowflake source out of the box, or does it go through script?',    'new',         NULL, now() - interval '2 days'),
    ('e5000000-0000-0000-0000-000000000006', v_website_id, 'Ethan Wong',        'ethan@cobaltframe.com',   '+1-555-0106', 'Cobalt Frame',      25,  'CTO',                   'Pricing',         'Sticker-shock question: do you have a startup tier?',                                 'new',         NULL, now() - interval '3 days'),
    ('e5000000-0000-0000-0000-000000000007', v_website_id, 'Mia Hernandez',     'mia@orchard.io',          NULL,          'Orchard',           NULL,NULL,                    'Demo',            'Hi! Send me a demo when you can. No rush.',                                           'new',         NULL, now() - interval '3 days'),
    ('e5000000-0000-0000-0000-000000000008', v_website_id, 'James Kim',         'james@stratosphere.cc',   '+1-555-0108', 'Stratosphere',      150, 'Head of Data',          'Embedded',        'Looking at embedded analytics specifically. Pricing + SLA details please.',           'new',         NULL, now() - interval '4 days'),
    ('e5000000-0000-0000-0000-000000000009', v_website_id, 'Charlotte Olsen',   'charlotte@finchlabs.com', '+1-555-0109', 'Finch Labs',        22,  'Designer',              'Self-serve',      'I made a free account and it is great so far. When does the paid tier kick in?',      'new',         NULL, now() - interval '5 days'),
    ('e5000000-0000-0000-0000-000000000010', v_website_id, 'William Adebayo',   'will@silverflag.co',      '+1-555-0110', 'Silverflag',        80,  'Director of IT',        'Security',        'Need SOC 2 + penetration test results to share with our security team.',              'new',         NULL, now() - interval '6 days'),
    ('e5000000-0000-0000-0000-000000000011', v_website_id, 'Ava Lindgren',      'ava@meridian.studio',     '+1-555-0111', 'Meridian Studio',   6,   'Designer',              'Demo',            'Booking demo for me + my partner. Wednesday or Thursday next week.',                  'new',         NULL, now() - interval '6 days'),
    ('e5000000-0000-0000-0000-000000000012', v_website_id, 'Benjamin Schmitt',  'ben@harborline.co',       '+1-555-0112', 'Harborline',        300, 'VP IT',                 'Enterprise',      'Procurement is asking for a contract draft.',                                         'new',         NULL, now() - interval '7 days'),
    ('e5000000-0000-0000-0000-000000000013', v_website_id, 'Isabella Rinaldi',  'isa@northbeam.org',       NULL,          'Northbeam',         NULL,NULL,                    'Self-serve',      'Stuck on the page builder onboarding. The connector picker is empty.',                'new',         NULL, now() - interval '8 days'),
    ('e5000000-0000-0000-0000-000000000014', v_website_id, 'Henry Chambers',    'henry@quintile.app',      '+1-555-0114', 'Quintile',          18,  'Engineering Lead',      'Integrations',    'Can the script connector talk to GraphQL APIs or only REST?',                         'new',         NULL, now() - interval '9 days'),
    ('e5000000-0000-0000-0000-000000000015', v_website_id, 'Amelia Park',       'amelia@brightroot.co',    '+1-555-0115', 'Brightroot',        40,  'Operations Manager',    'Demo',            'Booking demo for our ops team — 5 people.',                                           'new',         NULL, now() - interval '10 days'),

    -- In progress
    ('e5000000-0000-0000-0000-000000000016', v_website_id, 'Lucas Andersson',   'lucas@thornton.tech',     '+1-555-0116', 'Thornton',          90,  'Director of Engineering','Enterprise',      'Talking to sales rep already. This is a follow-up request for the security packet.',  'in_progress', NULL, now() - interval '11 days'),
    ('e5000000-0000-0000-0000-000000000017', v_website_id, 'Harper Yamamoto',   'harper@silken.io',        '+1-555-0117', 'Silken',            55,  'Product Manager',       'Demo',            'Demo went great last week — sending over a list of follow-up questions soon.',        'in_progress', NULL, now() - interval '12 days'),
    ('e5000000-0000-0000-0000-000000000018', v_website_id, 'Mason Caldwell',    'mason@vidalia.co',        '+1-555-0118', 'Vidalia',           14,  'Founder',               'Self-serve',      'Account works but the AI suggestions are odd. Walking through with support tomorrow.', 'in_progress', NULL, now() - interval '13 days'),
    ('e5000000-0000-0000-0000-000000000019', v_website_id, 'Evelyn Brookes',    'evelyn@vellan.co',        '+1-555-0119', 'Vellan',            120, 'Head of Analytics',     'Embedded',        'Trial extension granted; we are mid-evaluation.',                                     'in_progress', NULL, now() - interval '14 days'),
    ('e5000000-0000-0000-0000-000000000020', v_website_id, 'Logan Ferreira',    'logan@sentinel.app',      '+1-555-0120', 'Sentinel',          70,  'Director of Ops',       'Pricing',         'Asked for a custom quote; awaiting reply.',                                           'in_progress', NULL, now() - interval '16 days'),
    ('e5000000-0000-0000-0000-000000000021', v_website_id, 'Aria Johnson',      'aria@oakridge.co',        '+1-555-0121', 'Oakridge',          240, 'CFO',                   'Enterprise',      'Procurement review in progress.',                                                     'in_progress', NULL, now() - interval '17 days'),
    ('e5000000-0000-0000-0000-000000000022', v_website_id, 'Sebastian Park',    'seb@trentwise.com',       '+1-555-0122', 'Trentwise',         35,  'Engineering Lead',      'Integrations',    'POC scheduled for next week.',                                                        'in_progress', NULL, now() - interval '18 days'),

    -- Handled
    ('e5000000-0000-0000-0000-000000000023', v_website_id, 'Layla Costa',       'layla@aspenflow.com',     '+1-555-0123', 'Aspenflow',         50,  'CTO',                   'Demo',            'Demo done, follow-up sent.',                                                          'handled',     NULL, now() - interval '20 days'),
    ('e5000000-0000-0000-0000-000000000024', v_website_id, 'Nathan Brooks',     'nathan@indigo.tech',      '+1-555-0124', 'Indigo Tech',       18,  'Founder',               'Self-serve',      'Resolved in chat — they were missing a permission.',                                  'handled',     NULL, now() - interval '21 days'),
    ('e5000000-0000-0000-0000-000000000025', v_website_id, 'Riley Stewart',     'riley@northwood.org',     '+1-555-0125', 'Northwood',         85,  'IT Director',           'Security',        'Sent SOC 2 packet, no further questions.',                                            'handled',     NULL, now() - interval '23 days'),
    ('e5000000-0000-0000-0000-000000000026', v_website_id, 'Zoe Pemberton',     'zoe@nightingale.co',      '+1-555-0126', 'Nightingale',       11,  'Designer',              'Pricing',         'Self-serve tier was the right fit. Started a trial.',                                 'handled',     NULL, now() - interval '24 days'),
    ('e5000000-0000-0000-0000-000000000027', v_website_id, 'Theo Hartmann',     'theo@gravelhill.co',      '+1-555-0127', 'Gravelhill',        62,  'Head of Operations',    'Demo',            'Demo done, signed up for self-serve.',                                                'handled',     NULL, now() - interval '26 days'),
    ('e5000000-0000-0000-0000-000000000028', v_website_id, 'Eleanor Rasmussen', 'eleanor@blackwell.io',    '+1-555-0128', 'Blackwell',         100, 'VP Product',            'Integrations',    'Confirmed Snowflake support is on the way; happy to wait.',                           'handled',     NULL, now() - interval '28 days'),
    ('e5000000-0000-0000-0000-000000000029', v_website_id, 'Caleb Vasquez',     'caleb@trailmark.com',     '+1-555-0129', 'Trailmark',         28,  'Product Manager',       'Embedded',        'Sent embedded SDK docs.',                                                             'handled',     NULL, now() - interval '30 days'),
    ('e5000000-0000-0000-0000-000000000030', v_website_id, 'Anya Romanov',      'anya@quantis.co',         '+1-555-0130', 'Quantis',           45,  'CTO',                   'Pricing',         'Negotiated annual plan; closing this thread.',                                        'handled',     NULL, now() - interval '32 days'),
    ('e5000000-0000-0000-0000-000000000031', v_website_id, 'Jasper Lindholm',   'jasper@halestone.app',    '+1-555-0131', 'Halestone',         22,  'Founder',               'Self-serve',      'They had a billing question, answered.',                                              'handled',     NULL, now() - interval '34 days'),
    ('e5000000-0000-0000-0000-000000000032', v_website_id, 'Penelope Vance',    'penny@meritcrest.co',     '+1-555-0132', 'Meritcrest',        38,  'Designer',              'Demo',            'Demo recording sent.',                                                                'handled',     NULL, now() - interval '36 days'),
    ('e5000000-0000-0000-0000-000000000033', v_website_id, 'Felix Castellano',  'felix@lyrebird.studio',   '+1-555-0133', 'Lyrebird',          7,   'Founder',               'Self-serve',      'Onboarding resolved.',                                                                'handled',     NULL, now() - interval '40 days'),

    -- Spam
    ('e5000000-0000-0000-0000-000000000034', v_website_id, 'Bot1 ',             'bot1@spamfarm.example',   NULL,          'Discounted SEO',    NULL,NULL,                    'SEO',             'GUARANTEED FIRST PAGE GOOGLE RANKING — see link to my services',                      'spam',        'Generic SEO solicitation, irrelevant', now() - interval '15 days'),
    ('e5000000-0000-0000-0000-000000000035', v_website_id, 'CryptoGirl',        'noreply@coinhustle.win',  NULL,          'Coinhustle',        NULL,NULL,                    'Other',           'JOIN MY EXCLUSIVE TELEGRAM PUMP GROUP',                                               'spam',        'Crypto scam',                          now() - interval '19 days'),
    ('e5000000-0000-0000-0000-000000000036', v_website_id, 'mr.helpful',        'help@cheapwatches.io',    NULL,          NULL,                NULL,NULL,                    'Other',           'best watches lowest prices click profile',                                            'spam',        'Counterfeit goods spam',               now() - interval '22 days'),
    ('e5000000-0000-0000-0000-000000000037', v_website_id, 'Sales-AI Outreach', 'tools@growth.example',    NULL,          'GrowthTools',       NULL,NULL,                    'Other',           'Let me 10x your pipeline with our AI SDR tool. Are you the right person?',            'spam',        'Cold outbound AI SDR — opt out',       now() - interval '27 days'),
    ('e5000000-0000-0000-0000-000000000038', v_website_id, 'spamtronic',        'no@spamtronic.example',   NULL,          NULL,                NULL,NULL,                    'Other',           'asdklfjasdf',                                                                          'spam',        'Gibberish',                            now() - interval '33 days'),
    ('e5000000-0000-0000-0000-000000000039', v_website_id, 'BulkContact',       'fake@formfiller.example', NULL,          NULL,                NULL,NULL,                    'Other',           'TEST123 TEST123 TEST123 TEST123',                                                     'spam',        'Form-filler bot',                      now() - interval '37 days'),

    -- Closed
    ('e5000000-0000-0000-0000-000000000040', v_website_id, 'Reuben Asante',     'reuben@kindled.app',      '+1-555-0140', 'Kindled',           14,  'Founder',               'Self-serve',      'Closed - they decided to build internally.',                                          'closed',      NULL, now() - interval '42 days'),
    ('e5000000-0000-0000-0000-000000000041', v_website_id, 'Selina Vargas',     'selina@arborline.com',    '+1-555-0141', 'Arborline',         30,  'Head of Data',          'Demo',            'Closed - went with another vendor.',                                                  'closed',      NULL, now() - interval '44 days'),
    ('e5000000-0000-0000-0000-000000000042', v_website_id, 'Otto Nilsson',      'otto@beacon.studio',      '+1-555-0142', 'Beacon Studio',     6,   'Designer',              'Self-serve',      'Closed - not ready yet, will revisit next quarter.',                                  'closed',      NULL, now() - interval '47 days'),
    ('e5000000-0000-0000-0000-000000000043', v_website_id, 'Ines Marchetti',    'ines@plumbline.co',       '+1-555-0143', 'Plumbline',         48,  'Product Manager',       'Pricing',         'Closed - budget pulled.',                                                             'closed',      NULL, now() - interval '50 days'),

    -- Reviewed (older, awaiting approval-to-contact flow)
    ('e5000000-0000-0000-0000-000000000044', v_website_id, 'Tomás Avilés',      'tomas@cordillera.tech',   '+1-555-0144', 'Cordillera',        130, 'VP Engineering',        'Enterprise',      'Reviewed by ops, queued for sales follow-up.',                                        'reviewed',    NULL, now() - interval '52 days'),
    ('e5000000-0000-0000-0000-000000000045', v_website_id, 'Saoirse Doyle',     'saoirse@grayson.io',      '+1-555-0145', 'Grayson',           90,  'Director of Ops',       'Demo',            'Reviewed, demo scheduling out.',                                                      'reviewed',    NULL, now() - interval '54 days'),
    ('e5000000-0000-0000-0000-000000000046', v_website_id, 'Kofi Mensah',       'kofi@haven.app',          '+1-555-0146', 'Haven',             25,  'CTO',                   'Integrations',    'Reviewed and pending technical assignment.',                                          'reviewed',    NULL, now() - interval '55 days'),
    ('e5000000-0000-0000-0000-000000000047', v_website_id, 'Maeve Carlisle',    'maeve@northstack.com',    '+1-555-0147', 'Northstack',        14,  'Founder',               'Self-serve',      'Reviewed, no action needed.',                                                         'reviewed',    NULL, now() - interval '57 days'),

    -- A few older "new" rows to make the chart histogram interesting
    ('e5000000-0000-0000-0000-000000000048', v_website_id, 'Devin Pourier',     'devin@stoneflow.com',     '+1-555-0148', 'Stoneflow',         60,  'Engineering Lead',      'Demo',            'Older new inquiry that has not been triaged yet.',                                    'new',         NULL, now() - interval '38 days'),
    ('e5000000-0000-0000-0000-000000000049', v_website_id, 'Niamh Brennan',     'niamh@finchhill.io',      '+1-555-0149', 'Finchhill',         42,  'Director of Ops',       'Pricing',         'Older new inquiry, missed by triage.',                                                'new',         NULL, now() - interval '46 days'),
    ('e5000000-0000-0000-0000-000000000050', v_website_id, 'Tomoko Sato',       'tomoko@willowveil.com',   '+1-555-0150', 'Willowveil',        78,  'Head of Data',          'Embedded',        'Sat in the queue too long; should be re-triaged.',                                    'new',         NULL, now() - interval '58 days');

END $$;

COMMIT;

-- Summary:
--   1 website  (demo.envisiondata.com)
--   12 module_cj_core.contacts (commenters, tagged source='demo_website_seed')
--   12 contacts_web sidecar rows
--   12 posts (8 published, 1 scheduled-ish, 3 draft)
--   6 categories, 10 tags, 13 post_categories, 21 post_tags
--   51 comments — one 5-level-deep flagship thread on post 1
--                  (root → reply → reply-to-reply → reply-to-reply-to-reply → reply-to-...)
--                  one 2-level thread on post 2, a flat list on post 3,
--                  lighter coverage on posts 4-8, none on posts 9-12
--                  Statuses: approved, pending, spam, rejected
--   50 inquiries spread across 60 days, statuses: new (18), in_progress (7),
--                  handled (11), spam (6), closed (4), reviewed (4)
