-- ============================================================
-- DATABASE: crm_demo
-- CRM module — a connected data source in Conjure
-- Run these in the crm_demo database, not conjure_demo
-- ============================================================

CREATE TABLE companies (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name        text NOT NULL,
    industry    text,
    website     text,
    size        text,          -- 'startup', 'small', 'medium', 'enterprise'
    address     text,
    phone       text,
    notes       text,
    created_at  timestamptz DEFAULT now()
);

CREATE TABLE contacts (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id  uuid REFERENCES companies(id),
    first_name  text NOT NULL,
    last_name   text NOT NULL,
    email       text,
    phone       text,
    title       text,
    source      text,          -- 'inbound', 'referral', 'cold_outreach', 'event', 'website'
    status      text NOT NULL DEFAULT 'active',  -- 'active', 'inactive', 'do_not_contact'
    notes       text,
    created_at  timestamptz DEFAULT now()
);

CREATE INDEX idx_contacts_company ON contacts(company_id);

CREATE TABLE deal_stages (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name        text NOT NULL,
    sort_order  int NOT NULL DEFAULT 0,
    color       text,
    is_terminal boolean NOT NULL DEFAULT false,
    created_at  timestamptz DEFAULT now()
);

CREATE TABLE deals (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    title           text NOT NULL,
    company_id      uuid REFERENCES companies(id),
    stage_id        uuid NOT NULL REFERENCES deal_stages(id),
    value           numeric(12,2),
    probability     int DEFAULT 50,          -- 0-100
    expected_close  date,
    owner           text,
    source          text,
    lost_reason     text,
    notes           text,
    created_at      timestamptz DEFAULT now(),
    updated_at      timestamptz DEFAULT now()
);

CREATE INDEX idx_deals_company ON deals(company_id);
CREATE INDEX idx_deals_stage ON deals(stage_id);

CREATE TABLE deal_contacts (
    deal_id     uuid NOT NULL REFERENCES deals(id) ON DELETE CASCADE,
    contact_id  uuid NOT NULL REFERENCES contacts(id) ON DELETE CASCADE,
    role        text,          -- 'decision_maker', 'champion', 'influencer', 'user'
    PRIMARY KEY (deal_id, contact_id)
);

CREATE TABLE activities (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    type        text NOT NULL,  -- 'call', 'email', 'meeting', 'note', 'task'
    contact_id  uuid REFERENCES contacts(id),
    deal_id     uuid REFERENCES deals(id),
    company_id  uuid REFERENCES companies(id),
    subject     text NOT NULL,
    description text,
    date        timestamptz NOT NULL DEFAULT now(),
    duration    int,            -- minutes, for calls/meetings
    completed   boolean NOT NULL DEFAULT true,
    created_at  timestamptz DEFAULT now()
);

CREATE INDEX idx_activities_contact ON activities(contact_id);
CREATE INDEX idx_activities_deal ON activities(deal_id);
CREATE INDEX idx_activities_date ON activities(date DESC);


-- ============================================================
-- SEED DATA
-- ============================================================

-- Deal stages
INSERT INTO deal_stages (name, sort_order, color, is_terminal) VALUES
    ('Lead', 1, '#64748b', false),
    ('Qualified', 2, '#3b82f6', false),
    ('Proposal', 3, '#a855f7', false),
    ('Negotiation', 4, '#f59e0b', false),
    ('Closed Won', 5, '#22c55e', true),
    ('Closed Lost', 6, '#ef4444', true);

