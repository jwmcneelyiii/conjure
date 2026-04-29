-- Consolidates the 'form' widget kind into 'detail' (the canonical name for
-- single-record surfaces, per Jim's call). Renames form-context button
-- actions to their detail-context counterparts. The JSON shapes match
-- exactly (FormLayout and DetailLayout are structurally identical) so this
-- is a straight string-level rewrite of wireframe_doc.
--
-- jsonb stores canonical (un-spaced) JSON, so the literal "kind":"form" is
-- safe to match. The risk of a string value somewhere containing the literal
-- bytes is negligible.
--
-- Applies to both pages.wireframe_doc and page_versions.wireframe_doc so
-- saved drafts AND historical versions stay parseable under the new schema.

UPDATE pages
SET wireframe_doc = (
    REPLACE(
        REPLACE(
            REPLACE(
                wireframe_doc::text,
                '"kind":"form"', '"kind":"detail"'
            ),
            '"type":"formSubmit"', '"type":"detailSubmit"'
        ),
        '"type":"formCancel"', '"type":"detailCancel"'
    )
)::jsonb
WHERE wireframe_doc IS NOT NULL;

UPDATE page_versions
SET wireframe_doc = (
    REPLACE(
        REPLACE(
            REPLACE(
                wireframe_doc::text,
                '"kind":"form"', '"kind":"detail"'
            ),
            '"type":"formSubmit"', '"type":"detailSubmit"'
        ),
        '"type":"formCancel"', '"type":"detailCancel"'
    )
)::jsonb
WHERE wireframe_doc IS NOT NULL;
