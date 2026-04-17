-- ============================================================
-- module_cj_website (idempotent)
-- Website module: blog posts, categories, tags, moderated comments.
-- Scoped per website (public.websites.id). One blog per website.
-- Owned by EnvisionData. Super-admin only for DDL.
-- ============================================================
--
-- Depends on:
--   - public.websites (core multi-site table)
--   - public.users (authors, moderators)
--   - module_cj_core.contacts (commenter identity substrate)
-- ============================================================

CREATE SCHEMA IF NOT EXISTS module_cj_website;
GRANT USAGE ON SCHEMA module_cj_website TO conjure_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA module_cj_website GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO conjure_app;

-- ------------------------------------------------------------
-- contacts_web
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS module_cj_website.contacts_web (
    contact_id         uuid PRIMARY KEY
                           REFERENCES module_cj_core.contacts(id) ON DELETE CASCADE,
    is_blocked         boolean NOT NULL DEFAULT false,
    comment_count      integer NOT NULL DEFAULT 0,
    last_commented_at  timestamptz,
    created_at         timestamptz NOT NULL DEFAULT now(),
    updated_at         timestamptz NOT NULL DEFAULT now(),
    deleted_at         timestamptz
);

CREATE INDEX IF NOT EXISTS idx_cj_website_contacts_web_blocked
    ON module_cj_website.contacts_web (is_blocked)
    WHERE deleted_at IS NULL AND is_blocked = true;

-- ------------------------------------------------------------
-- posts
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS module_cj_website.posts (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    website_id        uuid NOT NULL REFERENCES public.websites(id) ON DELETE CASCADE,
    author_user_id    uuid NOT NULL REFERENCES public.users(id),
    slug              text NOT NULL,
    title             text NOT NULL,
    excerpt           text,
    body_markdown     text NOT NULL DEFAULT '',
    hero_image_url    text,
    meta_title        text,
    meta_description  text,
    og_image_url      text,
    status            text NOT NULL DEFAULT 'draft'
                          CHECK (status IN ('draft','scheduled','published')),
    published_at      timestamptz,
    priority          integer,
    created_at        timestamptz NOT NULL DEFAULT now(),
    updated_at        timestamptz NOT NULL DEFAULT now(),
    deleted_at        timestamptz
);

DO $$ BEGIN ALTER TABLE ONLY module_cj_website.posts ADD CONSTRAINT posts_website_slug_unique UNIQUE (website_id, slug); EXCEPTION WHEN duplicate_object THEN NULL; END $$;

CREATE INDEX IF NOT EXISTS idx_cj_website_posts_site_published
    ON module_cj_website.posts (website_id, published_at DESC)
    WHERE deleted_at IS NULL AND status = 'published';

CREATE INDEX IF NOT EXISTS idx_cj_website_posts_site_priority
    ON module_cj_website.posts (website_id, priority)
    WHERE deleted_at IS NULL AND priority IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_cj_website_posts_author
    ON module_cj_website.posts (author_user_id)
    WHERE deleted_at IS NULL;

-- ------------------------------------------------------------
-- categories
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS module_cj_website.categories (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    website_id  uuid NOT NULL REFERENCES public.websites(id) ON DELETE CASCADE,
    slug        text NOT NULL,
    name        text NOT NULL,
    description text,
    sort_order  integer NOT NULL DEFAULT 0,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    deleted_at  timestamptz
);

DO $$ BEGIN ALTER TABLE ONLY module_cj_website.categories ADD CONSTRAINT categories_website_slug_unique UNIQUE (website_id, slug); EXCEPTION WHEN duplicate_object THEN NULL; END $$;

CREATE INDEX IF NOT EXISTS idx_cj_website_categories_site
    ON module_cj_website.categories (website_id, sort_order)
    WHERE deleted_at IS NULL;

CREATE TABLE IF NOT EXISTS module_cj_website.post_categories (
    post_id     uuid NOT NULL REFERENCES module_cj_website.posts(id) ON DELETE CASCADE,
    category_id uuid NOT NULL REFERENCES module_cj_website.categories(id) ON DELETE CASCADE,
    PRIMARY KEY (post_id, category_id)
);

CREATE INDEX IF NOT EXISTS idx_cj_website_post_categories_category
    ON module_cj_website.post_categories (category_id);

