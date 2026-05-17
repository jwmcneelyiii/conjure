"""Tenant-aware email sender.

Wraps `src.email.ses.send_email` with logic for choosing the right
From-address per tenant:

  Free tier
    From: "<display_name>" <noreply@envisiondata.com>

  Enterprise tier (custom_email_enabled AND status='verified')
    From: "<display_name>" <<local_part>@<domain>>

If the custom domain is configured but verification is in any non-verified
state (pending/failed/missing) we fall back to the envisiondata.com sender
and log a warning. If a send attempt against the custom domain raises an
SES error at runtime (e.g. identity was revoked between checks), we catch
once and retry with the fallback so users never lose deliverability for
silent DNS drift.

Subject prefixing: a tenant's subject_prefix (e.g. '[AcmeCorp]') is
prepended unless the caller-provided subject already begins with '['.
"""
from __future__ import annotations

import logging
import os
from typing import Optional

from src.db import get_conjure_pool
from src.email import ses as ses_module
from src.email.template import branded_wrap, get_branding

logger = logging.getLogger(__name__)


# Platform fallback sender — the verified envisiondata.com identity that
# every tenant can use without per-tenant setup.
PLATFORM_FALLBACK_DOMAIN = os.environ.get("PLATFORM_EMAIL_DOMAIN", "envisiondata.com")
PLATFORM_FALLBACK_LOCAL = os.environ.get("PLATFORM_EMAIL_LOCAL", "noreply")


def _platform_from_address() -> str:
    return f"{PLATFORM_FALLBACK_LOCAL}@{PLATFORM_FALLBACK_DOMAIN}"


def _format_from_header(display_name: str | None, address: str) -> str:
    """Build a properly-quoted From header value. If display_name is empty
    we send a bare address; if it contains special characters we wrap it
    in double quotes (escaping any embedded quotes)."""
    if not display_name:
        return address
    safe = display_name.replace('"', '\\"')
    return f'"{safe}" <{address}>'


async def resolve_sender() -> dict:
    """Read tenant_settings for the current tenant and return the effective
    sender config. Always returns a usable result; falls back to platform
    defaults if any field is missing.

    Returned dict:
        from_address      — bare email address used in From
        from_header       — full From header value (display + address)
        reply_to          — Reply-To address (None if same as From)
        subject_prefix    — short string prepended to subject ('' if none)
        using_custom      — True if we resolved to the tenant's domain
        display_name      — resolved display name (tenant settings or platform default)
    """
    pool = await get_conjure_pool()
    row = await pool.fetchrow(
        """SELECT email_display_name, email_reply_to, email_subject_prefix,
                  custom_email_enabled, custom_email_domain,
                  custom_email_local_part, custom_email_status
             FROM tenant_settings WHERE id = 1"""
    )
    settings = dict(row) if row else {}

    display_name = settings.get("email_display_name") or "Conjure"
    reply_to = settings.get("email_reply_to") or None
    subject_prefix = settings.get("email_subject_prefix") or ""

    using_custom = False
    address = _platform_from_address()
    if (
        settings.get("custom_email_enabled")
        and settings.get("custom_email_status") == "verified"
        and settings.get("custom_email_domain")
        and settings.get("custom_email_local_part")
    ):
        address = f"{settings['custom_email_local_part']}@{settings['custom_email_domain']}"
        using_custom = True

    return {
        "from_address": address,
        "from_header": _format_from_header(display_name, address),
        "reply_to": reply_to,
        "subject_prefix": subject_prefix,
        "using_custom": using_custom,
        "display_name": display_name,
    }


def _apply_subject_prefix(subject: str, prefix: str) -> str:
    if not prefix:
        return subject
    # If caller already prefixed (e.g. starts with '[' or contains the prefix),
    # don't double up.
    if subject.startswith("[") or subject.startswith(prefix):
        return subject
    return f"{prefix} {subject}"


