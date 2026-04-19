-- ============================================================
-- DATABASE: conjure_demo
-- Conjure platform tables -- clean, app-agnostic
-- ============================================================

CREATE TABLE users (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  username        text NOT NULL UNIQUE,
  password        text NOT NULL,
  email           text,
  landing_page_id uuid,
  nav_tree        jsonb DEFAULT '[]',
  deactivated_at  timestamptz DEFAULT NULL,  -- NULL = active; timestamp = date of deactivation
  created_at      timestamptz DEFAULT now()
);
CREATE INDEX idx_users_active ON users (id) WHERE deactivated_at IS NULL;

CREATE TABLE pages (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id    uuid NOT NULL REFERENCES users(id),
  title      text NOT NULL,
  nav_path   text NOT NULL,  -- e.g. 'reports/performance', 'intake/new-inquiry'
  code       text NOT NULL,
  role_id              uuid REFERENCES roles(id),  -- null = personal/draft, set = published to role
  source_page_id       uuid REFERENCES pages(id),  -- for published copies, points back to the author's draft
  group_annotations    boolean NOT NULL DEFAULT false,
  target_type          varchar(20) NOT NULL DEFAULT 'self',  -- 'self', 'role'
  target_role_id       uuid REFERENCES roles(id),  -- the role this page was built for (intersection target)
  is_home              boolean DEFAULT NULL,  -- DEPRECATED: use purpose + nav_path instead
  is_widget            boolean DEFAULT NULL,  -- DEPRECATED: use purpose instead
  description          text DEFAULT NULL,     -- what this page/widget does, shown in embed picker + AI prompt
  purpose              varchar(20) NOT NULL DEFAULT 'internal',  -- 'internal', 'web_page', 'widget'
  public_path          text DEFAULT NULL,    -- public URL path for web_page purpose, NULL for others
  favicon_media_id     uuid REFERENCES media(id),  -- favicon for this page (web_page purpose)
  embeds               jsonb DEFAULT '[]',   -- [widget_page_id, ...] ordered list of embedded widget ids
  widget_settings      jsonb DEFAULT NULL,   -- widget protocol contract (purpose=widget only): {placement, contexts:[{entity_type, data_source, emits, consumes}]}
  build_options        jsonb NOT NULL DEFAULT '{}',  -- toggleable composition/layout flags (e.g. {"sticky_header": true})
  connection_ids       jsonb DEFAULT NULL,   -- ["uuid",...] selected data connections, NULL = all
  available_media      jsonb NOT NULL DEFAULT '[]',  -- ["media_id",...] images attached to this page but not necessarily placed in code
  created_at timestamptz DEFAULT now(),
  updated_at timestamptz DEFAULT now()
);

CREATE UNIQUE INDEX pages_role_source_unique ON pages (role_id, source_page_id) WHERE role_id IS NOT NULL;
CREATE UNIQUE INDEX pages_user_nav_unique ON pages (user_id, nav_path) WHERE role_id IS NULL;

CREATE TABLE page_versions (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  page_id     uuid NOT NULL REFERENCES pages(id),
  version_num integer NOT NULL,
  code        text NOT NULL,
  prompt      text,
  label       text,
  notes       text,
  design_image text,  -- base64 data URL of uploaded design/wireframe
  created_at  timestamptz DEFAULT now()
);


CREATE TABLE roles (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name            varchar(100) NOT NULL UNIQUE,
  description     text,
  is_system       boolean NOT NULL DEFAULT false,
  can_build       boolean NOT NULL DEFAULT false,
  can_publish_to  jsonb NOT NULL DEFAULT '[]',
  created_at      timestamptz DEFAULT now()
);

CREATE TABLE user_roles (
  user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  role_id     uuid NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
  PRIMARY KEY (user_id, role_id)
);

-- Seed: INSERT INTO roles (name, description, is_system) VALUES ('Public', 'Unauthenticated access — default role for all users', true);