-- Companies
INSERT INTO companies (id, name, industry, website, size, address, phone, notes) VALUES
    ('a1000000-0000-0000-0000-000000000001', 'Meridian Health Systems', 'Healthcare', 'www.meridianhealth.com', 'enterprise', '500 Medical Center Dr, Austin TX', '512-555-0100', 'Large hospital network, 12 facilities. IT modernization initiative underway.'),
    ('a1000000-0000-0000-0000-000000000002', 'Coastal Logistics Group', 'Logistics', 'www.coastallogistics.com', 'medium', '200 Harbor Blvd, Charleston SC', '843-555-0200', 'Regional shipping and warehousing. Growing fast, expanding to 3 new states.'),
    ('a1000000-0000-0000-0000-000000000003', 'Pinnacle Financial Advisors', 'Finance', 'www.pinnaclefa.com', 'small', '100 Wall St, Suite 400, New York NY', '212-555-0300', 'Boutique wealth management firm. High-touch clients.'),
    ('a1000000-0000-0000-0000-000000000004', 'TerraForm Construction', 'Construction', 'www.terraformbuilds.com', 'medium', '750 Industrial Pkwy, Denver CO', '303-555-0400', 'Commercial construction, government contracts. Need better project tracking.'),
    ('a1000000-0000-0000-0000-000000000005', 'NovaBright Education', 'Education', 'www.novabright.edu', 'medium', '300 Campus Way, Portland OR', '503-555-0500', 'Online learning platform, 50K students. Looking for admin tools.'),
    ('a1000000-0000-0000-0000-000000000006', 'Apex Manufacturing', 'Manufacturing', 'www.apexmfg.com', 'enterprise', '1200 Factory Rd, Detroit MI', '313-555-0600', 'Auto parts manufacturer. Legacy systems, need modernization.'),
    ('a1000000-0000-0000-0000-000000000007', 'Greenleaf Organics', 'Agriculture', 'www.greenleaforganics.com', 'small', '45 Farm Rd, Asheville NC', '828-555-0700', 'Organic food distributor. Fast growing, D2C and wholesale.'),
    ('a1000000-0000-0000-0000-000000000008', 'Velocity Sports Media', 'Media', 'www.velocitysports.com', 'small', '900 Broadcast Ave, Los Angeles CA', '310-555-0800', 'Sports content platform. Need real-time dashboards.'),
    ('a1000000-0000-0000-0000-000000000009', 'Sentinel Defense Corp', 'Defense', 'www.sentineldefense.com', 'enterprise', '1 Pentagon Way, Arlington VA', '703-555-0900', 'Defense contractor. Strict compliance requirements. Long sales cycle.'),
    ('a1000000-0000-0000-0000-000000000010', 'BrightPath Senior Living', 'Healthcare', 'www.brightpathsenior.com', 'medium', '600 Sunset Dr, Phoenix AZ', '480-555-1000', 'Senior care facilities, 8 locations. Need patient and staff management.');

