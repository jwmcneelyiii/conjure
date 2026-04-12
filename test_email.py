"""
Quick SES email test — run from project root:
    python test_email.py
"""

import asyncio
import sys
from dotenv import load_dotenv

load_dotenv()

from src.db import load_tenants, set_current_tenant, get_conjure_pool
from src.email.ses import send_email


async def main():
    to = input("Send test email to: ").strip()
    if not to:
        print("No address entered, aborting.")
        sys.exit(1)

    load_tenants()
    set_current_tenant("localhost")

    # Make sure the pool connects
    pool = await get_conjure_pool()
    print(f"Connected to database, sending to {to}...")

    message_id = await send_email(
        to=to,
        subject="Conjure Test Email",
        html_body="""
        <div style="font-family: sans-serif; max-width: 500px; margin: 0 auto; padding: 20px;">
            <h1 style="color: #333;">It works!</h1>
            <p>This is a test email from Conjure via AWS SES.</p>
            <p style="color: #888; font-size: 12px;">If you're reading this, email sending is operational.</p>
        </div>
        """,
        text_body="It works! This is a test email from Conjure via AWS SES.",
        from_address="noreply@envisiondata.com",
    )

    print(f"Sent! SES MessageId: {message_id}")


if __name__ == "__main__":
    asyncio.run(main())
