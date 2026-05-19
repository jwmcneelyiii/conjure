"""Per-tenant AI token accounting.

Event-log model. Every successful Anthropic call records one row in
`token_usage` with the four token counts the SDK reports. Period totals
are computed by SUM over the current calendar month.

Enforcement is **pre-call**: before making the API call, the caller asks
`check_caps()` whether the current usage is already at/over the cap. Tiny
leakage is possible (an in-flight call can land just over) — this is
documented behavior.
"""

import asyncpg
from fastapi import HTTPException


# Pre-migration safety constants: if the columns are missing, treat the
# tenant as uncapped (don't accidentally block their AI).
NO_CAP = None

# Cache reads cost ~10% of normal input tokens at Anthropic. Counting them
# at full weight against the cap makes the cap behave 3-5× stricter than
# the actual dollar spend. Weight them at 0.1× so the cap tracks cost,
# not raw token count. SQL and Python must agree on this weight.
CACHE_READ_WEIGHT = 0.1


def _weighted_total(inp: int, out: int, cr: int, cw: int) -> int:
    """Mirror the SQL weighting so back-calculated 'before' totals line up."""
    return int(round(inp + out + cr * CACHE_READ_WEIGHT + cw))


def _usage_tuple(usage_obj):
    """Pull the four counts out of an Anthropic usage object.

    Works with both the dict-like response from non-streamed `messages.create`
    and the object form from `stream.get_final_message().usage`. All four
    keys are optional in the SDK; default missing ones to 0.
    """
    if usage_obj is None:
        return 0, 0, 0, 0
    if isinstance(usage_obj, dict):
        get = usage_obj.get
    else:
        # SDK object — attribute access
        def get(k, default=0):
            return getattr(usage_obj, k, default) or 0
    return (
        int(get("input_tokens", 0) or 0),
        int(get("output_tokens", 0) or 0),
        int(get("cache_read_input_tokens", 0) or 0),
        int(get("cache_creation_input_tokens", 0) or 0),
    )


async def record(pool, user_id, model, usage_obj, page_id=None) -> None:
    """Insert one event-log row for a completed Anthropic call.

    `page_id` is optional; pass it for any call made in a page context so
    per-version build cost can be computed from the version timeline.
    Homepage suggestions and admin-only calls (brand scrape) pass None.

    Never raises; recording failures should not bubble up and break the
    user-facing AI response. The Anthropic call already succeeded —
    failing to record is a metering bug, not a user-facing failure.

    After recording, checks whether this call crossed any of the admin-
    alert thresholds (80/90/95/100%) for the tenant cap and/or the
    per-user cap, and dispatches one email per crossing.
    """
    inp, out, cr, cw = _usage_tuple(usage_obj)
    if (inp + out + cr + cw) == 0:
        # Nothing to record (e.g. failed mid-stream, no usage data).
        return
    delta = _weighted_total(inp, out, cr, cw)
    # Prefer the schema with page_id (migration 025); fall back to the
    # 024-only schema if page_id column is missing so partial-upgrade
    # tenants keep working.
    try:
        await pool.execute(
            "INSERT INTO token_usage "
            "(user_id, model, input_tokens, output_tokens, cache_read_tokens, cache_write_tokens, page_id) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7)",
            user_id, model, inp, out, cr, cw, page_id,
        )
    except asyncpg.exceptions.UndefinedColumnError:
        try:
            await pool.execute(
                "INSERT INTO token_usage "
                "(user_id, model, input_tokens, output_tokens, cache_read_tokens, cache_write_tokens) "
                "VALUES ($1, $2, $3, $4, $5, $6)",
                user_id, model, inp, out, cr, cw,
            )
        except (asyncpg.exceptions.UndefinedTableError,
                asyncpg.exceptions.UndefinedColumnError):
            return
    except asyncpg.exceptions.UndefinedTableError:
        # Migration 024 not yet applied — skip silently. Enforcement
        # also no-ops in that case, so behavior is consistent.
        return

    try:
        await _maybe_fire_threshold_alerts(pool, user_id, delta)
    except Exception as e:
        print(f"[token_usage] threshold alert dispatch failed: {e}")


ADMIN_ALERT_THRESHOLDS = (80, 90, 95, 100)


