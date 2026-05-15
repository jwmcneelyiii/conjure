"""
Store module script — product catalog, orders, checkout, and Stripe webhook.
Used as a Conjure script data connection.

Tables:
  - products: product catalog (CRUD)
  - product_options: per-product options like color, assembly (CRUD)
  - shipping_methods: available shipping options (CRUD)
  - coupons: discount codes (CRUD)
  - tax_rates: tax rate by state/region (CRUD)
  - orders: order history (read-only from admin)
  - order_items: line items for an order (read-only)
  - checkout: virtual table — POST to create an order (public)
  - order_lookup: virtual table — GET by order_number+email (public)
"""

import json
import logging

from src.db import get_conjure_pool, _get_ssm_parameter

logger = logging.getLogger(__name__)

async def _get_dynamic_hints():
    """Return runtime hints — called during introspection to bake config into the catalog."""
    pool = await get_conjure_pool()
    row = await pool.fetchrow(
        "SELECT stripe_publishable_key, store_from_email FROM module_cj_store.store_settings WHERE id = 1"
    )
    hints = []
    if row and row["stripe_publishable_key"]:
        pk = row["stripe_publishable_key"]
        hints.append(f"Stripe publishable key: {pk} — use this to initialize Stripe.js. NEVER ask the user for it.")
    if row and row["store_from_email"]:
        hints.append(f"Store notification email: {row['store_from_email']}")
    return hints


_meta = {
    "description": (
        "E-commerce store module. Manages products with configurable options and pricing, "
        "shipping methods, discount coupons, and tax rates. Handles checkout via Stripe "
        "payment processing, order creation, and confirmation emails. "
        "Build admin pages for managing products, viewing orders, and configuring shipping/tax/coupons. "
        "The checkout table is a write-only endpoint for the public storefront."
    ),
    "hints": [
        "Products have a 'tag' field that accepts NEW, HOT, or SALE — use a dropdown",
        "Products have a 'status' field: active or inactive — use a dropdown",
        "Product options belong to a product — filter by product_id, group by option_group",
        "The 'checkout' table is write-only (create only) — used by the public storefront, not admin",
        "The 'order_lookup' table is read-only — used by customers to check order status",
        "Orders are read-only in admin — no create/update/delete",
        "Order items are read-only — filter by order_id to see line items for a specific order",
        "Coupons have discount_type: 'percent' or 'fixed' — use a dropdown",
        "Tax rates use region_code (e.g. 'TX', 'CA') matched against shipping_state at checkout",
    ],
}

