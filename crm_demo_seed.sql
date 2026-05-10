-- ============================================================
-- module_cj_crm — DEMO SEED DATA
--
-- Run this in your demo tenant database AFTER cj_crm migrations
-- 001–005 have been applied. NOT a migration. Hand-run only.
--
-- Re-runnable: leading DELETEs wipe seeded rows in dependency
-- order. Does NOT touch deal_stages (seeded by 002) or
-- contact_roles (seeded by 005).
--
-- Touched tables:
--   owners, companies, contacts, deals, deal_contacts, activities
-- ============================================================

BEGIN;

-- ------------------------------------------------------------
-- Clear previous demo data (dependency order)
-- ------------------------------------------------------------
DELETE FROM module_cj_crm.activities;
DELETE FROM module_cj_crm.deal_contacts;
DELETE FROM module_cj_crm.deals;
DELETE FROM module_cj_crm.contacts;
DELETE FROM module_cj_crm.companies;
DELETE FROM module_cj_crm.owners;

-- ------------------------------------------------------------
-- Owners (sales team) — referenced by owner_id on deals,
-- companies, contacts, activities.
-- ------------------------------------------------------------
INSERT INTO module_cj_crm.owners (id, name, email, phone, territory, role, quota, active) VALUES
    ('d1000000-0000-0000-0000-000000000001', 'Jim McNeely',    'jim@envisiondata.com',    '555-100-0001', 'Enterprise', 'ae',  1500000.00, true),
    ('d1000000-0000-0000-0000-000000000002', 'Sarah Mitchell', 'sarah@envisiondata.com',  '555-100-0002', 'Mid-Market', 'ae',   900000.00, true),
    ('d1000000-0000-0000-0000-000000000003', 'Marcus Kim',     'marcus@envisiondata.com', '555-100-0003', 'SMB',        'sdr',  400000.00, true);

-- ------------------------------------------------------------
-- Companies
-- ------------------------------------------------------------
INSERT INTO module_cj_crm.companies (id, name, industry, website, size, address, phone, notes, owner_id) VALUES
    ('a1000000-0000-0000-0000-000000000001', 'Meridian Health Systems',     'Healthcare',    'www.meridianhealth.com',    'enterprise', '500 Medical Center Dr, Austin TX',         '512-555-0100', 'Large hospital network, 12 facilities. IT modernization initiative underway.', 'd1000000-0000-0000-0000-000000000001'),
    ('a1000000-0000-0000-0000-000000000002', 'Coastal Logistics Group',     'Logistics',     'www.coastallogistics.com',  'medium',     '200 Harbor Blvd, Charleston SC',           '843-555-0200', 'Regional shipping and warehousing. Growing fast, expanding to 3 new states.', 'd1000000-0000-0000-0000-000000000002'),
    ('a1000000-0000-0000-0000-000000000003', 'Pinnacle Financial Advisors', 'Finance',       'www.pinnaclefa.com',        'small',      '100 Wall St, Suite 400, New York NY',      '212-555-0300', 'Boutique wealth management firm. High-touch clients.',                       'd1000000-0000-0000-0000-000000000003'),
    ('a1000000-0000-0000-0000-000000000004', 'TerraForm Construction',      'Construction',  'www.terraformbuilds.com',   'medium',     '750 Industrial Pkwy, Denver CO',           '303-555-0400', 'Commercial construction, government contracts. Need better project tracking.','d1000000-0000-0000-0000-000000000002'),
    ('a1000000-0000-0000-0000-000000000005', 'NovaBright Education',        'Education',     'www.novabright.edu',        'medium',     '300 Campus Way, Portland OR',              '503-555-0500', 'Online learning platform, 50K students. Looking for admin tools.',           'd1000000-0000-0000-0000-000000000002'),
    ('a1000000-0000-0000-0000-000000000006', 'Apex Manufacturing',          'Manufacturing', 'www.apexmfg.com',           'enterprise', '1200 Factory Rd, Detroit MI',              '313-555-0600', 'Auto parts manufacturer. Legacy systems, need modernization.',               'd1000000-0000-0000-0000-000000000001'),
    ('a1000000-0000-0000-0000-000000000007', 'Greenleaf Organics',          'Agriculture',   'www.greenleaforganics.com', 'small',      '45 Farm Rd, Asheville NC',                 '828-555-0700', 'Organic food distributor. Fast growing, D2C and wholesale.',                 'd1000000-0000-0000-0000-000000000003'),
    ('a1000000-0000-0000-0000-000000000008', 'Velocity Sports Media',       'Media',         'www.velocitysports.com',    'small',      '900 Broadcast Ave, Los Angeles CA',        '310-555-0800', 'Sports content platform. Need real-time dashboards.',                        'd1000000-0000-0000-0000-000000000002'),
    ('a1000000-0000-0000-0000-000000000009', 'Sentinel Defense Corp',       'Defense',       'www.sentineldefense.com',   'enterprise', '1 Pentagon Way, Arlington VA',             '703-555-0900', 'Defense contractor. Strict compliance requirements. Long sales cycle.',      'd1000000-0000-0000-0000-000000000001'),
    ('a1000000-0000-0000-0000-000000000010', 'BrightPath Senior Living',    'Healthcare',    'www.brightpathsenior.com',  'medium',     '600 Sunset Dr, Phoenix AZ',                '480-555-1000', 'Senior care facilities, 8 locations. Need patient and staff management.',    'd1000000-0000-0000-0000-000000000001');

