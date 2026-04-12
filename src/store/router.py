"""
Store API — public-facing endpoints for browsing products and checking out.
No auth required (guest checkout).
"""

import json
import logging

import stripe
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from src.db import get_conjure_pool, _get_ssm_parameter

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/store", tags=["store"])


# ── Helpers ──────────────────────────────────────────────────────


async def _get_store_settings() -> dict:
    """Return the store_settings row for the current tenant."""
    pool = await get_conjure_pool()
    row = await pool.fetchrow("SELECT * FROM module_cj_store.store_settings WHERE id = 1")
    if not row:
        raise HTTPException(status_code=500, detail="Store is not configured")
    return dict(row)


async def _get_stripe_keys() -> tuple[str, str]:
    """Return (publishable_key, secret_key) for the current tenant."""
    settings = await _get_store_settings()
    publishable = settings.get("stripe_publishable_key", "")
    ssm_path = settings.get("stripe_secret_key_ssm")
    if not ssm_path:
        raise HTTPException(status_code=500, detail="Stripe secret key not configured")
    secret = _get_ssm_parameter(ssm_path)
    return publishable, secret


# ── Product browsing (public, no auth) ───────────────────────────


@router.get("/products")
async def list_products():
    """Active products with their options, sorted by sort_order."""
    pool = await get_conjure_pool()

    products = await pool.fetch(
        """
        SELECT id, name, slug, description, image_url, base_price, tag, sort_order
        FROM module_cj_store.products
        WHERE status = 'active' AND deleted_at IS NULL
        ORDER BY sort_order, name
        """
    )

    product_ids = [p["id"] for p in products]
    if not product_ids:
        return []

    options = await pool.fetch(
        """
        SELECT id, product_id, option_group, option_label, price_adjustment, sort_order
        FROM module_cj_store.product_options
        WHERE product_id = ANY($1)
        ORDER BY sort_order
        """,
        product_ids,
    )

    # Group options by product
    options_by_product = {}
    for o in options:
        options_by_product.setdefault(str(o["product_id"]), []).append(dict(o))

    result = []
    for p in products:
        product = dict(p)
        product["options"] = options_by_product.get(str(p["id"]), [])
        result.append(product)

    return result


@router.get("/products/{slug}")
async def get_product(slug: str):
    """Single product by slug with its options."""
    pool = await get_conjure_pool()

    product = await pool.fetchrow(
        """
        SELECT id, name, slug, description, image_url, base_price, tag, sort_order
        FROM module_cj_store.products
        WHERE lower(slug) = lower($1) AND status = 'active' AND deleted_at IS NULL
        """,
        slug,
    )
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")

    options = await pool.fetch(
        """
        SELECT id, product_id, option_group, option_label, price_adjustment, sort_order
        FROM module_cj_store.product_options
        WHERE product_id = $1
        ORDER BY sort_order
        """,
        product["id"],
    )

    result = dict(product)
    result["options"] = [dict(o) for o in options]
    return result


# ── Shipping methods ─────────────────────────────────────────────


@router.get("/shipping-methods")
async def list_shipping_methods():
    pool = await get_conjure_pool()
    rows = await pool.fetch(
        """
        SELECT id, name, description, base_cost, estimated_days
        FROM module_cj_store.shipping_methods
        WHERE is_active = true
        ORDER BY sort_order, name
        """
    )
    return [dict(r) for r in rows]


# ── Stripe config (publishable key for frontend) ────────────────


@router.get("/config")
async def store_config():
    """Return non-secret store config the frontend needs (Stripe publishable key, etc.)."""
    publishable, _ = await _get_stripe_keys()
    return {"stripe_publishable_key": publishable}


# ── Coupon validation ────────────────────────────────────────────


@router.get("/coupons/{code}/validate")
async def validate_coupon(code: str):
    """Check if a coupon code is valid and return its details."""
    pool = await get_conjure_pool()
    coupon = await pool.fetchrow(
        """
        SELECT id, code, discount_type, discount_value, min_order_amount, max_uses, times_used,
               valid_from, valid_until
        FROM module_cj_store.coupons
        WHERE lower(code) = lower($1) AND is_active = true
        """,
        code,
    )
    if not coupon:
        raise HTTPException(status_code=404, detail="Invalid coupon code")

    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)

    if coupon["valid_from"] and now < coupon["valid_from"]:
        raise HTTPException(status_code=400, detail="Coupon is not yet active")
    if coupon["valid_until"] and now > coupon["valid_until"]:
        raise HTTPException(status_code=400, detail="Coupon has expired")
    if coupon["max_uses"] and coupon["times_used"] >= coupon["max_uses"]:
        raise HTTPException(status_code=400, detail="Coupon usage limit reached")

    return {
        "code": coupon["code"],
        "discount_type": coupon["discount_type"],
        "discount_value": float(coupon["discount_value"]),
        "min_order_amount": float(coupon["min_order_amount"]) if coupon["min_order_amount"] else None,
    }


# ── Checkout ─────────────────────────────────────────────────────


class CartItem(BaseModel):
    product_id: str
    quantity: int = 1
    selected_options: list[dict] = []


