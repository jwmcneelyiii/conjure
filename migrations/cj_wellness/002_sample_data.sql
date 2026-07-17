--
-- Module cj_wellness — SAMPLE DATA (WWU pilot / demo)
--
-- ⚠ WWU-PILOT ONLY. Module migrations auto-apply to every tenant that
--   installs the module — DELETE (or renumber out of) this file before
--   bundling cj_wellness for any other tenant.
--
-- DEMO STAFF: if they do not already exist, this seed creates three roles
-- (Care Team / Residence Director / Resident Advisor — can_build = false)
-- and five demo staff users, all with password  Bellingham!2026 :
--   dtorres    Dana Torres     · Care Team
--   mwebb      Marcus Webb     · Residence Director
--   ralvarez   Riley Alvarez   · RA, Nash Hall
--   jokafor    Jess Okafor     · RA, Edens Hall
--   swhitfield Sam Whitfield   · RA, Mathes Hall
-- (The RA↔residence user field does not exist yet; assign those halls to
-- them when it does.)
--
-- Staff references (reporter_id, requested_by, recipients, actors) are then
-- resolved from public.users AT APPLY TIME by role-name match (care/…,
-- director/…, RA/resident/advisor), so the seed also works unchanged if you
-- later swap in real staff accounts and delete the demo ones. The resolved
-- mapping is RAISE NOTICEd so you can see who got which part.
--
-- Halls used: Nash Hall, Mathes Hall, Edens Hall.
--
-- All timestamps are relative to now() so the worklist looks live whenever
-- it is applied. Idempotent: skips itself if the marker student exists.
-- Ethics-hold tables (domain_mappings / import_batches / import_rows) are
-- intentionally left EMPTY.
--
-- Fixed-UUID scheme (for eyeballing in queries):
--   students     aaaa0000-…-01..12       flags        cccc0000-…-01..05
--   observations bbbb0000-…-01..22       check-ins    dddd0000-…-01..02
--   escalation   eeee0000-…-01           (junctions/notifications/audit use
--                                          gen_random_uuid; whole block gated)
--

SET search_path TO module_cj_wellness, public;

DO $seed$
DECLARE
    -- staff personas (platform users.id)
    cs uuid;  cs_name text;      -- care/support staff — flags worklist owner
    rd uuid;  rd_name text;      -- residence director
    ra1 uuid; ra1_name text;
    ra2 uuid; ra2_name text;
    ra3 uuid; ra3_name text;
    pool_ids uuid[]; pool_names text[];

    -- domain ids (seeded in 001 with random uuids, so look them up)
    d_wellbeing uuid; d_physical uuid; d_needs uuid;
    d_social uuid;    d_academic uuid;

    -- flag rule ids
    r_same uuid; r_multi_domain uuid; r_multi_reporter uuid;