def _highest_threshold_crossed(before: int, after: int, cap: int,
                                thresholds=ADMIN_ALERT_THRESHOLDS):
    """Return the highest threshold % crossed by this call, or None.

    Cross = before-call was strictly below and after-call is at or above.
    Natural one-shot per period (you can't cross 80% twice without a
    period reset), so no separate dedupe state is needed.
    """
    if cap <= 0:
        return None
    before_pct = (before / cap) * 100
    after_pct  = (after  / cap) * 100
    highest = None
    for t in thresholds:
        if before_pct < t <= after_pct:
            highest = t
    return highest


async def _maybe_fire_threshold_alerts(pool, user_id, delta: int) -> None:
    """Fire admin notification emails for any threshold the latest call
    just crossed, for the tenant cap and the per-user cap independently."""
    tenant_cap, user_cap = await _get_caps(pool)
    if tenant_cap is None and user_cap is None:
        return

    # Tenant scope
    if tenant_cap is not None:
        tenant_after  = await _period_total_tenant(pool)
        tenant_before = max(0, tenant_after - delta)
        crossed = _highest_threshold_crossed(tenant_before, tenant_after, tenant_cap)
        if crossed is not None:
            await _send_threshold_email(
                scope="tenant",
                threshold=crossed,
                current=tenant_after,
                cap=tenant_cap,
                user_id=None,
                pool=pool,
            )

    # Per-user scope
    if user_cap is not None:
        user_after  = await _period_total_user(pool, user_id)
        user_before = max(0, user_after - delta)
        crossed = _highest_threshold_crossed(user_before, user_after, user_cap)
        if crossed is not None:
            await _send_threshold_email(
                scope="user",
                threshold=crossed,
                current=user_after,
                cap=user_cap,
                user_id=user_id,
                pool=pool,
            )


def _fmt_tokens(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.2f}".rstrip("0").rstrip(".") + "M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}".rstrip("0").rstrip(".") + "k"
    return str(n)


async def _send_threshold_email(*, scope: str, threshold: int, current: int,
                                 cap: int, user_id, pool) -> None:
    """Compose + send one admin notification. Local import so the
    token_usage module doesn't drag in the email stack at import time.
    """
    from src.email.sender import send_admin_notification

    username = ""
    if scope == "user" and user_id:
        try:
            row = await pool.fetchrow("SELECT username FROM users WHERE id = $1", user_id)
            if row:
                username = row["username"]
        except Exception:
            pass

    is_blocked = (threshold >= 100)
    who = f"user @{username}" if scope == "user" else "tenant"
    severity = "AI BLOCKED" if is_blocked else f"AI tokens at {threshold}%"
    subject = f"[Conjure] {severity} — {who}"

    pct_text = f"{(current / cap) * 100:.0f}%"
    body_intro = (
        f"AI is now paused for the rest of this calendar month "
        f"because the {who} token cap was reached."
        if is_blocked
        else f"The {who} has crossed the {threshold}% mark of the monthly AI token budget."
    )

    text_body = (
        f"{body_intro}\n\n"
        f"Current usage: {_fmt_tokens(current)} tokens ({pct_text} of {_fmt_tokens(cap)}).\n"
        f"Period: current calendar month.\n\n"
        f"Review the Usage tab in the admin panel for the per-user breakdown.\n"
        f"To raise the cap, go to Superadmin → Tenants → Plan Limits.\n"
    )

    html_body = (
        f"<p>{body_intro}</p>"
        f"<p><strong>Current usage:</strong> {_fmt_tokens(current)} tokens "
        f"(<strong>{pct_text}</strong> of {_fmt_tokens(cap)}).<br>"
        f"<strong>Period:</strong> current calendar month.</p>"
        f"<p>Review the <strong>Usage</strong> tab in the admin panel for the "
        f"per-user breakdown. To raise the cap, go to "
        f"<strong>Superadmin → Tenants → Plan Limits</strong>.</p>"
    )

    try:
        await send_admin_notification(
            subject=subject,
            html_body=html_body,
            text_body=text_body,
        )
    except Exception as e:
        print(f"[token_usage] admin notification send failed: {e}")


