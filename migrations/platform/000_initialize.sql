--
-- Platform migration 000 — baseline DDL
-- Source: pg_dump of conjure_dev, 2026-04-15
--

--
-- Name: module_cj_core; Type: SCHEMA; Schema: -; Owner: -
--

CREATE SCHEMA module_cj_core;


--
-- Name: uploads; Type: SCHEMA; Schema: -; Owner: -
--

CREATE SCHEMA uploads;


--
-- Name: team_directory; Type: SCHEMA; Schema: -; Owner: -
--

CREATE SCHEMA team_directory;


--
-- Name: set_updated_at(); Type: FUNCTION; Schema: module_cj_core; Owner: -
--

CREATE FUNCTION module_cj_core.set_updated_at() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    NEW.updated_at = now();
    RETURN NEW;
END;
$$;


--
-- Name: contact_activities; Type: TABLE; Schema: module_cj_core; Owner: -
--

CREATE TABLE module_cj_core.contact_activities (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    contact_id uuid NOT NULL,
    activity_type text NOT NULL,
    reference_id uuid,
    reference_table text,
    summary text,
    metadata jsonb,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: contacts; Type: TABLE; Schema: module_cj_core; Owner: -
--

CREATE TABLE module_cj_core.contacts (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    organization_id uuid,
    first_name text,
    last_name text,
    email text,
    phone text,
    title text,
    notes text,
    source text,
    marketing_opt_in boolean DEFAULT false NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    deleted_at timestamp with time zone
);


--
-- Name: organizations; Type: TABLE; Schema: module_cj_core; Owner: -
--

CREATE TABLE module_cj_core.organizations (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    name text NOT NULL,
    website text,
    phone text,
    address text,
    notes text,
    source text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    deleted_at timestamp with time zone,
    company_size integer,
    domain text
);


--
-- Name: annotations; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.annotations (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    connection_id uuid NOT NULL,
    schema_name text NOT NULL,
    table_name text NOT NULL,
    row_id text NOT NULL,
    user_id uuid,
    data jsonb DEFAULT '{}'::jsonb NOT NULL,
    updated_at timestamp with time zone DEFAULT now()
);


--
-- Name: branding; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.branding (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    name text DEFAULT 'default'::text NOT NULL,
    logo_url text,
    icon_url text,
    app_name text,
    color_primary text,
    color_secondary text,
    color_neutral text,
    color_mood text,
    font_heading text,
    font_body text,
    border_radius text DEFAULT 'medium'::text,
    density text DEFAULT 'normal'::text,
    shadow_style text DEFAULT 'subtle'::text,
    scraped_from text,
    derived_palette jsonb,
    created_at timestamp with time zone DEFAULT now(),
    updated_at timestamp with time zone DEFAULT now(),
    color_background text,
    color_surface text,
    color_text text,
    color_text_secondary text
);


--
-- Name: connections; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.connections (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    name character varying(200) NOT NULL,
    conn_type character varying(50) NOT NULL,
    config jsonb NOT NULL,
    catalog jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now(),
    updated_at timestamp with time zone DEFAULT now(),
    is_system boolean,
    is_substrate boolean DEFAULT false NOT NULL
);


--
-- Name: media; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.media (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    name text NOT NULL,
    mime_type text NOT NULL,
    data_url text NOT NULL,
    size_bytes integer,
    created_at timestamp with time zone DEFAULT now(),
    deleted_at timestamp with time zone
);


--
-- Name: page_errors; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.page_errors (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    page_id uuid,
    user_id uuid,
    error_type text NOT NULL,
    message text NOT NULL,
    detail jsonb DEFAULT '{}'::jsonb NOT NULL,
    resolved boolean DEFAULT false NOT NULL,
    created_at timestamp with time zone DEFAULT now()
);


--
-- Name: page_versions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.page_versions (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    page_id uuid NOT NULL,
    version_num integer NOT NULL,
    code text NOT NULL,
    prompt text,
    label text,
    created_at timestamp with time zone DEFAULT now(),
    notes text,
    design_image text,
    system_prompt text,
    build_time_ms integer
);


--
-- Name: pages; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.pages (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid NOT NULL,
    title text NOT NULL,
    nav_path text NOT NULL,
    code text NOT NULL,
    created_at timestamp with time zone DEFAULT now(),
    updated_at timestamp with time zone DEFAULT now(),
    role_id uuid,
    shared_annotations boolean DEFAULT false NOT NULL,
    group_annotations boolean DEFAULT false NOT NULL,
    target_type character varying(20) DEFAULT 'self'::character varying NOT NULL,
    target_role_id uuid,
    is_home boolean,
    embeds jsonb DEFAULT '[]'::jsonb,
    is_widget boolean,
    purpose character varying(20) DEFAULT 'internal'::character varying NOT NULL,
    public_path text,
    favicon_media_id uuid,
    description text,
    connection_ids jsonb,
    published_version_id uuid,
    website_id uuid,
    available_media jsonb DEFAULT '[]'::jsonb NOT NULL,
    widget_settings jsonb,
    build_options jsonb DEFAULT '{}'::jsonb NOT NULL
);


--
-- Name: roles; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.roles (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    name character varying(100) NOT NULL,
    description text,
    created_at timestamp with time zone DEFAULT now(),
    is_system boolean DEFAULT false NOT NULL,
    can_build boolean DEFAULT false NOT NULL,
    can_publish_to jsonb DEFAULT '[]'::jsonb NOT NULL
);


--
-- Name: settings; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.settings (
    key text NOT NULL,
    value text NOT NULL,
    updated_at timestamp with time zone DEFAULT now()
);


--
-- Name: tenant_settings; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.tenant_settings (
    id integer DEFAULT 1 NOT NULL,
    jwt_secret_ssm text NOT NULL,
    saml_sp_entity_id text,
    saml_idp_entity_id text,
    saml_idp_sso_url text,
    saml_idp_cert text,
    CONSTRAINT tenant_settings_id_check CHECK ((id = 1))
);


--
-- Name: user_roles; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.user_roles (
    user_id uuid NOT NULL,
    role_id uuid NOT NULL
);


--
-- Name: users; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.users (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    username text NOT NULL,
    password text NOT NULL,
    email text,
    created_at timestamp with time zone DEFAULT now(),
    landing_page_id uuid,
    nav_order jsonb DEFAULT '[]'::jsonb NOT NULL,
    nav_tree jsonb DEFAULT '[]'::jsonb,
    deactivated_at timestamp with time zone
);


--
-- Name: websites; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.websites (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    domain text NOT NULL,
    name text NOT NULL,
    nav_tree jsonb DEFAULT '[]'::jsonb,
    default_embeds jsonb DEFAULT '[]'::jsonb,
    branding_id uuid,
    created_at timestamp with time zone DEFAULT now(),
    updated_at timestamp with time zone DEFAULT now()
);


--
-- Name: users; Type: VIEW; Schema: team_directory; Owner: -
--

CREATE VIEW team_directory.users AS
 SELECT id,
    username AS display_name,
    email,
    (deactivated_at IS NULL) AS active
   FROM public.users;


--
-- Name: contact_activities contact_activities_pkey; Type: CONSTRAINT; Schema: module_cj_core; Owner: -
--

ALTER TABLE ONLY module_cj_core.contact_activities
    ADD CONSTRAINT contact_activities_pkey PRIMARY KEY (id);


--
-- Name: contacts contacts_pkey; Type: CONSTRAINT; Schema: module_cj_core; Owner: -
--

ALTER TABLE ONLY module_cj_core.contacts
    ADD CONSTRAINT contacts_pkey PRIMARY KEY (id);


--
-- Name: organizations organizations_pkey; Type: CONSTRAINT; Schema: module_cj_core; Owner: -
--

ALTER TABLE ONLY module_cj_core.organizations
    ADD CONSTRAINT organizations_pkey PRIMARY KEY (id);


--
-- Name: annotations annotations_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.annotations
    ADD CONSTRAINT annotations_pkey PRIMARY KEY (id);


--
-- Name: branding branding_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.branding
    ADD CONSTRAINT branding_pkey PRIMARY KEY (id);


--
-- Name: connections connections_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.connections
    ADD CONSTRAINT connections_pkey PRIMARY KEY (id);


--
-- Name: media media_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.media
    ADD CONSTRAINT media_pkey PRIMARY KEY (id);


--
-- Name: page_errors page_errors_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.page_errors
    ADD CONSTRAINT page_errors_pkey PRIMARY KEY (id);


--
-- Name: page_versions page_versions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.page_versions
    ADD CONSTRAINT page_versions_pkey PRIMARY KEY (id);


--
-- Name: pages pages_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.pages
    ADD CONSTRAINT pages_pkey PRIMARY KEY (id);


--
-- Name: roles roles_name_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.roles
    ADD CONSTRAINT roles_name_key UNIQUE (name);


--
-- Name: roles roles_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.roles
    ADD CONSTRAINT roles_pkey PRIMARY KEY (id);


--
-- Name: settings settings_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.settings
    ADD CONSTRAINT settings_pkey PRIMARY KEY (key);


--
-- Name: tenant_settings tenant_settings_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.tenant_settings
    ADD CONSTRAINT tenant_settings_pkey PRIMARY KEY (id);


--
-- Name: user_roles user_roles_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_roles
    ADD CONSTRAINT user_roles_pkey PRIMARY KEY (user_id, role_id);


--
-- Name: users users_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_pkey PRIMARY KEY (id);


--
-- Name: users users_username_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_username_key UNIQUE (username);


--
-- Name: websites websites_domain_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.websites
    ADD CONSTRAINT websites_domain_key UNIQUE (domain);


--
-- Name: websites websites_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.websites
    ADD CONSTRAINT websites_pkey PRIMARY KEY (id);


--
-- Name: idx_cj_core_activities_contact; Type: INDEX; Schema: module_cj_core; Owner: -
--

CREATE INDEX idx_cj_core_activities_contact ON module_cj_core.contact_activities USING btree (contact_id, created_at DESC);


--
-- Name: idx_cj_core_activities_metadata; Type: INDEX; Schema: module_cj_core; Owner: -
--

CREATE INDEX idx_cj_core_activities_metadata ON module_cj_core.contact_activities USING gin (metadata) WHERE (metadata IS NOT NULL);


--
-- Name: idx_cj_core_activities_ref; Type: INDEX; Schema: module_cj_core; Owner: -
--

CREATE INDEX idx_cj_core_activities_ref ON module_cj_core.contact_activities USING btree (reference_id) WHERE (reference_id IS NOT NULL);


--
-- Name: idx_cj_core_activities_ses_message; Type: INDEX; Schema: module_cj_core; Owner: -
--

CREATE INDEX idx_cj_core_activities_ses_message ON module_cj_core.contact_activities USING btree (((metadata ->> 'ses_message_id'::text))) WHERE ((activity_type = 'email_sent'::text) AND ((metadata ->> 'ses_message_id'::text) IS NOT NULL));


--
-- Name: idx_cj_core_activities_type; Type: INDEX; Schema: module_cj_core; Owner: -
--

CREATE INDEX idx_cj_core_activities_type ON module_cj_core.contact_activities USING btree (activity_type);


--
-- Name: idx_cj_core_contacts_email; Type: INDEX; Schema: module_cj_core; Owner: -
--

CREATE INDEX idx_cj_core_contacts_email ON module_cj_core.contacts USING btree (lower(email)) WHERE (deleted_at IS NULL);


--
-- Name: idx_cj_core_contacts_lname; Type: INDEX; Schema: module_cj_core; Owner: -
--

CREATE INDEX idx_cj_core_contacts_lname ON module_cj_core.contacts USING btree (lower(last_name)) WHERE (deleted_at IS NULL);


--
-- Name: idx_cj_core_contacts_org; Type: INDEX; Schema: module_cj_core; Owner: -
--

CREATE INDEX idx_cj_core_contacts_org ON module_cj_core.contacts USING btree (organization_id) WHERE (deleted_at IS NULL);


--
-- Name: idx_cj_core_orgs_domain; Type: INDEX; Schema: module_cj_core; Owner: -
--

CREATE INDEX idx_cj_core_orgs_domain ON module_cj_core.organizations USING btree (lower(domain)) WHERE ((deleted_at IS NULL) AND (domain IS NOT NULL));


--
-- Name: idx_cj_core_orgs_name; Type: INDEX; Schema: module_cj_core; Owner: -
--

CREATE INDEX idx_cj_core_orgs_name ON module_cj_core.organizations USING btree (lower(name)) WHERE (deleted_at IS NULL);


--
-- Name: annotations_personal_unique; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX annotations_personal_unique ON public.annotations USING btree (connection_id, schema_name, table_name, row_id, user_id) WHERE (user_id IS NOT NULL);


--
-- Name: annotations_shared_unique; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX annotations_shared_unique ON public.annotations USING btree (connection_id, schema_name, table_name, row_id) WHERE (user_id IS NULL);


--
-- Name: idx_users_active; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_users_active ON public.users USING btree (id) WHERE (deactivated_at IS NULL);


--
-- Name: pages_role_nav_unique; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX pages_role_nav_unique ON public.pages USING btree (role_id, nav_path) WHERE (role_id IS NOT NULL);


--
-- Name: contacts trg_cj_core_contacts_updated_at; Type: TRIGGER; Schema: module_cj_core; Owner: -
--

CREATE TRIGGER trg_cj_core_contacts_updated_at BEFORE UPDATE ON module_cj_core.contacts FOR EACH ROW EXECUTE FUNCTION module_cj_core.set_updated_at();


--
-- Name: organizations trg_cj_core_orgs_updated_at; Type: TRIGGER; Schema: module_cj_core; Owner: -
--

CREATE TRIGGER trg_cj_core_orgs_updated_at BEFORE UPDATE ON module_cj_core.organizations FOR EACH ROW EXECUTE FUNCTION module_cj_core.set_updated_at();


--
-- Name: contact_activities contact_activities_contact_id_fkey; Type: FK CONSTRAINT; Schema: module_cj_core; Owner: -
--

ALTER TABLE ONLY module_cj_core.contact_activities
    ADD CONSTRAINT contact_activities_contact_id_fkey FOREIGN KEY (contact_id) REFERENCES module_cj_core.contacts(id) ON DELETE CASCADE;


--
-- Name: contacts contacts_organization_id_fkey; Type: FK CONSTRAINT; Schema: module_cj_core; Owner: -
--

ALTER TABLE ONLY module_cj_core.contacts
    ADD CONSTRAINT contacts_organization_id_fkey FOREIGN KEY (organization_id) REFERENCES module_cj_core.organizations(id) ON DELETE SET NULL;


--
-- Name: annotations annotations_connection_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.annotations
    ADD CONSTRAINT annotations_connection_id_fkey FOREIGN KEY (connection_id) REFERENCES public.connections(id) ON DELETE CASCADE;


--
-- Name: annotations annotations_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.annotations
    ADD CONSTRAINT annotations_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: page_errors page_errors_page_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.page_errors
    ADD CONSTRAINT page_errors_page_id_fkey FOREIGN KEY (page_id) REFERENCES public.pages(id) ON DELETE SET NULL;


--
-- Name: page_versions page_versions_page_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.page_versions
    ADD CONSTRAINT page_versions_page_id_fkey FOREIGN KEY (page_id) REFERENCES public.pages(id);


--
-- Name: pages pages_published_version_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.pages
    ADD CONSTRAINT pages_published_version_id_fkey FOREIGN KEY (published_version_id) REFERENCES public.page_versions(id);


--
-- Name: pages pages_role_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.pages
    ADD CONSTRAINT pages_role_id_fkey FOREIGN KEY (role_id) REFERENCES public.roles(id);


--
-- Name: pages pages_target_role_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.pages
    ADD CONSTRAINT pages_target_role_id_fkey FOREIGN KEY (target_role_id) REFERENCES public.roles(id);


--
-- Name: pages pages_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.pages
    ADD CONSTRAINT pages_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id);


--
-- Name: pages pages_website_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.pages
    ADD CONSTRAINT pages_website_id_fkey FOREIGN KEY (website_id) REFERENCES public.websites(id);


--
-- Name: user_roles user_roles_role_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_roles
    ADD CONSTRAINT user_roles_role_id_fkey FOREIGN KEY (role_id) REFERENCES public.roles(id) ON DELETE CASCADE;


--
-- Name: user_roles user_roles_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_roles
    ADD CONSTRAINT user_roles_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: websites websites_branding_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.websites
    ADD CONSTRAINT websites_branding_id_fkey FOREIGN KEY (branding_id) REFERENCES public.branding(id);


--
-- PostgreSQL database dump complete
--