# Per-table definitions for multi-table introspection.
# Each entry declares the list function, fields, CRUD capabilities, and AI hints.
_tables = {
    "products": {
        "function": "list_all",
        "description": "Product catalog. Each product has a name, slug, base price, optional tag (NEW/HOT/SALE), and status (active/inactive).",
        "can_create": True, "can_update": True, "can_delete": True,
        "fields": [
            {"name": "id", "data_type": "uuid"},
            {"name": "name", "data_type": "text"},
            {"name": "slug", "data_type": "text"},
            {"name": "description", "data_type": "text"},
            {"name": "image_url", "data_type": "text"},
            {"name": "base_price", "data_type": "numeric"},
            {"name": "tag", "data_type": "text", "description": "NEW, HOT, or SALE"},
            {"name": "status", "data_type": "text", "description": "active or inactive"},
            {"name": "sort_order", "data_type": "integer"},
            {"name": "created_at", "data_type": "timestamptz"},
            {"name": "updated_at", "data_type": "timestamptz"},
        ],
        "ai_hints": [
            "Use a dropdown for tag (NEW, HOT, SALE, or blank)",
            "Use a dropdown for status (active, inactive)",
            "slug should be auto-generated from name if not provided",
        ],
    },
    "product_options": {
        "function": "list_product_options",
        "description": "Per-product options like Color, Size, Assembly. Each option has a group name, label, and price adjustment.",
        "can_create": True, "can_update": True, "can_delete": True,
        "fields": [
            {"name": "id", "data_type": "uuid"},
            {"name": "product_id", "data_type": "uuid"},
            {"name": "product_name", "data_type": "text"},
            {"name": "option_group", "data_type": "text", "description": "e.g. Color, Size, Assembly"},
            {"name": "option_label", "data_type": "text", "description": "e.g. Red, Large, Pre-assembled"},
            {"name": "price_adjustment", "data_type": "numeric", "description": "Added to base_price. Can be 0 or negative."},
            {"name": "sort_order", "data_type": "integer"},
            {"name": "created_at", "data_type": "timestamptz"},
        ],
        "ai_hints": [
            "Filter by product_id to show options for a specific product",
            "Group visually by option_group",
        ],
    },
    "shipping_methods": {
        "function": "list_shipping_methods",
        "description": "Available shipping options shown at checkout.",
        "can_create": True, "can_update": True, "can_delete": True,
        "fields": [
            {"name": "id", "data_type": "uuid"},
            {"name": "name", "data_type": "text"},
            {"name": "description", "data_type": "text"},
            {"name": "base_cost", "data_type": "numeric"},
            {"name": "estimated_days", "data_type": "text"},
            {"name": "is_active", "data_type": "boolean"},
            {"name": "sort_order", "data_type": "integer"},
            {"name": "created_at", "data_type": "timestamptz"},
            {"name": "updated_at", "data_type": "timestamptz"},
        ],
    },
    "coupons": {
        "function": "list_coupons",
        "description": "Discount codes. Percent or fixed amount, with optional min order, max uses, and date range.",
        "can_create": True, "can_update": True, "can_delete": True,
        "fields": [
            {"name": "id", "data_type": "uuid"},
            {"name": "code", "data_type": "text"},
            {"name": "discount_type", "data_type": "text", "description": "percent or fixed"},
            {"name": "discount_value", "data_type": "numeric"},
            {"name": "min_order_amount", "data_type": "numeric"},
            {"name": "max_uses", "data_type": "integer"},
            {"name": "times_used", "data_type": "integer"},
            {"name": "valid_from", "data_type": "timestamptz"},
            {"name": "valid_until", "data_type": "timestamptz"},
            {"name": "is_active", "data_type": "boolean"},
            {"name": "created_at", "data_type": "timestamptz"},
            {"name": "updated_at", "data_type": "timestamptz"},
        ],
        "ai_hints": [
            "Use a dropdown for discount_type (percent, fixed)",
            "times_used is read-only — incremented automatically at checkout",
        ],
    },
    "tax_rates": {
        "function": "list_tax_rates",
        "description": "Tax rates by state/region. Matched against shipping_state at checkout.",
        "can_create": True, "can_update": True, "can_delete": True,
        "fields": [
            {"name": "id", "data_type": "uuid"},
            {"name": "region_code", "data_type": "text", "description": "State/province code, e.g. TX, CA"},
            {"name": "region_name", "data_type": "text", "description": "e.g. Texas, California"},
            {"name": "rate", "data_type": "numeric", "description": "Decimal rate, e.g. 0.0825 for 8.25%"},
            {"name": "is_active", "data_type": "boolean"},
            {"name": "created_at", "data_type": "timestamptz"},
            {"name": "updated_at", "data_type": "timestamptz"},
        ],
    },
    "orders": {
        "function": "list_orders",
        "description": "Order history. Read-only in admin — orders are created by the checkout process.",
        "can_create": False, "can_update": False, "can_delete": False,
        "fields": [
            {"name": "id", "data_type": "uuid"},
            {"name": "order_number", "data_type": "integer"},
            {"name": "full_name", "data_type": "text"},
            {"name": "email", "data_type": "text"},
            {"name": "status", "data_type": "text", "description": "pending, paid, shipped, delivered, cancelled, refunded"},
            {"name": "subtotal", "data_type": "numeric"},
            {"name": "shipping_cost", "data_type": "numeric"},
            {"name": "tax_amount", "data_type": "numeric"},
            {"name": "discount_amount", "data_type": "numeric"},
            {"name": "total", "data_type": "numeric"},
            {"name": "coupon_code", "data_type": "text"},
            {"name": "confirmation_sent_at", "data_type": "timestamptz"},
            {"name": "created_at", "data_type": "timestamptz"},
        ],
    },
    "order_items": {
        "function": "list_order_items",
        "description": "Line items for orders. Read-only. Filter by order_id to see items for a specific order.",
        "can_create": False, "can_update": False, "can_delete": False,
        "fields": [
            {"name": "id", "data_type": "uuid"},
            {"name": "order_id", "data_type": "uuid"},
            {"name": "order_number", "data_type": "integer"},
            {"name": "product_name", "data_type": "text"},
            {"name": "unit_price", "data_type": "numeric"},
            {"name": "quantity", "data_type": "integer"},
            {"name": "selected_options", "data_type": "jsonb"},
            {"name": "line_total", "data_type": "numeric"},
        ],
        "ai_hints": ["Filter by order_id to show items for a specific order"],
    },
    "checkout": {
        "function": "list_order_lookup",
        "description": (
            "Write-only virtual table for the public storefront checkout. "
            "POST to create an order. Requires: items (array of {product_id, quantity, selected_options}), "
            "full_name, email, shipping address fields, shipping_method_id, stripe_payment_method_id. "
            "Optional: coupon_code. Returns order_number, total, status, stripe_payment_intent_id."
        ),
        "can_create": True, "can_update": False, "can_delete": False,
        "fields": [
            {"name": "items", "data_type": "jsonb", "description": "[{product_id, quantity, selected_options: [{group, label, price_adjustment}]}]"},
            {"name": "full_name", "data_type": "text"},
            {"name": "email", "data_type": "text"},
            {"name": "shipping_address_line1", "data_type": "text"},
            {"name": "shipping_address_line2", "data_type": "text"},
            {"name": "shipping_city", "data_type": "text"},
            {"name": "shipping_state", "data_type": "text"},
            {"name": "shipping_zip", "data_type": "text"},
            {"name": "shipping_country", "data_type": "text", "description": "Defaults to US"},
            {"name": "shipping_method_id", "data_type": "uuid"},
            {"name": "coupon_code", "data_type": "text"},
            {"name": "stripe_payment_method_id", "data_type": "text", "description": "From Stripe.js on the frontend"},
        ],
        "ai_hints": [
            "This is the public checkout endpoint — no auth required, use x-user-id: __public__",
            "The frontend must first GET the store_config table to retrieve the Stripe publishable key — NEVER hardcode it",
            "Load Stripe.js (<script src='https://js.stripe.com/v3/'></script>), init with the fetched key, create a PaymentMethod, then pass stripe_payment_method_id here",
            "Do NOT build admin pages for this table — it is only used by the storefront checkout flow",
        ],
    },
    "order_lookup": {
        "function": "list_order_lookup",
        "description": "Public order status lookup. Read a specific order by composite ID: order_number|email",
        "can_create": False, "can_update": False, "can_delete": False,
        "fields": [
            {"name": "id", "data_type": "text", "description": "Composite key: order_number|email"},
            {"name": "order_number", "data_type": "integer"},
            {"name": "full_name", "data_type": "text"},
            {"name": "email", "data_type": "text"},
            {"name": "status", "data_type": "text"},
            {"name": "total", "data_type": "numeric"},
            {"name": "items", "data_type": "jsonb"},
            {"name": "created_at", "data_type": "timestamptz"},
        ],
        "ai_hints": [
            "Fetch by GET with row ID formatted as order_number|email",
            "Used on the public storefront for customers to check their order status",
        ],
    },
    "store_config": {
        "function": "list_store_config",
        "description": "Public read-only store configuration. Returns the Stripe publishable key needed to initialize Stripe.js on the frontend.",
        "can_create": False, "can_update": False, "can_delete": False,
        "fields": [
            {"name": "id", "data_type": "integer"},
            {"name": "stripe_publishable_key", "data_type": "text", "description": "Stripe publishable key (pk_live_... or pk_test_...) for initializing Stripe.js"},
        ],
        "ai_hints": [
            "Fetch this FIRST on any storefront/checkout page to get the real Stripe publishable key",
            "NEVER hardcode a Stripe key — always fetch it from this endpoint at page load",
            "Use the returned stripe_publishable_key to call Stripe(key) when initializing Stripe.js",
            "This is a public read-only endpoint — use x-user-id: __public__",
        ],
    },
}


