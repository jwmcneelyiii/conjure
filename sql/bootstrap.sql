-- ============================================================
-- Conjure Bootstrap SQL
-- Run against an empty database to create a ready-to-use tenant.
-- ============================================================

-- ── Schema version tracking ────────────────────────────────
CREATE TABLE IF NOT EXISTS schema_version (
  version     integer PRIMARY KEY,
  description text,
  applied_at  timestamptz DEFAULT now()
);

-- ── Core tables ────────────────────────────────────────────

CREATE TABLE users (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  username        text NOT NULL UNIQUE,
  password        text NOT NULL,
  email           text,
  landing_page_id uuid,
  nav_tree        jsonb DEFAULT '[]',
  created_at      timestamptz DEFAULT now()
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

CREATE TABLE media (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name        text NOT NULL,
  mime_type   text NOT NULL,
  data_url    text NOT NULL,
  size_bytes  integer,
  created_at  timestamptz DEFAULT now()
);

CREATE TABLE branding (
  id                   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name                 text NOT NULL DEFAULT 'default',
  logo_url             text,
  icon_url             text,
  app_name             text,
  color_primary        text,
  color_secondary      text,
  color_neutral        text,
  color_mood           text,
  color_background     text,
  color_surface        text,
  color_text           text,
  color_text_secondary text,
  font_heading         text,
  font_body            text,
  border_radius        text DEFAULT 'medium',
  density              text DEFAULT 'normal',
  shadow_style         text DEFAULT 'subtle',
  scraped_from         text,
  derived_palette      jsonb,
  created_at           timestamptz DEFAULT now(),
  updated_at           timestamptz DEFAULT now()
);

CREATE TABLE connections (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name        varchar(200) NOT NULL,
  conn_type   varchar(50) NOT NULL,
  config      jsonb NOT NULL,
  catalog     jsonb NOT NULL DEFAULT '{}',
  is_system   boolean DEFAULT NULL,
  created_at  timestamptz DEFAULT now(),
  updated_at  timestamptz DEFAULT now()
);

CREATE TABLE pages (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id          uuid NOT NULL REFERENCES users(id),
  title            text NOT NULL,
  nav_path         text NOT NULL,
  code             text NOT NULL,
  role_id          uuid REFERENCES roles(id),
  group_annotations boolean NOT NULL DEFAULT false,
  target_type      varchar(20) NOT NULL DEFAULT 'self',
  target_role_id   uuid REFERENCES roles(id),
  is_home          boolean DEFAULT NULL,
  is_widget        boolean DEFAULT NULL,
  description      text DEFAULT NULL,
  purpose          varchar(20) NOT NULL DEFAULT 'internal',
  public_path      text DEFAULT NULL,
  favicon_media_id uuid REFERENCES media(id),
  embeds           jsonb DEFAULT '[]',
  connection_ids   jsonb DEFAULT NULL,
  created_at       timestamptz DEFAULT now(),
  updated_at       timestamptz DEFAULT now()
);

CREATE UNIQUE INDEX pages_role_nav_unique ON pages (role_id, nav_path) WHERE role_id IS NOT NULL;

CREATE TABLE page_versions (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  page_id       uuid NOT NULL REFERENCES pages(id),
  version_num   integer NOT NULL,
  code          text NOT NULL,
  prompt        text,
  label         text,
  notes         text,
  design_image  text,
  system_prompt text,
  build_time_ms integer,
  created_at    timestamptz DEFAULT now()
);

CREATE TABLE page_errors (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  page_id     uuid NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
  user_id     uuid REFERENCES users(id) ON DELETE CASCADE,
  error_type  text NOT NULL,
  message     text NOT NULL,
  detail      jsonb NOT NULL DEFAULT '{}',
  resolved    boolean NOT NULL DEFAULT false,
  created_at  timestamptz DEFAULT now()
);

CREATE TABLE annotations (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  connection_id  uuid NOT NULL REFERENCES connections(id) ON DELETE CASCADE,
  schema_name    text NOT NULL,
  table_name     text NOT NULL,
  row_id         text NOT NULL,
  user_id        uuid REFERENCES users(id) ON DELETE CASCADE,
  data           jsonb NOT NULL DEFAULT '{}',
  updated_at     timestamptz DEFAULT now()
);

CREATE UNIQUE INDEX annotations_shared_unique
  ON annotations (connection_id, schema_name, table_name, row_id)
  WHERE user_id IS NULL;

CREATE UNIQUE INDEX annotations_personal_unique
  ON annotations (connection_id, schema_name, table_name, row_id, user_id)
  WHERE user_id IS NOT NULL;

CREATE TABLE websites (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  domain          text NOT NULL UNIQUE,
  name            text NOT NULL,
  nav_tree        jsonb DEFAULT '[]',
  default_embeds  jsonb DEFAULT '[]',
  branding_id     uuid REFERENCES branding(id),
  created_at      timestamptz DEFAULT now(),
  updated_at      timestamptz DEFAULT now()
);

-- ── Uploads schema ─────────────────────────────────────────
CREATE SCHEMA IF NOT EXISTS uploads;

-- ── Seed data ──────────────────────────────────────────────

-- System roles
INSERT INTO roles (name, description, is_system) VALUES
  ('Administrator', 'Full system access', true),
  ('Public', 'Unauthenticated public visitors', true),
  ('All Users', 'All authenticated internal users', true);

-- Record baseline schema version
INSERT INTO schema_version (version, description) VALUES
  (1, 'Initial bootstrap');
