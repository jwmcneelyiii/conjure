"""
Run database migrations.
Usage: poetry run python migrate.py
"""
import asyncio
import asyncpg
import os
from dotenv import load_dotenv

load_dotenv()

MIGRATIONS = [
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS landing_page_id uuid;",
]

async def migrate():
    conn = await asyncpg.connect(os.getenv("DATABASE_URL"))
    for sql in MIGRATIONS:
        print(f"Running: {sql}")
        await conn.execute(sql)
        print("  OK")
    await conn.close()
    print("Done.")

if __name__ == "__main__":
    asyncio.run(migrate())
