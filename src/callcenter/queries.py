from asyncpg import Pool


async def create_agent(pool: Pool, name: str, email: str, phone: str = None, user_id: str = None):
    return await pool.fetchrow(
        """
        INSERT INTO agents (name, email, phone, user_id)
        VALUES ($1, $2, $3, $4)
        RETURNING *
        """,
        name, email, phone, user_id
    )


async def get_agents(pool: Pool):
    return await pool.fetch("SELECT * FROM agents WHERE active = true ORDER BY name")


async def get_agent_by_id(pool: Pool, agent_id: str):
    return await pool.fetchrow("SELECT * FROM agents WHERE id = $1", agent_id)


async def create_customer(pool: Pool, name: str, email: str = None, phone: str = None, company: str = None):
    return await pool.fetchrow(
        """
        INSERT INTO customers (name, email, phone, company)
        VALUES ($1, $2, $3, $4)
        RETURNING *
        """,
        name, email, phone, company
    )


async def get_customers(pool: Pool):
    return await pool.fetch("SELECT * FROM customers ORDER BY name")


async def create_inquiry(pool: Pool, customer_id: str, subject: str, description: str = None,
                         agent_id: str = None, priority: str = "normal", sla_due_at=None):
    return await pool.fetchrow(
        """
        INSERT INTO inquiries (customer_id, subject, description, agent_id, priority, sla_due_at)
        VALUES ($1, $2, $3, $4, $5, $6)
        RETURNING *
        """,
        customer_id, subject, description, agent_id, priority, sla_due_at
    )


async def get_inquiries(pool: Pool, status: str = None, agent_id: str = None):
    conditions = []
    params = []
    if status:
        params.append(status)
        conditions.append(f"status = ${len(params)}")
    if agent_id:
        params.append(agent_id)
        conditions.append(f"agent_id = ${len(params)}")

    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    return await pool.fetch(
        f"SELECT * FROM inquiries {where} ORDER BY opened_at DESC",
        *params
    )


async def update_inquiry_status(pool: Pool, inquiry_id: str, status: str, agent_id: str = None):
    resolved_at = "now()" if status == "resolved" else "NULL"
    return await pool.fetchrow(
        f"""
        UPDATE inquiries
        SET status = $1,
            agent_id = COALESCE($2, agent_id),
            resolved_at = CASE WHEN $1 = 'resolved' THEN now() ELSE NULL END,
            updated_at = now()
        WHERE id = $3
        RETURNING *
        """,
        status, agent_id, inquiry_id
    )
