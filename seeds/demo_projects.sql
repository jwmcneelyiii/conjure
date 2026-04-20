--
-- Demo seed data for module_cj_projects
-- Run once against your demo database, then snapshot.
--
-- psql -h <host> -U conjure_admin -d conjure_demo1 -f seeds/demo_projects.sql
--

BEGIN;

-- Clean slate (idempotent — safe to re-run)
TRUNCATE module_cj_projects.comments CASCADE;
TRUNCATE module_cj_projects.items CASCADE;
TRUNCATE module_cj_projects.project_statuses CASCADE;
TRUNCATE module_cj_projects.projects CASCADE;
TRUNCATE module_cj_projects.contacts CASCADE;

-- ── Contacts (demo team) ─────────────────────────────────────────────────

INSERT INTO module_cj_projects.contacts (id, name, email) VALUES
  ('a0000000-0000-0000-0000-000000000001', 'Sarah Chen',    'sarah@example.com'),
  ('a0000000-0000-0000-0000-000000000002', 'Marcus Webb',   'marcus@example.com'),
  ('a0000000-0000-0000-0000-000000000003', 'Priya Patel',   'priya@example.com'),
  ('a0000000-0000-0000-0000-000000000004', 'Jake Morrison',  'jake@example.com'),
  ('a0000000-0000-0000-0000-000000000005', 'Lisa Nguyen',   'lisa@example.com');


-- ═══════════════════════════════════════════════════════════════════════════
-- PROJECT 1: Website Redesign
-- ═══════════════════════════════════════════════════════════════════════════

INSERT INTO module_cj_projects.projects (id, name, description, "order") VALUES
  ('b0000000-0000-0000-0000-000000000001',
   'Website Redesign',
   'Complete overhaul of the company website — new branding, mobile-first, accessibility audit.',
   1);

INSERT INTO module_cj_projects.project_statuses (id, project_id, name, sort_order, color, is_terminal) VALUES
  ('c0000001-0000-0000-0000-000000000001', 'b0000000-0000-0000-0000-000000000001', 'Backlog',     0, '#94a3b8', false),
  ('c0000001-0000-0000-0000-000000000002', 'b0000000-0000-0000-0000-000000000001', 'In Progress', 1, '#3b82f6', false),
  ('c0000001-0000-0000-0000-000000000003', 'b0000000-0000-0000-0000-000000000001', 'Review',      2, '#f59e0b', false),
  ('c0000001-0000-0000-0000-000000000004', 'b0000000-0000-0000-0000-000000000001', 'Done',        3, '#22c55e', true);

-- Backlog items
INSERT INTO module_cj_projects.items (id, project_id, status_id, assignee_id, title, description, sort_order) VALUES
  ('d0000001-0000-0000-0000-000000000001', 'b0000000-0000-0000-0000-000000000001', 'c0000001-0000-0000-0000-000000000001', NULL,
   'SEO audit on new page structure', 'Run Lighthouse and Screaming Frog before launch.', 0),
  ('d0000001-0000-0000-0000-000000000002', 'b0000000-0000-0000-0000-000000000001', 'c0000001-0000-0000-0000-000000000001', NULL,
   'Write copy for About page', 'Marketing team to provide first draft.', 1),
  ('d0000001-0000-0000-0000-000000000003', 'b0000000-0000-0000-0000-000000000001', 'c0000001-0000-0000-0000-000000000001', 'a0000000-0000-0000-0000-000000000004',
   'Implement dark mode toggle', 'Should persist preference in localStorage.', 2);

-- In Progress items
INSERT INTO module_cj_projects.items (id, project_id, status_id, assignee_id, title, description, sort_order) VALUES
  ('d0000001-0000-0000-0000-000000000004', 'b0000000-0000-0000-0000-000000000001', 'c0000001-0000-0000-0000-000000000002', 'a0000000-0000-0000-0000-000000000001',
   'Build responsive nav component', 'Hamburger on mobile, full nav on desktop. Use existing brand colors.', 0),
  ('d0000001-0000-0000-0000-000000000005', 'b0000000-0000-0000-0000-000000000001', 'c0000001-0000-0000-0000-000000000002', 'a0000000-0000-0000-0000-000000000003',
   'Migrate blog posts to new CMS', 'Export from WordPress, import into new schema. ~340 posts.', 1),
  ('d0000001-0000-0000-0000-000000000006', 'b0000000-0000-0000-0000-000000000001', 'c0000001-0000-0000-0000-000000000002', 'a0000000-0000-0000-0000-000000000002',
   'Design contact form with validation', 'Include honeypot spam protection, not CAPTCHA.', 2);

