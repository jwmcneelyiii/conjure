-- ============================================================
-- module_cj_store migration 002 (idempotent)
-- Tax rates by state/region. Lookup by buyer's shipping state
-- at checkout — no match means no tax collected.
-- ============================================================

CREATE TABLE IF NOT EXISTS module_cj_store.tax_rates (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    region_code      text NOT NULL,
    region_name      text NOT NULL,
    rate             numeric(5,4) NOT NULL,
    is_active        boolean NOT NULL DEFAULT true,
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now()
);

COMMENT ON COLUMN module_cj_store.tax_rates.region_code IS
    'State/province code, e.g. "TX", "CA", "ON". Matched against shipping_state at checkout.';

COMMENT ON COLUMN module_cj_store.tax_rates.rate IS
    'Decimal tax rate, e.g. 0.0825 for 8.25%.';

CREATE UNIQUE INDEX IF NOT EXISTS idx_cj_store_tax_rates_region
    ON module_cj_store.tax_rates (lower(region_code))
    WHERE is_active = true;

DROP TRIGGER IF EXISTS trg_cj_store_tax_rates_updated_at ON module_cj_store.tax_rates;
CREATE TRIGGER trg_cj_store_tax_rates_updated_at
    BEFORE UPDATE ON module_cj_store.tax_rates
    FOR EACH ROW EXECUTE FUNCTION module_cj_store.set_updated_at();