class CheckoutRequest(BaseModel):
    items: list[CartItem]
    full_name: str
    email: str
    shipping_address_line1: str | None = None
    shipping_address_line2: str | None = None
    shipping_city: str | None = None
    shipping_state: str | None = None
    shipping_zip: str | None = None
    shipping_country: str = "US"
    shipping_method_id: str | None = None
    coupon_code: str | None = None
    stripe_payment_method_id: str


@router.post("/checkout")
async def checkout(body: CheckoutRequest):
    """Process a guest checkout: validate cart, calculate totals, charge via Stripe, send confirmation."""
    pool = await get_conjure_pool()
    _, secret_key = await _get_stripe_keys()
    stripe.api_key = secret_key

    # ── Resolve products ──
    product_ids = [item.product_id for item in body.items]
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
        raise HTTPException(status_code=400, detail=f"Products not found: {missing}")

    # ── Build line items and calculate subtotal ──
    line_items = []
    subtotal = 0

    for item in body.items:
        product = products_by_id[item.product_id]
        unit_price = float(product["base_price"])

        # Add option price adjustments
        for opt in item.selected_options:
            unit_price += float(opt.get("price_adjustment", 0))

        line_total = round(unit_price * item.quantity, 2)
        subtotal += line_total

        line_items.append({
            "product_id": item.product_id,
            "product_name": product["name"],
            "unit_price": unit_price,
            "quantity": item.quantity,
            "selected_options": item.selected_options,
            "line_total": line_total,
        })

    # ── Shipping ──
    shipping_cost = 0
    if body.shipping_method_id:
        shipping = await pool.fetchrow(
            "SELECT base_cost FROM module_cj_store.shipping_methods WHERE id = $1 AND is_active = true",
            body.shipping_method_id,
        )
        if shipping:
            shipping_cost = float(shipping["base_cost"])

    # ── Coupon ──
    discount_amount = 0
    if body.coupon_code:
        coupon = await pool.fetchrow(
            """
            SELECT id, discount_type, discount_value, min_order_amount, max_uses, times_used
            FROM module_cj_store.coupons
            WHERE lower(code) = lower($1) AND is_active = true
            """,
            body.coupon_code,
        )
        if coupon:
            if coupon["min_order_amount"] and subtotal < float(coupon["min_order_amount"]):
                raise HTTPException(status_code=400, detail="Order does not meet minimum for coupon")
            if coupon["max_uses"] and coupon["times_used"] >= coupon["max_uses"]:
                raise HTTPException(status_code=400, detail="Coupon usage limit reached")

            if coupon["discount_type"] == "percent":
                discount_amount = round(subtotal * float(coupon["discount_value"]) / 100, 2)
            else:
                discount_amount = min(float(coupon["discount_value"]), subtotal)

    # ── Tax ──
    tax_amount = 0
    if body.shipping_state:
        tax_row = await pool.fetchrow(
            """
            SELECT rate FROM module_cj_store.tax_rates
            WHERE lower(region_code) = lower($1) AND is_active = true
            """,
            body.shipping_state,
        )
        if tax_row:
            taxable = subtotal - discount_amount
            tax_amount = round(taxable * float(tax_row["rate"]), 2)

    # ── Total ──
    total = round(subtotal + shipping_cost + tax_amount - discount_amount, 2)
    total_cents = int(total * 100)

    # ── Charge via Stripe ──
    try:
        intent = stripe.PaymentIntent.create(
            amount=total_cents,
            currency="usd",
            payment_method=body.stripe_payment_method_id,
            confirm=True,
            automatic_payment_methods={"enabled": True, "allow_redirects": "never"},
            metadata={"email": body.email, "name": body.full_name},
        )
    except stripe.StripeError as e:
        raise HTTPException(status_code=400, detail=str(e))

    if intent.status != "succeeded":
        raise HTTPException(status_code=400, detail=f"Payment not completed: {intent.status}")

    # ── Find or create contact ──
    contact = await pool.fetchrow(
        """
        SELECT id FROM module_cj_core.contacts
        WHERE lower(email) = lower($1) AND deleted_at IS NULL
        """,
        body.email,
    )
    if contact:
        contact_id = contact["id"]
    else:
        # Split full_name into first/last
        parts = body.full_name.strip().rsplit(" ", 1)
        first_name = parts[0]
        last_name = parts[1] if len(parts) > 1 else ""
        contact_id = await pool.fetchval(
            """
            INSERT INTO module_cj_core.contacts (first_name, last_name, email, source)
            VALUES ($1, $2, $3, 'store')
            RETURNING id
            """,
            first_name, last_name, body.email,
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
        contact_id, body.full_name, body.email,
        body.shipping_address_line1, body.shipping_address_line2,
        body.shipping_city, body.shipping_state, body.shipping_zip, body.shipping_country,
        body.shipping_method_id, subtotal, shipping_cost, tax_amount,
        discount_amount, total, body.coupon_code,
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
    if body.coupon_code and coupon:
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
        store_settings = await _get_store_settings()
        from_address = store_settings.get("store_from_email") or "noreply@envisiondata.com"
        from src.email.ses import send_email

        await send_email(
            to=body.email,
            subject=f"Order Confirmation #{order_number}",
            html_body=_build_confirmation_html(order_number, body, line_items, subtotal, shipping_cost, tax_amount, discount_amount, total),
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
        "order_number": order_number,
        "total": total,
        "status": "paid",
        "stripe_payment_intent_id": intent.id,
    }


# ── Order lookup (by order number + email for guest access) ──────


@router.get("/orders/{order_number}")
async def get_order(order_number: int, email: str):
    """Look up an order by number + email (guest-friendly, no login required)."""
    pool = await get_conjure_pool()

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
        raise HTTPException(status_code=404, detail="Order not found")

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


# ── Stripe webhook ───────────────────────────────────────────────


@router.post("/webhooks/stripe")
async def stripe_webhook(request: Request):
    """Handle Stripe webhook events (payment confirmations, refunds, etc.)."""
    payload = await request.body()
    sig_header = request.headers.get("stripe-signature", "")

    store_settings = await _get_store_settings()
    ssm_path = store_settings.get("stripe_webhook_secret_ssm")
    if not ssm_path:
        raise HTTPException(status_code=500, detail="Stripe webhook secret not configured")
    webhook_secret = _get_ssm_parameter(ssm_path)

    try:
        event = stripe.Webhook.construct_event(payload, sig_header, webhook_secret)
    except (ValueError, stripe.SignatureVerificationError):
        raise HTTPException(status_code=400, detail="Invalid webhook signature")

    pool = await get_conjure_pool()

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


# ── Confirmation email template ──────────────────────────────────


def _build_confirmation_html(
    order_number, body, line_items, subtotal, shipping_cost, tax_amount, discount_amount, total
) -> str:
    """Build a simple order confirmation HTML email."""
    items_html = ""
    for li in line_items:
        options_str = ""
        if li["selected_options"]:
            opts = [f"{o.get('group', '')}: {o.get('label', '')}" for o in li["selected_options"]]
            options_str = f"<br><small style='color:#666'>{', '.join(opts)}</small>"

        items_html += f"""
        <tr>
            <td style="padding:8px;border-bottom:1px solid #eee">
                {li['product_name']}{options_str}
            </td>
            <td style="padding:8px;border-bottom:1px solid #eee;text-align:center">{li['quantity']}</td>
            <td style="padding:8px;border-bottom:1px solid #eee;text-align:right">${li['line_total']:.2f}</td>
        </tr>
        """

    totals_html = f"""
    <tr><td colspan="2" style="padding:4px 8px;text-align:right">Subtotal:</td>
        <td style="padding:4px 8px;text-align:right">${subtotal:.2f}</td></tr>
    """
    if shipping_cost:
        totals_html += f"""
        <tr><td colspan="2" style="padding:4px 8px;text-align:right">Shipping:</td>
            <td style="padding:4px 8px;text-align:right">${shipping_cost:.2f}</td></tr>
        """
    if discount_amount:
        totals_html += f"""
        <tr><td colspan="2" style="padding:4px 8px;text-align:right;color:green">Discount:</td>
            <td style="padding:4px 8px;text-align:right;color:green">-${discount_amount:.2f}</td></tr>
        """
    if tax_amount:
        totals_html += f"""
        <tr><td colspan="2" style="padding:4px 8px;text-align:right">Tax:</td>
            <td style="padding:4px 8px;text-align:right">${tax_amount:.2f}</td></tr>
        """
    totals_html += f"""
    <tr><td colspan="2" style="padding:8px;text-align:right;font-weight:bold;border-top:2px solid #333">Total:</td>
        <td style="padding:8px;text-align:right;font-weight:bold;border-top:2px solid #333">${total:.2f}</td></tr>
    """

    return f"""
    <div style="font-family:sans-serif;max-width:600px;margin:0 auto;padding:20px">
        <h1 style="color:#333;margin-bottom:4px">Order Confirmed!</h1>
        <p style="color:#666;margin-top:0">Order #{order_number}</p>

        <p>Hi {body.full_name},</p>
        <p>Thank you for your order. Here's your summary:</p>

        <table style="width:100%;border-collapse:collapse;margin:20px 0">
            <thead>
                <tr style="background:#f5f5f5">
                    <th style="padding:8px;text-align:left">Item</th>
                    <th style="padding:8px;text-align:center">Qty</th>
                    <th style="padding:8px;text-align:right">Price</th>
                </tr>
            </thead>
            <tbody>
                {items_html}
                {totals_html}
            </tbody>
        </table>

        <div style="background:#f9f9f9;padding:12px;border-radius:4px;margin:20px 0">
            <strong>Shipping to:</strong><br>
            {body.full_name}<br>
            {body.shipping_address_line1 or ''}<br>
            {f'{body.shipping_address_line2}<br>' if body.shipping_address_line2 else ''}
            {body.shipping_city or ''}, {body.shipping_state or ''} {body.shipping_zip or ''}<br>
            {body.shipping_country}
        </div>

        <p style="color:#888;font-size:12px">
            If you have any questions about your order, just reply to this email.
        </p>
    </div>
    """