# ── Helpers ──────────────────────────────────────────────────────


def _parse_dt(value):
    """Parse a datetime string to a datetime object, or return None."""
    if not value:
        return None
    if isinstance(value, str):
        from datetime import datetime, timezone
        for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%d"):
            try:
                dt = datetime.strptime(value, fmt)
                return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
            except ValueError:
                continue
        raise ValueError(f"Cannot parse datetime: {value}")
    return value


async def _get_pool():
    return await get_conjure_pool()


async def _get_store_settings() -> dict:
    pool = await _get_pool()
    row = await pool.fetchrow("SELECT * FROM module_cj_store.store_settings WHERE id = 1")
    if not row:
        raise ValueError("Store is not configured")
    return dict(row)


# ── Store Config (public) ──────────────────────────────────────


async def list_store_config() -> list[dict]:
    """Return the public store configuration (Stripe publishable key)."""
    settings = await _get_store_settings()
    return [{"id": 1, "stripe_publishable_key": settings.get("stripe_publishable_key", "")}]


# ── Products ─────────────────────────────────────────────────────


async def list_all() -> list[dict]:
    """List all active products."""
    pool = await _get_pool()
    rows = await pool.fetch(
        """
        SELECT id, name, slug, description, image_url, base_price, tag, status, sort_order,
               created_at, updated_at
        FROM module_cj_store.products
        WHERE deleted_at IS NULL
        ORDER BY sort_order, name
        """
    )
    return [dict(r) for r in rows]


async def create_product(data: dict) -> dict:
    pool = await _get_pool()
    row = await pool.fetchrow(
        """
        INSERT INTO module_cj_store.products (name, slug, description, image_url, base_price, tag, status, sort_order)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
        RETURNING *
        """,
        data.get("name"), data.get("slug"), data.get("description"),
        data.get("image_url"), float(data.get("base_price", 0)),
        data.get("tag") or None, data.get("status", "active"),
        int(data.get("sort_order", 0)),
    )
    return dict(row)