-- Review items
INSERT INTO module_cj_projects.items (id, project_id, status_id, assignee_id, title, description, sort_order) VALUES
  ('d0000001-0000-0000-0000-000000000007', 'b0000000-0000-0000-0000-000000000001', 'c0000001-0000-0000-0000-000000000003', 'a0000000-0000-0000-0000-000000000005',
   'Hero section animations', 'Subtle fade-in on scroll. Check performance on low-end devices.', 0),
  ('d0000001-0000-0000-0000-000000000008', 'b0000000-0000-0000-0000-000000000001', 'c0000001-0000-0000-0000-000000000003', 'a0000000-0000-0000-0000-000000000001',
   'Footer with sitemap links', 'Matches new IA. Needs legal review for privacy link placement.', 1);

-- Done items
INSERT INTO module_cj_projects.items (id, project_id, status_id, assignee_id, title, description, sort_order) VALUES
  ('d0000001-0000-0000-0000-000000000009', 'b0000000-0000-0000-0000-000000000001', 'c0000001-0000-0000-0000-000000000004', 'a0000000-0000-0000-0000-000000000003',
   'Set up new hosting environment', 'AWS us-east-1, CloudFront CDN, S3 for assets.', 0),
  ('d0000001-0000-0000-0000-000000000010', 'b0000000-0000-0000-0000-000000000001', 'c0000001-0000-0000-0000-000000000004', 'a0000000-0000-0000-0000-000000000001',
   'Brand style guide finalized', 'Colors, typography, spacing — all signed off.', 1),
  ('d0000001-0000-0000-0000-000000000011', 'b0000000-0000-0000-0000-000000000001', 'c0000001-0000-0000-0000-000000000004', 'a0000000-0000-0000-0000-000000000002',
   'Wireframes for all pages', 'Approved by stakeholders. Figma link shared.', 2),
  ('d0000001-0000-0000-0000-000000000012', 'b0000000-0000-0000-0000-000000000001', 'c0000001-0000-0000-0000-000000000004', 'a0000000-0000-0000-0000-000000000004',
   'Choose font pairing', 'Inter for body, Playfair Display for headings.', 3);

-- Sub-task example
INSERT INTO module_cj_projects.items (id, project_id, status_id, assignee_id, parent_item_id, title, sort_order) VALUES
  ('d0000001-0000-0000-0000-000000000013', 'b0000000-0000-0000-0000-000000000001', 'c0000001-0000-0000-0000-000000000002', 'a0000000-0000-0000-0000-000000000001',
   'd0000001-0000-0000-0000-000000000004', 'Add aria labels to nav links', 0),
  ('d0000001-0000-0000-0000-000000000014', 'b0000000-0000-0000-0000-000000000001', 'c0000001-0000-0000-0000-000000000004', 'a0000000-0000-0000-0000-000000000001',
   'd0000001-0000-0000-0000-000000000004', 'Test nav on Safari and Firefox', 1);


-- ═══════════════════════════════════════════════════════════════════════════
-- PROJECT 2: Q3 Product Launch
-- ═══════════════════════════════════════════════════════════════════════════

INSERT INTO module_cj_projects.projects (id, name, description, "order") VALUES
  ('b0000000-0000-0000-0000-000000000002',
   'Q3 Product Launch',
   'Coordinating the launch of the new analytics dashboard — marketing, engineering, and support.',
   2);

INSERT INTO module_cj_projects.project_statuses (id, project_id, name, sort_order, color, is_terminal) VALUES
  ('c0000002-0000-0000-0000-000000000001', 'b0000000-0000-0000-0000-000000000002', 'Planning',     0, '#a78bfa', false),
  ('c0000002-0000-0000-0000-000000000002', 'b0000000-0000-0000-0000-000000000002', 'Building',     1, '#3b82f6', false),
  ('c0000002-0000-0000-0000-000000000003', 'b0000000-0000-0000-0000-000000000002', 'Testing',      2, '#f59e0b', false),
  ('c0000002-0000-0000-0000-000000000004', 'b0000000-0000-0000-0000-000000000002', 'Ready',        3, '#22c55e', false),
  ('c0000002-0000-0000-0000-000000000005', 'b0000000-0000-0000-0000-000000000002', 'Launched',     4, '#10b981', true);

