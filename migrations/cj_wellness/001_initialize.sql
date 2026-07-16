--
-- Module cj_wellness — Student Wellbeing Observation Platform (idempotent)
--
-- Source of truth: wellbeing_platform_spec.md §4 (data dictionary),
-- reconciled against the July 2026 wireframes, which came later and WIN
-- where they differ. The deltas, so nobody re-litigates them:
--
--   * users / staff_assignments / residence_units (spec §4.1/4.3/4.4) are
--     NOT created. Identity, roles, and SSO are Conjure's; RA↔residence
--     assignment is a Conjure-native user field (dossier §11). Reporter /
--     uploader columns hold platform users.id values without FKs.
--   * domain_prompts (§4.6) replaced by domain_chips: the wireframes
--     collapsed configurable follow-up questions into per-domain quick-add
--     chip libraries (concern + positive) managed in admin S23, plus FIXED
--     system controls (frequency, concern level, recent-change) which are
--     explicit columns on observation_domains, not configurable prompts.
--   * check_in_requests: spec had ONE assigned_to RA; the wireframes made
--     requests FAN OUT (S13) — check_in_request_recipients carries
--     per-recipient sub-status; first response closes the rest.
--   * import matching is ID-ONLY (dossier decision); the spec's
--     matched_by_name / ambiguous_pending statuses are dropped.
--   * flags gain reason_text + priority (the human-readable strings the
--     console renders); escalations gain reason / snapshot retention /
--     re-open (wireframe flow 9).
--
-- Conjure conventions: no FKs / NOT NULL / enums — application logic
-- enforces; allowed values are listed in comments. Timestamps timestamptz.
--
-- ⚠ ETHICS HOLD: the "Bulk import" section near the bottom
-- (domain_mappings, import_batches, import_rows) supports the passive
-- institutional-data import feature, which is under ethical objection and
-- not being built yet. The tables are included so the module matches the
-- spec, but you can delete that section before applying if you'd rather
-- not carry them. Nothing else references them.
--

CREATE SCHEMA IF NOT EXISTS module_cj_wellness;
GRANT USAGE ON SCHEMA module_cj_wellness TO conjure_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA module_cj_wellness
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO conjure_app;

SET search_path TO module_cj_wellness;

-- ── Reference: domains + chip libraries ─────────────────────────────────────

-- The five wellbeing domains (spec §2). Fixed spine; seeded below.
CREATE TABLE IF NOT EXISTS domains (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    domain_number integer,          -- 1-5
    name text,                      -- "General Wellbeing", ...
    short_label text,               -- one-word canvas label: Wellbeing/Physical/Needs/Social/Academic
    focus_description text,
    plain_language_help text,       -- shown on the observation form
    display_order integer,
    is_active boolean DEFAULT true
);

-- Quick-add chips per domain (admin S23). kind: 'concern' | 'positive'.
-- Chips are shortcuts only; free text always remains available.
CREATE TABLE IF NOT EXISTS domain_chips (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    domain_id uuid,
    kind text,                      -- 'concern' | 'positive'
    label text,
    display_order integer,
    is_active boolean DEFAULT true
);

-- ── Students (subjects, not users) ──────────────────────────────────────────

CREATE TABLE IF NOT EXISTS students (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    student_id_number text,         -- institutional ID (W0123456); ONLY import match key
    full_name text,
    first_name text,
    last_name text,
    preferred_name text,
    pronouns text,                  -- profile header "(they/them)"
    email text,
    class_standing text,            -- first-year / sophomore / ...
    enrollment_status text,         -- 'active' | 'withdrawn' | 'on-leave'
    hall text,                      -- must match the RA residence user field values
    room text,
    created_at timestamptz DEFAULT now(),
    updated_at timestamptz DEFAULT now()
);

-- ── Observations (the heart) ────────────────────────────────────────────────