-- Contacts
INSERT INTO contacts (id, company_id, first_name, last_name, email, phone, title, source, status, notes) VALUES
    ('b1000000-0000-0000-0000-000000000001', 'a1000000-0000-0000-0000-000000000001', 'Sarah', 'Chen', 'schen@meridianhealth.com', '512-555-0101', 'CTO', 'referral', 'active', 'Technical decision maker. Prefers email. Met at HIMSS conference.'),
    ('b1000000-0000-0000-0000-000000000002', 'a1000000-0000-0000-0000-000000000001', 'Michael', 'Rodriguez', 'mrodriguez@meridianhealth.com', '512-555-0102', 'VP of Operations', 'referral', 'active', 'Budget holder. Very data-driven.'),
    ('b1000000-0000-0000-0000-000000000003', 'a1000000-0000-0000-0000-000000000002', 'James', 'Patterson', 'jpatterson@coastallogistics.com', '843-555-0201', 'CEO', 'cold_outreach', 'active', 'Founder. Hands-on, wants to see demos.'),
    ('b1000000-0000-0000-0000-000000000004', 'a1000000-0000-0000-0000-000000000002', 'Lisa', 'Wang', 'lwang@coastallogistics.com', '843-555-0202', 'Director of IT', 'cold_outreach', 'active', 'Technical evaluator. Concerned about integration.'),
    ('b1000000-0000-0000-0000-000000000005', 'a1000000-0000-0000-0000-000000000003', 'Robert', 'Blackwell', 'rblackwell@pinnaclefa.com', '212-555-0301', 'Managing Partner', 'event', 'active', 'Met at fintech conference. Interested in client portal.'),
    ('b1000000-0000-0000-0000-000000000006', 'a1000000-0000-0000-0000-000000000004', 'Amanda', 'Torres', 'atorres@terraformbuilds.com', '303-555-0401', 'VP of Technology', 'inbound', 'active', 'Came through website. Urgent need for project tracking.'),
    ('b1000000-0000-0000-0000-000000000007', 'a1000000-0000-0000-0000-000000000004', 'David', 'Kim', 'dkim@terraformbuilds.com', '303-555-0402', 'Project Manager', 'inbound', 'active', 'End user champion. Will drive adoption.'),
    ('b1000000-0000-0000-0000-000000000008', 'a1000000-0000-0000-0000-000000000005', 'Jennifer', 'Okafor', 'jokafor@novabright.edu', '503-555-0501', 'Head of Product', 'website', 'active', 'Exploring admin tool options. Budget approved for Q2.'),
    ('b1000000-0000-0000-0000-000000000009', 'a1000000-0000-0000-0000-000000000006', 'Thomas', 'Mueller', 'tmueller@apexmfg.com', '313-555-0601', 'CIO', 'referral', 'active', 'Referred by Meridian Health. Long evaluation process.'),
    ('b1000000-0000-0000-0000-000000000010', 'a1000000-0000-0000-0000-000000000006', 'Patricia', 'Johnson', 'pjohnson@apexmfg.com', '313-555-0602', 'Director of Manufacturing Systems', 'referral', 'active', 'Technical influencer. Wants API access.'),
    ('b1000000-0000-0000-0000-000000000011', 'a1000000-0000-0000-0000-000000000007', 'Marcus', 'Green', 'mgreen@greenleaforganics.com', '828-555-0701', 'Founder & CEO', 'event', 'active', 'Passionate about technology. Small team, fast decisions.'),
    ('b1000000-0000-0000-0000-000000000012', 'a1000000-0000-0000-0000-000000000008', 'Rachel', 'Santos', 'rsantos@velocitysports.com', '310-555-0801', 'Head of Engineering', 'inbound', 'active', 'Needs real-time data dashboards for live events.'),
    ('b1000000-0000-0000-0000-000000000013', 'a1000000-0000-0000-0000-000000000009', 'Colonel William', 'Hayes', 'whayes@sentineldefense.com', '703-555-0901', 'Program Director', 'cold_outreach', 'active', 'Government procurement process. 6-12 month cycle.'),
    ('b1000000-0000-0000-0000-000000000014', 'a1000000-0000-0000-0000-000000000009', 'Diana', 'Frost', 'dfrost@sentineldefense.com', '703-555-0902', 'Compliance Officer', 'cold_outreach', 'active', 'Needs FedRAMP compliance documentation.'),
    ('b1000000-0000-0000-0000-000000000015', 'a1000000-0000-0000-0000-000000000010', 'Kevin', 'Patel', 'kpatel@brightpathsenior.com', '480-555-1001', 'Director of Operations', 'website', 'active', 'Managing rapid expansion. Needs scalable tools.'),
    ('b1000000-0000-0000-0000-000000000016', NULL, 'Emily', 'Chang', 'emily.chang@gmail.com', '415-555-2001', 'Freelance Consultant', 'event', 'active', 'Independent consultant. Potential reseller partner.'),
    ('b1000000-0000-0000-0000-000000000017', NULL, 'Alex', 'Rivera', 'alex.rivera@outlook.com', '305-555-2002', 'Startup Founder', 'inbound', 'active', 'Pre-revenue startup. Interested but no budget yet.'),
    ('b1000000-0000-0000-0000-000000000018', 'a1000000-0000-0000-0000-000000000001', 'Dr. Karen', 'Williams', 'kwilliams@meridianhealth.com', '512-555-0103', 'Chief Medical Officer', 'referral', 'active', 'Clinical perspective. Wants patient-facing tools.');