BEGIN
    -- ── gate: already seeded? ────────────────────────────────────────────
    IF EXISTS (SELECT 1 FROM students
               WHERE id = 'aaaa0000-0000-4000-8000-000000000001') THEN
        RAISE NOTICE 'cj_wellness sample data already present — skipping.';
        RETURN;
    END IF;

    -- ── demo staff roles + users (skipped for any username that exists) ──
    -- created_at offsets force RA pool order: ra1=Nash, ra2=Edens, ra3=Mathes
    INSERT INTO public.roles (name, description, can_build)
    SELECT v.name, v.descr, false
    FROM (VALUES
        ('Care Team',          'Wellbeing care/support staff (CS) — flags worklist, check-ins, escalations'),
        ('Residence Director', 'Residence director (RD)'),
        ('Resident Advisor',   'Resident advisor (RA)')
    ) AS v(name, descr)
    WHERE NOT EXISTS (SELECT 1 FROM public.roles r WHERE r.name = v.name);

    INSERT INTO public.users (username, password, email, created_at, password_changed_at)
    SELECT v.username, v.password, v.email, now() - v.ago, now()
    FROM (VALUES
        ('dtorres',    '$2b$12$xmtZ7nRNiukWx/RaI1swIeOuWtSc8n4y9Yu67TdXbivrEIyUUWyve', 'dana.torres@wwu.edu',    interval '5 minutes'),
        ('mwebb',      '$2b$12$9xWOs7zmwhak9OeZJ19m0eNs7j83eRFPjlNlZjqS8JkbdxvFCmBEK', 'marcus.webb@wwu.edu',    interval '4 minutes'),
        ('ralvarez',   '$2b$12$oJHz3tKPdWGzHWUx2lfon.tk9UyB6bGZPWNbtmpkOIf6wY2hvbp4i', 'riley.alvarez@wwu.edu',  interval '3 minutes'),
        ('jokafor',    '$2b$12$d.fxyF3EZA..7OSY/ekHnegZ2ANJw19c/pmdZ4daYgosrkPAjMS4a', 'jess.okafor@wwu.edu',    interval '2 minutes'),
        ('swhitfield', '$2b$12$huXh.TB9fq1jlTRZoYSHyOV5vBYQa.Tok0r20vdTUEORXFkS.2ag.', 'sam.whitfield@wwu.edu',  interval '1 minute')
    ) AS v(username, password, email, ago)
    WHERE NOT EXISTS (SELECT 1 FROM public.users u WHERE u.username = v.username);

    INSERT INTO public.user_roles (user_id, role_id)
    SELECT u.id, r.id
    FROM (VALUES
        ('dtorres',    'Care Team'),
        ('mwebb',      'Residence Director'),
        ('ralvarez',   'Resident Advisor'),
        ('jokafor',    'Resident Advisor'),
        ('swhitfield', 'Resident Advisor')
    ) AS v(username, role_name)
    JOIN public.users u ON u.username = v.username
    JOIN public.roles r ON r.name = v.role_name
    WHERE NOT EXISTS (SELECT 1 FROM public.user_roles ur
                      WHERE ur.user_id = u.id AND ur.role_id = r.id);

    -- ── resolve staff personas from live users ──────────────────────────
    SELECT u.id, u.username INTO cs, cs_name
    FROM public.users u
    JOIN public.user_roles ur ON ur.user_id = u.id
    JOIN public.roles r ON r.id = ur.role_id
    WHERE u.deactivated_at IS NULL
      AND r.name ~* 'care|case|support|counsel|wellbeing|dean'
    ORDER BY u.created_at LIMIT 1;
    IF cs IS NULL THEN
        SELECT id, username INTO cs, cs_name FROM public.users
        WHERE deactivated_at IS NULL ORDER BY created_at LIMIT 1;
    END IF;
    IF cs IS NULL THEN
        RAISE EXCEPTION 'cj_wellness sample data: no active users in public.users — create the WWU users first';
    END IF;

    SELECT u.id, u.username INTO rd, rd_name
    FROM public.users u
    JOIN public.user_roles ur ON ur.user_id = u.id
    JOIN public.roles r ON r.id = ur.role_id
    WHERE u.deactivated_at IS NULL AND u.id <> cs
      AND r.name ~* 'director|\mrd\M'
    ORDER BY u.created_at LIMIT 1;
    IF rd IS NULL THEN
        SELECT id, username INTO rd, rd_name FROM public.users
        WHERE deactivated_at IS NULL AND id <> cs
        ORDER BY created_at LIMIT 1;
    END IF;
    IF rd IS NULL THEN rd := cs; rd_name := cs_name; END IF;

    -- RA pool: role-matched users first, then everyone else
    SELECT array_agg(x.id ORDER BY x.is_ra DESC, x.created_at),
           array_agg(x.username ORDER BY x.is_ra DESC, x.created_at)
      INTO pool_ids, pool_names
    FROM (
        SELECT u.id, u.username, u.created_at,
               coalesce(bool_or(r.name ~* '\mra\M|resident|advisor'), false) AS is_ra
        FROM public.users u
        LEFT JOIN public.user_roles ur ON ur.user_id = u.id
        LEFT JOIN public.roles r ON r.id = ur.role_id
        WHERE u.deactivated_at IS NULL AND u.id <> cs AND u.id <> rd
        GROUP BY u.id, u.username, u.created_at
    ) x;
    ra1 := coalesce(pool_ids[1], rd);  ra1_name := coalesce(pool_names[1], rd_name);
    ra2 := coalesce(pool_ids[2], ra1); ra2_name := coalesce(pool_names[2], ra1_name);
    ra3 := coalesce(pool_ids[3], ra2); ra3_name := coalesce(pool_names[3], ra2_name);

    RAISE NOTICE 'cj_wellness sample data personas — CS: % · RD: % · RAs: %, %, %',
        cs_name, rd_name, ra1_name, ra2_name, ra3_name;

    -- ── lookups ──────────────────────────────────────────────────────────
    SELECT id INTO d_wellbeing FROM domains WHERE domain_number = 1;
    SELECT id INTO d_physical  FROM domains WHERE domain_number = 2;
    SELECT id INTO d_needs     FROM domains WHERE domain_number = 3;
    SELECT id INTO d_social    FROM domains WHERE domain_number = 4;
    SELECT id INTO d_academic  FROM domains WHERE domain_number = 5;
    IF d_wellbeing IS NULL THEN
        RAISE EXCEPTION 'cj_wellness sample data: domains not seeded — apply 001_initialize.sql first';
    END IF;

    SELECT id INTO r_same           FROM flag_rules WHERE rule_type = 'same_domain_repeat' AND sensitivity_profile = 'default' LIMIT 1;
    SELECT id INTO r_multi_domain   FROM flag_rules WHERE rule_type = 'multi_domain'       AND sensitivity_profile = 'default' LIMIT 1;
    SELECT id INTO r_multi_reporter FROM flag_rules WHERE rule_type = 'multi_reporter'     AND sensitivity_profile = 'default' LIMIT 1;

    -- ── students ─────────────────────────────────────────────────────────
    INSERT INTO students (id, student_id_number, full_name, first_name, last_name,
                          preferred_name, pronouns, email, class_standing,
                          enrollment_status, hall, room) VALUES
    ('aaaa0000-0000-4000-8000-000000000001', 'W0184203', 'Jordan Rivera',  'Jordan',  'Rivera',  NULL,    'they/them', 'riveraj7@wwu.edu',  'sophomore',  'active',    'Nash Hall',   '214'),
    ('aaaa0000-0000-4000-8000-000000000002', 'W0179552', 'Maya Chen',      'Maya',    'Chen',    NULL,    'she/her',   'chenm22@wwu.edu',   'first-year', 'active',    'Nash Hall',   '118'),
    ('aaaa0000-0000-4000-8000-000000000003', 'W0171830', 'Devon Park',     'Devon',   'Park',    NULL,    'he/him',    'parkd4@wwu.edu',    'junior',     'active',    'Mathes Hall', '305'),
    ('aaaa0000-0000-4000-8000-000000000004', 'W0188417', 'Sofia Ramos',    'Sofia',   'Ramos',   NULL,    'she/her',   'ramoss9@wwu.edu',   'first-year', 'active',    'Nash Hall',   '122'),
    ('aaaa0000-0000-4000-8000-000000000005', 'W0175966', 'Ethan Wilkes',   'Ethan',   'Wilkes',  NULL,    'he/him',    'wilkese2@wwu.edu',  'senior',     'active',    'Edens Hall',  '410'),
    ('aaaa0000-0000-4000-8000-000000000006', 'W0182734', 'Priya Nair',     'Priya',   'Nair',    NULL,    'she/her',   'nairp3@wwu.edu',    'sophomore',  'active',    'Mathes Hall', '218'),
    ('aaaa0000-0000-4000-8000-000000000007', 'W0177012', 'Lucas Grant',    'Lucas',   'Grant',   'Luke',  'he/him',    'grantl8@wwu.edu',   'first-year', 'active',    'Nash Hall',   '131'),
    ('aaaa0000-0000-4000-8000-000000000008', 'W0186540', 'Amara Osei',     'Amara',   'Osei',    NULL,    'she/her',   'oseia1@wwu.edu',    'junior',     'active',    'Edens Hall',  '302'),
    ('aaaa0000-0000-4000-8000-000000000009', 'W0173328', 'Tommy Nguyen',   'Thomas',  'Nguyen',  'Tommy', 'he/him',    'nguyent6@wwu.edu',  'sophomore',  'active',    'Mathes Hall', '226'),
    ('aaaa0000-0000-4000-8000-000000000010', 'W0181199', 'Isabel Fuentes', 'Isabel',  'Fuentes', NULL,    'she/her',   'fuentesi5@wwu.edu', 'first-year', 'on-leave',  'Edens Hall',  '115'),
    ('aaaa0000-0000-4000-8000-000000000011', 'W0176645', 'Noah Berg',      'Noah',    'Berg',    NULL,    'he/him',    'bergn1@wwu.edu',    'senior',     'active',    'Nash Hall',   '401'),
    ('aaaa0000-0000-4000-8000-000000000012', 'W0189023', 'Grace Kim',      'Grace',   'Kim',     NULL,    'she/her',   'kimg12@wwu.edu',    'sophomore',  'active',    'Edens Hall',  '208');

    -- ── observations ─────────────────────────────────────────────────────
    -- (id, student, reporter, source, check_in_request_id, elapsed, submitted)
    INSERT INTO observations (id, student_id, reporter_id, source_type,
                              check_in_request_id, elapsed_seconds, submitted_at, created_at) VALUES
    -- Jordan Rivera: three reporters, three domains over 9 days → multi-domain flag
    ('bbbb0000-0000-4000-8000-000000000001', 'aaaa0000-0000-4000-8000-000000000001', ra1, 'staff_observation',   NULL, 140, now() - interval '9 days',  now() - interval '9 days'),
    ('bbbb0000-0000-4000-8000-000000000002', 'aaaa0000-0000-4000-8000-000000000001', rd,  'staff_observation',   NULL, 110, now() - interval '6 days',  now() - interval '6 days'),
    ('bbbb0000-0000-4000-8000-000000000003', 'aaaa0000-0000-4000-8000-000000000001', cs,  'staff_observation',   NULL,  95, now() - interval '4 days',  now() - interval '4 days'),
    -- Jordan: RA response that closed check-in dddd…01
    ('bbbb0000-0000-4000-8000-000000000004', 'aaaa0000-0000-4000-8000-000000000001', ra1, 'ra_checkin_response', 'dddd0000-0000-4000-8000-000000000001', 205, now() - interval '2 days', now() - interval '2 days'),
    -- Maya Chen: same RA, same domain, three times in 12 days → repeat flag
    ('bbbb0000-0000-4000-8000-000000000005', 'aaaa0000-0000-4000-8000-000000000002', ra1, 'staff_observation',   NULL,  85, now() - interval '12 days', now() - interval '12 days'),
    ('bbbb0000-0000-4000-8000-000000000006', 'aaaa0000-0000-4000-8000-000000000002', ra1, 'staff_observation',   NULL,  90, now() - interval '8 days',  now() - interval '8 days'),
    ('bbbb0000-0000-4000-8000-000000000007', 'aaaa0000-0000-4000-8000-000000000002', ra1, 'staff_observation',   NULL, 130, now() - interval '3 days',  now() - interval '3 days'),
    -- Devon Park: escalated case, ~3 weeks back
    ('bbbb0000-0000-4000-8000-000000000008', 'aaaa0000-0000-4000-8000-000000000003', ra3, 'staff_observation',   NULL, 180, now() - interval '20 days', now() - interval '20 days'),
    ('bbbb0000-0000-4000-8000-000000000009', 'aaaa0000-0000-4000-8000-000000000003', rd,  'staff_observation',   NULL, 150, now() - interval '16 days', now() - interval '16 days'),
    ('bbbb0000-0000-4000-8000-000000000010', 'aaaa0000-0000-4000-8000-000000000003', cs,  'staff_observation',   NULL, 240, now() - interval '15 days', now() - interval '15 days'),
    -- Sofia Ramos: two reporters → flag, later dismissed; then a protective follow-up
    ('bbbb0000-0000-4000-8000-000000000011', 'aaaa0000-0000-4000-8000-000000000004', ra1, 'staff_observation',   NULL,  75, now() - interval '17 days', now() - interval '17 days'),
    ('bbbb0000-0000-4000-8000-000000000012', 'aaaa0000-0000-4000-8000-000000000004', rd,  'staff_observation',   NULL,  80, now() - interval '15 days', now() - interval '15 days'),
    ('bbbb0000-0000-4000-8000-000000000013', 'aaaa0000-0000-4000-8000-000000000004', ra1, 'staff_observation',   NULL,  60, now() - interval '9 days',  now() - interval '9 days'),
    -- Grace Kim: two reporters on academics → flag with check-in still pending
    ('bbbb0000-0000-4000-8000-000000000014', 'aaaa0000-0000-4000-8000-000000000012', cs,  'staff_observation',   NULL, 100, now() - interval '7 days',  now() - interval '7 days'),
    ('bbbb0000-0000-4000-8000-000000000015', 'aaaa0000-0000-4000-8000-000000000012', rd,  'staff_observation',   NULL, 120, now() - interval '5 days',  now() - interval '5 days'),
    -- Healthy baseline: protective-factor observations
    ('bbbb0000-0000-4000-8000-000000000016', 'aaaa0000-0000-4000-8000-000000000005', ra2, 'staff_observation',   NULL,  70, now() - interval '11 days', now() - interval '11 days'),
    ('bbbb0000-0000-4000-8000-000000000017', 'aaaa0000-0000-4000-8000-000000000005', rd,  'staff_observation',   NULL,  55, now() - interval '5 days',  now() - interval '5 days'),
    ('bbbb0000-0000-4000-8000-000000000018', 'aaaa0000-0000-4000-8000-000000000007', ra1, 'staff_observation',   NULL,  65, now() - interval '6 days',  now() - interval '6 days'),
    ('bbbb0000-0000-4000-8000-000000000019', 'aaaa0000-0000-4000-8000-000000000009', cs,  'staff_observation',   NULL,  50, now() - interval '8 days',  now() - interval '8 days'),
    -- Single mild concern, below every threshold — no flag
    ('bbbb0000-0000-4000-8000-000000000020', 'aaaa0000-0000-4000-8000-000000000006', rd,  'staff_observation',   NULL, 145, now() - interval '10 days', now() - interval '10 days'),
    -- Fresh single URGENT observation — recency test for the worklist, no flag yet
    ('bbbb0000-0000-4000-8000-000000000021', 'aaaa0000-0000-4000-8000-000000000008', ra2, 'staff_observation',   NULL, 190, now() - interval '1 day',   now() - interval '1 day'),
    -- On-leave student, older observation
    ('bbbb0000-0000-4000-8000-000000000022', 'aaaa0000-0000-4000-8000-000000000010', ra2, 'staff_observation',   NULL, 160, now() - interval '30 days', now() - interval '30 days');

    -- ── observation domain entries ───────────────────────────────────────
    INSERT INTO observation_domains (observation_id, domain_id, entry_type, chips,
                                     frequency, concern_level, is_recent_change, narrative) VALUES
    -- Jordan
    ('bbbb0000-0000-4000-8000-000000000001', d_wellbeing, 'risk_indicator',    '["Withdrawn","Low energy"]', 'pattern', 'notable',  true,  'Much quieter than usual at hall events this week; kept to their room most evenings.'),
    ('bbbb0000-0000-4000-8000-000000000002', d_social,    'risk_indicator',    '["Eating alone","Skipping events"]', 'pattern', 'noticing', false, 'Skipped two floor programs they normally help run.'),
    ('bbbb0000-0000-4000-8000-000000000003', d_academic,  'risk_indicator',    '["Missing classes"]', 'single', 'notable', true,  'Instructor reached out — missed three sessions of one course in a row.'),
    ('bbbb0000-0000-4000-8000-000000000004', d_wellbeing, 'risk_indicator',    '["Low energy"]', 'single', 'noticing', false, 'Checked in after dinner. Says the quarter got heavy fast but they are talking to someone about it.'),
    ('bbbb0000-0000-4000-8000-000000000004', d_wellbeing, 'protective_factor', '["Seeing a counselor"]', NULL, NULL, NULL, 'Started weekly counseling center appointments last week.'),
    -- Maya
    ('bbbb0000-0000-4000-8000-000000000005', d_physical,  'risk_indicator',    '["Sleeping in class"]', 'single', 'noticing', false, 'Dozed off during the floor study session.'),
    ('bbbb0000-0000-4000-8000-000000000006', d_physical,  'risk_indicator',    '["Skipping meals"]', 'pattern', 'noticing', false, 'Roommate mentioned she has been skipping dining hall dinners.'),
    ('bbbb0000-0000-4000-8000-000000000007', d_physical,  'risk_indicator',    '["Skipping meals","Sleeping in class"]', 'pattern', 'notable', true, 'Third time in two weeks — visibly exhausted at the front desk this morning.'),
    -- Devon
    ('bbbb0000-0000-4000-8000-000000000008', d_wellbeing, 'risk_indicator',    '["Tearful","Withdrawn"]', 'pattern', 'urgent', true, 'Very distressed after a phone call; declined to talk but accepted counseling center info.'),
    ('bbbb0000-0000-4000-8000-000000000009', d_needs,     'risk_indicator',    '["Money worries","Housing uncertainty"]', 'pattern', 'notable', true, 'Asked about emergency housing options for winter break.'),
    ('bbbb0000-0000-4000-8000-000000000010', d_academic,  'risk_indicator',    '["Falling behind"]', 'pattern', 'notable', false, 'Two instructors flagged missing midterm work.'),
    -- Sofia
    ('bbbb0000-0000-4000-8000-000000000011', d_social,    'risk_indicator',    '["Skipping events"]', 'single', 'noticing', false, 'Stopped coming to floor dinners.'),
    ('bbbb0000-0000-4000-8000-000000000012', d_social,    'risk_indicator',    '["Eating alone"]', 'single', 'noticing', false, 'Seen eating alone several times this week.'),
    ('bbbb0000-0000-4000-8000-000000000013', d_social,    'protective_factor', '["Strong friendships"]', NULL, NULL, NULL, 'Room change went through; back at floor events with her new roommate.'),
    -- Grace
    ('bbbb0000-0000-4000-8000-000000000014', d_academic,  'risk_indicator',    '["Missing classes"]', 'single', 'noticing', false, 'Advisor note — missed two advising appointments.'),
    ('bbbb0000-0000-4000-8000-000000000015', d_academic,  'risk_indicator',    '["Falling behind"]', 'pattern', 'notable', true, 'Mentioned she is behind in two courses and unsure how to catch up.'),
    -- Protective baseline
    ('bbbb0000-0000-4000-8000-000000000016', d_physical,  'protective_factor', '["Exercising","Regular meals"]', NULL, NULL, NULL, 'Training for the spring 10k with a regular group.'),
    ('bbbb0000-0000-4000-8000-000000000017', d_social,    'protective_factor', '["In a club / team"]', NULL, NULL, NULL, 'Elected treasurer of the outdoor club.'),
    ('bbbb0000-0000-4000-8000-000000000018', d_wellbeing, 'protective_factor', '["Good routine","Positive mood"]', NULL, NULL, NULL, 'Settled in well; steady routine and upbeat at the front desk.'),
    ('bbbb0000-0000-4000-8000-000000000019', d_academic,  'protective_factor', '["Attending study groups"]', NULL, NULL, NULL, 'Organizing a weekly study group for his major cohort.'),
    -- Priya: single mild concern
    ('bbbb0000-0000-4000-8000-000000000020', d_needs,     'risk_indicator',    '["Money worries"]', 'single', 'noticing', false, 'Asked about on-campus jobs; textbook costs were higher than expected.'),
    -- Amara: fresh urgent
    ('bbbb0000-0000-4000-8000-000000000021', d_wellbeing, 'risk_indicator',    '["Tearful"]', 'single', 'urgent', true, 'Found her very upset in the lounge late last night; sat with her for a while. She has a counseling appointment tomorrow and agreed I could pass this along.'),
    -- Isabel: older, pre-leave
    ('bbbb0000-0000-4000-8000-000000000022', d_needs,     'risk_indicator',    '["Housing uncertainty"]', 'single', 'notable', false, 'Family situation at home; considering a leave of absence.');

    -- ── flags (rules-engine output) ──────────────────────────────────────
    INSERT INTO flags (id, student_id, reason_type, reason_text, weight, priority,
                       window_start, triggering_rule_id, status,
                       resolved_by, resolved_at, notes, created_at) VALUES
    ('cccc0000-0000-4000-8000-000000000001', 'aaaa0000-0000-4000-8000-000000000001', 'multi_domain',       'Multiple domains · 3 reporters',            3.0, 'high', now() - interval '10 days', r_multi_domain,   'checkin_requested', NULL, NULL, NULL, now() - interval '4 days'),
    ('cccc0000-0000-4000-8000-000000000002', 'aaaa0000-0000-4000-8000-000000000002', 'same_domain_repeat', 'Sleep & nutrition · 3 reports in 14 days',  2.5, 'med',  now() - interval '14 days', r_same,           'active',            NULL, NULL, NULL, now() - interval '3 days'),
    ('cccc0000-0000-4000-8000-000000000003', 'aaaa0000-0000-4000-8000-000000000003', 'multi_domain',       'Multiple domains · 3 reporters · urgent',   3.5, 'high', now() - interval '21 days', r_multi_domain,   'escalated',         NULL, NULL, NULL, now() - interval '15 days'),
    ('cccc0000-0000-4000-8000-000000000004', 'aaaa0000-0000-4000-8000-000000000004', 'multi_reporter',     'Social connection · 2 reporters',           2.0, 'low',  now() - interval '18 days', r_multi_reporter, 'dismissed',         cs,   now() - interval '13 days', 'Roommate conflict; resolved after a room change. Follow-up observation is positive.', now() - interval '15 days'),
    ('cccc0000-0000-4000-8000-000000000005', 'aaaa0000-0000-4000-8000-000000000012', 'multi_reporter',     'Academic engagement · 2 reporters',         2.0, 'med',  now() - interval '8 days',  r_multi_reporter, 'checkin_requested', NULL, NULL, NULL, now() - interval '5 days');

    INSERT INTO flag_observations (flag_id, observation_id) VALUES
    ('cccc0000-0000-4000-8000-000000000001', 'bbbb0000-0000-4000-8000-000000000001'),
    ('cccc0000-0000-4000-8000-000000000001', 'bbbb0000-0000-4000-8000-000000000002'),
    ('cccc0000-0000-4000-8000-000000000001', 'bbbb0000-0000-4000-8000-000000000003'),
    ('cccc0000-0000-4000-8000-000000000002', 'bbbb0000-0000-4000-8000-000000000005'),
    ('cccc0000-0000-4000-8000-000000000002', 'bbbb0000-0000-4000-8000-000000000006'),
    ('cccc0000-0000-4000-8000-000000000002', 'bbbb0000-0000-4000-8000-000000000007'),
    ('cccc0000-0000-4000-8000-000000000003', 'bbbb0000-0000-4000-8000-000000000008'),
    ('cccc0000-0000-4000-8000-000000000003', 'bbbb0000-0000-4000-8000-000000000009'),
    ('cccc0000-0000-4000-8000-000000000003', 'bbbb0000-0000-4000-8000-000000000010'),
    ('cccc0000-0000-4000-8000-000000000004', 'bbbb0000-0000-4000-8000-000000000011'),
    ('cccc0000-0000-4000-8000-000000000004', 'bbbb0000-0000-4000-8000-000000000012'),
    ('cccc0000-0000-4000-8000-000000000005', 'bbbb0000-0000-4000-8000-000000000014'),
    ('cccc0000-0000-4000-8000-000000000005', 'bbbb0000-0000-4000-8000-000000000015');

    -- ── check-in requests (fan-out) ──────────────────────────────────────
    -- Jordan: responded — ra1 answered (observation bbbb…04), ra2 closed silently
    INSERT INTO check_in_requests (id, student_id, flag_id, requested_by, prompt_text,
                                   status, response_observation_id, created_at, responded_at) VALUES
    ('dddd0000-0000-4000-8000-000000000001', 'aaaa0000-0000-4000-8000-000000000001', 'cccc0000-0000-4000-8000-000000000001', cs,
     'When you get a natural chance, please check in with Jordan Rivera (Nash 214). Areas of interest: General Wellbeing, Social Connection. No urgency implied — just a friendly touch-base.',
     'responded', 'bbbb0000-0000-4000-8000-000000000004', now() - interval '3 days', now() - interval '2 days'),
    -- Grace: still out — ra2 viewed, ra3 has not opened it
    ('dddd0000-0000-4000-8000-000000000002', 'aaaa0000-0000-4000-8000-000000000012', 'cccc0000-0000-4000-8000-000000000005', rd,
     'Please check in with Grace Kim (Edens 208) when you can. Area of interest: Academic Engagement.',
     'sent', NULL, now() - interval '1 day', NULL);

    INSERT INTO check_in_request_recipients (check_in_request_id, user_id, status, viewed_at, responded_at) VALUES
    ('dddd0000-0000-4000-8000-000000000001', ra1, 'responded',        now() - interval '2 days 6 hours', now() - interval '2 days'),
    ('dddd0000-0000-4000-8000-000000000001', ra2, 'closed_no_action', NULL, NULL),
    ('dddd0000-0000-4000-8000-000000000002', ra2, 'viewed',           now() - interval '20 hours', NULL),
    ('dddd0000-0000-4000-8000-000000000002', ra3, 'sent',             NULL, NULL);

    INSERT INTO check_in_request_domains (check_in_request_id, domain_id) VALUES
    ('dddd0000-0000-4000-8000-000000000001', d_wellbeing),
    ('dddd0000-0000-4000-8000-000000000001', d_social),
    ('dddd0000-0000-4000-8000-000000000002', d_academic);

    -- ── escalation (Devon → Advocate, CSV export) ────────────────────────
    INSERT INTO escalations (id, student_id, flag_id, escalated_by, reason, method,
                             summary_snapshot, snapshot_csv, retention_until, status, created_at) VALUES
    ('eeee0000-0000-4000-8000-000000000001', 'aaaa0000-0000-4000-8000-000000000003', 'cccc0000-0000-4000-8000-000000000003', cs,
     'Urgent wellbeing signal combined with housing insecurity and academic decline across three weeks. Needs coordinated case management beyond residence-life scope.',
     'csv_export',
     jsonb_build_object(
         'student', 'Devon Park (W0171830)',
         'flag', 'Multiple domains · 3 reporters · urgent',
         'window', '21 days',
         'domains', jsonb_build_array('General Wellbeing', 'Basic Needs & Finances', 'Academic Engagement'),
         'observation_count', 3,
         'protective_factors_present', false
     ),
     E'student_id,student_name,domain,concern_level,observed_at\nW0171830,Devon Park,General Wellbeing,urgent,' ||
       to_char(now() - interval '20 days', 'YYYY-MM-DD') ||
       E'\nW0171830,Devon Park,Basic Needs & Finances,notable,' ||
       to_char(now() - interval '16 days', 'YYYY-MM-DD') ||
       E'\nW0171830,Devon Park,Academic Engagement,notable,' ||
       to_char(now() - interval '15 days', 'YYYY-MM-DD'),
     now() + interval '351 days',   -- 365 days from creation (14 days ago)
     'exported', now() - interval '14 days');

    -- ── notifications (pointers only; never reporter identity) ───────────
    INSERT INTO notifications (user_id, type, related_entity_type, related_entity_id, message, read_at, created_at) VALUES
    (ra1, 'checkin_request',  'check_in_request', 'dddd0000-0000-4000-8000-000000000001', 'Check-in requested: Jordan Rivera — General Wellbeing, Social Connection.', now() - interval '2 days 18 hours', now() - interval '3 days'),
    (ra2, 'checkin_request',  'check_in_request', 'dddd0000-0000-4000-8000-000000000001', 'Check-in requested: Jordan Rivera — General Wellbeing, Social Connection.', NULL, now() - interval '3 days'),
    (ra2, 'checkin_handled',  'check_in_request', 'dddd0000-0000-4000-8000-000000000001', 'The check-in for Jordan Rivera has been handled — no action needed.', NULL, now() - interval '2 days'),
    (cs,  'checkin_response', 'check_in_request', 'dddd0000-0000-4000-8000-000000000001', 'A check-in response was submitted for Jordan Rivera.', NULL, now() - interval '2 days'),
    (cs,  'flag_raised',      'flag', 'cccc0000-0000-4000-8000-000000000001', 'New flag: Jordan Rivera — multiple domains.', now() - interval '3 days 12 hours', now() - interval '4 days'),
    (cs,  'flag_raised',      'flag', 'cccc0000-0000-4000-8000-000000000002', 'New flag: Maya Chen — repeated signals in Sleep, Nutrition & Physical Activity.', NULL, now() - interval '3 days'),
    (cs,  'flag_raised',      'flag', 'cccc0000-0000-4000-8000-000000000005', 'New flag: Grace Kim — Academic Engagement, multiple reporters.', now() - interval '4 days 12 hours', now() - interval '5 days'),
    (ra2, 'checkin_request',  'check_in_request', 'dddd0000-0000-4000-8000-000000000002', 'Check-in requested: Grace Kim — Academic Engagement.', now() - interval '20 hours', now() - interval '1 day'),
    (ra3, 'checkin_request',  'check_in_request', 'dddd0000-0000-4000-8000-000000000002', 'Check-in requested: Grace Kim — Academic Engagement.', NULL, now() - interval '1 day');

    -- ── audit trail (representative FERPA entries) ───────────────────────
    INSERT INTO audit_log (actor_id, actor_label, action_type, entity_type, entity_id, target_label, detail, created_at) VALUES
    (ra3,  ra3_name || ' · RA',                'observation_submitted', 'observation',      'bbbb0000-0000-4000-8000-000000000008', 'Devon Park (W0171830)',     jsonb_build_object('source', 'staff_observation', 'domains', jsonb_build_array('General Wellbeing')), now() - interval '20 days'),
    (NULL, 'System',                           'flag_raised',           'flag',             'cccc0000-0000-4000-8000-000000000003', 'Devon Park (W0171830)',     jsonb_build_object('rule', 'multi_domain', 'weight', 3.5), now() - interval '15 days'),
    (cs,   cs_name || ' · Care Team',          'profile_view',          'student',          'aaaa0000-0000-4000-8000-000000000003', 'Devon Park (W0171830)',     NULL, now() - interval '14 days 2 hours'),
    (cs,   cs_name || ' · Care Team',          'escalation',            'escalation',       'eeee0000-0000-4000-8000-000000000001', 'Devon Park (W0171830)',     jsonb_build_object('method', 'csv_export'), now() - interval '14 days'),
    (cs,   cs_name || ' · Care Team',          'export',                'escalation',       'eeee0000-0000-4000-8000-000000000001', 'Devon Park (W0171830)',     jsonb_build_object('what', 'snapshot_csv re-download'), now() - interval '13 days'),
    (ra1,  ra1_name || ' · RA',                'observation_submitted', 'observation',      'bbbb0000-0000-4000-8000-000000000001', 'Jordan Rivera (W0184203)',  jsonb_build_object('source', 'staff_observation', 'domains', jsonb_build_array('General Wellbeing')), now() - interval '9 days'),
    (NULL, 'System',                           'flag_raised',           'flag',             'cccc0000-0000-4000-8000-000000000001', 'Jordan Rivera (W0184203)',  jsonb_build_object('rule', 'multi_domain', 'weight', 3.0), now() - interval '4 days'),
    (cs,   cs_name || ' · Care Team',          'checkin_sent',          'check_in_request', 'dddd0000-0000-4000-8000-000000000001', 'Jordan Rivera (W0184203)',  jsonb_build_object('recipients', 2, 'domains', jsonb_build_array('General Wellbeing', 'Social Connection')), now() - interval '3 days'),
    (ra1,  ra1_name || ' · RA',                'observation_submitted', 'observation',      'bbbb0000-0000-4000-8000-000000000004', 'Jordan Rivera (W0184203)',  jsonb_build_object('source', 'ra_checkin_response'), now() - interval '2 days'),
    (NULL, 'System',                           'flag_raised',           'flag',             'cccc0000-0000-4000-8000-000000000002', 'Maya Chen (W0179552)',      jsonb_build_object('rule', 'same_domain_repeat', 'weight', 2.5), now() - interval '3 days'),
    (rd,   rd_name || ' · Residence Director', 'checkin_sent',          'check_in_request', 'dddd0000-0000-4000-8000-000000000002', 'Grace Kim (W0189023)',      jsonb_build_object('recipients', 2, 'domains', jsonb_build_array('Academic Engagement')), now() - interval '1 day'),
    (cs,   cs_name || ' · Care Team',          'profile_view',          'student',          'aaaa0000-0000-4000-8000-000000000001', 'Jordan Rivera (W0184203)',  NULL, now() - interval '2 hours');

    RAISE NOTICE 'cj_wellness sample data: 12 students, 22 observations, 5 flags, 2 check-ins, 1 escalation seeded.';
END
$seed$;

RESET search_path;
