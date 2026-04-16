--
-- Module cj_whiteboard — collaborative whiteboard
-- Source: pg_dump of conjure_demo.module_whiteboard, 2026-04-15
--

CREATE SCHEMA IF NOT EXISTS module_cj_whiteboard;


--
-- Name: set_updated_at(); Type: FUNCTION; Schema: module_whiteboard; Owner: -
--

CREATE FUNCTION module_cj_whiteboard.set_updated_at() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    NEW.updated_at = now();
    RETURN NEW;
END;
$$;


--
-- Name: boards; Type: TABLE; Schema: module_whiteboard; Owner: -
--

CREATE TABLE module_cj_whiteboard.boards (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    name text DEFAULT 'Untitled Board'::text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: connectors; Type: TABLE; Schema: module_whiteboard; Owner: -
--

CREATE TABLE module_cj_whiteboard.connectors (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    board_id uuid NOT NULL,
    source_shape_id uuid NOT NULL,
    target_shape_id uuid NOT NULL,
    source_anchor text DEFAULT 'auto'::text NOT NULL,
    target_anchor text DEFAULT 'auto'::text NOT NULL,
    source_end_style text DEFAULT 'none'::text NOT NULL,
    target_end_style text DEFAULT 'arrow'::text NOT NULL,
    line_style text DEFAULT 'solid'::text NOT NULL,
    path_type text DEFAULT 'straight'::text NOT NULL,
    stroke_color text DEFAULT '#000000'::text NOT NULL,
    stroke_width double precision DEFAULT 2 NOT NULL,
    label text DEFAULT ''::text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: shapes; Type: TABLE; Schema: module_whiteboard; Owner: -
--

CREATE TABLE module_cj_whiteboard.shapes (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    board_id uuid NOT NULL,
    shape_type text DEFAULT 'rectangle'::text NOT NULL,
    x double precision DEFAULT 0 NOT NULL,
    y double precision DEFAULT 0 NOT NULL,
    width double precision DEFAULT 120 NOT NULL,
    height double precision DEFAULT 80 NOT NULL,
    rotation double precision DEFAULT 0 NOT NULL,
    z_index integer DEFAULT 0 NOT NULL,
    text text DEFAULT ''::text NOT NULL,
    fill_color text DEFAULT '#ffffff'::text NOT NULL,
    stroke_color text DEFAULT '#000000'::text NOT NULL,
    stroke_width double precision DEFAULT 2 NOT NULL,
    font_size double precision DEFAULT 14 NOT NULL,
    font_color text DEFAULT '#000000'::text NOT NULL,
    text_align text DEFAULT 'center'::text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: boards boards_pkey; Type: CONSTRAINT; Schema: module_whiteboard; Owner: -
--

ALTER TABLE ONLY module_cj_whiteboard.boards
    ADD CONSTRAINT boards_pkey PRIMARY KEY (id);


--
-- Name: connectors connectors_pkey; Type: CONSTRAINT; Schema: module_whiteboard; Owner: -
--

ALTER TABLE ONLY module_cj_whiteboard.connectors
    ADD CONSTRAINT connectors_pkey PRIMARY KEY (id);


--
-- Name: shapes shapes_pkey; Type: CONSTRAINT; Schema: module_whiteboard; Owner: -
--

ALTER TABLE ONLY module_cj_whiteboard.shapes
    ADD CONSTRAINT shapes_pkey PRIMARY KEY (id);


--
-- Name: idx_connectors_board_id; Type: INDEX; Schema: module_whiteboard; Owner: -
--

CREATE INDEX idx_connectors_board_id ON module_cj_whiteboard.connectors USING btree (board_id);


--
-- Name: idx_connectors_source; Type: INDEX; Schema: module_whiteboard; Owner: -
--

CREATE INDEX idx_connectors_source ON module_cj_whiteboard.connectors USING btree (source_shape_id);


--
-- Name: idx_connectors_target; Type: INDEX; Schema: module_whiteboard; Owner: -
--

CREATE INDEX idx_connectors_target ON module_cj_whiteboard.connectors USING btree (target_shape_id);


--
-- Name: idx_shapes_board_id; Type: INDEX; Schema: module_whiteboard; Owner: -
--

CREATE INDEX idx_shapes_board_id ON module_cj_whiteboard.shapes USING btree (board_id);


--
-- Name: boards trg_boards_updated_at; Type: TRIGGER; Schema: module_whiteboard; Owner: -
--

CREATE TRIGGER trg_boards_updated_at BEFORE UPDATE ON module_cj_whiteboard.boards FOR EACH ROW EXECUTE FUNCTION module_cj_whiteboard.set_updated_at();


--
-- Name: connectors trg_connectors_updated_at; Type: TRIGGER; Schema: module_whiteboard; Owner: -
--

CREATE TRIGGER trg_connectors_updated_at BEFORE UPDATE ON module_cj_whiteboard.connectors FOR EACH ROW EXECUTE FUNCTION module_cj_whiteboard.set_updated_at();


--
-- Name: shapes trg_shapes_updated_at; Type: TRIGGER; Schema: module_whiteboard; Owner: -
--

CREATE TRIGGER trg_shapes_updated_at BEFORE UPDATE ON module_cj_whiteboard.shapes FOR EACH ROW EXECUTE FUNCTION module_cj_whiteboard.set_updated_at();


--
-- Name: connectors connectors_board_id_fkey; Type: FK CONSTRAINT; Schema: module_whiteboard; Owner: -
--

ALTER TABLE ONLY module_cj_whiteboard.connectors
    ADD CONSTRAINT connectors_board_id_fkey FOREIGN KEY (board_id) REFERENCES module_cj_whiteboard.boards(id) ON DELETE CASCADE;


--
-- Name: connectors connectors_source_shape_id_fkey; Type: FK CONSTRAINT; Schema: module_whiteboard; Owner: -
--

ALTER TABLE ONLY module_cj_whiteboard.connectors
    ADD CONSTRAINT connectors_source_shape_id_fkey FOREIGN KEY (source_shape_id) REFERENCES module_cj_whiteboard.shapes(id) ON DELETE CASCADE;


--
-- Name: connectors connectors_target_shape_id_fkey; Type: FK CONSTRAINT; Schema: module_whiteboard; Owner: -
--

ALTER TABLE ONLY module_cj_whiteboard.connectors
    ADD CONSTRAINT connectors_target_shape_id_fkey FOREIGN KEY (target_shape_id) REFERENCES module_cj_whiteboard.shapes(id) ON DELETE CASCADE;


--
-- Name: shapes shapes_board_id_fkey; Type: FK CONSTRAINT; Schema: module_whiteboard; Owner: -
--

ALTER TABLE ONLY module_cj_whiteboard.shapes
    ADD CONSTRAINT shapes_board_id_fkey FOREIGN KEY (board_id) REFERENCES module_cj_whiteboard.boards(id) ON DELETE CASCADE;


--
-- PostgreSQL database dump complete
--