-- ------------------------------------------------------------
-- Contacts — role values match the contact_roles lookup
-- (Champion, Decision Maker, Influencer, User, Gatekeeper, Blocker)
-- ------------------------------------------------------------
INSERT INTO module_cj_crm.contacts (id, company_id, first_name, last_name, email, phone, title, source, status, role, notes, owner_id) VALUES
    ('b1000000-0000-0000-0000-000000000001', 'a1000000-0000-0000-0000-000000000001', 'Sarah',          'Chen',       'schen@meridianhealth.com',         '512-555-0101', 'CTO',                                'referral',      'active', 'Champion',       'Technical decision maker. Prefers email. Met at HIMSS conference.', 'd1000000-0000-0000-0000-000000000001'),
    ('b1000000-0000-0000-0000-000000000002', 'a1000000-0000-0000-0000-000000000001', 'Michael',        'Rodriguez',  'mrodriguez@meridianhealth.com',    '512-555-0102', 'VP of Operations',                   'referral',      'active', 'Decision Maker', 'Budget holder. Very data-driven.',                                  'd1000000-0000-0000-0000-000000000001'),
    ('b1000000-0000-0000-0000-000000000003', 'a1000000-0000-0000-0000-000000000002', 'James',          'Patterson',  'jpatterson@coastallogistics.com',  '843-555-0201', 'CEO',                                'cold_outreach', 'active', 'Decision Maker', 'Founder. Hands-on, wants to see demos.',                            'd1000000-0000-0000-0000-000000000002'),
    ('b1000000-0000-0000-0000-000000000004', 'a1000000-0000-0000-0000-000000000002', 'Lisa',           'Wang',       'lwang@coastallogistics.com',       '843-555-0202', 'Director of IT',                     'cold_outreach', 'active', 'Champion',       'Technical evaluator. Concerned about integration.',                 'd1000000-0000-0000-0000-000000000002'),
    ('b1000000-0000-0000-0000-000000000005', 'a1000000-0000-0000-0000-000000000003', 'Robert',         'Blackwell',  'rblackwell@pinnaclefa.com',        '212-555-0301', 'Managing Partner',                   'event',         'active', 'Decision Maker', 'Met at fintech conference. Interested in client portal.',           'd1000000-0000-0000-0000-000000000003'),
    ('b1000000-0000-0000-0000-000000000006', 'a1000000-0000-0000-0000-000000000004', 'Amanda',         'Torres',     'atorres@terraformbuilds.com',      '303-555-0401', 'VP of Technology',                   'inbound',       'active', 'Champion',       'Came through website. Urgent need for project tracking.',           'd1000000-0000-0000-0000-000000000002'),
    ('b1000000-0000-0000-0000-000000000007', 'a1000000-0000-0000-0000-000000000004', 'David',          'Kim',        'dkim@terraformbuilds.com',         '303-555-0402', 'Project Manager',                    'inbound',       'active', 'User',           'End user champion. Will drive adoption.',                           'd1000000-0000-0000-0000-000000000002'),
    ('b1000000-0000-0000-0000-000000000008', 'a1000000-0000-0000-0000-000000000005', 'Jennifer',       'Okafor',     'jokafor@novabright.edu',           '503-555-0501', 'Head of Product',                    'website',       'active', 'Decision Maker', 'Exploring admin tool options. Budget approved for Q2.',             'd1000000-0000-0000-0000-000000000002'),
    ('b1000000-0000-0000-0000-000000000009', 'a1000000-0000-0000-0000-000000000006', 'Thomas',         'Mueller',    'tmueller@apexmfg.com',             '313-555-0601', 'CIO',                                'referral',      'active', 'Champion',       'Referred by Meridian Health. Long evaluation process.',             'd1000000-0000-0000-0000-000000000001'),
    ('b1000000-0000-0000-0000-000000000010', 'a1000000-0000-0000-0000-000000000006', 'Patricia',       'Johnson',    'pjohnson@apexmfg.com',             '313-555-0602', 'Director of Manufacturing Systems',  'referral',      'active', 'Influencer',     'Technical influencer. Wants API access.',                           'd1000000-0000-0000-0000-000000000001'),
    ('b1000000-0000-0000-0000-000000000011', 'a1000000-0000-0000-0000-000000000007', 'Marcus',         'Green',      'mgreen@greenleaforganics.com',     '828-555-0701', 'Founder & CEO',                      'event',         'active', 'Decision Maker', 'Passionate about technology. Small team, fast decisions.',          'd1000000-0000-0000-0000-000000000003'),
    ('b1000000-0000-0000-0000-000000000012', 'a1000000-0000-0000-0000-000000000008', 'Rachel',         'Santos',     'rsantos@velocitysports.com',       '310-555-0801', 'Head of Engineering',                'inbound',       'active', 'Champion',       'Needs real-time data dashboards for live events.',                  'd1000000-0000-0000-0000-000000000002'),
    ('b1000000-0000-0000-0000-000000000013', 'a1000000-0000-0000-0000-000000000009', 'Colonel William','Hayes',      'whayes@sentineldefense.com',       '703-555-0901', 'Program Director',                   'cold_outreach', 'active', 'Decision Maker', 'Government procurement process. 6-12 month cycle.',                 'd1000000-0000-0000-0000-000000000001'),
    ('b1000000-0000-0000-0000-000000000014', 'a1000000-0000-0000-0000-000000000009', 'Diana',          'Frost',      'dfrost@sentineldefense.com',       '703-555-0902', 'Compliance Officer',                 'cold_outreach', 'active', 'Influencer',     'Needs FedRAMP compliance documentation.',                           'd1000000-0000-0000-0000-000000000001'),
    ('b1000000-0000-0000-0000-000000000015', 'a1000000-0000-0000-0000-000000000010', 'Kevin',          'Patel',      'kpatel@brightpathsenior.com',      '480-555-1001', 'Director of Operations',             'website',       'active', 'Decision Maker', 'Managing rapid expansion. Needs scalable tools.',                   'd1000000-0000-0000-0000-000000000001'),
    ('b1000000-0000-0000-0000-000000000016', NULL,                                    'Emily',          'Chang',      'emily.chang@gmail.com',            '415-555-2001', 'Freelance Consultant',               'event',         'active', NULL,             'Independent consultant. Potential reseller partner.',               NULL),
    ('b1000000-0000-0000-0000-000000000017', NULL,                                    'Alex',           'Rivera',     'alex.rivera@outlook.com',          '305-555-2002', 'Startup Founder',                    'inbound',       'active', NULL,             'Pre-revenue startup. Interested but no budget yet.',                NULL),
    ('b1000000-0000-0000-0000-000000000018', 'a1000000-0000-0000-0000-000000000001', 'Dr. Karen',      'Williams',   'kwilliams@meridianhealth.com',     '512-555-0103', 'Chief Medical Officer',              'referral',      'active', 'Influencer',     'Clinical perspective. Wants patient-facing tools.',                 'd1000000-0000-0000-0000-000000000001');

