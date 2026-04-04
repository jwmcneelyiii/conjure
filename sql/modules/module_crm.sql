-- ============================================================
-- Module: CRM (Customer Relationship Management)
-- Creates schema, tables, seed data, and connection registration.
-- Run against a tenant database that already has bootstrap.sql applied.
-- ============================================================

CREATE SCHEMA IF NOT EXISTS crm;

CREATE TABLE crm.companies (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name        text NOT NULL,
  industry    text,
  website     text,
  size        text,
  address     text,
  phone       text,
  notes       text,
  created_at  timestamptz DEFAULT now()
);

CREATE TABLE crm.contacts (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  company_id  uuid REFERENCES crm.companies(id),
  first_name  text NOT NULL,
  last_name   text NOT NULL,
  email       text,
  phone       text,
  title       text,
  source      text,
  status      text NOT NULL DEFAULT 'active',
  notes       text,
  created_at  timestamptz DEFAULT now()
);

CREATE INDEX idx_crm_contacts_company ON crm.contacts(company_id);

CREATE TABLE crm.deal_stages (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name        text NOT NULL,
  sort_order  int NOT NULL DEFAULT 0,
  color       text,
  is_terminal boolean NOT NULL DEFAULT false,
  created_at  timestamptz DEFAULT now()
);

CREATE TABLE crm.deals (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  title           text NOT NULL,
  company_id      uuid REFERENCES crm.companies(id),
  stage_id        uuid NOT NULL REFERENCES crm.deal_stages(id),
  value           numeric(12,2),
  probability     int DEFAULT 50,
  expected_close  date,
  owner           text,
  source          text,
  lost_reason     text,
  notes           text,
  created_at      timestamptz DEFAULT now(),
  updated_at      timestamptz DEFAULT now()
);

CREATE INDEX idx_crm_deals_company ON crm.deals(company_id);
CREATE INDEX idx_crm_deals_stage ON crm.deals(stage_id);

CREATE TABLE crm.deal_contacts (
  deal_id     uuid NOT NULL REFERENCES crm.deals(id) ON DELETE CASCADE,
  contact_id  uuid NOT NULL REFERENCES crm.contacts(id) ON DELETE CASCADE,
  role        text,
  PRIMARY KEY (deal_id, contact_id)
);

CREATE TABLE crm.activities (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  type        text NOT NULL,
  contact_id  uuid REFERENCES crm.contacts(id),
  deal_id     uuid REFERENCES crm.deals(id),
  company_id  uuid REFERENCES crm.companies(id),
  subject     text NOT NULL,
  description text,
  date        timestamptz NOT NULL DEFAULT now(),
  duration    int,
  completed   boolean NOT NULL DEFAULT true,
  created_at  timestamptz DEFAULT now()
);

CREATE INDEX idx_crm_activities_contact ON crm.activities(contact_id);
CREATE INDEX idx_crm_activities_deal ON crm.activities(deal_id);
CREATE INDEX idx_crm_activities_date ON crm.activities(date DESC);

-- ── Seed data ──────────────────────────────────────────────

INSERT INTO crm.deal_stages (name, sort_order, color, is_terminal) VALUES
  ('Lead', 1, '#64748b', false),
  ('Qualified', 2, '#3b82f6', false),
  ('Proposal', 3, '#a855f7', false),
  ('Negotiation', 4, '#f59e0b', false),
  ('Closed Won', 5, '#22c55e', true),
  ('Closed Lost', 6, '#ef4444', true);

INSERT INTO crm.companies (id, name, industry, website, size, phone, notes) VALUES
  ('a1000000-0000-0000-0000-000000000001', 'Meridian Health Systems', 'Healthcare', 'www.meridianhealth.com', 'enterprise', '512-555-0100', 'Large hospital network, 12 facilities.'),
  ('a1000000-0000-0000-0000-000000000002', 'Coastal Logistics Group', 'Logistics', 'www.coastallogistics.com', 'medium', '843-555-0200', 'Regional shipping and warehousing.'),
  ('a1000000-0000-0000-0000-000000000003', 'Pinnacle Financial Advisors', 'Finance', 'www.pinnaclefa.com', 'small', '212-555-0300', 'Boutique wealth management firm.'),
  ('a1000000-0000-0000-0000-000000000004', 'TerraForm Construction', 'Construction', 'www.terraformbuilds.com', 'medium', '303-555-0400', 'Commercial construction, government contracts.'),
  ('a1000000-0000-0000-0000-000000000005', 'NovaBright Education', 'Education', 'www.novabright.edu', 'medium', '503-555-0500', 'Online learning platform, 50K students.');

INSERT INTO crm.contacts (id, company_id, first_name, last_name, email, phone, title, source, status) VALUES
  ('b1000000-0000-0000-0000-000000000001', 'a1000000-0000-0000-0000-000000000001', 'Sarah', 'Chen', 'schen@meridianhealth.com', '512-555-0101', 'CTO', 'referral', 'active'),
  ('b1000000-0000-0000-0000-000000000002', 'a1000000-0000-0000-0000-000000000001', 'Michael', 'Rodriguez', 'mrodriguez@meridianhealth.com', '512-555-0102', 'VP of Operations', 'referral', 'active'),
  ('b1000000-0000-0000-0000-000000000003', 'a1000000-0000-0000-0000-000000000002', 'James', 'Patterson', 'jpatterson@coastallogistics.com', '843-555-0201', 'CEO', 'cold_outreach', 'active'),
  ('b1000000-0000-0000-0000-000000000004', 'a1000000-0000-0000-0000-000000000003', 'Robert', 'Blackwell', 'rblackwell@pinnaclefa.com', '212-555-0301', 'Managing Partner', 'event', 'active'),
  ('b1000000-0000-0000-0000-000000000005', 'a1000000-0000-0000-0000-000000000004', 'Amanda', 'Torres', 'atorres@terraformbuilds.com', '303-555-0401', 'VP of Technology', 'inbound', 'active'),
  ('b1000000-0000-0000-0000-000000000006', 'a1000000-0000-0000-0000-000000000005', 'Jennifer', 'Okafor', 'jokafor@novabright.edu', '503-555-0501', 'Head of Product', 'website', 'active');

INSERT INTO crm.deals (title, company_id, stage_id, value, probability, expected_close, owner, source, notes) VALUES
  ('Meridian Health — Enterprise Platform', 'a1000000-0000-0000-0000-000000000001', (SELECT id FROM crm.deal_stages WHERE name = 'Negotiation'), 285000.00, 75, '2026-05-15', 'Jim McNeely', 'referral', 'Multi-facility deployment.'),
  ('Coastal Logistics — Operations Suite', 'a1000000-0000-0000-0000-000000000002', (SELECT id FROM crm.deal_stages WHERE name = 'Proposal'), 95000.00, 60, '2026-04-30', 'Jim McNeely', 'cold_outreach', 'Competing with custom dev.'),
  ('TerraForm — Project Management', 'a1000000-0000-0000-0000-000000000004', (SELECT id FROM crm.deal_stages WHERE name = 'Closed Won'), 120000.00, 100, '2026-03-01', 'Jim McNeely', 'inbound', 'Contract signed!'),
  ('NovaBright — Admin Platform', 'a1000000-0000-0000-0000-000000000005', (SELECT id FROM crm.deal_stages WHERE name = 'Proposal'), 78000.00, 55, '2026-05-31', 'Jim McNeely', 'website', 'Budget approved.');