async def send_tenant_email(
    *,
    to: str,
    subject: str,
    html_body: str,
    text_body: str = "",
    wrap_in_template: bool = True,
    contact_id: Optional[str] = None,
) -> dict:
    """Send an email on behalf of the current tenant.

    Resolves the active sender (custom domain or platform fallback),
    applies the tenant's subject prefix and Reply-To, optionally wraps
    the body in the tenant-branded shell, and ships via SES. On SES
    errors against a custom domain we transparently retry with the
    platform fallback so a silent DKIM drift doesn't block password
    resets — the failure is logged so it surfaces in ops.

    Returns:
        {message_id, from_address, used_fallback}
    """
    sender = await resolve_sender()
    final_subject = _apply_subject_prefix(subject, sender["subject_prefix"])

    if wrap_in_template:
        brand = await get_branding()
        html_body = branded_wrap(html_body, brand, subject_line=subject)

    used_fallback = False
    try:
        message_id = await _send_with_sender(
            to=to,
            subject=final_subject,
            html_body=html_body,
            text_body=text_body,
            sender=sender,
            contact_id=contact_id,
        )
    except Exception as primary_err:
        if not sender["using_custom"]:
            raise
        logger.warning(
            f"[email-sender] custom-domain send failed ({sender['from_address']}): "
            f"{primary_err!r} — falling back to platform sender"
        )
        # Build a fallback sender, preserving display name + reply-to.
        fallback = {
            "from_address":   _platform_from_address(),
            "from_header":    _format_from_header(sender["display_name"], _platform_from_address()),
            "reply_to":       sender["reply_to"],
            "subject_prefix": sender["subject_prefix"],
            "using_custom":   False,
            "display_name":   sender["display_name"],
        }
        message_id = await _send_with_sender(
            to=to,
            subject=final_subject,
            html_body=html_body,
            text_body=text_body,
            sender=fallback,
            contact_id=contact_id,
        )
        used_fallback = True
        # Best-effort: mark the custom identity as failed so the admin UI
        # surfaces the broken state and the daily sweep doesn't keep
        # treating it as verified.
        try:
            pool = await get_conjure_pool()
            await pool.execute(
                """UPDATE tenant_settings
                     SET custom_email_status = 'failed',
                         custom_email_last_checked_at = NOW()
                   WHERE id = 1 AND custom_email_status = 'verified'"""
            )
        except Exception:
            pass

    return {
        "message_id": message_id,
        "from_address": sender["from_address"] if not used_fallback else _platform_from_address(),
        "used_fallback": used_fallback,
    }


async def _send_with_sender(
    *,
    to: str,
    subject: str,
    html_body: str,
    text_body: str,
    sender: dict,
    contact_id: Optional[str],
) -> str:
    """Inner send — uses SES directly so we can set Reply-To.

    The pre-existing src.email.ses.send_email helper doesn't expose
    Reply-To, so we replicate the minimal SES call here. Activity
    logging to contact_activities is delegated when contact_id is set.
    """
    import boto3
    import json
    from datetime import datetime, timezone

    ses = boto3.client("ses", region_name=ses_module.SES_REGION)

    kwargs: dict = {
        "Source": sender["from_header"],
        "Destination": {"ToAddresses": [to]},
        "Message": {
            "Subject": {"Data": subject, "Charset": "UTF-8"},
            "Body": {"Html": {"Data": html_body, "Charset": "UTF-8"}},
        },
    }
    if text_body:
        kwargs["Message"]["Body"]["Text"] = {"Data": text_body, "Charset": "UTF-8"}
    if sender["reply_to"]:
        kwargs["ReplyToAddresses"] = [sender["reply_to"]]
    if ses_module.SES_CONFIGURATION_SET:
        kwargs["ConfigurationSetName"] = ses_module.SES_CONFIGURATION_SET

    response = ses.send_email(**kwargs)
    message_id = response["MessageId"]

    if contact_id:
        pool = await get_conjure_pool()
        await pool.execute(
            """
            INSERT INTO module_cj_core.contact_activities
                (contact_id, activity_type, reference_id, reference_table, summary, metadata)
            VALUES ($1, 'email_sent', NULL, NULL, $2, $3)
            """,
            contact_id,
            f"Email sent: {subject}",
            json.dumps({
                "ses_message_id": message_id,
                "to_address": to,
                "from_address": sender["from_address"],
                "subject": subject,
                "sent_at": datetime.now(timezone.utc).isoformat(),
            }),
        )

    logger.info(
        f"[email-sender] sent to={to} from={sender['from_address']} "
        f"subject={subject!r} message_id={message_id}"
    )
    return message_id


async def send_admin_notification(
    *,
    subject: str,
    html_body: str,
    text_body: str = "",
    wrap_in_template: bool = True,
) -> Optional[dict]:
    """Send a system notification to the current tenant's admin address.

    The destination is `tenant_settings.admin_notification_email`. If it
    isn't set, the notification is logged and skipped — never raises.
    That lets callers (page-error reporter, threshold watcher, etc.)
    invoke this unconditionally without worrying about whether a tenant
    has configured a destination yet.

    Returns the send result dict (same shape as send_tenant_email) when
    a notification was actually sent, or None when skipped.
    """
    pool = await get_conjure_pool()
    row = await pool.fetchrow(
        "SELECT admin_notification_email FROM tenant_settings WHERE id = 1"
    )
    addr = (row["admin_notification_email"] if row else None) or ""
    addr = addr.strip()
    if not addr:
        logger.info(
            f"[admin-notify] skipped — no admin_notification_email set; "
            f"subject={subject!r}"
        )
        return None
    return await send_tenant_email(
        to=addr,
        subject=subject,
        html_body=html_body,
        text_body=text_body,
        wrap_in_template=wrap_in_template,
    )


