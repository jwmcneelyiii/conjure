-- Project Manager schema
-- Database: projects_demo

CREATE TABLE contacts (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name        text NOT NULL,
    email       text,
    user_id     uuid,  -- optional link to conjure_demo.users(id)
    created_at  timestamptz DEFAULT now()
);

CREATE TABLE projects (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name        text NOT NULL,
    description text,
    created_at  timestamptz DEFAULT now(),
    updated_at  timestamptz DEFAULT now()
);

CREATE TABLE project_statuses (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id  uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name        text NOT NULL,
    sort_order  int NOT NULL DEFAULT 0,
    color       text,
    is_terminal boolean NOT NULL DEFAULT false,
    created_at  timestamptz DEFAULT now()
);

CREATE INDEX idx_project_statuses_project ON project_statuses(project_id, sort_order);

CREATE TABLE items (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id      uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    parent_item_id  uuid REFERENCES items(id) ON DELETE CASCADE,
    status_id       uuid NOT NULL REFERENCES project_statuses(id),
    assignee_id     uuid,  -- loose ref, could be a contact or a conjure user
    title           text NOT NULL,
    description     text,
    sort_order      int NOT NULL DEFAULT 0,
    created_at      timestamptz DEFAULT now(),
    updated_at      timestamptz DEFAULT now()
);

CREATE INDEX idx_items_project ON items(project_id);
CREATE INDEX idx_items_parent ON items(parent_item_id);
CREATE INDEX idx_items_status ON items(status_id);
CREATE INDEX idx_items_assignee ON items(assignee_id);

CREATE TABLE comments (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    item_id     uuid NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    author_id   uuid,  -- loose ref, could be a contact or a conjure user
    body        text NOT NULL,
    created_at  timestamptz DEFAULT now()
);

CREATE INDEX idx_comments_item ON comments(item_id);

-- Auto-assign first project status when status_id is not provided
CREATE OR REPLACE FUNCTION default_item_status()
RETURNS TRIGGER AS $$
BEGIN
    IF NEW.status_id IS NULL THEN
        SELECT id INTO NEW.status_id
        FROM project_statuses
        WHERE project_id = NEW.project_id
        ORDER BY sort_order
        LIMIT 1;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_default_item_status
    BEFORE INSERT ON items
    FOR EACH ROW
    EXECUTE FUNCTION default_item_status();
