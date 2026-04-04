-- ============================================================
-- Module: Call Center / Inquiry Management
-- Creates schema, tables, seed data, and connection registration.
-- Run against a tenant database that already has bootstrap.sql applied.
-- ============================================================

CREATE SCHEMA IF NOT EXISTS callcenter;

CREATE TABLE callcenter.agents (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id    uuid,
  name       text NOT NULL,
  email      text NOT NULL UNIQUE,
  phone      text,
  active     boolean NOT NULL DEFAULT true,
  created_at timestamptz DEFAULT now()
);

CREATE TABLE callcenter.customers (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name       text NOT NULL,
  email      text,
  phone      text,
  company    text,
  created_at timestamptz DEFAULT now()
);

CREATE TABLE callcenter.inquiries (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  customer_id  uuid NOT NULL REFERENCES callcenter.customers(id),
  agent_id     uuid REFERENCES callcenter.agents(id),
  subject      text NOT NULL,
  description  text,
  status       text NOT NULL DEFAULT 'open',
  priority     text NOT NULL DEFAULT 'normal',
  sla_due_at   timestamptz,
  opened_at    timestamptz DEFAULT now(),
  resolved_at  timestamptz,
  updated_at   timestamptz DEFAULT now()
);

-- ── Seed data ──────────────────────────────────────────────

INSERT INTO callcenter.agents (name, email, phone) VALUES
  ('Sarah Mitchell',  'smitchell@acmecorp.com',  '503-555-0101'),
  ('Derek Hoang',     'dhoang@acmecorp.com',     '503-555-0102'),
  ('Priya Nair',      'pnair@acmecorp.com',      '503-555-0103'),
  ('Carlos Reyes',    'creyes@acmecorp.com',      '503-555-0104'),
  ('Tamara Ellis',    'tellis@acmecorp.com',      '503-555-0105');

INSERT INTO callcenter.customers (name, email, phone, company) VALUES
  ('Northgate Manufacturing',  'support@northgate.com',    '206-555-1001', 'Northgate Manufacturing'),
  ('Pinnacle Logistics',       'it@pinnacle-log.com',      '415-555-1002', 'Pinnacle Logistics'),
  ('Crestview Medical',        'admin@crestviewmed.org',   '312-555-1003', 'Crestview Medical'),
  ('Harbor Financial',         'ops@harborfinancial.com',  '617-555-1004', 'Harbor Financial'),
  ('Redwood Retail Group',     'help@redwoodretail.com',   '512-555-1005', 'Redwood Retail Group'),
  ('Summit Technology',        'desk@summittech.io',       '720-555-1006', 'Summit Technology'),
  ('Ironclad Construction',    'info@ironclad.build',      '214-555-1007', 'Ironclad Construction'),
  ('Bayshore Insurance',       'claims@bayshore.com',      '813-555-1008', 'Bayshore Insurance'),
  ('Clearwater Energy',        'support@clearwater.energy', '303-555-1009', 'Clearwater Energy'),
  ('Atlas Pharmaceuticals',    'it@atlaspharma.com',       '858-555-1010', 'Atlas Pharmaceuticals');

-- ── Register as a Conjure connection ───────────────────────
-- NOTE: The config host/port/database must match the tenant's database.
-- The provisioning script will substitute the correct values.
-- The catalog JSON tells Conjure what's in this schema.

-- Placeholder — the provisioning script handles connection registration
-- with the correct host/port/database for the tenant.