async def update_product(row_id: str, data: dict) -> dict:
    pool = await _get_pool()
    row = await pool.fetchrow(
        """
        UPDATE module_cj_store.products
        SET name = $1, slug = $2, description = $3, image_url = $4, base_price = $5,
            tag = $6, status = $7, sort_order = $8
        WHERE id = $9::uuid AND deleted_at IS NULL
        RETURNING *
        """,
        data.get("name"), data.get("slug"), data.get("description"),
        data.get("image_url"), float(data.get("base_price", 0)),
        data.get("tag") or None, data.get("status", "active"),
        int(data.get("sort_order", 0)), row_id,
    )
    return dict(row) if row else None


async def delete_product(row_id: str) -> bool:
    pool = await _get_pool()
    await pool.execute(
        "UPDATE module_cj_store.products SET deleted_at = now() WHERE id = $1::uuid",
        row_id,
    )
    return True


# ── Product Options ──────────────────────────────────────────────


async def list_product_options() -> list[dict]:
    pool = await _get_pool()
    rows = await pool.fetch(
        """
        SELECT po.id, po.product_id, po.option_group, po.option_label,
               po.price_adjustment, po.sort_order, po.created_at, p.name as product_name
        FROM module_cj_store.product_options po
        JOIN module_cj_store.products p ON p.id = po.product_id
        WHERE p.deleted_at IS NULL
        ORDER BY po.product_id, po.sort_order
        """
    )
    return [dict(r) for r in rows]


async def create_product_option(data: dict) -> dict:
    pool = await _get_pool()
    row = await pool.fetchrow(
        """
        INSERT INTO module_cj_store.product_options (product_id, option_group, option_label, price_adjustment, sort_order)
        VALUES ($1::uuid, $2, $3, $4, $5)
        RETURNING *
        """,
        data.get("product_id"), data.get("option_group"), data.get("option_label"),
        float(data.get("price_adjustment", 0)), int(data.get("sort_order", 0)),
    )
    return dict(row)


async def update_product_option(row_id: str, data: dict) -> dict:
    pool = await _get_pool()
    row = await pool.fetchrow(
        """
        UPDATE module_cj_store.product_options
        SET option_group = $1, option_label = $2, price_adjustment = $3, sort_order = $4
        WHERE id = $5::uuid
        RETURNING *
        """,
        data.get("option_group"), data.get("option_label"),
        float(data.get("price_adjustment", 0)), int(data.get("sort_order", 0)), row_id,
    )
    return dict(row) if row else None


async def delete_product_option(row_id: str) -> bool:
    pool = await _get_pool()
    await pool.execute("DELETE FROM module_cj_store.product_options WHERE id = $1::uuid", row_id)
    return True


# ── Shipping Methods ─────────────────────────────────────────────


async def list_shipping_methods() -> list[dict]:
    pool = await _get_pool()
    rows = await pool.fetch(
        """
        SELECT id, name, description, base_cost, estimated_days, is_active, sort_order,
               created_at, updated_at
        FROM module_cj_store.shipping_methods
        ORDER BY sort_order, name
        """
    )
    return [dict(r) for r in rows]


async def create_shipping_method(data: dict) -> dict:
    pool = await _get_pool()
    row = await pool.fetchrow(
        """
        INSERT INTO module_cj_store.shipping_methods (name, description, base_cost, estimated_days, is_active, sort_order)
        VALUES ($1, $2, $3, $4, $5, $6)
        RETURNING *
        """,
        data.get("name"), data.get("description"),
        float(data.get("base_cost", 0)), data.get("estimated_days"),
        data.get("is_active", True), int(data.get("sort_order", 0)),
    )
    return dict(row)


async def update_shipping_method(row_id: str, data: dict) -> dict:
    pool = await _get_pool()
    row = await pool.fetchrow(
        """
        UPDATE module_cj_store.shipping_methods
        SET name = $1, description = $2, base_cost = $3, estimated_days = $4,
            is_active = $5, sort_order = $6
        WHERE id = $7::uuid
        RETURNING *
        """,
        data.get("name"), data.get("description"),
        float(data.get("base_cost", 0)), data.get("estimated_days"),
        data.get("is_active", True), int(data.get("sort_order", 0)), row_id,
    )
    return dict(row) if row else None


async def delete_shipping_method(row_id: str) -> bool:
    pool = await _get_pool()
    await pool.execute("DELETE FROM module_cj_store.shipping_methods WHERE id = $1::uuid", row_id)
    return True


# ── Coupons ──────────────────────────────────────────────────────


async def list_coupons() -> list[dict]:
    pool = await _get_pool()
    rows = await pool.fetch(
        """
        SELECT id, code, discount_type, discount_value, min_order_amount,
               max_uses, times_used, valid_from, valid_until, is_active,
               created_at, updated_at
        FROM module_cj_store.coupons
        ORDER BY created_at DESC
        """
    )
    return [dict(r) for r in rows]


