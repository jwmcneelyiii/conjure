from asyncpg import Pool


# ── Roles ────────────────────────────────────────────────────────────────────

async def create_role(pool: Pool, name: str, description: str = None):
    return await pool.fetchrow(
        """
        INSERT INTO roles (name, description)
        VALUES ($1, $2)
        RETURNING *
        """,
        name, description
    )


async def get_roles(pool: Pool):
    return await pool.fetch("SELECT * FROM roles ORDER BY name")


async def get_role_by_id(pool: Pool, role_id: str):
    return await pool.fetchrow("SELECT * FROM roles WHERE id = $1", role_id)


async def update_role(pool: Pool, role_id: str, name: str, description: str = None):
    return await pool.fetchrow(
        """
        UPDATE roles SET name = $1, description = $2
        WHERE id = $3 AND is_system = false
        RETURNING *
        """,
        name, description, role_id
    )


async def delete_role(pool: Pool, role_id: str):
    return await pool.fetchval(
        "DELETE FROM roles WHERE id = $1 AND is_system = false RETURNING id",
        role_id
    )


# ── User Roles ───────────────────────────────────────────────────────────────

async def get_roles_for_user(pool: Pool, user_id: str):
    return await pool.fetch(
        """
        SELECT r.* FROM roles r
        JOIN user_roles ur ON ur.role_id = r.id
        WHERE ur.user_id = $1
        ORDER BY r.name
        """,
        user_id
    )


async def assign_role(pool: Pool, user_id: str, role_id: str):
    return await pool.fetchrow(
        """
        INSERT INTO user_roles (user_id, role_id)
        VALUES ($1, $2)
        ON CONFLICT DO NOTHING
        RETURNING *
        """,
        user_id, role_id
    )


async def remove_role(pool: Pool, user_id: str, role_id: str):
    return await pool.fetchval(
        "DELETE FROM user_roles WHERE user_id = $1 AND role_id = $2 RETURNING user_id",
        user_id, role_id
    )


# ── Connections ──────────────────────────────────────────────────────────────

async def create_connection(pool: Pool, name: str, conn_type: str, config: str):
    """config is a JSON string."""
    return await pool.fetchrow(
        """
        INSERT INTO connections (name, conn_type, config)
        VALUES ($1, $2, $3::jsonb)
        RETURNING *
        """,
        name, conn_type, config
    )


async def get_connections(pool: Pool):
    return await pool.fetch("SELECT * FROM connections ORDER BY name")


async def get_connection_by_id(pool: Pool, connection_id: str):
    return await pool.fetchrow("SELECT * FROM connections WHERE id = $1", connection_id)


async def update_connection(pool: Pool, connection_id: str, name: str, conn_type: str, config: str):
    return await pool.fetchrow(
        """
        UPDATE connections SET name = $1, conn_type = $2, config = $3::jsonb, updated_at = now()
        WHERE id = $4
        RETURNING *
        """,
        name, conn_type, config, connection_id
    )


async def update_catalog(pool: Pool, connection_id: str, catalog: str):
    """catalog is a JSON string — the full introspected hierarchy with descriptions and permissions."""
    return await pool.fetchrow(
        """
        UPDATE connections SET catalog = $1::jsonb, updated_at = now()
        WHERE id = $2
        RETURNING *
        """,
        catalog, connection_id
    )


async def delete_connection(pool: Pool, connection_id: str):
    return await pool.fetchval(
        "DELETE FROM connections WHERE id = $1 RETURNING id",
        connection_id
    )