-- Deals (with stage references — need to use subqueries)
INSERT INTO deals (id, title, company_id, stage_id, value, probability, expected_close, owner, source, notes) VALUES
    ('c1000000-0000-0000-0000-000000000001', 'Meridian Health — Enterprise Platform', 'a1000000-0000-0000-0000-000000000001', (SELECT id FROM deal_stages WHERE name = 'Negotiation'), 285000.00, 75, '2026-05-15', 'Jim McNeely', 'referral', 'Multi-facility deployment. Negotiating enterprise pricing and SLA terms.'),
    ('c1000000-0000-0000-0000-000000000002', 'Coastal Logistics — Operations Suite', 'a1000000-0000-0000-0000-000000000002', (SELECT id FROM deal_stages WHERE name = 'Proposal'), 95000.00, 60, '2026-04-30', 'Jim McNeely', 'cold_outreach', 'Proposal sent last week. Competing with custom development option.'),
    ('c1000000-0000-0000-0000-000000000003', 'Pinnacle FA — Client Portal', 'a1000000-0000-0000-0000-000000000003', (SELECT id FROM deal_stages WHERE name = 'Qualified'), 45000.00, 40, '2026-06-30', 'Jim McNeely', 'event', 'Early stage. Need to demonstrate compliance capabilities.'),
    ('c1000000-0000-0000-0000-000000000004', 'TerraForm — Project Management', 'a1000000-0000-0000-0000-000000000004', (SELECT id FROM deal_stages WHERE name = 'Closed Won'), 120000.00, 100, '2026-03-01', 'Jim McNeely', 'inbound', 'CLOSED! Annual contract signed. Implementation starting next month.'),
    ('c1000000-0000-0000-0000-000000000005', 'NovaBright — Admin Platform', 'a1000000-0000-0000-0000-000000000005', (SELECT id FROM deal_stages WHERE name = 'Proposal'), 78000.00, 55, '2026-05-31', 'Jim McNeely', 'website', 'Strong interest. Budget approved. Decision expected in 4 weeks.'),
    ('c1000000-0000-0000-0000-000000000006', 'Apex Manufacturing — Modernization', 'a1000000-0000-0000-0000-000000000006', (SELECT id FROM deal_stages WHERE name = 'Qualified'), 350000.00, 30, '2026-09-30', 'Jim McNeely', 'referral', 'Huge opportunity. Long evaluation. CIO is champion but board approval needed.'),
    ('c1000000-0000-0000-0000-000000000007', 'Greenleaf — Operations Dashboard', 'a1000000-0000-0000-0000-000000000007', (SELECT id FROM deal_stages WHERE name = 'Closed Won'), 28000.00, 100, '2026-02-15', 'Jim McNeely', 'event', 'CLOSED! Small but enthusiastic customer. Great reference potential.'),
    ('c1000000-0000-0000-0000-000000000008', 'Velocity Sports — Real-time Dashboards', 'a1000000-0000-0000-0000-000000000008', (SELECT id FROM deal_stages WHERE name = 'Lead'), 65000.00, 20, '2026-07-31', 'Jim McNeely', 'inbound', 'Early conversations. Need to prove real-time capability.'),
    ('c1000000-0000-0000-0000-000000000009', 'Sentinel Defense — Secure Platform', 'a1000000-0000-0000-0000-000000000009', (SELECT id FROM deal_stages WHERE name = 'Lead'), 500000.00, 15, '2027-01-31', 'Jim McNeely', 'cold_outreach', 'Massive opportunity. Need FedRAMP. 12+ month cycle.'),
    ('c1000000-0000-0000-0000-000000000010', 'BrightPath — Care Management', 'a1000000-0000-0000-0000-000000000010', (SELECT id FROM deal_stages WHERE name = 'Negotiation'), 155000.00, 70, '2026-04-15', 'Jim McNeely', 'website', 'Strong fit. Negotiating multi-year terms and implementation timeline.'),
    ('c1000000-0000-0000-0000-000000000011', 'Meridian Health — Analytics Add-on', 'a1000000-0000-0000-0000-000000000001', (SELECT id FROM deal_stages WHERE name = 'Proposal'), 75000.00, 50, '2026-06-15', 'Jim McNeely', 'referral', 'Expansion opportunity from main deal. Advanced analytics module.'),
    ('c1000000-0000-0000-0000-000000000012', 'Coastal Logistics — Phase 2 Expansion', 'a1000000-0000-0000-0000-000000000002', (SELECT id FROM deal_stages WHERE name = 'Lead'), 140000.00, 25, '2026-08-31', 'Jim McNeely', 'cold_outreach', 'Dependent on Phase 1 success. Warehouse automation integration.'),
    ('c1000000-0000-0000-0000-000000000013', 'TerraForm — Mobile Extension', 'a1000000-0000-0000-0000-000000000004', (SELECT id FROM deal_stages WHERE name = 'Qualified'), 55000.00, 45, '2026-06-30', 'Jim McNeely', 'inbound', 'Add-on to existing contract. Field workers need mobile access.');