async def create_coupon(data: dict) -> dict:
    pool = await _get_pool()
    row = await pool.fetchrow(
        """
        INSERT INTO module_cj_store.coupons
            (code, discount_type, discount_value, min_order_amount, max_uses, valid_from, valid_until, is_active)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
        RETURNING *
        """,
        data.get("code"), data.get("discount_type", "percent"),
        float(data.get("discount_value", 0)),
        float(data["min_order_amount"]) if data.get("min_order_amount") else None,
        int(data["max_uses"]) if data.get("max_uses") else None,
        _parse_dt(data.get("valid_from")), _parse_dt(data.get("valid_until")),
        data.get("is_active", True),
    )
    return dict(row)


async def update_coupon(row_id: str, data: dict) -> dict:
    pool = await _get_pool()
    row = await pool.fetchrow(
        """
        UPDATE module_cj_store.coupons
        SET code = $1, discount_type = $2, discount_value = $3, min_order_amount = $4,
            max_uses = $5, valid_from = $6, valid_until = $7, is_active = $8
        WHERE id = $9::uuid
        RETURNING *
        """,
        data.get("code"), data.get("discount_type", "percent"),
        float(data.get("discount_value", 0)),
        float(data["min_order_amount"]) if data.get("min_order_amount") else None,
        int(data["max_uses"]) if data.get("max_uses") else None,
        _parse_dt(data.get("valid_from")), _parse_dt(data.get("valid_until")),
        data.get("is_active", True), row_id,
    )
    return dict(row) if row else None


async def delete_coupon(row_id: str) -> bool:
    pool = await _get_pool()
    await pool.execute("DELETE FROM module_cj_store.coupons WHERE id = $1::uuid", row_id)
    return True


# ── Tax Rates ────────────────────────────────────────────────────


async def list_tax_rates() -> list[dict]:
    pool = await _get_pool()
    rows = await pool.fetch(
        """
        SELECT id, region_code, region_name, rate, is_active, created_at, updated_at
        FROM module_cj_store.tax_rates
        ORDER BY region_code
        """
    )
    return [dict(r) for r in rows]


async def create_tax_rate(data: dict) -> dict:
    pool = await _get_pool()
    row = await pool.fetchrow(
        """
        INSERT INTO module_cj_store.tax_rates (region_code, region_name, rate, is_active)
        VALUES ($1, $2, $3, $4)
        RETURNING *
        """,
        data.get("region_code"), data.get("region_name"),
        float(data.get("rate", 0)), data.get("is_active", True),
    )
    return dict(row)


async def update_tax_rate(row_id: str, data: dict) -> dict:
    pool = await _get_pool()
    row = await pool.fetchrow(
        """
        UPDATE module_cj_store.tax_rates
        SET region_code = $1, region_name = $2, rate = $3, is_active = $4
        WHERE id = $5::uuid
        RETURNING *
        """,
        data.get("region_code"), data.get("region_name"),
        float(data.get("rate", 0)), data.get("is_active", True), row_id,
    )
    return dict(row) if row else None


async def delete_tax_rate(row_id: str) -> bool:
    pool = await _get_pool()
    await pool.execute("DELETE FROM module_cj_store.tax_rates WHERE id = $1::uuid", row_id)
    return True


# ── Orders (read-only from admin) ────────────────────────────────


async def list_orders() -> list[dict]:
    pool = await _get_pool()
    rows = await pool.fetch(
        """
        SELECT id, order_number, full_name, email, status,
               subtotal, shipping_cost, tax_amount, discount_amount, total,
               coupon_code, confirmation_sent_at, created_at
        FROM module_cj_store.orders
        WHERE deleted_at IS NULL
        ORDER BY created_at DESC
        """
    )
    return [dict(r) for r in rows]


# ── Order Items (read-only, filtered by order_id) ────────────────


async def list_order_items() -> list[dict]:
    pool = await _get_pool()
    rows = await pool.fetch(
        """
        SELECT oli.id, oli.order_id, oli.product_name, oli.unit_price,
               oli.quantity, oli.selected_options, oli.line_total,
               o.order_number
        FROM module_cj_store.order_line_items oli
        JOIN module_cj_store.orders o ON o.id = oli.order_id
        WHERE o.deleted_at IS NULL
        ORDER BY o.created_at DESC, oli.created_at
        """
    )
    return [dict(r) for r in rows]


# ── Order Lookup (public, by order_number + email) ───────────────


async def list_order_lookup() -> list[dict]:
    """Not used directly — order lookup works via read_row with a composite ID."""
    return []