-- One row per submission event (spec §4.7). reporter_id = platform users.id;
-- null for system-generated micro-observations.
CREATE TABLE IF NOT EXISTS observations (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    student_id uuid,
    reporter_id uuid,               -- platform users.id; null = system import
    source_type text,               -- 'staff_observation' | 'ra_checkin_response' | 'system_import'
    check_in_request_id uuid,       -- set when this answers a check-in
    import_batch_id uuid,           -- set for system_import rows
    elapsed_seconds integer,        -- confirmation screen "Took about 2 minutes"
    submitted_at timestamptz DEFAULT now(),
    created_at timestamptz DEFAULT now()
);

-- Per-(domain × side) content (spec §4.8, reshaped per the entry canvas).
CREATE TABLE IF NOT EXISTS observation_domains (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    observation_id uuid,
    domain_id uuid,
    entry_type text,                -- 'risk_indicator' | 'protective_factor'
    chips jsonb,                    -- chip LABELS as selected (snapshot; admin edits must not rewrite history)
    frequency text,                 -- 'single' | 'pattern'      (concern side only)
    concern_level text,             -- 'noticing' | 'notable' | 'urgent' (concern side only)
    is_recent_change boolean,       -- "Recent change?" toggle   (concern side only)
    narrative text,                 -- optional free text
    created_at timestamptz DEFAULT now()
);

-- ── Flags (rules-engine output; never hand-entered) ─────────────────────────

CREATE TABLE IF NOT EXISTS flags (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    student_id uuid,
    reason_type text,               -- 'same_domain_repeat' | 'multi_domain' | 'multi_reporter' | 'system_plus_staff' | 'protective_absence' | 'composite'
    reason_text text,               -- rendered string: "Multiple domains · 3 reporters"
    weight numeric,                 -- computed score; default worklist sort
    priority text,                  -- 'high' | 'med' | 'low' (banded from weight)
    window_start timestamptz,
    triggering_rule_id uuid,
    status text DEFAULT 'active',   -- 'active' | 'acknowledged' | 'checkin_requested' | 'escalated' | 'dismissed' — only a person changes it
    resolved_by uuid,               -- platform users.id
    resolved_at timestamptz,
    notes text,
    created_at timestamptz DEFAULT now()
);

