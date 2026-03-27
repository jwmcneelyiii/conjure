"""
Creates a Conjure user for each call center agent and links them.
Run with: poetry run python seed_users.py
"""

import asyncio
import asyncpg
import os
from dotenv import load_dotenv

load_dotenv()

DEFAULT_PASSWORD = "demo1234"


async def seed_users():
    conjure = await asyncpg.connect(os.getenv("DATABASE_URL"))
    callcenter = await asyncpg.connect(os.getenv("CALLCENTER_DATABASE_URL"))

    agents = await callcenter.fetch("SELECT * FROM agents ORDER BY name")

    print(f"Found {len(agents)} agents. Creating Conjure users...\n")

    for agent in agents:
        # derive username from email (part before @)
        username = agent["email"].split("@")[0]

        # create conjure user
        user = await conjure.fetchrow(
            """
            INSERT INTO users (username, password, email)
            VALUES ($1, $2, $3)
            ON CONFLICT (username) DO UPDATE SET email = EXCLUDED.email
            RETURNING *
            """,
            username, DEFAULT_PASSWORD, agent["email"]
        )

        # link agent back to conjure user
        await callcenter.execute(
            "UPDATE agents SET user_id = $1 WHERE id = $2",
            user["id"], agent["id"]
        )

        print(f"  {agent['name']:25s} -> username: {username}  password: {DEFAULT_PASSWORD}")

    await conjure.close()
    await callcenter.close()
    print("\nDone.")


if __name__ == "__main__":
    asyncio.run(seed_users())
