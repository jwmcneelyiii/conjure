"""
Seed script for callcenter_demo database.
Run with: poetry run python seed.py
"""

import asyncio
import asyncpg
import os
import random
from datetime import datetime, timedelta, timezone
from dotenv import load_dotenv

load_dotenv()

AGENTS = [
    {"name": "Sarah Mitchell",  "email": "smitchell@acmecorp.com",  "phone": "503-555-0101"},
    {"name": "Derek Hoang",     "email": "dhoang@acmecorp.com",     "phone": "503-555-0102"},
    {"name": "Priya Nair",      "email": "pnair@acmecorp.com",      "phone": "503-555-0103"},
    {"name": "Carlos Reyes",    "email": "creyes@acmecorp.com",     "phone": "503-555-0104"},
    {"name": "Tamara Ellis",    "email": "tellis@acmecorp.com",     "phone": "503-555-0105"},
]

CUSTOMERS = [
    {"name": "Northgate Manufacturing",  "email": "support@northgate.com",   "phone": "206-555-1001", "company": "Northgate Manufacturing"},
    {"name": "Pinnacle Logistics",       "email": "it@pinnacle-log.com",     "phone": "415-555-1002", "company": "Pinnacle Logistics"},
    {"name": "Crestview Medical",        "email": "admin@crestviewmed.org",  "phone": "312-555-1003", "company": "Crestview Medical"},
    {"name": "Harbor Financial",         "email": "ops@harborfinancial.com", "phone": "617-555-1004", "company": "Harbor Financial"},
    {"name": "Redwood Retail Group",     "email": "help@redwoodretail.com",  "phone": "512-555-1005", "company": "Redwood Retail Group"},
    {"name": "Summit Technology",        "email": "desk@summittech.io",      "phone": "720-555-1006", "company": "Summit Technology"},
    {"name": "Ironclad Construction",    "email": "info@ironclad.build",     "phone": "214-555-1007", "company": "Ironclad Construction"},
    {"name": "Bayshore Insurance",       "email": "claims@bayshore.com",     "phone": "813-555-1008", "company": "Bayshore Insurance"},
    {"name": "Clearwater Energy",        "email": "support@clearwater.energy","phone": "303-555-1009","company": "Clearwater Energy"},
    {"name": "Atlas Pharmaceuticals",    "email": "it@atlaspharma.com",      "phone": "858-555-1010", "company": "Atlas Pharmaceuticals"},
]

INQUIRY_TEMPLATES = [
    {"subject": "Unable to access customer portal",         "description": "Customer cannot log in after password reset. Error message: 'Account locked'.", "priority": "high"},
    {"subject": "Billing discrepancy on last invoice",      "description": "Invoice #4872 shows a charge of $2,340 but contract rate is $1,980. Requesting correction.", "priority": "normal"},
    {"subject": "System down — production impact",          "description": "Order processing system has been unresponsive since 9:15 AM. Multiple users affected.", "priority": "urgent"},
    {"subject": "Request for data export",                  "description": "Need full export of transaction records for Q4 audit. CSV format preferred.", "priority": "low"},
    {"subject": "New user onboarding",                      "description": "Three new staff members need accounts created and permissions configured.", "priority": "normal"},
    {"subject": "Integration failing with third-party API", "description": "Webhook calls to payment processor returning 401 since yesterday's update.", "priority": "high"},
    {"subject": "Performance issues on reporting module",   "description": "Monthly summary reports taking over 4 minutes to generate. Previously under 30 seconds.", "priority": "normal"},
    {"subject": "Feature request: bulk upload",             "description": "Team would like ability to import customer records via CSV instead of one at a time.", "priority": "low"},
    {"subject": "Security concern — unusual login activity","description": "Received alert for login from unrecognized IP. Requesting account audit.", "priority": "urgent"},
    {"subject": "Training request for new staff",           "description": "Five new hires need walkthrough of the ticketing and reporting workflows.", "priority": "low"},
    {"subject": "Email notifications not sending",          "description": "Automated confirmation emails stopped going out as of Tuesday. Checked spam, not there.", "priority": "high"},
    {"subject": "Contract renewal questions",               "description": "Current contract expires in 45 days. Would like to discuss renewal options and pricing.", "priority": "normal"},
    {"subject": "Duplicate records in customer database",   "description": "Merger last month created duplicate entries for about 200 customers. Need cleanup.", "priority": "normal"},
    {"subject": "Mobile app crashing on iOS 18",            "description": "All iOS users reporting crash on launch after latest OS update.", "priority": "urgent"},
    {"subject": "Request for custom report",                "description": "Need a report showing SLA compliance by agent for Q1. Standard reports don't have this.", "priority": "normal"},
]

STATUSES = ["open", "open", "open", "in_progress", "in_progress", "resolved", "closed"]


def random_past_date(days_back_min=1, days_back_max=60):
    delta = random.randint(days_back_min, days_back_max)
    return datetime.now(timezone.utc) - timedelta(days=delta, hours=random.randint(0, 23))


def sla_due(opened_at, priority):
    hours = {"urgent": 4, "high": 24, "normal": 72, "low": 168}
    return opened_at + timedelta(hours=hours[priority])


async def seed():
    conn = await asyncpg.connect(os.getenv("CALLCENTER_DATABASE_URL"))

    print("Clearing existing data...")
    await conn.execute("TRUNCATE inquiries, customers, agents RESTART IDENTITY CASCADE")

    print("Seeding agents...")
    agent_ids = []
    for a in AGENTS:
        row = await conn.fetchrow(
            "INSERT INTO agents (name, email, phone) VALUES ($1, $2, $3) RETURNING id",
            a["name"], a["email"], a["phone"]
        )
        agent_ids.append(str(row["id"]))

    print("Seeding customers...")
    customer_ids = []
    for c in CUSTOMERS:
        row = await conn.fetchrow(
            "INSERT INTO customers (name, email, phone, company) VALUES ($1, $2, $3, $4) RETURNING id",
            c["name"], c["email"], c["phone"], c["company"]
        )
        customer_ids.append(str(row["id"]))

    print("Seeding inquiries...")
    for i in range(40):
        template = random.choice(INQUIRY_TEMPLATES)
        status = random.choice(STATUSES)
        opened_at = random_past_date()
        agent_id = random.choice(agent_ids) if status in ("in_progress", "resolved", "closed") else None
        resolved_at = opened_at + timedelta(hours=random.randint(1, 48)) if status in ("resolved", "closed") else None

        await conn.execute(
            """
            INSERT INTO inquiries
              (customer_id, agent_id, subject, description, status, priority, sla_due_at, opened_at, resolved_at, updated_at)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)
            """,
            random.choice(customer_ids),
            agent_id,
            template["subject"],
            template["description"],
            status,
            template["priority"],
            sla_due(opened_at, template["priority"]),
            opened_at,
            resolved_at,
            opened_at + timedelta(hours=random.randint(0, 12))
        )

    await conn.close()
    print("Done. Seeded 5 agents, 10 customers, 40 inquiries.")


if __name__ == "__main__":
    asyncio.run(seed())
