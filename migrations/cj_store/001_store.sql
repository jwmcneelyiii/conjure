-- ============================================================
-- module_cj_store (idempotent)
-- E-commerce: products, orders, line items, shipping, coupons
-- Owned by EnvisionData. Super-admin only for DDL.
-- ============================================================

CREATE SCHEMA IF NOT EXISTS module_cj_store;
GRANT USAGE ON SCHEMA module_cj_store TO conjure_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA module_cj_store GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO conjure_app;

-- ------------------------------------------------------------
-- updated_at trigger function
-- ------------------------------------------------------------
CREATE OR REPLACE FUNCTION module_cj_store.set_updated_at()
RETURNS trigger AS $$
BEGIN
    NEW.updated_at = now();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

-- ------------------------------------------------------------
-- products
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS module_cj_store.products (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name             text NOT NULL,
    slug             text NOT NULL,
    description      text,
    image_url        text,
    base_price       numeric(10,2) NOT NULL DEFAULT 0,
    tag              text CHECK (tag IN ('NEW','HOT','SALE')),
    status           text NOT NULL DEFAULT 'active' CHECK (status IN ('active','inactive')),
    sort_order       integer NOT NULL DEFAULT 0,
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now(),
    deleted_at       timestamptz
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_cj_store_products_slug
    ON module_cj_store.products (lower(slug))
    WHERE deleted_at IS NULL;

CREATE INDEX IF NOT EXISTS idx_cj_store_products_status
    ON module_cj_store.products (status, sort_order)
    WHERE deleted_at IS NULL;

-- ------------------------------------------------------------
-- product_options
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS module_cj_store.product_options (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    product_id       uuid NOT NULL REFERENCES module_cj_store.products(id) ON DELETE CASCADE,
    option_group     text NOT NULL,
    option_label     text NOT NULL,
    price_adjustment numeric(10,2) NOT NULL DEFAULT 0,
    sort_order       integer NOT NULL DEFAULT 0,
    created_at       timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_cj_store_product_options_product
    ON module_cj_store.product_options (product_id, sort_order);

-- ------------------------------------------------------------
-- shipping_methods
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS module_cj_store.shipping_methods (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name             text NOT NULL,
    description      text,
    base_cost        numeric(10,2) NOT NULL DEFAULT 0,
    estimated_days   text,
    is_active        boolean NOT NULL DEFAULT true,
    sort_order       integer NOT NULL DEFAULT 0,
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now()
);

-- ------------------------------------------------------------
-- coupons
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS module_cj_store.coupons (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    code             text NOT NULL,
    discount_type    text NOT NULL CHECK (discount_type IN ('percent','fixed')),
    discount_value   numeric(10,2) NOT NULL,
    min_order_amount numeric(10,2),
    max_uses         integer,
    times_used       integer NOT NULL DEFAULT 0,
    valid_from       timestamptz,
    valid_until      timestamptz,
    is_active        boolean NOT NULL DEFAULT true,
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_cj_store_coupons_code
    ON module_cj_store.coupons (lower(code))
    WHERE is_active = true;

-- ------------------------------------------------------------
-- orders
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS module_cj_store.orders (
    id                      uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    order_number            serial NOT NULL,
    contact_id              uuid REFERENCES module_cj_core.contacts(id) ON DELETE SET NULL,
    full_name               text NOT NULL,
    email                   text NOT NULL,
    shipping_address_line1  text,
    shipping_address_line2  text,
    shipping_city           text,
    shipping_state          text,
    shipping_zip            text,
    shipping_country        text DEFAULT 'US',
    shipping_method_id      uuid REFERENCES module_cj_store.shipping_methods(id) ON DELETE SET NULL,
    subtotal                numeric(10,2) NOT NULL DEFAULT 0,
    shipping_cost           numeric(10,2) NOT NULL DEFAULT 0,
    tax_amount              numeric(10,2) NOT NULL DEFAULT 0,
    discount_amount         numeric(10,2) NOT NULL DEFAULT 0,
    total                   numeric(10,2) NOT NULL DEFAULT 0,
    coupon_code             text,
    stripe_payment_intent_id text,
    stripe_charge_id        text,
    status                  text NOT NULL DEFAULT 'pending'
                            CHECK (status IN ('pending','paid','shipped','delivered','cancelled','refunded')),
    confirmation_sent_at    timestamptz,
    created_at              timestamptz NOT NULL DEFAULT now(),
    updated_at              timestamptz NOT NULL DEFAULT now(),
    deleted_at              timestamptz
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_cj_store_orders_number
    ON module_cj_store.orders (order_number);

CREATE INDEX IF NOT EXISTS idx_cj_store_orders_contact
    ON module_cj_store.orders (contact_id)
    WHERE deleted_at IS NULL;

CREATE INDEX IF NOT EXISTS idx_cj_store_orders_status
    ON module_cj_store.orders (status)
    WHERE deleted_at IS NULL;

CREATE INDEX IF NOT EXISTS idx_cj_store_orders_email
    ON module_cj_store.orders (lower(email))
    WHERE deleted_at IS NULL;

-- ------------------------------------------------------------
-- order_line_items
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS module_cj_store.order_line_items (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    order_id         uuid NOT NULL REFERENCES module_cj_store.orders(id) ON DELETE CASCADE,
    product_id       uuid REFERENCES module_cj_store.products(id) ON DELETE SET NULL,
    product_name     text NOT NULL,
    unit_price       numeric(10,2) NOT NULL,
    quantity         integer NOT NULL DEFAULT 1,
    selected_options jsonb DEFAULT '[]',
    line_total       numeric(10,2) NOT NULL,
    created_at       timestamptz NOT NULL DEFAULT now()
);

COMMENT ON COLUMN module_cj_store.order_line_items.selected_options IS
    'JSON array of chosen options, e.g. [{"group":"Color","label":"Red","price_adjustment":0}]';

CREATE INDEX IF NOT EXISTS idx_cj_store_line_items_order
    ON module_cj_store.order_line_items (order_id);

-- ------------------------------------------------------------
-- store_settings (single-row config for this tenant's store)
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS module_cj_store.store_settings (
    id                        integer PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    stripe_publishable_key    text,
    stripe_secret_key_ssm     text,
    stripe_webhook_secret_ssm text,
    store_from_email           text,
    created_at                timestamptz NOT NULL DEFAULT now(),
    updated_at                timestamptz NOT NULL DEFAULT now()
);

-- ------------------------------------------------------------
-- triggers
-- ------------------------------------------------------------
DROP TRIGGER IF EXISTS trg_cj_store_products_updated_at ON module_cj_store.products;
CREATE TRIGGER trg_cj_store_products_updated_at
    BEFORE UPDATE ON module_cj_store.products
    FOR EACH ROW EXECUTE FUNCTION module_cj_store.set_updated_at();

DROP TRIGGER IF EXISTS trg_cj_store_shipping_methods_updated_at ON module_cj_store.shipping_methods;
CREATE TRIGGER trg_cj_store_shipping_methods_updated_at
    BEFORE UPDATE ON module_cj_store.shipping_methods
    FOR EACH ROW EXECUTE FUNCTION module_cj_store.set_updated_at();

DROP TRIGGER IF EXISTS trg_cj_store_coupons_updated_at ON module_cj_store.coupons;
CREATE TRIGGER trg_cj_store_coupons_updated_at
    BEFORE UPDATE ON module_cj_store.coupons
    FOR EACH ROW EXECUTE FUNCTION module_cj_store.set_updated_at();

DROP TRIGGER IF EXISTS trg_cj_store_orders_updated_at ON module_cj_store.orders;
CREATE TRIGGER trg_cj_store_orders_updated_at
    BEFORE UPDATE ON module_cj_store.orders
    FOR EACH ROW EXECUTE FUNCTION module_cj_store.set_updated_at();

DROP TRIGGER IF EXISTS trg_cj_store_settings_updated_at ON module_cj_store.store_settings;
CREATE TRIGGER trg_cj_store_settings_updated_at
    BEFORE UPDATE ON module_cj_store.store_settings
    FOR EACH ROW EXECUTE FUNCTION module_cj_store.set_updated_at();
