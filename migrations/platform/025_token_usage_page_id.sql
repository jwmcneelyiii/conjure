-- Attribute token usage to the page it was spent on.
--
-- token_usage gets a nullable page_id so per-version cost can be computed
-- by SUMming rows in the time window between consecutive page_versions
-- rows. Nullable because some AI calls aren't page-scoped (homepage
-- suggestions, brand scrape).

ALTER TABLE public.token_usage
    ADD COLUMN IF NOT EXISTS page_id uuid;

CREATE INDEX IF NOT EXISTS token_usage_page_created_idx
    ON public.token_usage (page_id, created_at)
    WHERE page_id IS NOT NULL;