-- Contributing observations (traceability; profile shows "the flag's
-- contributing observations").
CREATE TABLE IF NOT EXISTS flag_observations (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    flag_id uuid,
    observation_id uuid
);

-- Configurable thresholds (spec §4.13). Protective factors NEVER lower a
-- weight — protective_absence_modifier only ADDS when none are present.
CREATE TABLE IF NOT EXISTS flag_rules (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    rule_type text,                 -- values as flags.reason_type
    domain_id uuid,                 -- null = any domain
    time_window_days integer,
    count_threshold integer,
    distinct_domains_threshold integer,
    distinct_reporters_threshold integer,
    protective_absence_modifier numeric,
    weight numeric,
    sensitivity_profile text,       -- 'default', 'finals-week', ...
    is_active boolean DEFAULT true
);

-- ── Check-in requests (fan-out per wireframe S13/S14) ───────────────────────

CREATE TABLE IF NOT EXISTS check_in_requests (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    student_id uuid,
    flag_id uuid,                   -- areas come from the flag; read-only in compose
    requested_by uuid,              -- platform users.id (CS or RD)
    prompt_text text,               -- the exact domain-only message sent (§5.3: no reporter identity, no history)
    status text DEFAULT 'sent',     -- 'sent' | 'viewed' | 'responded' | 'cancelled' | 'expired' (overall; per-RA state lives on recipients)
    response_observation_id uuid,   -- the closing response
    created_at timestamptz DEFAULT now(),
    responded_at timestamptz,
    cancelled_by uuid,
    cancelled_at timestamptz
);

-- One row per RA the request fanned out to. First to respond closes the
-- request; the rest become 'closed_no_action' (their copy silently removed).
CREATE TABLE IF NOT EXISTS check_in_request_recipients (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    check_in_request_id uuid,
    user_id uuid,                   -- platform users.id (the RA)
    status text DEFAULT 'sent',     -- 'sent' | 'viewed' | 'responded' | 'closed_no_action'
    viewed_at timestamptz,
    responded_at timestamptz
);

-- Domains of interest for a request (junction, spec §4.10).
CREATE TABLE IF NOT EXISTS check_in_request_domains (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    check_in_request_id uuid,
    domain_id uuid
);

-- ── Escalations (hand-off to Advocate, wireframe flow 9) ────────────────────

CREATE TABLE IF NOT EXISTS escalations (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    student_id uuid,
    flag_id uuid,
    escalated_by uuid,              -- platform users.id (CS)
    reason text,                    -- optional "reason for escalating", logged
    method text DEFAULT 'csv_export',  -- 'csv_export' (Phase 1) | 'advocate_api' (Phase 2)
    summary_snapshot jsonb,         -- structured profile summary at escalation time
    snapshot_csv text,              -- the generated CSV; re-downloadable from the banner
    retention_until timestamptz,    -- 365 days from creation
    advocate_case_ref text,
    status text DEFAULT 'exported', -- 'exported' | 'submitted' | 'acknowledged'
    created_at timestamptz DEFAULT now(),
    reopened_by uuid,               -- "Re-open in wellbeing"; student read-only while open
    reopened_at timestamptz
);

-- ── Notifications (pointers, not records — §5.3) ────────────────────────────

CREATE TABLE IF NOT EXISTS notifications (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid,                   -- platform users.id (recipient)
    type text,                      -- 'checkin_request' | 'checkin_response' | 'checkin_handled' | 'flag_raised' | 'import_complete'
    related_entity_type text,       -- 'check_in_request' | 'flag' | 'import_batch' | 'student'
    related_entity_id uuid,
    message text,                   -- student + domains only; never reporter identity or detail
    read_at timestamptz,
    created_at timestamptz DEFAULT now()
);

-- ── Audit log (FERPA trail; immutable — app code never UPDATEs/DELETEs) ─────

CREATE TABLE IF NOT EXISTS audit_log (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    actor_id uuid,                  -- platform users.id; null = System (rules engine)
    actor_label text,               -- snapshot "Dana Torres · CS" — survives user changes
    action_type text,               -- 'profile_view' | 'observation_submitted' | 'checkin_sent' | 'bulk_import' | 'escalation' | 'export' | 'threshold_change' | 'mapping_change' | 'flag_raised'
    entity_type text,
    entity_id uuid,
    target_label text,              -- "Jordan Rivera (W0123456)"
    detail jsonb,
    ip_address text,
    created_at timestamptz DEFAULT now()
);

-- ═════════════════════════════════════════════════════════════════════════
-- ⚠ ETHICS HOLD SECTION — bulk institutional-data import (spec §4.14-4.16).
-- Feature under ethical objection; not being built yet. Delete this section
-- before applying if you'd rather not carry the tables. Nothing above
-- references them (observations.import_batch_id just stays null).
-- ═════════════════════════════════════════════════════════════════════════

-- Data source label → domain + signal type (admin S22). One label needing
-- two domains = two rows.
CREATE TABLE IF NOT EXISTS domain_mappings (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    data_source_label text,
    domain_id uuid,
    entry_type text,                -- 'risk_indicator' | 'protective_factor'
    default_narrative text,         -- boilerplate stamped onto generated micro-observations
    is_active boolean DEFAULT true,
    created_by uuid
);

CREATE TABLE IF NOT EXISTS import_batches (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    uploaded_by uuid,               -- platform users.id (CS only)
    file_name text,
    file_type text,                 -- 'csv' | 'xlsx'
    original_file bytea,            -- retained 365 days with the batch (FERPA)
    retention_until timestamptz,
    data_type_label text,
    resolved_domain_id uuid,
    entry_type text,
    row_count integer,
    matched_count integer,
    skipped_count integer,
    flags_raised_count integer,
    status text DEFAULT 'pending',  -- 'pending' | 'processing' | 'completed' | 'completed_with_exceptions' | 'failed'
    created_at timestamptz DEFAULT now()
);

-- Per-row results / exception report. ID-only matching (wireframe decision):
-- names are reference-only, never used to match.
CREATE TABLE IF NOT EXISTS import_rows (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    batch_id uuid,
    raw_identifier text,
    raw_name text,                  -- reference only
    resolved_student_id uuid,
    match_status text,              -- 'matched' | 'skipped_unknown_id' | 'skipped_malformed' | 'skipped_blank' | 'skipped_withdrawn'
    generated_observation_id uuid,
    note text
);

-- ═══════════════════════════ end ethics-hold section ═══════════════════════

-- ── Seeds (idempotent: insert only when the table is empty) ─────────────────

INSERT INTO domains (domain_number, name, short_label, focus_description, display_order)
SELECT * FROM (VALUES
    (1, 'General Wellbeing',                     'Wellbeing', 'Mood, emotional state', 1),
    (2, 'Sleep, Nutrition & Physical Activity',  'Physical',  'Sleep, eating, movement', 2),
    (3, 'Basic Needs & Finances',                'Needs',     'Housing, food security, money', 3),
    (4, 'Social Connection',                     'Social',    'Friendships, involvement, isolation', 4),
    (5, 'Academic Engagement',                   'Academic',  'Attendance, coursework, momentum', 5)
) AS v(domain_number, name, short_label, focus_description, display_order)
WHERE NOT EXISTS (SELECT 1 FROM domains);

-- Starter chip libraries (from the wireframes; admin S23 manages these).
INSERT INTO domain_chips (domain_id, kind, label, display_order)
SELECT d.id, v.kind, v.label, v.ord
FROM (VALUES
    (1, 'concern',  'Withdrawn', 1), (1, 'concern', 'Tearful', 2),
    (1, 'concern',  'Low energy', 3), (1, 'concern', 'Irritable', 4),
    (1, 'positive', 'Seeing a counselor', 1), (1, 'positive', 'Good routine', 2),
    (1, 'positive', 'Positive mood', 3),
    (2, 'concern',  'Skipping meals', 1), (2, 'concern', 'Sleeping in class', 2),
    (2, 'positive', 'Regular meals', 1), (2, 'positive', 'Exercising', 2),
    (3, 'concern',  'Money worries', 1), (3, 'concern', 'Housing uncertainty', 2),
    (3, 'positive', 'Basic Needs Hub registered', 1),
    (4, 'concern',  'Eating alone', 1), (4, 'concern', 'Skipping events', 2),
    (4, 'positive', 'Strong friendships', 1), (4, 'positive', 'In a club / team', 2),
    (4, 'positive', 'Good support', 3),
    (5, 'concern',  'Missing classes', 1), (5, 'concern', 'Falling behind', 2),
    (5, 'positive', 'Attending study groups', 1)
) AS v(domain_number, kind, label, ord)
JOIN domains d ON d.domain_number = v.domain_number
WHERE NOT EXISTS (SELECT 1 FROM domain_chips);

-- Default flag rules (§5.2 patterns; tune with Odessa).
INSERT INTO flag_rules (rule_type, time_window_days, count_threshold,
                        distinct_domains_threshold, distinct_reporters_threshold,
                        protective_absence_modifier, weight, sensitivity_profile)
SELECT * FROM (VALUES
    ('same_domain_repeat', 14, 3, NULL::int, NULL::int, 0.5, 2.0, 'default'),
    ('multi_domain',       10, 3, 2,         NULL::int, 0.5, 2.5, 'default'),
    ('multi_reporter',     14, 2, NULL::int, 2,         0.5, 2.0, 'default'),
    ('system_plus_staff',  14, 2, NULL::int, NULL::int, 0.5, 1.5, 'default')
) AS v(rule_type, time_window_days, count_threshold, distinct_domains_threshold,
       distinct_reporters_threshold, protective_absence_modifier, weight, sensitivity_profile)
WHERE NOT EXISTS (SELECT 1 FROM flag_rules);

RESET search_path;