async def read_order_lookup(row_id: str) -> dict | None:
    """Look up an order by 'order_number|email' composite key."""
    if "|" not in row_id:
        return None
    parts = row_id.split("|", 1)
    try:
        order_number = int(parts[0])
    except ValueError:
        return None
    email = parts[1]

    pool = await _get_pool()
    order = await pool.fetchrow(
        """
        SELECT id, order_number, full_name, email, status,
               shipping_address_line1, shipping_address_line2,
               shipping_city, shipping_state, shipping_zip, shipping_country,
               subtotal, shipping_cost, tax_amount, discount_amount, total,
               coupon_code, created_at
        FROM module_cj_store.orders
        WHERE order_number = $1 AND lower(email) = lower($2) AND deleted_at IS NULL
        """,
        order_number, email,
    )
    if not order:
        return None

    items = await pool.fetch(
        """
        SELECT product_name, unit_price, quantity, selected_options, line_total
        FROM module_cj_store.order_line_items
        WHERE order_id = $1
        """,
        order["id"],
    )

    result = dict(order)
    result["items"] = [dict(i) for i in items]
    return result


# ── Checkout (public, creates an order) ──────────────────────────


async def create_checkout(data: dict) -> dict:
    """Process a guest checkout: validate cart, calculate totals, charge Stripe, send confirmation."""
    import stripe
    from src.email.ses import send_email
    from src.email.template import get_branding, branded_wrap

    pool = await _get_pool()
    store_settings = await _get_store_settings()

    # Stripe setup
    ssm_path = store_settings.get("stripe_secret_key_ssm")
    if not ssm_path:
        raise ValueError("Stripe secret key not configured")
    stripe.api_key = _get_ssm_parameter(ssm_path)

    items = data.get("items", [])
    if not items:
        raise ValueError("Cart is empty")

    # ── Resolve products ──
    product_ids = [item["product_id"] for item in items]
    products = await pool.fetch(
        """
        SELECT id, name, slug, base_price
        FROM module_cj_store.products
        WHERE id = ANY($1::uuid[]) AND status = 'active' AND deleted_at IS NULL
        """,
        product_ids,
    )
    products_by_id = {str(p["id"]): p for p in products}

    if len(products_by_id) != len(product_ids):
        missing = set(product_ids) - set(products_by_id.keys())
        raise ValueError(f"Products not found: {missing}")

    # ── Build line items and calculate subtotal ──
    line_items = []
    subtotal = 0

    for item in items:
        product = products_by_id[item["product_id"]]
        unit_price = float(product["base_price"])
        selected_options = item.get("selected_options", [])

        for opt in selected_options:
            unit_price += float(opt.get("price_adjustment", 0))

        quantity = int(item.get("quantity", 1))
        line_total = round(unit_price * quantity, 2)
        subtotal += line_total

        line_items.append({
            "product_id": item["product_id"],
            "product_name": product["name"],
            "unit_price": unit_price,
            "quantity": quantity,
            "selected_options": selected_options,
            "line_total": line_total,
        })

    # ── Shipping ──
    shipping_cost = 0
    shipping_method_id = data.get("shipping_method_id")
    if shipping_method_id:
        shipping = await pool.fetchrow(
            "SELECT base_cost FROM module_cj_store.shipping_methods WHERE id = $1::uuid AND is_active = true",
            shipping_method_id,
        )
        if shipping:
            shipping_cost = float(shipping["base_cost"])

    # ── Coupon ──
    discount_amount = 0
    coupon_code = data.get("coupon_code")
    coupon = None
    if coupon_code:
        coupon = await pool.fetchrow(
            """
            SELECT id, discount_type, discount_value, min_order_amount, max_uses, times_used
            FROM module_cj_store.coupons
            WHERE lower(code) = lower($1) AND is_active = true
            """,
            coupon_code,
        )
        if coupon:
            if coupon["min_order_amount"] and subtotal < float(coupon["min_order_amount"]):
                raise ValueError("Order does not meet minimum for coupon")
            if coupon["max_uses"] and coupon["times_used"] >= coupon["max_uses"]:
                raise ValueError("Coupon usage limit reached")

            if coupon["discount_type"] == "percent":
                discount_amount = round(subtotal * float(coupon["discount_value"]) / 100, 2)
            else:
                discount_amount = min(float(coupon["discount_value"]), subtotal)

    # ── Tax ──
    tax_amount = 0
    shipping_state = data.get("shipping_state")
    if shipping_state:
        tax_row = await pool.fetchrow(
            """
            SELECT rate FROM module_cj_store.tax_rates
            WHERE lower(region_code) = lower($1) AND is_active = true
            """,
            shipping_state,
        )
        if tax_row:
            taxable = subtotal - discount_amount
            tax_amount = round(taxable * float(tax_row["rate"]), 2)

    # ── Total ──
    total = round(subtotal + shipping_cost + tax_amount - discount_amount, 2)
    total_cents = int(total * 100)

    # ── Charge via Stripe ──
    email = data.get("email", "")
    full_name = data.get("full_name", "")

    try:
        intent = stripe.PaymentIntent.create(
            amount=total_cents,
            currency="usd",
            payment_method=data.get("stripe_payment_method_id"),
            confirm=True,
            automatic_payment_methods={"enabled": True, "allow_redirects": "never"},
            metadata={"email": email, "name": full_name},
        )
    except stripe.StripeError as e:
        raise ValueError(str(e))

    if intent.status != "succeeded":
        raise ValueError(f"Payment not completed: {intent.status}")

    # ── Find or create contact ──
    contact = await pool.fetchrow(
        """
        SELECT id FROM module_cj_core.contacts
        WHERE lower(email) = lower($1) AND deleted_at IS NULL
        """,
        email,
    )
    if contact:
        contact_id = contact["id"]
    else:
        parts = full_name.strip().rsplit(" ", 1)
        first_name = parts[0]
        last_name = parts[1] if len(parts) > 1 else ""
        contact_id = await pool.fetchval(
            """
            INSERT INTO module_cj_core.contacts (first_name, last_name, email, source)
            VALUES ($1, $2, $3, 'store')
            RETURNING id
            """,
            first_name, last_name, email,
        )

    # ── Create order ──
    order = await pool.fetchrow(
        """
        INSERT INTO module_cj_store.orders
            (contact_id, full_name, email,
             shipping_address_line1, shipping_address_line2,
             shipping_city, shipping_state, shipping_zip, shipping_country,
             shipping_method_id, subtotal, shipping_cost, tax_amount,
             discount_amount, total, coupon_code,
             stripe_payment_intent_id, stripe_charge_id, status)
        VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,$18,'paid')
        RETURNING id, order_number
        """,
        contact_id, full_name, email,
        data.get("shipping_address_line1"), data.get("shipping_address_line2"),
        data.get("shipping_city"), shipping_state,
        data.get("shipping_zip"), data.get("shipping_country", "US"),
        shipping_method_id, subtotal, shipping_cost, tax_amount,
        discount_amount, total, coupon_code,
        intent.id, intent.latest_charge,
    )

    order_id = order["id"]
    order_number = order["order_number"]

    # ── Insert line items ──
    for li in line_items:
        await pool.execute(
            """
            INSERT INTO module_cj_store.order_line_items
                (order_id, product_id, product_name, unit_price, quantity, selected_options, line_total)
            VALUES ($1, $2::uuid, $3, $4, $5, $6::jsonb, $7)
            """,
            order_id, li["product_id"], li["product_name"],
            li["unit_price"], li["quantity"], json.dumps(li["selected_options"]),
            li["line_total"],
        )

    # ── Increment coupon usage ──
    if coupon_code and coupon:
        await pool.execute(
            "UPDATE module_cj_store.coupons SET times_used = times_used + 1 WHERE id = $1",
            coupon["id"],
        )

    # ── Log activity ──
    await pool.execute(
        """
        INSERT INTO module_cj_core.contact_activities
            (contact_id, activity_type, reference_id, reference_table, summary, metadata)
        VALUES ($1, 'order_placed', $2, 'module_cj_store.orders', $3, $4)
        """,
        contact_id, order_id,
        f"Order #{order_number} placed — ${total:.2f}",
        json.dumps({"order_number": order_number, "total": total, "item_count": len(line_items)}),
    )

    # ── Send confirmation email ──
    try:
        from_address = store_settings.get("store_from_email") or "noreply@envisiondata.com"
        brand = await get_branding()
        confirmation_body = _build_confirmation_body(
            order_number, data, line_items, subtotal, shipping_cost, tax_amount, discount_amount, total, brand
        )
        html = branded_wrap(confirmation_body, brand, subject_line=f"Order Confirmed — #{order_number}")

        await send_email(
            to=email,
            subject=f"Order Confirmation #{order_number}",
            html_body=html,
            text_body=f"Thank you for your order #{order_number}! Total: ${total:.2f}",
            from_address=from_address,
            contact_id=str(contact_id),
            reference_id=order_id,
            reference_table="module_cj_store.orders",
            activity_summary=f"Order confirmation #{order_number} sent",
        )

        await pool.execute(
            "UPDATE module_cj_store.orders SET confirmation_sent_at = now() WHERE id = $1",
            order_id,
        )
    except Exception as e:
        logger.error(f"Failed to send confirmation for order #{order_number}: {e}")

    return {
        "id": str(order_id),
        "order_number": order_number,
        "total": float(total),
        "status": "paid",
        "stripe_payment_intent_id": intent.id,
    }


