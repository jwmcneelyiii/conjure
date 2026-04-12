-- ============================================================
-- module_cj_core migration 003
-- Universal contact activity log.
-- Any module (store, website, CRM, etc.) can register
-- activities against a contact for a unified timeline.
-- ============================================================

CREATE TABLE module_cj_core.contact_activities (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    contact_id       uuid NOT NULL REFERENCES module_cj_core.contacts(id) ON DELETE CASCADE,
    activity_type    text NOT NULL,
    reference_id     uuid,
    reference_table  text,
    summary          text,
    metadata         jsonb,
    created_at       timestamptz NOT NULL DEFAULT now()
);

COMMENT ON COLUMN module_cj_core.contact_activities.activity_type IS
    'Freeform type tag: order_placed, email_sent, inquiry, note, etc.';

COMMENT ON COLUMN module_cj_core.contact_activities.reference_id IS
    'UUID of the related row (order, email, inquiry, etc.) in the originating module.';

COMMENT ON COLUMN module_cj_core.contact_activities.reference_table IS
    'Fully-qualified table name (e.g. module_cj_store.orders) so the UI can link back.';

COMMENT ON COLUMN module_cj_core.contact_activities.summary IS
    'Human-readable one-liner shown in the contact timeline.';

CREATE INDEX idx_cj_core_activities_contact
    ON module_cj_core.contact_activities (contact_id, created_at DESC);

CREATE INDEX idx_cj_core_activities_type
    ON module_cj_core.contact_activities (activity_type);

CREATE INDEX idx_cj_core_activities_ref
    ON module_cj_core.contact_activities (reference_id)
    WHERE reference_id IS NOT NULL;

-- SES webhook lookups by message ID
CREATE INDEX idx_cj_core_activities_ses_message
    ON module_cj_core.contact_activities ((metadata->>'ses_message_id'))
    WHERE activity_type = 'email_sent' AND metadata->>'ses_message_id' IS NOT NULL;

-- General metadata queries (bounce reports, delivery stats, etc.)
CREATE INDEX idx_cj_core_activities_metadata
    ON module_cj_core.contact_activities USING gin (metadata)
    WHERE metadata IS NOT NULL;