-- ------------------------------------------------------------
-- tags
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS module_cj_website.tags (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    website_id  uuid NOT NULL REFERENCES public.websites(id) ON DELETE CASCADE,
    slug        text NOT NULL,
    name        text NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    deleted_at  timestamptz
);

DO $$ BEGIN ALTER TABLE ONLY module_cj_website.tags ADD CONSTRAINT tags_website_slug_unique UNIQUE (website_id, slug); EXCEPTION WHEN duplicate_object THEN NULL; END $$;

CREATE INDEX IF NOT EXISTS idx_cj_website_tags_site
    ON module_cj_website.tags (website_id)
    WHERE deleted_at IS NULL;

CREATE TABLE IF NOT EXISTS module_cj_website.post_tags (
    post_id uuid NOT NULL REFERENCES module_cj_website.posts(id) ON DELETE CASCADE,
    tag_id  uuid NOT NULL REFERENCES module_cj_website.tags(id) ON DELETE CASCADE,
    PRIMARY KEY (post_id, tag_id)
);

CREATE INDEX IF NOT EXISTS idx_cj_website_post_tags_tag
    ON module_cj_website.post_tags (tag_id);

-- ------------------------------------------------------------
-- comments
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS module_cj_website.comments (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    post_id             uuid NOT NULL REFERENCES module_cj_website.posts(id) ON DELETE CASCADE,
    contact_id          uuid NOT NULL REFERENCES module_cj_core.contacts(id),
    parent_comment_id   uuid REFERENCES module_cj_website.comments(id) ON DELETE CASCADE,
    body                text NOT NULL,
    status              text NOT NULL DEFAULT 'pending'
                            CHECK (status IN ('pending','approved','spam','rejected')),
    moderated_by_user_id uuid REFERENCES public.users(id),
    moderated_at        timestamptz,
    ip_address          inet,
    user_agent          text,
    created_at          timestamptz NOT NULL DEFAULT now(),
    updated_at          timestamptz NOT NULL DEFAULT now(),
    deleted_at          timestamptz
);

CREATE INDEX IF NOT EXISTS idx_cj_website_comments_post_approved
    ON module_cj_website.comments (post_id, created_at)
    WHERE deleted_at IS NULL AND status = 'approved';

CREATE INDEX IF NOT EXISTS idx_cj_website_comments_pending
    ON module_cj_website.comments (created_at)
    WHERE deleted_at IS NULL AND status = 'pending';

CREATE INDEX IF NOT EXISTS idx_cj_website_comments_contact
    ON module_cj_website.comments (contact_id);

CREATE INDEX IF NOT EXISTS idx_cj_website_comments_parent
    ON module_cj_website.comments (parent_comment_id)
    WHERE parent_comment_id IS NOT NULL;

-- ------------------------------------------------------------
-- updated_at trigger function
-- ------------------------------------------------------------
CREATE OR REPLACE FUNCTION module_cj_website.set_updated_at()
RETURNS trigger AS $$
BEGIN
    NEW.updated_at = now();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

-- ------------------------------------------------------------
-- triggers
-- ------------------------------------------------------------
DROP TRIGGER IF EXISTS trg_cj_website_contacts_web_updated_at ON module_cj_website.contacts_web;
CREATE TRIGGER trg_cj_website_contacts_web_updated_at
    BEFORE UPDATE ON module_cj_website.contacts_web
    FOR EACH ROW EXECUTE FUNCTION module_cj_website.set_updated_at();

DROP TRIGGER IF EXISTS trg_cj_website_posts_updated_at ON module_cj_website.posts;
CREATE TRIGGER trg_cj_website_posts_updated_at
    BEFORE UPDATE ON module_cj_website.posts
    FOR EACH ROW EXECUTE FUNCTION module_cj_website.set_updated_at();

DROP TRIGGER IF EXISTS trg_cj_website_categories_updated_at ON module_cj_website.categories;
CREATE TRIGGER trg_cj_website_categories_updated_at
    BEFORE UPDATE ON module_cj_website.categories
    FOR EACH ROW EXECUTE FUNCTION module_cj_website.set_updated_at();

DROP TRIGGER IF EXISTS trg_cj_website_comments_updated_at ON module_cj_website.comments;
CREATE TRIGGER trg_cj_website_comments_updated_at
    BEFORE UPDATE ON module_cj_website.comments
    FOR EACH ROW EXECUTE FUNCTION module_cj_website.set_updated_at();
