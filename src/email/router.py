"""
Email routes — SES webhook for delivery tracking.
"""

import json
import logging

import httpx
from fastapi import APIRouter, HTTPException, Request

from src.db import get_conjure_pool

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/email", tags=["email"])


# ── SNS webhook for SES event notifications ──────────────────────


@router.post("/webhooks/ses")
async def ses_webhook(request: Request):
    """Receive SES event notifications via SNS.

    SNS sends three message types:
    - SubscriptionConfirmation: auto-confirm by fetching the SubscribeURL
    - Notification: delivery/bounce/complaint/open/click events from SES
    - UnsubscribeConfirmation: acknowledgement (no action needed)
    """
    body = await request.json()
    msg_type = request.headers.get("x-amz-sns-message-type", "")

    # ── Auto-confirm SNS subscription ──
    if msg_type == "SubscriptionConfirmation":
        subscribe_url = body.get("SubscribeURL")
        if subscribe_url:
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
