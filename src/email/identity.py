"""SESv2 domain-identity management for the custom-sender feature.

Each tenant on the enterprise tier registers their own email domain (e.g.
acmecorp.com) as an SES email identity. SES issues 3 DKIM tokens; the
tenant adds matching CNAME records to their DNS; SES auto-verifies. From
there we can send `From: noreply@acmecorp.com` with DKIM aligned to
acmecorp.com.

These helpers wrap SESv2's identity API:
  - create_email_identity         → returns DKIM tokens for the UI
  - get_identity_status           → poll for verification progress
  - delete_email_identity         → tear down when a tenant disables

If `SES_CONFIGURATION_SET` is set we attach the identity to it on create,
so bounce/complaint notifications flow through the existing SNS webhook
regardless of which sender domain produced the message.
"""
from __future__ import annotations

import logging
import os
from typing import Optional

import boto3

logger = logging.getLogger(__name__)

SES_REGION = os.environ.get("SES_REGION", "us-west-2")
SES_CONFIGURATION_SET = os.environ.get("SES_CONFIGURATION_SET", "")


def _ses_client():
    return boto3.client("sesv2", region_name=SES_REGION)


def create_email_identity(domain: str) -> dict:
    """Provision an SES email identity for `domain` with Easy DKIM.

    Idempotent: if the identity already exists, SES raises AlreadyExists
    and we fall through to fetching the existing one so the caller always
    gets back the current DKIM tokens.

    Returns:
        {
            "domain": str,
            "dkim_tokens": [t1, t2, t3],  # for CNAME setup
            "verification_status": "PENDING" | "SUCCESS" | "FAILED" | "TEMPORARY_FAILURE",
        }
    """
    client = _ses_client()
    try:
        client.create_email_identity(EmailIdentity=domain)
        logger.info(f"[email-identity] created SES identity for {domain}")
    except client.exceptions.AlreadyExistsException:
        logger.info(f"[email-identity] SES identity for {domain} already exists; reusing")

    # Attach to the platform configuration set so bounces/complaints flow
    # through the same SNS pipeline as the platform identity.
    if SES_CONFIGURATION_SET:
        try:
            client.put_email_identity_configuration_set_attributes(
                EmailIdentity=domain,
                ConfigurationSetName=SES_CONFIGURATION_SET,
            )
        except Exception as e:
            # Non-fatal — the identity is still usable, just won't share
            # the bounce/complaint pipeline.
            logger.warning(
                f"[email-identity] failed to attach {domain} to config set "
                f"{SES_CONFIGURATION_SET!r}: {e!r}"
            )

    return get_identity_status(domain)


def get_identity_status(domain: str) -> dict:
    """Fetch the current verification state for `domain`. The DKIM tokens
    are SES-stable across calls — they're derived from the SES master key
    and the domain name — so the UI can rely on the values for displaying
    CNAMEs even after the first response.
    """
    client = _ses_client()
    resp = client.get_email_identity(EmailIdentity=domain)

    dkim = resp.get("DkimAttributes", {}) or {}
    tokens = dkim.get("Tokens", []) or []
    dkim_status = dkim.get("Status", "PENDING")
    verified_for_sending = resp.get("VerifiedForSendingStatus", False)

    return {
        "domain": domain,
        "dkim_tokens": list(tokens),
        "dkim_status": dkim_status,
        "verified_for_sending": bool(verified_for_sending),
    }


def delete_email_identity(domain: str) -> None:
    """Remove the identity from SES. Idempotent — missing identities are
    treated as already-deleted. Called when a tenant disables custom
    domain or changes to a different domain.
    """
    client = _ses_client()
    try:
        client.delete_email_identity(EmailIdentity=domain)
        logger.info(f"[email-identity] deleted SES identity for {domain}")
    except client.exceptions.NotFoundException:
        pass
    except Exception as e:
        logger.warning(f"[email-identity] failed to delete {domain}: {e!r}")


def cname_records_for(domain: str, tokens: list[str]) -> list[dict]:
    """Translate the 3 DKIM tokens into a copy-pasteable list of CNAME
    records for the UI. Each record's `host` is what the customer adds
    to their DNS; `points_to` is the value side.

    Format: <token>._domainkey.<domain>  CNAME  <token>.dkim.amazonses.com
    """
    return [
        {
            "host": f"{token}._domainkey.{domain}",
            "type": "CNAME",
            "points_to": f"{token}.dkim.amazonses.com",
        }
        for token in tokens
    ]