-- Deal-Contact relationships
INSERT INTO deal_contacts (deal_id, contact_id, role) VALUES
    ('c1000000-0000-0000-0000-000000000001', 'b1000000-0000-0000-0000-000000000001', 'champion'),
    ('c1000000-0000-0000-0000-000000000001', 'b1000000-0000-0000-0000-000000000002', 'decision_maker'),
    ('c1000000-0000-0000-0000-000000000001', 'b1000000-0000-0000-0000-000000000018', 'influencer'),
    ('c1000000-0000-0000-0000-000000000002', 'b1000000-0000-0000-0000-000000000003', 'decision_maker'),
    ('c1000000-0000-0000-0000-000000000002', 'b1000000-0000-0000-0000-000000000004', 'champion'),
    ('c1000000-0000-0000-0000-000000000003', 'b1000000-0000-0000-0000-000000000005', 'decision_maker'),
    ('c1000000-0000-0000-0000-000000000004', 'b1000000-0000-0000-0000-000000000006', 'champion'),
    ('c1000000-0000-0000-0000-000000000004', 'b1000000-0000-0000-0000-000000000007', 'user'),
    ('c1000000-0000-0000-0000-000000000005', 'b1000000-0000-0000-0000-000000000008', 'decision_maker'),
    ('c1000000-0000-0000-0000-000000000006', 'b1000000-0000-0000-0000-000000000009', 'champion'),
    ('c1000000-0000-0000-0000-000000000006', 'b1000000-0000-0000-0000-000000000010', 'influencer'),
    ('c1000000-0000-0000-0000-000000000007', 'b1000000-0000-0000-0000-000000000011', 'decision_maker'),
    ('c1000000-0000-0000-0000-000000000008', 'b1000000-0000-0000-0000-000000000012', 'champion'),
    ('c1000000-0000-0000-0000-000000000009', 'b1000000-0000-0000-0000-000000000013', 'decision_maker'),
    ('c1000000-0000-0000-0000-000000000009', 'b1000000-0000-0000-0000-000000000014', 'influencer'),
    ('c1000000-0000-0000-0000-000000000010', 'b1000000-0000-0000-0000-000000000015', 'decision_maker'),
    ('c1000000-0000-0000-0000-000000000011', 'b1000000-0000-0000-0000-000000000001', 'champion'),
    ('c1000000-0000-0000-0000-000000000012', 'b1000000-0000-0000-0000-000000000004', 'champion'),
    ('c1000000-0000-0000-0000-000000000013', 'b1000000-0000-0000-0000-000000000006', 'champion');