# ── Account-security event templates ──────────────────────────────────


def _absolute_url(path: str) -> str:
    """Build a full URL pointing back at this tenant's primary hostname.
    Used in password-reset / welcome links so the user lands on the same
    tenant they belong to.

    Preference order:
      1. The current request's actual scheme+host (with port) — this is
         what the user's browser is talking to, so links here will reach
         the same server. Captured by TenantMiddleware per request.
      2. PLATFORM_BASE_URL env var, for emails sent from background
         tasks where no request context exists.
      3. Constructed from the tenant's primary hostname.
    """
    import os
    from src.db import get_current_request_base_url, get_current_tenant, _tenants_by_host

    base = get_current_request_base_url()
    if base:
        return f"{base}{path}"

    override = os.getenv("PLATFORM_BASE_URL")
    if override:
        return f"{override.rstrip('/')}{path}"

    hostname = get_current_tenant() or ""
    config = _tenants_by_host.get(hostname) or {}
    hostnames = config.get("hostname") or hostname
    if isinstance(hostnames, list):
        hostnames = hostnames[0] if hostnames else hostname
    if not hostnames:
        hostnames = os.getenv("PLATFORM_EMAIL_DOMAIN", "envisiondata.com")
    scheme = "https" if hostnames and "localhost" not in hostnames else "http"
    return f"{scheme}://{hostnames}{path}"


async def send_password_reset_email(*, to: str, reset_token: str, purpose: str = "forgot") -> None:
    """Send the user the single-use reset/setup link. `purpose` switches
    the copy:
      - 'forgot'  : they hit Forgot Password themselves
      - 'admin'   : an admin reset their password
      - 'welcome' : initial password setup for a new account
    """
    link = _absolute_url(f"/set-password?token={reset_token}")
    if purpose == "welcome":
        subject = "Welcome — set your password"
        html = (
            f"<p>Welcome! Your account is ready. Click the link below to set your password.</p>"
            f"<p><a href=\"{link}\">Set your password</a></p>"
            f"<p>The link is single-use and expires in 1 hour.</p>"
            f"<p>If you weren't expecting this email, you can ignore it.</p>"
        )
    elif purpose == "admin":
        subject = "An administrator reset your password"
        html = (
            f"<p>An administrator has issued a password reset on your account.</p>"
            f"<p><a href=\"{link}\">Choose a new password</a></p>"
            f"<p>The link is single-use and expires in 1 hour. If you didn't expect this, "
            f"contact your administrator.</p>"
        )
    else:
        subject = "Reset your password"
        html = (
            f"<p>You (or someone using your email) requested a password reset.</p>"
            f"<p><a href=\"{link}\">Choose a new password</a></p>"
            f"<p>The link is single-use and expires in 1 hour. If you didn't request this, "
            f"you can safely ignore this email — your password hasn't changed.</p>"
        )
    text = f"{subject}\n\nOpen this link: {link}\n\nThe link is single-use and expires in 1 hour."
    try:
        await send_tenant_email(to=to, subject=subject, html_body=html, text_body=text)
    except Exception as e:
        logger.warning(f"[email-sender] reset email send failed for {to}: {e!r}")


async def send_password_changed_notification(*, to: str) -> None:
    """Notify a user that their password just changed. Sent AFTER a
    successful change/reset, not as part of the change flow itself —
    if it was the user, the email is reassuring; if it wasn't, it's
    the alarm bell that gets them to act."""
    subject = "Your password was changed"
    html = (
        f"<p>The password on your account was just changed.</p>"
        f"<p>If this was you, you can ignore this email.</p>"
        f"<p>If this wasn't you, contact your administrator immediately — your account "
        f"may be compromised.</p>"
    )
    text = (
        "Your password was changed.\n\n"
        "If this was you, ignore this email.\n"
        "If it wasn't, contact your administrator immediately."
    )
    try:
        await send_tenant_email(to=to, subject=subject, html_body=html, text_body=text)
    except Exception as e:
        logger.warning(f"[email-sender] change-notify failed for {to}: {e!r}")
