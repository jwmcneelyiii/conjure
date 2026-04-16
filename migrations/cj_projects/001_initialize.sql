--
-- Module cj_projects — project management
-- Source: pg_dump of projects_demo, 2026-04-15
--

CREATE SCHEMA IF NOT EXISTS module_cj_projects;

--
-- Name: default_item_status(); Type: FUNCTION; Schema: module_cj_projects; Owner: -
--

CREATE FUNCTION module_cj_projects.default_item_status() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    IF NEW.status_id IS NULL THEN
        SELECT id INTO NEW.status_id
        FROM module_cj_projects.project_statuses
        WHERE project_id = NEW.project_id
        ORDER BY sort_order
        LIMIT 1;
    END IF;
    RETURN NEW;
END;
$$;


--
-- Name: comments; Type: TABLE; Schema: module_cj_projects; Owner: -
--

CREATE TABLE module_cj_projects.comments (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    item_id uuid NOT NULL,
    author_id uuid,
    body text NOT NULL,
    created_at timestamp with time zone DEFAULT now()
);


--
-- Name: contacts; Type: TABLE; Schema: module_cj_projects; Owner: -
--

CREATE TABLE module_cj_projects.contacts (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    name text NOT NULL,
    email text,
    user_id uuid,
    created_at timestamp with time zone DEFAULT now(),
    default_project_id uuid
);


--
-- Name: items; Type: TABLE; Schema: module_cj_projects; Owner: -
--

CREATE TABLE module_cj_projects.items (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    project_id uuid NOT NULL,
    parent_item_id uuid,
    status_id uuid,
    assignee_id uuid,
    title text NOT NULL,
    description text,
    sort_order integer DEFAULT 0 NOT NULL,
    created_at timestamp with time zone DEFAULT now(),
    updated_at timestamp with time zone DEFAULT now()
);


--
-- Name: project_statuses; Type: TABLE; Schema: module_cj_projects; Owner: -
--

CREATE TABLE module_cj_projects.project_statuses (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    project_id uuid NOT NULL,
    name text NOT NULL,
    sort_order integer DEFAULT 0 NOT NULL,
    color text,
    is_terminal boolean DEFAULT false NOT NULL,
    created_at timestamp with time zone DEFAULT now()
);


--
-- Name: projects; Type: TABLE; Schema: module_cj_projects; Owner: -
--

CREATE TABLE module_cj_projects.projects (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    name text NOT NULL,
    description text,
    created_at timestamp with time zone DEFAULT now(),
    updated_at timestamp with time zone DEFAULT now(),
    "order" integer
);


--
-- Constraints
--

ALTER TABLE ONLY module_cj_projects.comments
    ADD CONSTRAINT comments_pkey PRIMARY KEY (id);

ALTER TABLE ONLY module_cj_projects.contacts
    ADD CONSTRAINT contacts_pkey PRIMARY KEY (id);

ALTER TABLE ONLY module_cj_projects.items
    ADD CONSTRAINT items_pkey PRIMARY KEY (id);

ALTER TABLE ONLY module_cj_projects.project_statuses
    ADD CONSTRAINT project_statuses_pkey PRIMARY KEY (id);

ALTER TABLE ONLY module_cj_projects.projects
    ADD CONSTRAINT projects_pkey PRIMARY KEY (id);


--
-- Indexes
--

CREATE INDEX idx_comments_item ON module_cj_projects.comments USING btree (item_id);

CREATE INDEX idx_items_assignee ON module_cj_projects.items USING btree (assignee_id);

CREATE INDEX idx_items_parent ON module_cj_projects.items USING btree (parent_item_id);

CREATE INDEX idx_items_project ON module_cj_projects.items USING btree (project_id);

CREATE INDEX idx_items_status ON module_cj_projects.items USING btree (status_id);

CREATE INDEX idx_project_statuses_project ON module_cj_projects.project_statuses USING btree (project_id, sort_order);


--
-- Trigger
--

CREATE TRIGGER trg_default_item_status BEFORE INSERT ON module_cj_projects.items FOR EACH ROW EXECUTE FUNCTION module_cj_projects.default_item_status();


--
-- Foreign keys
--

ALTER TABLE ONLY module_cj_projects.comments
    ADD CONSTRAINT comments_item_id_fkey FOREIGN KEY (item_id) REFERENCES module_cj_projects.items(id) ON DELETE CASCADE;

ALTER TABLE ONLY module_cj_projects.items
    ADD CONSTRAINT items_parent_item_id_fkey FOREIGN KEY (parent_item_id) REFERENCES module_cj_projects.items(id) ON DELETE CASCADE;

ALTER TABLE ONLY module_cj_projects.items
    ADD CONSTRAINT items_project_id_fkey FOREIGN KEY (project_id) REFERENCES module_cj_projects.projects(id) ON DELETE CASCADE;

ALTER TABLE ONLY module_cj_projects.items
    ADD CONSTRAINT items_status_id_fkey FOREIGN KEY (status_id) REFERENCES module_cj_projects.project_statuses(id);

ALTER TABLE ONLY module_cj_projects.project_statuses
    ADD CONSTRAINT project_statuses_project_id_fkey FOREIGN KEY (project_id) REFERENCES module_cj_projects.projects(id) ON DELETE CASCADE;