-- ------------------------------------------------------------
-- Deals — stage_id resolved by name, owner_id + free-text owner.
-- Stage names match 002_seed_stages: Lead, Qualified, Demo,
-- Proposal, Negotiation, Won, Lost.
-- ------------------------------------------------------------
INSERT INTO module_cj_crm.deals (id, title, company_id, stage_id, value, probability, expected_close, owner, owner_id, source, notes) VALUES
    ('c1000000-0000-0000-0000-000000000001', 'Meridian Health — Enterprise Platform', 'a1000000-0000-0000-0000-000000000001', (SELECT id FROM module_cj_crm.deal_stages WHERE name = 'Negotiation'), 285000.00, 75,  '2026-05-15', 'Jim McNeely',    'd1000000-0000-0000-0000-000000000001', 'referral',      'Multi-facility deployment. Negotiating enterprise pricing and SLA terms.'),
    ('c1000000-0000-0000-0000-000000000002', 'Coastal Logistics — Operations Suite',  'a1000000-0000-0000-0000-000000000002', (SELECT id FROM module_cj_crm.deal_stages WHERE name = 'Proposal'),     95000.00, 60, '2026-04-30', 'Sarah Mitchell', 'd1000000-0000-0000-0000-000000000002', 'cold_outreach', 'Proposal sent last week. Competing with custom development option.'),
    ('c1000000-0000-0000-0000-000000000003', 'Pinnacle FA — Client Portal',           'a1000000-0000-0000-0000-000000000003', (SELECT id FROM module_cj_crm.deal_stages WHERE name = 'Qualified'),    45000.00, 40, '2026-06-30', 'Marcus Kim',     'd1000000-0000-0000-0000-000000000003', 'event',         'Early stage. Need to demonstrate compliance capabilities.'),
    ('c1000000-0000-0000-0000-000000000004', 'TerraForm — Project Management',        'a1000000-0000-0000-0000-000000000004', (SELECT id FROM module_cj_crm.deal_stages WHERE name = 'Won'),         120000.00, 100, '2026-03-01', 'Sarah Mitchell', 'd1000000-0000-0000-0000-000000000002', 'inbound',       'CLOSED! Annual contract signed. Implementation starting next month.'),
    ('c1000000-0000-0000-0000-000000000005', 'NovaBright — Admin Platform',           'a1000000-0000-0000-0000-000000000005', (SELECT id FROM module_cj_crm.deal_stages WHERE name = 'Proposal'),     78000.00, 55, '2026-05-31', 'Sarah Mitchell', 'd1000000-0000-0000-0000-000000000002', 'website',       'Strong interest. Budget approved. Decision expected in 4 weeks.'),
    ('c1000000-0000-0000-0000-000000000006', 'Apex Manufacturing — Modernization',    'a1000000-0000-0000-0000-000000000006', (SELECT id FROM module_cj_crm.deal_stages WHERE name = 'Qualified'),   350000.00, 30, '2026-09-30', 'Jim McNeely',    'd1000000-0000-0000-0000-000000000001', 'referral',      'Huge opportunity. Long evaluation. CIO is champion but board approval needed.'),
    ('c1000000-0000-0000-0000-000000000007', 'Greenleaf — Operations Dashboard',      'a1000000-0000-0000-0000-000000000007', (SELECT id FROM module_cj_crm.deal_stages WHERE name = 'Won'),          28000.00, 100, '2026-02-15', 'Marcus Kim',     'd1000000-0000-0000-0000-000000000003', 'event',         'CLOSED! Small but enthusiastic customer. Great reference potential.'),
    ('c1000000-0000-0000-0000-000000000008', 'Velocity Sports — Real-time Dashboards','a1000000-0000-0000-0000-000000000008', (SELECT id FROM module_cj_crm.deal_stages WHERE name = 'Lead'),         65000.00, 20, '2026-07-31', 'Sarah Mitchell', 'd1000000-0000-0000-0000-000000000002', 'inbound',       'Early conversations. Need to prove real-time capability.'),
    ('c1000000-0000-0000-0000-000000000009', 'Sentinel Defense — Secure Platform',    'a1000000-0000-0000-0000-000000000009', (SELECT id FROM module_cj_crm.deal_stages WHERE name = 'Lead'),        500000.00, 15, '2027-01-31', 'Jim McNeely',    'd1000000-0000-0000-0000-000000000001', 'cold_outreach', 'Massive opportunity. Need FedRAMP. 12+ month cycle.'),
    ('c1000000-0000-0000-0000-000000000010', 'BrightPath — Care Management',          'a1000000-0000-0000-0000-000000000010', (SELECT id FROM module_cj_crm.deal_stages WHERE name = 'Negotiation'), 155000.00, 70, '2026-04-15', 'Jim McNeely',    'd1000000-0000-0000-0000-000000000001', 'website',       'Strong fit. Negotiating multi-year terms and implementation timeline.'),
    ('c1000000-0000-0000-0000-000000000011', 'Meridian Health — Analytics Add-on',    'a1000000-0000-0000-0000-000000000001', (SELECT id FROM module_cj_crm.deal_stages WHERE name = 'Proposal'),     75000.00, 50, '2026-06-15', 'Jim McNeely',    'd1000000-0000-0000-0000-000000000001', 'referral',      'Expansion opportunity from main deal. Advanced analytics module.'),
    ('c1000000-0000-0000-0000-000000000012', 'Coastal Logistics — Phase 2 Expansion', 'a1000000-0000-0000-0000-000000000002', (SELECT id FROM module_cj_crm.deal_stages WHERE name = 'Lead'),        140000.00, 25, '2026-08-31', 'Sarah Mitchell', 'd1000000-0000-0000-0000-000000000002', 'cold_outreach', 'Dependent on Phase 1 success. Warehouse automation integration.'),
    ('c1000000-0000-0000-0000-000000000013', 'TerraForm — Mobile Extension',          'a1000000-0000-0000-0000-000000000004', (SELECT id FROM module_cj_crm.deal_stages WHERE name = 'Qualified'),    55000.00, 45, '2026-06-30', 'Marcus Kim',     'd1000000-0000-0000-0000-000000000003', 'inbound',       'Add-on to existing contract. Field workers need mobile access.');