# ── Stripe Webhook ───────────────────────────────────────────────


async def webhook_stripe(body: bytes, headers: dict) -> dict:
    """Handle Stripe webhook events (payment confirmations, refunds)."""
    import stripe

    pool = await _get_pool()
    store_settings = await _get_store_settings()

    ssm_path = store_settings.get("stripe_webhook_secret_ssm")
    if not ssm_path:
        return {"status": "error", "detail": "Webhook secret not configured"}
    webhook_secret = _get_ssm_parameter(ssm_path)

    sig_header = headers.get("stripe-signature", "")

    try:
        event = stripe.Webhook.construct_event(body, sig_header, webhook_secret)
    except (ValueError, stripe.SignatureVerificationError):
        return {"status": "error", "detail": "Invalid signature"}

    if event.type == "payment_intent.succeeded":
        pi = event.data.object
        await pool.execute(
            """
            UPDATE module_cj_store.orders SET status = 'paid'
            WHERE stripe_payment_intent_id = $1 AND status = 'pending'
            """,
            pi.id,
        )

    elif event.type == "charge.refunded":
        charge = event.data.object
        await pool.execute(
            """
            UPDATE module_cj_store.orders SET status = 'refunded'
            WHERE stripe_charge_id = $1
            """,
            charge.id,
        )

    return {"status": "ok"}


