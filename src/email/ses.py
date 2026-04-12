"""
SES email client — send HTML/text emails and log to contact_activities.
"""

import boto3
import json
import logging
import os
from datetime import datetime, timezone

from src.db import get_conjure_pool

logger = logging.getLogger(__name__)

SES_REGION = os.environ.get("SES_REGION", "us-west-2")
SES_CONFIGURATION_SET = os.environ.get("SES_CONFIGURATION_SET", "")


def _ses_client():
    return boto3.client("ses", region_name=SES_REGION)


async def send_email(
    *,
    to: str,
    subject: str,
    html_body: str,
    text_body: str = "",
    from_address: str,
    contact_id: str | None = None,
    reference_id: str | None = None,
    reference_table: str | None = None,
    activity_summary: str | None = None,
) -> str:
    """Send an email via SES and log it as a contact activity.

    Returns the SES MessageId.
    """
    ses = _ses_client()

    kwargs = {
        "Source": from_address,
        "Destination": {"ToAddresses": [to]},
        "Message": {
            "Subject": {"Data": subject, "Charset": "UTF-8"},
            "Body": {
                "Html": {"Data": html_body, "Charset": "UTF-8"},
            },
        },
    }

    if text_body:
        kwargs["Message"]["Body"]["Text"] = {"Data": text_body, "Charset": "UTF-8"}

    if SES_CONFIGURATION_SET:
        kwargs["ConfigurationSetName"] = SES_CONFIGURATION_SET

    response = ses.send_email(**kwargs)
    message_id = response["MessageId"]

    # Log to contact_activities if we have a contact
    if contact_id:
        pool = await get_conjure_pool()
        await pool.execute(
            """
            INSERT INTO module_cj_core.contact_activities
                (contact_id, activity_type, reference_id, reference_table, summary, metadata)
            VALUES ($1, 'email_sent', $2, $3, $4, $5)
            """,
            contact_id,
            reference_id,
            reference_table,
            activity_summary or f"Email sent: {subject}",
            json.dumps({
                "ses_message_id": message_id,
                "to_address": to,
                "from_address": from_address,
                "subject": subject,
                "sent_at": datetime.now(timezone.utc).isoformat(),
                "delivered_at": None,
                "opened_at": None,
                "clicked_at": None,
                "bounced_at": None,
                "complained_at": None,
            }),
        )

    logger.info(f"Email sent to {to} — SES MessageId: {message_id}")
    return message_id