-- ------------------------------------------------------------
-- Deal-Contact relationships — role values match contact_roles
-- ------------------------------------------------------------
INSERT INTO module_cj_crm.deal_contacts (deal_id, contact_id, role) VALUES
    ('c1000000-0000-0000-0000-000000000001', 'b1000000-0000-0000-0000-000000000001', 'Champion'),
    ('c1000000-0000-0000-0000-000000000001', 'b1000000-0000-0000-0000-000000000002', 'Decision Maker'),
    ('c1000000-0000-0000-0000-000000000001', 'b1000000-0000-0000-0000-000000000018', 'Influencer'),
    ('c1000000-0000-0000-0000-000000000002', 'b1000000-0000-0000-0000-000000000003', 'Decision Maker'),
    ('c1000000-0000-0000-0000-000000000002', 'b1000000-0000-0000-0000-000000000004', 'Champion'),
    ('c1000000-0000-0000-0000-000000000003', 'b1000000-0000-0000-0000-000000000005', 'Decision Maker'),
    ('c1000000-0000-0000-0000-000000000004', 'b1000000-0000-0000-0000-000000000006', 'Champion'),
    ('c1000000-0000-0000-0000-000000000004', 'b1000000-0000-0000-0000-000000000007', 'User'),
    ('c1000000-0000-0000-0000-000000000005', 'b1000000-0000-0000-0000-000000000008', 'Decision Maker'),
    ('c1000000-0000-0000-0000-000000000006', 'b1000000-0000-0000-0000-000000000009', 'Champion'),
    ('c1000000-0000-0000-0000-000000000006', 'b1000000-0000-0000-0000-000000000010', 'Influencer'),
    ('c1000000-0000-0000-0000-000000000007', 'b1000000-0000-0000-0000-000000000011', 'Decision Maker'),
    ('c1000000-0000-0000-0000-000000000008', 'b1000000-0000-0000-0000-000000000012', 'Champion'),
    ('c1000000-0000-0000-0000-000000000009', 'b1000000-0000-0000-0000-000000000013', 'Decision Maker'),
    ('c1000000-0000-0000-0000-000000000009', 'b1000000-0000-0000-0000-000000000014', 'Influencer'),
    ('c1000000-0000-0000-0000-000000000010', 'b1000000-0000-0000-0000-000000000015', 'Decision Maker'),
    ('c1000000-0000-0000-0000-000000000011', 'b1000000-0000-0000-0000-000000000001', 'Champion'),
    ('c1000000-0000-0000-0000-000000000012', 'b1000000-0000-0000-0000-000000000004', 'Champion'),
    ('c1000000-0000-0000-0000-000000000013', 'b1000000-0000-0000-0000-000000000006', 'Champion');

