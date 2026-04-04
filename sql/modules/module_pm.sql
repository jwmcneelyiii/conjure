-- ============================================================
-- Module: Project Management
-- Creates schema, tables, triggers, and seed data.
-- Run against a tenant database that already has bootstrap.sql applied.
-- ============================================================

CREATE SCHEMA IF NOT EXISTS pm;

CREATE TABLE pm.contacts (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name            text NOT NULL,
  email           text,
  user_id         uuid,
  created_at      timestamptz DEFAULT now(),
  default_project_id uuid
);

CREATE TABLE pm.projects (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name        text NOT NULL,
  description text,
  created_at  timestamptz DEFAULT now(),
  updated_at  timestamptz DEFAULT now(),
  "order"     integer
);

CREATE TABLE pm.project_statuses (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  project_id  uuid NOT NULL REFERENCES pm.projects(id) ON DELETE CASCADE,
  name        text NOT NULL,
  sort_order  int NOT NULL DEFAULT 0,
  color       text,
  is_terminal boolean NOT NULL DEFAULT false,
  created_at  timestamptz DEFAULT now()
);

CREATE INDEX idx_pm_project_statuses_project ON pm.project_statuses(project_id, sort_order);

CREATE TABLE pm.items (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  project_id      uuid NOT NULL REFERENCES pm.projects(id) ON DELETE CASCADE,
  parent_item_id  uuid REFERENCES pm.items(id) ON DELETE CASCADE,
  status_id       uuid NOT NULL REFERENCES pm.project_statuses(id),
  assignee_id     uuid,
  title           text NOT NULL,
  description     text,
  sort_order      int NOT NULL DEFAULT 0,
  created_at      timestamptz DEFAULT now(),
  updated_at      timestamptz DEFAULT now()
);

CREATE INDEX idx_pm_items_project ON pm.items(project_id);
CREATE INDEX idx_pm_items_parent ON pm.items(parent_item_id);
CREATE INDEX idx_pm_items_status ON pm.items(status_id);
CREATE INDEX idx_pm_items_assignee ON pm.items(assignee_id);

CREATE TABLE pm.comments (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  item_id     uuid NOT NULL REFERENCES pm.items(id) ON DELETE CASCADE,
  author_id   uuid,
  body        text NOT NULL,
  created_at  timestamptz DEFAULT now()
);

CREATE INDEX idx_pm_comments_item ON pm.comments(item_id);

-- Auto-assign first project status when status_id is not provided
CREATE OR REPLACE FUNCTION pm.default_item_status()
RETURNS TRIGGER AS $$
BEGIN
  IF NEW.status_id IS NULL THEN
    SELECT id INTO NEW.status_id
    FROM pm.project_statuses
    WHERE project_id = NEW.project_id
    ORDER BY sort_order
    LIMIT 1;
  END IF;
  RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_pm_default_item_status
  BEFORE INSERT ON pm.items
  FOR EACH ROW
  EXECUTE FUNCTION pm.default_item_status();

-- ── Seed data ──────────────────────────────────────────────

INSERT INTO pm.projects (id, name, description, "order") VALUES
  ('d1000000-0000-0000-0000-000000000001', 'Website Redesign', 'Complete redesign of the company website', 1),
  ('d1000000-0000-0000-0000-000000000002', 'Mobile App v2', 'Second version of the mobile application', 2);

INSERT INTO pm.project_statuses (id, project_id, name, sort_order, color, is_terminal) VALUES
  ('e1000000-0000-0000-0000-000000000001', 'd1000000-0000-0000-0000-000000000001', 'Backlog', 0, '#64748b', false),
  ('e1000000-0000-0000-0000-000000000002', 'd1000000-0000-0000-0000-000000000001', 'In Progress', 1, '#3b82f6', false),
  ('e1000000-0000-0000-0000-000000000003', 'd1000000-0000-0000-0000-000000000001', 'Review', 2, '#f59e0b', false),
  ('e1000000-0000-0000-0000-000000000004', 'd1000000-0000-0000-0000-000000000001', 'Done', 3, '#22c55e', true),
  ('e1000000-0000-0000-0000-000000000005', 'd1000000-0000-0000-0000-000000000002', 'To Do', 0, '#64748b', false),
  ('e1000000-0000-0000-0000-000000000006', 'd1000000-0000-0000-0000-000000000002', 'Developing', 1, '#3b82f6', false),
  ('e1000000-0000-0000-0000-000000000007', 'd1000000-0000-0000-0000-000000000002', 'Testing', 2, '#a855f7', false),
  ('e1000000-0000-0000-0000-000000000008', 'd1000000-0000-0000-0000-000000000002', 'Released', 3, '#22c55e', true);

INSERT INTO pm.contacts (name, email) VALUES
  ('Alice Johnson', 'alice@example.com'),
  ('Bob Smith', 'bob@example.com'),
  ('Carol Davis', 'carol@example.com');

INSERT INTO pm.items (project_id, status_id, title, description, sort_order) VALUES
  ('d1000000-0000-0000-0000-000000000001', 'e1000000-0000-0000-0000-000000000002', 'Design homepage mockup', 'Create wireframes and high-fidelity designs', 1),
  ('d1000000-0000-0000-0000-000000000001', 'e1000000-0000-0000-0000-000000000001', 'Set up CI/CD pipeline', 'Configure automated build and deploy', 2),
  ('d1000000-0000-0000-0000-000000000001', 'e1000000-0000-0000-0000-000000000003', 'Content migration', 'Move existing content to new CMS', 3),
  ('d1000000-0000-0000-0000-000000000002', 'e1000000-0000-0000-0000-000000000006', 'Implement push notifications', 'Add Firebase push notification support', 1),
  ('d1000000-0000-0000-0000-000000000002', 'e1000000-0000-0000-0000-000000000005', 'Offline mode', 'Enable offline data caching', 2);