INSERT INTO module_cj_projects.items (id, project_id, status_id, assignee_id, title, description, sort_order) VALUES
  -- Planning
  ('d0000002-0000-0000-0000-000000000001', 'b0000000-0000-0000-0000-000000000002', 'c0000002-0000-0000-0000-000000000001', 'a0000000-0000-0000-0000-000000000005',
   'Competitive analysis document', 'Compare our analytics to Mixpanel, Amplitude, PostHog.', 0),
  ('d0000002-0000-0000-0000-000000000002', 'b0000000-0000-0000-0000-000000000002', 'c0000002-0000-0000-0000-000000000001', NULL,
   'Define pricing tiers', 'Free, Pro, Enterprise. Need input from finance.', 1),

  -- Building
  ('d0000002-0000-0000-0000-000000000003', 'b0000000-0000-0000-0000-000000000002', 'c0000002-0000-0000-0000-000000000002', 'a0000000-0000-0000-0000-000000000002',
   'Dashboard chart components', 'Line, bar, pie, funnel. Use Recharts library.', 0),
  ('d0000002-0000-0000-0000-000000000004', 'b0000000-0000-0000-0000-000000000002', 'c0000002-0000-0000-0000-000000000002', 'a0000000-0000-0000-0000-000000000004',
   'Data export (CSV + PDF)', 'Include date range filters. PDF needs company branding.', 1),
  ('d0000002-0000-0000-0000-000000000005', 'b0000000-0000-0000-0000-000000000002', 'c0000002-0000-0000-0000-000000000002', 'a0000000-0000-0000-0000-000000000003',
   'Real-time event pipeline', 'Kinesis → Lambda → DynamoDB → WebSocket push.', 2),

  -- Testing
  ('d0000002-0000-0000-0000-000000000006', 'b0000000-0000-0000-0000-000000000002', 'c0000002-0000-0000-0000-000000000003', 'a0000000-0000-0000-0000-000000000001',
   'Load test with 10k concurrent users', 'Use k6. Target: p95 under 200ms.', 0),
  ('d0000002-0000-0000-0000-000000000007', 'b0000000-0000-0000-0000-000000000002', 'c0000002-0000-0000-0000-000000000003', 'a0000000-0000-0000-0000-000000000005',
   'Beta user feedback round', '20 customers in closed beta. Survey + interview.', 1),

  -- Ready
  ('d0000002-0000-0000-0000-000000000008', 'b0000000-0000-0000-0000-000000000002', 'c0000002-0000-0000-0000-000000000004', 'a0000000-0000-0000-0000-000000000005',
   'Launch blog post drafted', 'Technical deep-dive + customer quotes.', 0),

  -- Launched
  ('d0000002-0000-0000-0000-000000000009', 'b0000000-0000-0000-0000-000000000002', 'c0000002-0000-0000-0000-000000000005', 'a0000000-0000-0000-0000-000000000003',
   'API documentation published', 'OpenAPI spec, code samples in 4 languages.', 0),
  ('d0000002-0000-0000-0000-000000000010', 'b0000000-0000-0000-0000-000000000002', 'c0000002-0000-0000-0000-000000000005', 'a0000000-0000-0000-0000-000000000002',
   'Onboarding wizard built', 'Step-by-step setup: connect data source → first dashboard → invite team.', 1);


-- ═══════════════════════════════════════════════════════════════════════════
-- PROJECT 3: Office Move
-- ═══════════════════════════════════════════════════════════════════════════

INSERT INTO module_cj_projects.projects (id, name, description, "order") VALUES
  ('b0000000-0000-0000-0000-000000000003',
   'Office Move — Downtown',
   'Relocating from the suburbs to the new downtown space. Target move-in: August 15.',
   3);

INSERT INTO module_cj_projects.project_statuses (id, project_id, name, sort_order, color, is_terminal) VALUES
  ('c0000003-0000-0000-0000-000000000001', 'b0000000-0000-0000-0000-000000000003', 'To Do',        0, '#94a3b8', false),
  ('c0000003-0000-0000-0000-000000000002', 'b0000000-0000-0000-0000-000000000003', 'In Progress',  1, '#3b82f6', false),
  ('c0000003-0000-0000-0000-000000000003', 'b0000000-0000-0000-0000-000000000003', 'Blocked',      2, '#ef4444', false),
  ('c0000003-0000-0000-0000-000000000004', 'b0000000-0000-0000-0000-000000000003', 'Complete',     3, '#22c55e', true);