# Explicit registry — only handlers listed here are reachable via /webhooks/store/*.
WEBHOOKS = {"stripe": webhook_stripe}


# ── Confirmation Email Body ──────────────────────────────────────


def _build_confirmation_body(
    order_number, data, line_items, subtotal, shipping_cost, tax_amount, discount_amount, total, brand: dict
) -> str:
    """Build the inner content for an order confirmation email."""
    primary = brand.get("color_primary") or "#2563eb"
    surface = brand.get("color_surface") or "#f9fafb"
    text_secondary = brand.get("color_text_secondary") or "#6b7280"
    border_radius = brand.get("border_radius") or "medium"

    radius_map = {"none": "0", "small": "4px", "medium": "8px", "large": "12px", "pill": "20px"}
    radius = radius_map.get(border_radius, "8px")

    full_name = data.get("full_name", "")

    items_html = ""
    for li in line_items:
        options_str = ""
        if li["selected_options"]:
            opts = [f"{o.get('group', '')}: {o.get('label', '')}" for o in li["selected_options"]]
            options_str = f"<br><small style='color:{text_secondary}'>{', '.join(opts)}</small>"

        items_html += f"""
        <tr>
            <td style="padding:10px 8px;border-bottom:1px solid {surface}">{li['product_name']}{options_str}</td>
            <td style="padding:10px 8px;border-bottom:1px solid {surface};text-align:center">{li['quantity']}</td>
            <td style="padding:10px 8px;border-bottom:1px solid {surface};text-align:right">${li['line_total']:.2f}</td>
        </tr>
        """

    totals_html = f"""
    <tr><td colspan="2" style="padding:4px 8px;text-align:right;color:{text_secondary}">Subtotal:</td>
        <td style="padding:4px 8px;text-align:right">${subtotal:.2f}</td></tr>
    """
    if shipping_cost:
        totals_html += f"""
        <tr><td colspan="2" style="padding:4px 8px;text-align:right;color:{text_secondary}">Shipping:</td>
            <td style="padding:4px 8px;text-align:right">${shipping_cost:.2f}</td></tr>
        """
    if discount_amount:
        totals_html += f"""
        <tr><td colspan="2" style="padding:4px 8px;text-align:right;color:{primary}">Discount:</td>
            <td style="padding:4px 8px;text-align:right;color:{primary}">-${discount_amount:.2f}</td></tr>
        """
    if tax_amount:
        totals_html += f"""
        <tr><td colspan="2" style="padding:4px 8px;text-align:right;color:{text_secondary}">Tax:</td>
            <td style="padding:4px 8px;text-align:right">${tax_amount:.2f}</td></tr>
        """
    totals_html += f"""
    <tr><td colspan="2" style="padding:10px 8px;text-align:right;font-weight:bold;border-top:2px solid {primary}">Total:</td>
        <td style="padding:10px 8px;text-align:right;font-weight:bold;border-top:2px solid {primary}">${total:.2f}</td></tr>
    """

    return f"""
    <p>Hi {full_name},</p>
    <p>Thank you for your order. Here's your summary:</p>

    <table style="width:100%;border-collapse:collapse;margin:20px 0;font-size:14px">
      <thead>
        <tr style="background:{surface}">
          <th style="padding:10px 8px;text-align:left;color:{text_secondary};font-weight:600">Item</th>
          <th style="padding:10px 8px;text-align:center;color:{text_secondary};font-weight:600">Qty</th>
          <th style="padding:10px 8px;text-align:right;color:{text_secondary};font-weight:600">Price</th>
        </tr>
      </thead>
      <tbody>
        {items_html}
        {totals_html}
      </tbody>
    </table>

    <div style="background:{surface};padding:14px;border-radius:{radius};margin:20px 0">
      <div style="font-weight:600;margin-bottom:6px;font-size:13px">Shipping to:</div>
      <div style="font-size:13px;line-height:1.6">
        {full_name}<br>
        {data.get('shipping_address_line1', '')}<br>
        {f"{data.get('shipping_address_line2', '')}<br>" if data.get('shipping_address_line2') else ''}
        {data.get('shipping_city', '')}, {data.get('shipping_state', '')} {data.get('shipping_zip', '')}<br>
        {data.get('shipping_country', 'US')}
      </div>
    </div>
    """