-- Activities (rich timeline data)
INSERT INTO activities (type, contact_id, deal_id, company_id, subject, description, date, duration, completed) VALUES
    -- Meridian Health activities
    ('email', 'b1000000-0000-0000-0000-000000000001', 'c1000000-0000-0000-0000-000000000001', 'a1000000-0000-0000-0000-000000000001', 'Initial outreach', 'Sent introduction email after HIMSS conference meeting. Outlined platform capabilities.', '2026-01-15 09:00:00', NULL, true),
    ('call', 'b1000000-0000-0000-0000-000000000001', 'c1000000-0000-0000-0000-000000000001', 'a1000000-0000-0000-0000-000000000001', 'Discovery call', 'Discussed current pain points. Legacy system costing them $2M/year in maintenance. Need HIPAA compliance.', '2026-01-22 14:00:00', 45, true),
    ('meeting', 'b1000000-0000-0000-0000-000000000002', 'c1000000-0000-0000-0000-000000000001', 'a1000000-0000-0000-0000-000000000001', 'Executive demo', 'Full platform demo for VP Ops and CTO. Very positive response. Asked about SSO and audit logging.', '2026-02-05 10:00:00', 90, true),
    ('email', 'b1000000-0000-0000-0000-000000000001', 'c1000000-0000-0000-0000-000000000001', 'a1000000-0000-0000-0000-000000000001', 'Technical requirements doc', 'Sent detailed technical requirements questionnaire. Sarah will coordinate with IT team.', '2026-02-12 11:00:00', NULL, true),
    ('call', 'b1000000-0000-0000-0000-000000000002', 'c1000000-0000-0000-0000-000000000001', 'a1000000-0000-0000-0000-000000000001', 'Pricing discussion', 'Michael wants enterprise pricing with volume discount. Discussed 3-year commitment option.', '2026-03-01 15:00:00', 30, true),
    ('note', 'b1000000-0000-0000-0000-000000000001', 'c1000000-0000-0000-0000-000000000001', 'a1000000-0000-0000-0000-000000000001', 'Contract review', 'Legal team reviewing contract. Sarah says expect 2-3 week turnaround. Looking good.', '2026-03-15 09:00:00', NULL, true),
    ('task', NULL, 'c1000000-0000-0000-0000-000000000001', 'a1000000-0000-0000-0000-000000000001', 'Follow up on contract status', 'Check in with Sarah on legal review progress.', '2026-04-01 09:00:00', NULL, false),

    -- Coastal Logistics activities
    ('email', 'b1000000-0000-0000-0000-000000000003', 'c1000000-0000-0000-0000-000000000002', 'a1000000-0000-0000-0000-000000000002', 'Cold outreach', 'Targeted outreach based on LinkedIn activity about supply chain challenges.', '2026-02-01 10:00:00', NULL, true),
    ('call', 'b1000000-0000-0000-0000-000000000003', 'c1000000-0000-0000-0000-000000000002', 'a1000000-0000-0000-0000-000000000002', 'Intro call with CEO', 'James very interested. Company growing 40% YoY, systems can''t keep up. Wants demo next week.', '2026-02-08 11:00:00', 25, true),
    ('meeting', 'b1000000-0000-0000-0000-000000000004', 'c1000000-0000-0000-0000-000000000002', 'a1000000-0000-0000-0000-000000000002', 'Technical deep dive', 'Lisa had detailed questions about API integration with their WMS. Positive but cautious.', '2026-02-20 14:00:00', 60, true),
    ('email', 'b1000000-0000-0000-0000-000000000003', 'c1000000-0000-0000-0000-000000000002', 'a1000000-0000-0000-0000-000000000002', 'Proposal sent', 'Sent comprehensive proposal with ROI analysis. Highlighted 30% efficiency gains.', '2026-03-10 09:00:00', NULL, true),
    ('task', 'b1000000-0000-0000-0000-000000000003', 'c1000000-0000-0000-0000-000000000002', 'a1000000-0000-0000-0000-000000000002', 'Schedule proposal review meeting', 'Need to get James and Lisa together to review proposal.', '2026-03-25 09:00:00', NULL, false),

    -- TerraForm activities (closed won)
    ('email', 'b1000000-0000-0000-0000-000000000006', 'c1000000-0000-0000-0000-000000000004', 'a1000000-0000-0000-0000-000000000004', 'Inbound inquiry', 'Amanda found us through Google. Needs project tracking urgently for government contracts.', '2025-12-01 08:00:00', NULL, true),
    ('call', 'b1000000-0000-0000-0000-000000000006', 'c1000000-0000-0000-0000-000000000004', 'a1000000-0000-0000-0000-000000000004', 'Requirements gathering', 'Detailed requirements call. Government compliance, multi-project views, Gantt charts.', '2025-12-05 10:00:00', 60, true),
    ('meeting', 'b1000000-0000-0000-0000-000000000007', 'c1000000-0000-0000-0000-000000000004', 'a1000000-0000-0000-0000-000000000004', 'Live build demo', 'Built a project dashboard LIVE in front of David. His jaw dropped. "This changes everything."', '2025-12-15 13:00:00', 45, true),
    ('email', 'b1000000-0000-0000-0000-000000000006', 'c1000000-0000-0000-0000-000000000004', 'a1000000-0000-0000-0000-000000000004', 'Proposal and pricing', 'Sent proposal. Amanda said pricing was "very reasonable" compared to alternatives.', '2025-12-20 09:00:00', NULL, true),
    ('note', 'b1000000-0000-0000-0000-000000000006', 'c1000000-0000-0000-0000-000000000004', 'a1000000-0000-0000-0000-000000000004', 'Deal closed!', 'Contract signed! 12-month annual agreement. Implementation kickoff scheduled for March.', '2026-02-28 16:00:00', NULL, true),

    -- Greenleaf activities (closed won)
    ('call', 'b1000000-0000-0000-0000-000000000011', 'c1000000-0000-0000-0000-000000000007', 'a1000000-0000-0000-0000-000000000007', 'Intro call', 'Marcus wants inventory and order tracking. Currently using spreadsheets. Quick decision maker.', '2026-01-10 11:00:00', 20, true),
    ('meeting', 'b1000000-0000-0000-0000-000000000011', 'c1000000-0000-0000-0000-000000000007', 'a1000000-0000-0000-0000-000000000007', 'Demo and sign-up', 'Showed the platform, Marcus signed up on the spot. "This is exactly what I need."', '2026-01-18 14:00:00', 30, true),
    ('note', 'b1000000-0000-0000-0000-000000000011', 'c1000000-0000-0000-0000-000000000007', 'a1000000-0000-0000-0000-000000000007', 'Onboarding complete', 'Marcus and team fully onboarded. Already building custom dashboards. Great reference customer.', '2026-02-15 10:00:00', NULL, true),

    -- BrightPath activities
    ('email', 'b1000000-0000-0000-0000-000000000015', 'c1000000-0000-0000-0000-000000000010', 'a1000000-0000-0000-0000-000000000010', 'Website inquiry response', 'Kevin submitted a form on our site. Responded within 1 hour.', '2026-02-10 14:00:00', NULL, true),
    ('call', 'b1000000-0000-0000-0000-000000000015', 'c1000000-0000-0000-0000-000000000010', 'a1000000-0000-0000-0000-000000000010', 'Discovery call', 'Managing 8 facilities, expanding to 12. Need centralized resident and staff management.', '2026-02-15 10:00:00', 40, true),
    ('meeting', 'b1000000-0000-0000-0000-000000000015', 'c1000000-0000-0000-0000-000000000010', 'a1000000-0000-0000-0000-000000000010', 'On-site demo', 'Visited BrightPath HQ. Demo went extremely well. Kevin wants to move fast.', '2026-03-01 09:00:00', 120, true),
    ('email', 'b1000000-0000-0000-0000-000000000015', 'c1000000-0000-0000-0000-000000000010', 'a1000000-0000-0000-0000-000000000010', 'Contract terms discussion', 'Sent contract draft. Kevin reviewing with their legal. Expects quick turnaround.', '2026-03-10 11:00:00', NULL, true),
    ('task', 'b1000000-0000-0000-0000-000000000015', 'c1000000-0000-0000-0000-000000000010', 'a1000000-0000-0000-0000-000000000010', 'Send implementation timeline', 'Kevin asked for detailed implementation plan with milestones.', '2026-03-20 09:00:00', NULL, false),

    -- Apex Manufacturing activities
    ('email', 'b1000000-0000-0000-0000-000000000009', 'c1000000-0000-0000-0000-000000000006', 'a1000000-0000-0000-0000-000000000006', 'Referral introduction', 'Sarah Chen from Meridian introduced us. Thomas wants to modernize manufacturing systems.', '2026-02-20 09:00:00', NULL, true),
    ('call', 'b1000000-0000-0000-0000-000000000009', 'c1000000-0000-0000-0000-000000000006', 'a1000000-0000-0000-0000-000000000006', 'Initial assessment', '15 legacy systems need consolidation. $350K budget approved but board sign-off required.', '2026-03-05 14:00:00', 55, true),
    ('note', 'b1000000-0000-0000-0000-000000000010', 'c1000000-0000-0000-0000-000000000006', 'a1000000-0000-0000-0000-000000000006', 'Technical evaluation', 'Patricia wants API documentation and security audit results before proceeding.', '2026-03-15 11:00:00', NULL, true),

    -- Sentinel Defense activities
    ('email', 'b1000000-0000-0000-0000-000000000013', 'c1000000-0000-0000-0000-000000000009', 'a1000000-0000-0000-0000-000000000009', 'Initial contact', 'Cold outreach to Col. Hayes. Referenced our compliance capabilities.', '2026-03-01 08:00:00', NULL, true),
    ('call', 'b1000000-0000-0000-0000-000000000013', 'c1000000-0000-0000-0000-000000000009', 'a1000000-0000-0000-0000-000000000009', 'Preliminary discussion', 'Interested but need FedRAMP authorization. Long procurement process. Worth the wait — $500K+ deal.', '2026-03-20 15:00:00', 35, true);