CREATE TABLE connections (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name        varchar(200) NOT NULL,
  conn_type   varchar(50) NOT NULL,   -- postgres, mysql, aws, api, etc.
  config      jsonb NOT NULL,          -- host, port, database, credentials — shape varies by conn_type
  catalog     jsonb NOT NULL DEFAULT '{}',  -- introspected hierarchy: schemas/tables/fields, descriptions, permissions per role
  is_system   boolean DEFAULT NULL,  -- true = system connection (e.g. uploads), hidden from admin UI
  is_substrate boolean NOT NULL DEFAULT false,  -- true = auto-attached to every non-Public-targeted page in capability_context
  created_at  timestamptz DEFAULT now(),
  updated_at  timestamptz DEFAULT now()
);


CREATE TABLE annotations (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  connection_id  uuid NOT NULL REFERENCES connections(id) ON DELETE CASCADE,
  schema_name    text NOT NULL,
  table_name     text NOT NULL,
  row_id         text NOT NULL,
  user_id        uuid REFERENCES users(id) ON DELETE CASCADE,  -- null = shared, set = personal
  data           jsonb NOT NULL DEFAULT '{}',
  updated_at     timestamptz DEFAULT now()
);

CREATE UNIQUE INDEX annotations_shared_unique
  ON annotations (connection_id, schema_name, table_name, row_id)
  WHERE user_id IS NULL;

CREATE UNIQUE INDEX annotations_personal_unique
  ON annotations (connection_id, schema_name, table_name, row_id, user_id)
  WHERE user_id IS NOT NULL;


CREATE TABLE branding (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name            text NOT NULL DEFAULT 'default',
  logo_url        text,
  icon_url        text,
  app_name        text,
  color_primary   text,
  color_secondary text,
  color_neutral   text,
  color_mood      text,
  color_background text,
  color_surface   text,
  color_text      text,
  color_text_secondary text,
  font_heading    text,
  font_body       text,
  border_radius   text DEFAULT 'medium',
  density         text DEFAULT 'normal',
  shadow_style    text DEFAULT 'subtle',
  scraped_from    text,
  derived_palette jsonb,
  created_at      timestamptz DEFAULT now(),
  updated_at      timestamptz DEFAULT now()
);


CREATE TABLE settings (
  key         text PRIMARY KEY,
  value       text NOT NULL,
  updated_at  timestamptz DEFAULT now()
);


CREATE TABLE media (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name        text NOT NULL,
  mime_type   text NOT NULL,
  data_url    text NOT NULL,
  size_bytes  integer,
  created_at  timestamptz DEFAULT now(),
  deleted_at  timestamptz
);


CREATE TABLE websites (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  domain          text NOT NULL UNIQUE,
  name            text NOT NULL,
  nav_tree        jsonb DEFAULT '[]',
  default_embeds  jsonb DEFAULT '[]',  -- [widget_page_id, ...] applied to all pages on this site
  branding_id     uuid REFERENCES branding(id),
  created_at      timestamptz DEFAULT now(),
  updated_at      timestamptz DEFAULT now()
);


-- ============================================================
-- DATABASE: callcenter_demo
-- Call center domain data -- a connected data source in Conjure
-- Run these in the callcenter_demo database, not conjure_demo
-- ============================================================

CREATE TABLE agents (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id    uuid,  -- references conjure_demo.users(id) -- cross-db, enforced at app level
  name       text NOT NULL,
  email      text NOT NULL UNIQUE,
  phone      text,
  active     boolean NOT NULL DEFAULT true,
  created_at timestamptz DEFAULT now()
);

CREATE TABLE customers (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name       text NOT NULL,
  email      text,
  phone      text,
  company    text,
  created_at timestamptz DEFAULT now()
);

CREATE TABLE inquiries (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  customer_id  uuid NOT NULL REFERENCES customers(id),
  agent_id     uuid REFERENCES agents(id),
  subject      text NOT NULL,
  description  text,
  status       text NOT NULL DEFAULT 'open',   -- open, in_progress, resolved, closed
  priority     text NOT NULL DEFAULT 'normal', -- low, normal, high, urgent
  sla_due_at   timestamptz,
  opened_at    timestamptz DEFAULT now(),
  resolved_at  timestamptz,
  updated_at   timestamptz DEFAULT now()
);
