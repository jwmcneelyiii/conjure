"""
Email routes — SES webhook for delivery tracking.
"""

import json
import logging
import os
import re

import httpx
from fastapi import APIRouter, HTTPException, Request

from src.db import get_conjure_pool

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/email", tags=["email"])


# Allowed AWS SNS hostnames for outbound URL fetches in the subscription
# confirmation handler. Without this, the handler is an SSRF gun pointed
# at internal infrastructure (instance metadata, RDS, anything the box can
# reach). Matches sns.<region>.amazonaws.com and the China-region variant.
_SNS_URL_RE = re.compile(r"^https://sns\.[a-z0-9-]+\.amazonaws\.com(?:\.cn)?/")


def _ses_is_configured() -> bool:
    """SES is considered active for this process when the configuration set
    name is set in the environment. With no configuration set, no legitimate
    SNS notifications can fire here, so the webhook is dead code that only
    serves as attack surface."""
    return bool(os.environ.get("SES_CONFIGURATION_SET"))


# ── SNS webhook for SES event notifications ──────────────────────


@router.post("/webhooks/ses")
async def ses_webhook(request: Request):
    """Receive SES event notifications via SNS.

    SNS sends three message types:
    - SubscriptionConfirmation: auto-confirm by fetching a strictly-validated SubscribeURL
    - Notification: delivery/bounce/complaint/open/click events from SES
    - UnsubscribeConfirmation: acknowledgement (no action needed)

    Security model:
    - Endpoint returns 404 unless SES_CONFIGURATION_SET is set on the
      process. Closes the SSRF surface on every deployment not using SES.
    - Any outbound URL pulled from the body (SubscribeURL) must match the
      AWS SNS hostname pattern. Without this, an attacker could POST a
      forged SubscriptionConfirmation pointing SubscribeURL at internal
      services (e.g. 169.254.169.254 for instance metadata).
    - TODO: full SNS signature verification (Signature, SigningCertURL,
      canonical string-to-sign) for tenants that turn on SES — needed to
      prevent forged Notification messages from poisoning contact metadata.
    """
    if not _ses_is_configured():
        # Don't reveal the endpoint exists when SES isn't on. 404 looks
        # identical to "no such route" to an external scanner.
        raise HTTPException(status_code=404, detail="Not Found")

    body = await request.json()
    msg_type = request.headers.get("x-amz-sns-message-type", "")

    # ── Auto-confirm SNS subscription ──
    if msg_type == "SubscriptionConfirmation":
        subscribe_url = body.get("SubscribeURL") or ""
        if not _SNS_URL_RE.match(subscribe_url):
            logger.warning(f"Refusing SNS subscription with non-AWS SubscribeURL host: {subscribe_url[:80]}")
            raise HTTPException(status_code=400, detail="SubscribeURL must be an AWS SNS endpoint")
        async with httpx.AsyncClient() as client:
            await client.get(subscribe_url)
        logger.info("SNS subscription confirmed")
        return {"status": "subscribed"}

    # ── Process SES event notification ──
    if msg_type == "Notification":
        try:
            message = json.loads(body.get("Message", "{}"))
        except json.JSONDecodeError:
            raise HTTPException(status_code=400, detail="Invalid Message JSON")

        event_type = message.get("eventType") or message.get("notificationType", "")
        mail = message.get("mail", {})
        ses_message_id = mail.get("messageId")

        if not ses_message_id:
            return {"status": "ignored", "reason": "no messageId"}

        await _update_activity(ses_message_id, event_type, message)
        return {"status": "processed", "event": event_type}

    return {"status": "ignored"}


# ── Map SES events to metadata field updates ──


_EVENT_FIELD_MAP = {
    "Delivery": "delivered_at",
    "Open": "opened_at",
    "Click": "clicked_at",
    "Bounce": "bounced_at",
    "Complaint": "complained_at",
}


async def _update_activity(ses_message_id: str, event_type: str, event_data: dict):
    """Find the contact_activity by ses_message_id and stamp the event timestamp."""
    field = _EVENT_FIELD_MAP.get(event_type)
    if not field:
        logger.debug(f"Ignoring SES event type: {event_type}")
        return

    pool = await get_conjure_pool()

    # Find the activity row
    row = await pool.fetchrow(
        """
        SELECT id, metadata FROM module_cj_core.contact_activities
        WHERE activity_type = 'email_sent'
          AND metadata->>'ses_message_id' = $1
        """,
        ses_message_id,
    )

    if not row:
        logger.warning(f"No activity found for SES message {ses_message_id}")
        return

    metadata = row["metadata"] if isinstance(row["metadata"], dict) else json.loads(row["metadata"])

    # Only stamp the first occurrence (don't overwrite if already set)
    if metadata.get(field):
        return

    from datetime import datetime, timezone
    metadata[field] = datetime.now(timezone.utc).isoformat()

    # For bounces/complaints, stash the diagnostic details
    if event_type == "Bounce":
        metadata["bounce_type"] = event_data.get("bounce", {}).get("bounceType")
        metadata["bounce_subtype"] = event_data.get("bounce", {}).get("bounceSubType")
    elif event_type == "Complaint":
        metadata["complaint_type"] = event_data.get("complaint", {}).get("complaintFeedbackType")

    await pool.execute(
        """
        UPDATE module_cj_core.contact_activities
        SET metadata = $1::jsonb
        WHERE id = $2
        """,
        json.dumps(metadata),
        row["id"],
    )

    logger.info(f"SES {event_type} recorded for message {ses_message_id}")
