-- Per-tenant AI token accounting.
--
-- token_usage is an append-only event log: one row per successful Anthropic
-- API call, with the four token counts the SDK reports (input, output,
-- cache-read, cache-write). The current period total is computed by SUM
-- over rows where created_at >= date_trunc('month', now()). Same philosophy
-- as the storage gauge: truth is truth, no counter to drift.
--
-- Caps live on the singleton tenant_settings row:
--   - max_tokens_per_period          → tenant-wide ceiling for the period
--   - max_tokens_per_user_per_period → per-user ceiling (NULL = no per-user cap)
-- NULL on either column means "no cap." Default is NULL on both so a tenant
-- with the migration applied but no plan-tier configured is uncapped, not
-- accidentally zero.

CREATE TABLE IF NOT EXISTS public.token_usage (
    id              uuid        DEFAULT gen_random_uuid() PRIMARY KEY,
    user_id         uuid,
    model           text,
    input_tokens    integer     DEFAULT 0,
    output_tokens   integer     DEFAULT 0,
    cache_read_tokens  integer  DEFAULT 0,
    cache_write_tokens integer  DEFAULT 0,
    created_at      timestamptz DEFAULT now()
);

CREATE INDEX IF NOT EXISTS token_usage_user_created_idx
    ON public.token_usage (user_id, created_at);

CREATE INDEX IF NOT EXISTS token_usage_created_idx
    ON public.token_usage (created_at);

ALTER TABLE tenant_settings
    ADD COLUMN IF NOT EXISTS max_tokens_per_period          bigint,
    ADD COLUMN IF NOT EXISTS max_tokens_per_user_per_period bigint;