INSERT INTO module_cj_projects.items (id, project_id, status_id, assignee_id, title, description, sort_order) VALUES
  -- To Do
  ('d0000003-0000-0000-0000-000000000001', 'b0000000-0000-0000-0000-000000000003', 'c0000003-0000-0000-0000-000000000001', NULL,
   'Order standing desks', 'Budget approved for 30 sit-stand desks. Get at least 3 quotes.', 0),
  ('d0000003-0000-0000-0000-000000000002', 'b0000000-0000-0000-0000-000000000003', 'c0000003-0000-0000-0000-000000000001', 'a0000000-0000-0000-0000-000000000005',
   'Update company address everywhere', 'Google Business, website, contracts, bank, insurance.', 1),
  ('d0000003-0000-0000-0000-000000000003', 'b0000000-0000-0000-0000-000000000003', 'c0000003-0000-0000-0000-000000000001', NULL,
   'Plan team lunch for first day', 'Catering for 45 people. Check dietary restrictions.', 2),

  -- In Progress
  ('d0000003-0000-0000-0000-000000000004', 'b0000000-0000-0000-0000-000000000003', 'c0000003-0000-0000-0000-000000000002', 'a0000000-0000-0000-0000-000000000004',
   'Network infrastructure setup', 'Run Cat6 to all desks, configure switches, set up WiFi 6 APs.', 0),
  ('d0000003-0000-0000-0000-000000000005', 'b0000000-0000-0000-0000-000000000003', 'c0000003-0000-0000-0000-000000000002', 'a0000000-0000-0000-0000-000000000001',
   'Floor plan and seating chart', 'Engineering near the server room, sales near the front.', 1),

  -- Blocked
  ('d0000003-0000-0000-0000-000000000006', 'b0000000-0000-0000-0000-000000000003', 'c0000003-0000-0000-0000-000000000003', 'a0000000-0000-0000-0000-000000000002',
   'Lease signing', 'Legal reviewing indemnity clause. Waiting on landlord''s attorney.', 0),
  ('d0000003-0000-0000-0000-000000000007', 'b0000000-0000-0000-0000-000000000003', 'c0000003-0000-0000-0000-000000000003', 'a0000000-0000-0000-0000-000000000004',
   'Server room cooling', 'HVAC vendor says 6-week lead time on the unit we need.', 1),

  -- Complete
  ('d0000003-0000-0000-0000-000000000008', 'b0000000-0000-0000-0000-000000000003', 'c0000003-0000-0000-0000-000000000004', 'a0000000-0000-0000-0000-000000000002',
   'Tour and select the space', 'Visited 5 locations. Downtown spot unanimous winner.', 0),
  ('d0000003-0000-0000-0000-000000000009', 'b0000000-0000-0000-0000-000000000003', 'c0000003-0000-0000-0000-000000000004', 'a0000000-0000-0000-0000-000000000005',
   'Budget approval from board', 'Approved at $18k/month, 3-year lease.', 1),
  ('d0000003-0000-0000-0000-000000000010', 'b0000000-0000-0000-0000-000000000003', 'c0000003-0000-0000-0000-000000000004', 'a0000000-0000-0000-0000-000000000003',
   'Hire moving company', 'Booked for Aug 12-13 weekend. Insurance confirmed.', 2);


-- ═══════════════════════════════════════════════════════════════════════════
-- PROJECT 4: Customer Onboarding Playbook (smaller, mostly done)
-- ═══════════════════════════════════════════════════════════════════════════

INSERT INTO module_cj_projects.projects (id, name, description, "order") VALUES
  ('b0000000-0000-0000-0000-000000000004',
   'Customer Onboarding Playbook',
   'Standardize the first 30 days for new customers — templates, automation, success metrics.',
   4);

INSERT INTO module_cj_projects.project_statuses (id, project_id, name, sort_order, color, is_terminal) VALUES
  ('c0000004-0000-0000-0000-000000000001', 'b0000000-0000-0000-0000-000000000004', 'To Do',    0, '#94a3b8', false),
  ('c0000004-0000-0000-0000-000000000002', 'b0000000-0000-0000-0000-000000000004', 'Doing',    1, '#3b82f6', false),
  ('c0000004-0000-0000-0000-000000000003', 'b0000000-0000-0000-0000-000000000004', 'Done',     2, '#22c55e', true);

