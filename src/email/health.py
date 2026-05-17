"""Background health check for custom-domain email identities.

Every tenant on the enterprise tier has a custom email domain whose DKIM
verification depends on DNS records the customer controls. Those records
can be deleted or rotated silently by the customer's IT — so without a
periodic re-check we'd keep sending mail that recipients silently reject.

The sweeper:
  1. Walks every tenant whose `custom_email_enabled` is true.
  2. Fetches the latest status from SES.
  3. Writes `custom_email_status` + `custom_email_last_checked_at` to
     tenant_settings, and sets `custom_email_verified_at` the first time
     a tenant transitions into the verified state.
  4. If a previously-verified tenant drops out of verified, logs at
     warning level so the failure is visible in ops.

Send-time fallback (in src/email/sender.py) plus this sweep means a
broken custom-domain DNS record causes at most one bad send before the
status flips to 'failed' and future sends fall back to envisiondata.com
automatically.
"""
from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timezone

from src.db import _tenants_by_id, get_conjure_pool, set_current_tenant

logger = logging.getLogger(__name__)


# How often to sweep. Hourly is plenty — DNS propagation typically takes
# minutes to a day, and routine drift is rare. Override for testing.
SWEEP_INTERVAL_SECONDS = int(os.environ.get("EMAIL_HEALTH_SWEEP_SECONDS", str(60 * 60)))


def _ses_status_to_app_status(ses_status: str, verified_for_sending: bool) -> str:
    """Translate SES's status codes into our 4-value app status.

    SES values: PENDING, SUCCESS, FAILED, TEMPORARY_FAILURE, NOT_STARTED.
    """
    if ses_status == "SUCCESS" and verified_for_sending:
        return "verified"
    if ses_status == "FAILED":
        return "failed"
    return "pending"


async def _check_one_tenant(tenant_id: str, hostname: str) -> str:
    """Sweep a single tenant. Returns a one-word status for logging."""
    from src.email import identity as identity_module

    set_current_tenant(hostname)
    try:
        pool = await get_conjure_pool()
        row = await pool.fetchrow(
            """SELECT custom_email_enabled, custom_email_domain, custom_email_status
                 FROM tenant_settings WHERE id = 1"""
        )
        if not row:
            return "no-settings"
        if not row["custom_email_enabled"]:
            return "disabled"
        domain = row["custom_email_domain"]
        if not domain:
            return "no-domain"

        try:
            ses_state = identity_module.get_identity_status(domain)
        except Exception as e:
            logger.warning(
                f"[email-health] tenant '{tenant_id}' SES check failed for "
                f"{domain}: {e!r}"
            )
            return "ses-error"

        new_status = _ses_status_to_app_status(
            ses_state["dkim_status"],
            ses_state["verified_for_sending"],
        )
        previous_status = row["custom_email_status"]

        # First-time-verified gets a verified_at timestamp; ongoing drops
        # in status do not clear it (history preserved).
        if new_status == "verified" and previous_status != "verified":
            await pool.execute(
                """UPDATE tenant_settings
                     SET custom_email_status         = $1,
                         custom_email_verified_at    = NOW(),
                         custom_email_last_checked_at= NOW(),
                         custom_email_dkim_tokens    = $2
                   WHERE id = 1""",
                new_status, ses_state["dkim_tokens"],
            )
        else:
            await pool.execute(
                """UPDATE tenant_settings
                     SET custom_email_status         = $1,
                         custom_email_last_checked_at= NOW(),
                         custom_email_dkim_tokens    = $2
                   WHERE id = 1""",
                new_status, ses_state["dkim_tokens"],
            )

        if previous_status == "verified" and new_status != "verified":
            logger.warning(
                f"[email-health] tenant '{tenant_id}' custom domain '{domain}' "
                f"DROPPED from verified to {new_status}; future sends will fall "
                f"back to platform sender"
            )
        return new_status
    finally:
        set_current_tenant("")


async def _sweep_once() -> None:
    """Walk every tenant DB once. Dedupes when multiple hostnames point at
    the same DB."""
    seen = set()
    for tenant_id, config in _tenants_by_id.items():
        db = config.get("database")
        if db in seen:
            continue
        seen.add(db)

        hostnames = config.get("hostname")
        if isinstance(hostnames, list):
            hostname = hostnames[0] if hostnames else None
        else:
            hostname = hostnames
        if not hostname:
            continue

        try:
            status = await _check_one_tenant(tenant_id, hostname)
            if status not in ("disabled", "no-domain", "no-settings"):
                logger.info(f"[email-health] tenant '{tenant_id}': {status}")
        except Exception as e:
            logger.warning(f"[email-health] tenant '{tenant_id}' failed: {e!r}")


async def run_scheduler(stop_event: asyncio.Event) -> None:
    """Background coroutine — same shape as the secret rotation scheduler.
    Spawned at app startup, cancelled on shutdown.
    """
    # Initial delay so first sweep doesn't race app startup.
    try:
        await asyncio.wait_for(stop_event.wait(), timeout=120)
        return
    except asyncio.TimeoutError:
        pass

    while not stop_event.is_set():
        try:
            await _sweep_once()
        except Exception as e:
            logger.warning(f"[email-health] sweep failed: {e!r}")
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=SWEEP_INTERVAL_SECONDS)
        except asyncio.TimeoutError:
            continue
