-- Whiteboard / Diagramming schema
-- Run against an existing database to add whiteboard capability

CREATE SCHEMA IF NOT EXISTS whiteboard;

-- Boards (canvases)
CREATE TABLE whiteboard.boards (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name text NOT NULL DEFAULT 'Untitled Board',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

-- Shapes (rectangles, ellipses, diamonds, text blocks, etc.)
CREATE TABLE whiteboard.shapes (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    board_id uuid NOT NULL REFERENCES whiteboard.boards(id) ON DELETE CASCADE,
    shape_type text NOT NULL DEFAULT 'rectangle',
    x float NOT NULL DEFAULT 0,
    y float NOT NULL DEFAULT 0,
    width float NOT NULL DEFAULT 120,
    height float NOT NULL DEFAULT 80,
    rotation float NOT NULL DEFAULT 0,
    z_index int NOT NULL DEFAULT 0,
    text text NOT NULL DEFAULT '',
    fill_color text NOT NULL DEFAULT '#ffffff',
    stroke_color text NOT NULL DEFAULT '#000000',
    stroke_width float NOT NULL DEFAULT 2,
    font_size float NOT NULL DEFAULT 14,
    font_color text NOT NULL DEFAULT '#000000',
    text_align text NOT NULL DEFAULT 'center',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX idx_shapes_board_id ON whiteboard.shapes(board_id);

-- Connectors (lines between shapes)
CREATE TABLE whiteboard.connectors (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    board_id uuid NOT NULL REFERENCES whiteboard.boards(id) ON DELETE CASCADE,
    source_shape_id uuid NOT NULL REFERENCES whiteboard.shapes(id) ON DELETE CASCADE,
    target_shape_id uuid NOT NULL REFERENCES whiteboard.shapes(id) ON DELETE CASCADE,
    source_anchor text NOT NULL DEFAULT 'auto',
    target_anchor text NOT NULL DEFAULT 'auto',
    source_end_style text NOT NULL DEFAULT 'none',
    target_end_style text NOT NULL DEFAULT 'arrow',
    line_style text NOT NULL DEFAULT 'solid',
    path_type text NOT NULL DEFAULT 'straight',
    stroke_color text NOT NULL DEFAULT '#000000',
    stroke_width float NOT NULL DEFAULT 2,
    label text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX idx_connectors_board_id ON whiteboard.connectors(board_id);
CREATE INDEX idx_connectors_source ON whiteboard.connectors(source_shape_id);
CREATE INDEX idx_connectors_target ON whiteboard.connectors(target_shape_id);

-- Auto-update updated_at timestamps
CREATE OR REPLACE FUNCTION whiteboard.set_updated_at()
RETURNS trigger AS $$
BEGIN
    NEW.updated_at = now();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_boards_updated_at
    BEFORE UPDATE ON whiteboard.boards
    FOR EACH ROW EXECUTE FUNCTION whiteboard.set_updated_at();

CREATE TRIGGER trg_shapes_updated_at
    BEFORE UPDATE ON whiteboard.shapes
    FOR EACH ROW EXECUTE FUNCTION whiteboard.set_updated_at();

CREATE TRIGGER trg_connectors_updated_at
    BEFORE UPDATE ON whiteboard.connectors
    FOR EACH ROW EXECUTE FUNCTION whiteboard.set_updated_at();