-- ------------------------------------------------------------
-- Activities — owner_id matches the owning deal's owner_id
-- ------------------------------------------------------------
INSERT INTO module_cj_crm.activities (type, contact_id, deal_id, company_id, subject, description, date, duration, completed, owner_id) VALUES
    -- Meridian Health (Jim)
    ('email',   'b1000000-0000-0000-0000-000000000001', 'c1000000-0000-0000-0000-000000000001', 'a1000000-0000-0000-0000-000000000001', 'Initial outreach',           'Sent introduction email after HIMSS conference meeting. Outlined platform capabilities.',                          '2026-01-15 09:00:00', NULL, true,  'd1000000-0000-0000-0000-000000000001'),
    ('call',    'b1000000-0000-0000-0000-000000000001', 'c1000000-0000-0000-0000-000000000001', 'a1000000-0000-0000-0000-000000000001', 'Discovery call',             'Discussed current pain points. Legacy system costing them $2M/year in maintenance. Need HIPAA compliance.',        '2026-01-22 14:00:00', 45,   true,  'd1000000-0000-0000-0000-000000000001'),
    ('meeting', 'b1000000-0000-0000-0000-000000000002', 'c1000000-0000-0000-0000-000000000001', 'a1000000-0000-0000-0000-000000000001', 'Executive demo',             'Full platform demo for VP Ops and CTO. Very positive response. Asked about SSO and audit logging.',                '2026-02-05 10:00:00', 90,   true,  'd1000000-0000-0000-0000-000000000001'),
    ('email',   'b1000000-0000-0000-0000-000000000001', 'c1000000-0000-0000-0000-000000000001', 'a1000000-0000-0000-0000-000000000001', 'Technical requirements doc', 'Sent detailed technical requirements questionnaire. Sarah will coordinate with IT team.',                          '2026-02-12 11:00:00', NULL, true,  'd1000000-0000-0000-0000-000000000001'),
    ('call',    'b1000000-0000-0000-0000-000000000002', 'c1000000-0000-0000-0000-000000000001', 'a1000000-0000-0000-0000-000000000001', 'Pricing discussion',         'Michael wants enterprise pricing with volume discount. Discussed 3-year commitment option.',                       '2026-03-01 15:00:00', 30,   true,  'd1000000-0000-0000-0000-000000000001'),
    ('note',    'b1000000-0000-0000-0000-000000000001', 'c1000000-0000-0000-0000-000000000001', 'a1000000-0000-0000-0000-000000000001', 'Contract review',            'Legal team reviewing contract. Sarah says expect 2-3 week turnaround. Looking good.',                              '2026-03-15 09:00:00', NULL, true,  'd1000000-0000-0000-0000-000000000001'),
    ('task',    NULL,                                    'c1000000-0000-0000-0000-000000000001', 'a1000000-0000-0000-0000-000000000001', 'Follow up on contract status','Check in with Sarah on legal review progress.',                                                                    '2026-04-01 09:00:00', NULL, false, 'd1000000-0000-0000-0000-000000000001'),

    -- Coastal Logistics (Sarah)
    ('email',   'b1000000-0000-0000-0000-000000000003', 'c1000000-0000-0000-0000-000000000002', 'a1000000-0000-0000-0000-000000000002', 'Cold outreach',                  'Targeted outreach based on LinkedIn activity about supply chain challenges.',                                  '2026-02-01 10:00:00', NULL, true,  'd1000000-0000-0000-0000-000000000002'),
    ('call',    'b1000000-0000-0000-0000-000000000003', 'c1000000-0000-0000-0000-000000000002', 'a1000000-0000-0000-0000-000000000002', 'Intro call with CEO',            'James very interested. Company growing 40% YoY, systems can''t keep up. Wants demo next week.',                '2026-02-08 11:00:00', 25,   true,  'd1000000-0000-0000-0000-000000000002'),
    ('meeting', 'b1000000-0000-0000-0000-000000000004', 'c1000000-0000-0000-0000-000000000002', 'a1000000-0000-0000-0000-000000000002', 'Technical deep dive',            'Lisa had detailed questions about API integration with their WMS. Positive but cautious.',                     '2026-02-20 14:00:00', 60,   true,  'd1000000-0000-0000-0000-000000000002'),
    ('email',   'b1000000-0000-0000-0000-000000000003', 'c1000000-0000-0000-0000-000000000002', 'a1000000-0000-0000-0000-000000000002', 'Proposal sent',                  'Sent comprehensive proposal with ROI analysis. Highlighted 30% efficiency gains.',                             '2026-03-10 09:00:00', NULL, true,  'd1000000-0000-0000-0000-000000000002'),
    ('task',    'b1000000-0000-0000-0000-000000000003', 'c1000000-0000-0000-0000-000000000002', 'a1000000-0000-0000-0000-000000000002', 'Schedule proposal review meeting','Need to get James and Lisa together to review proposal.',                                                      '2026-03-25 09:00:00', NULL, false, 'd1000000-0000-0000-0000-000000000002'),

    -- TerraForm (Sarah, closed won)
    ('email',   'b1000000-0000-0000-0000-000000000006', 'c1000000-0000-0000-0000-000000000004', 'a1000000-0000-0000-0000-000000000004', 'Inbound inquiry',            'Amanda found us through Google. Needs project tracking urgently for government contracts.',                       '2025-12-01 08:00:00', NULL, true,  'd1000000-0000-0000-0000-000000000002'),
    ('call',    'b1000000-0000-0000-0000-000000000006', 'c1000000-0000-0000-0000-000000000004', 'a1000000-0000-0000-0000-000000000004', 'Requirements gathering',     'Detailed requirements call. Government compliance, multi-project views, Gantt charts.',                            '2025-12-05 10:00:00', 60,   true,  'd1000000-0000-0000-0000-000000000002'),
    ('meeting', 'b1000000-0000-0000-0000-000000000007', 'c1000000-0000-0000-0000-000000000004', 'a1000000-0000-0000-0000-000000000004', 'Live build demo',            'Built a project dashboard LIVE in front of David. His jaw dropped. "This changes everything."',                    '2025-12-15 13:00:00', 45,   true,  'd1000000-0000-0000-0000-000000000002'),
    ('email',   'b1000000-0000-0000-0000-000000000006', 'c1000000-0000-0000-0000-000000000004', 'a1000000-0000-0000-0000-000000000004', 'Proposal and pricing',       'Sent proposal. Amanda said pricing was "very reasonable" compared to alternatives.',                               '2025-12-20 09:00:00', NULL, true,  'd1000000-0000-0000-0000-000000000002'),
    ('note',    'b1000000-0000-0000-0000-000000000006', 'c1000000-0000-0000-0000-000000000004', 'a1000000-0000-0000-0000-000000000004', 'Deal closed!',               'Contract signed! 12-month annual agreement. Implementation kickoff scheduled for March.',                         '2026-02-28 16:00:00', NULL, true,  'd1000000-0000-0000-0000-000000000002'),

    -- Greenleaf (Marcus, closed won)
    ('call',    'b1000000-0000-0000-0000-000000000011', 'c1000000-0000-0000-0000-000000000007', 'a1000000-0000-0000-0000-000000000007', 'Intro call',                 'Marcus wants inventory and order tracking. Currently using spreadsheets. Quick decision maker.',                   '2026-01-10 11:00:00', 20,   true,  'd1000000-0000-0000-0000-000000000003'),
    ('meeting', 'b1000000-0000-0000-0000-000000000011', 'c1000000-0000-0000-0000-000000000007', 'a1000000-0000-0000-0000-000000000007', 'Demo and sign-up',           'Showed the platform, Marcus signed up on the spot. "This is exactly what I need."',                                '2026-01-18 14:00:00', 30,   true,  'd1000000-0000-0000-0000-000000000003'),
    ('note',    'b1000000-0000-0000-0000-000000000011', 'c1000000-0000-0000-0000-000000000007', 'a1000000-0000-0000-0000-000000000007', 'Onboarding complete',        'Marcus and team fully onboarded. Already building custom dashboards. Great reference customer.',                   '2026-02-15 10:00:00', NULL, true,  'd1000000-0000-0000-0000-000000000003'),

    -- BrightPath (Jim)
    ('email',   'b1000000-0000-0000-0000-000000000015', 'c1000000-0000-0000-0000-000000000010', 'a1000000-0000-0000-0000-000000000010', 'Website inquiry response',   'Kevin submitted a form on our site. Responded within 1 hour.',                                                     '2026-02-10 14:00:00', NULL, true,  'd1000000-0000-0000-0000-000000000001'),
    ('call',    'b1000000-0000-0000-0000-000000000015', 'c1000000-0000-0000-0000-000000000010', 'a1000000-0000-0000-0000-000000000010', 'Discovery call',             'Managing 8 facilities, expanding to 12. Need centralized resident and staff management.',                          '2026-02-15 10:00:00', 40,   true,  'd1000000-0000-0000-0000-000000000001'),
    ('meeting', 'b1000000-0000-0000-0000-000000000015', 'c1000000-0000-0000-0000-000000000010', 'a1000000-0000-0000-0000-000000000010', 'On-site demo',               'Visited BrightPath HQ. Demo went extremely well. Kevin wants to move fast.',                                       '2026-03-01 09:00:00', 120,  true,  'd1000000-0000-0000-0000-000000000001'),
    ('email',   'b1000000-0000-0000-0000-000000000015', 'c1000000-0000-0000-0000-000000000010', 'a1000000-0000-0000-0000-000000000010', 'Contract terms discussion',  'Sent contract draft. Kevin reviewing with their legal. Expects quick turnaround.',                                 '2026-03-10 11:00:00', NULL, true,  'd1000000-0000-0000-0000-000000000001'),
    ('task',    'b1000000-0000-0000-0000-000000000015', 'c1000000-0000-0000-0000-000000000010', 'a1000000-0000-0000-0000-000000000010', 'Send implementation timeline','Kevin asked for detailed implementation plan with milestones.',                                                    '2026-03-20 09:00:00', NULL, false, 'd1000000-0000-0000-0000-000000000001'),

    -- Apex Manufacturing (Jim)
    ('email',   'b1000000-0000-0000-0000-000000000009', 'c1000000-0000-0000-0000-000000000006', 'a1000000-0000-0000-0000-000000000006', 'Referral introduction',      'Sarah Chen from Meridian introduced us. Thomas wants to modernize manufacturing systems.',                         '2026-02-20 09:00:00', NULL, true,  'd1000000-0000-0000-0000-000000000001'),
    ('call',    'b1000000-0000-0000-0000-000000000009', 'c1000000-0000-0000-0000-000000000006', 'a1000000-0000-0000-0000-000000000006', 'Initial assessment',         '15 legacy systems need consolidation. $350K budget approved but board sign-off required.',                         '2026-03-05 14:00:00', 55,   true,  'd1000000-0000-0000-0000-000000000001'),
    ('note',    'b1000000-0000-0000-0000-000000000010', 'c1000000-0000-0000-0000-000000000006', 'a1000000-0000-0000-0000-000000000006', 'Technical evaluation',       'Patricia wants API documentation and security audit results before proceeding.',                                   '2026-03-15 11:00:00', NULL, true,  'd1000000-0000-0000-0000-000000000001'),

    -- Sentinel Defense (Jim)
    ('email',   'b1000000-0000-0000-0000-000000000013', 'c1000000-0000-0000-0000-000000000009', 'a1000000-0000-0000-0000-000000000009', 'Initial contact',            'Cold outreach to Col. Hayes. Referenced our compliance capabilities.',                                             '2026-03-01 08:00:00', NULL, true,  'd1000000-0000-0000-0000-000000000001'),
    ('call',    'b1000000-0000-0000-0000-000000000013', 'c1000000-0000-0000-0000-000000000009', 'a1000000-0000-0000-0000-000000000009', 'Preliminary discussion',     'Interested but need FedRAMP authorization. Long procurement process. Worth the wait — $500K+ deal.',                '2026-03-20 15:00:00', 35,   true,  'd1000000-0000-0000-0000-000000000001');

-- ------------------------------------------------------------
-- Sanity check: any deal that failed to resolve a stage?
-- ------------------------------------------------------------
DO $$
DECLARE
    bad_count int;
BEGIN
    SELECT count(*) INTO bad_count FROM module_cj_crm.deals WHERE stage_id IS NULL;
    IF bad_count > 0 THEN
        RAISE EXCEPTION 'Demo seed: % deal(s) have NULL stage_id — check that 002_seed_stages.sql has run.', bad_count;
    END IF;
END $$;

COMMIT;