INSERT INTO module_cj_projects.items (id, project_id, status_id, assignee_id, title, description, sort_order) VALUES
  -- To Do
  ('d0000004-0000-0000-0000-000000000001', 'b0000000-0000-0000-0000-000000000004', 'c0000004-0000-0000-0000-000000000001', 'a0000000-0000-0000-0000-000000000003',
   'Automated health-check email at day 14', 'Trigger if customer hasn''t logged in for 5+ days.', 0),

  -- Doing
  ('d0000004-0000-0000-0000-000000000002', 'b0000000-0000-0000-0000-000000000004', 'c0000004-0000-0000-0000-000000000002', 'a0000000-0000-0000-0000-000000000005',
   'Record walkthrough videos', '5 short videos: setup, first dashboard, inviting team, integrations, billing.', 0),

  -- Done
  ('d0000004-0000-0000-0000-000000000003', 'b0000000-0000-0000-0000-000000000004', 'c0000004-0000-0000-0000-000000000003', 'a0000000-0000-0000-0000-000000000005',
   'Welcome email sequence (5 emails)', 'Drip over 14 days. Approved by marketing.', 0),
  ('d0000004-0000-0000-0000-000000000004', 'b0000000-0000-0000-0000-000000000004', 'c0000004-0000-0000-0000-000000000003', 'a0000000-0000-0000-0000-000000000001',
   'Kickoff call template', 'Agenda, slide deck, checklist. Stored in shared drive.', 1),
  ('d0000004-0000-0000-0000-000000000005', 'b0000000-0000-0000-0000-000000000004', 'c0000004-0000-0000-0000-000000000003', 'a0000000-0000-0000-0000-000000000002',
   'Success metrics defined', 'Day 1: login. Day 7: first dashboard. Day 30: 3+ active users.', 2),
  ('d0000004-0000-0000-0000-000000000006', 'b0000000-0000-0000-0000-000000000004', 'c0000004-0000-0000-0000-000000000003', 'a0000000-0000-0000-0000-000000000003',
   'Internal handoff checklist (sales → CS)', 'Salesforce automation triggers Slack notification + Asana task.', 3);


-- ═══════════════════════════════════════════════════════════════════════════
-- Comments (sprinkle across projects to show collaboration)
-- ═══════════════════════════════════════════════════════════════════════════

INSERT INTO module_cj_projects.comments (item_id, author_id, body, created_at) VALUES
  -- On "Build responsive nav component"
  ('d0000001-0000-0000-0000-000000000004', 'a0000000-0000-0000-0000-000000000001',
   'Started with a mobile-first approach. Hamburger menu animates to X on open.',
   now() - interval '3 days'),
  ('d0000001-0000-0000-0000-000000000004', 'a0000000-0000-0000-0000-000000000003',
   'Looks great! Can we add a subtle backdrop blur when the mobile menu is open?',
   now() - interval '2 days'),
  ('d0000001-0000-0000-0000-000000000004', 'a0000000-0000-0000-0000-000000000001',
   'Done — backdrop-filter: blur(8px). Check the preview link.',
   now() - interval '1 day'),

  -- On "Migrate blog posts to new CMS"
  ('d0000001-0000-0000-0000-000000000005', 'a0000000-0000-0000-0000-000000000003',
   'Export complete — 342 posts. 12 have broken image links that need manual fixing.',
   now() - interval '5 days'),
  ('d0000001-0000-0000-0000-000000000005', 'a0000000-0000-0000-0000-000000000004',
   'I can write a script to find and relink those images. Want me to take that?',
   now() - interval '4 days'),

  -- On "Real-time event pipeline"
  ('d0000002-0000-0000-0000-000000000005', 'a0000000-0000-0000-0000-000000000003',
   'Kinesis shard count set to 4 for now. We can scale up before launch if needed.',
   now() - interval '6 days'),
  ('d0000002-0000-0000-0000-000000000005', 'a0000000-0000-0000-0000-000000000002',
   'Make sure the Lambda has a DLQ configured — we lost events in staging last week.',
   now() - interval '5 days'),

  -- On "Lease signing" (blocked)
  ('d0000003-0000-0000-0000-000000000006', 'a0000000-0000-0000-0000-000000000002',
   'Landlord''s attorney is on vacation until Monday. Expecting redline by Wednesday.',
   now() - interval '2 days'),
  ('d0000003-0000-0000-0000-000000000006', 'a0000000-0000-0000-0000-000000000005',
   'Can we get our attorney to prep the final signature package in the meantime so we''re ready to go?',
   now() - interval '1 day'),

  -- On "Load test with 10k concurrent users"
  ('d0000002-0000-0000-0000-000000000006', 'a0000000-0000-0000-0000-000000000001',
   'First run: p95 at 340ms. Bottleneck is the aggregation query. Adding an index.',
   now() - interval '1 day'),

  -- On "Record walkthrough videos"
  ('d0000004-0000-0000-0000-000000000002', 'a0000000-0000-0000-0000-000000000005',
   'Videos 1-3 are recorded and edited. Working on integrations video next.',
   now() - interval '2 days');

COMMIT;

-- Summary:
--   4 projects, 17 statuses, 40 items (including 2 sub-tasks), 11 comments
--   Distribution: backlog, active, blocked, review, and done items across all projects
--   5 team members with realistic assignments