async def _get_caps(pool):
    """Return (tenant_cap, per_user_cap) or (None, None) if no caps.

    Returns (None, None) if migration 024 hasn't been applied on this
    tenant — i.e. uncapped fallback so AI keeps working during rollout.
    """
    try:
        row = await pool.fetchrow(
            "SELECT max_tokens_per_period, max_tokens_per_user_per_period "
            "FROM tenant_settings WHERE id = 1"
        )
    except asyncpg.exceptions.UndefinedColumnError:
        return None, None
    if not row:
        return None, None
    return (
        int(row["max_tokens_per_period"]) if row["max_tokens_per_period"] is not None else None,
        int(row["max_tokens_per_user_per_period"]) if row["max_tokens_per_user_per_period"] is not None else None,
    )


async def _period_total_tenant(pool) -> int:
    try:
        val = await pool.fetchval(
            "SELECT COALESCE(SUM(input_tokens + output_tokens "
            "                 + cache_read_tokens * 0.1 "
            "                 + cache_write_tokens), 0) "
            "FROM token_usage WHERE created_at >= date_trunc('month', now())"
        )
    except asyncpg.exceptions.UndefinedTableError:
        return 0
    return int(val or 0)


async def _period_total_user(pool, user_id) -> int:
    try:
        val = await pool.fetchval(
            "SELECT COALESCE(SUM(input_tokens + output_tokens "
            "                 + cache_read_tokens * 0.1 "
            "                 + cache_write_tokens), 0) "
            "FROM token_usage "
            "WHERE created_at >= date_trunc('month', now()) AND user_id = $1",
            user_id,
        )
    except asyncpg.exceptions.UndefinedTableError:
        return 0
    return int(val or 0)


async def check_caps(pool, user_id) -> None:
    """Pre-call gate: raise 402 if either cap is already met or exceeded.

    Whichever cap is closer wins — the modal text tells the user which.
    NULL caps are skipped (uncapped).
    """
    tenant_cap, user_cap = await _get_caps(pool)
    if tenant_cap is None and user_cap is None:
        return

    if tenant_cap is not None:
        tenant_total = await _period_total_tenant(pool)
        if tenant_total >= tenant_cap:
            raise HTTPException(
                status_code=402,
                detail={
                    "code": "token_cap_exceeded",
                    "scope": "tenant",
                    "current_tokens": tenant_total,
                    "max_tokens": tenant_cap,
                },
            )

    if user_cap is not None:
        user_total = await _period_total_user(pool, user_id)
        if user_total >= user_cap:
            raise HTTPException(
                status_code=402,
                detail={
                    "code": "token_cap_exceeded",
                    "scope": "user",
                    "current_tokens": user_total,
                    "max_tokens": user_cap,
                },
            )


async def get_usage_snapshot(pool, user_id) -> dict:
    """Return the current period usage state for the Usage tab + chip.

    Includes per-user breakdown so the Usage tab can show "who's burning
    the budget" without a second roundtrip.
    """
    tenant_cap, user_cap = await _get_caps(pool)
    tenant_total = await _period_total_tenant(pool)
    user_total   = await _period_total_user(pool, user_id)

    # Per-user breakdown for the Usage tab. Joins to users for display name.
    per_user = []
    try:
        rows = await pool.fetch(
            "SELECT t.user_id, COALESCE(u.username, '(deleted user)') AS username, "
            "       SUM(t.input_tokens + t.output_tokens "
            "         + t.cache_read_tokens * 0.1 "
            "         + t.cache_write_tokens) AS total "
            "FROM token_usage t "
            "LEFT JOIN users u ON u.id = t.user_id "
            "WHERE t.created_at >= date_trunc('month', now()) "
            "GROUP BY t.user_id, u.username "
            "ORDER BY total DESC"
        )
        per_user = [
            {
                "user_id": str(r["user_id"]) if r["user_id"] else None,
                "username": r["username"],
                "tokens": int(r["total"] or 0),
            }
            for r in rows
        ]
    except asyncpg.exceptions.UndefinedTableError:
        pass

    return {
        "period_start_iso": None,  # set by caller; we'd need a SQL roundtrip
        "tenant": {"current_tokens": tenant_total, "max_tokens": tenant_cap},
        "user":   {"current_tokens": user_total,   "max_tokens": user_cap},
        "by_user": per_user,
    }
