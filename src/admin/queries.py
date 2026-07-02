from asyncpg import Pool


# ── Roles ────────────────────────────────────────────────────────────────────

async def create_role(pool: Pool, name: str, description: str = None,
                     can_build: bool = False, can_publish_to: str = '[]'):
    return await pool.fetchrow(
        """
        INSERT INTO roles (name, description, can_build, can_publish_to)
        VALUES ($1, $2, $3, $4::jsonb)
        RETURNING *
        """,
        name, description, can_build, can_publish_to
    )


async def get_roles(pool: Pool):
    return await pool.fetch("SELECT * FROM roles ORDER BY name")


async def get_role_by_id(pool: Pool, role_id: str):
    return await pool.fetchrow("SELECT * FROM roles WHERE id = $1", role_id)


async def update_role(pool: Pool, role_id: str, name: str, description: str = None,
                     can_build: bool = False, can_publish_to: str = '[]'):
    # System roles: preserve name. Only force can_build=false for non-Administrator system roles.
    return await pool.fetchrow(
        """
        UPDATE roles SET
          name = CASE WHEN is_system THEN name ELSE $1 END,
          description = $2,
          can_build = CASE WHEN is_system AND name != 'Administrator' THEN false ELSE $3 END,
          can_publish_to = $4::jsonb
        WHERE id = $5
        RETURNING *
        """,
        name, description, can_build, can_publish_to, role_id
    )


async def delete_role(pool: Pool, role_id: str):
    return await pool.fetchval(
        "DELETE FROM roles WHERE id = $1 AND is_system = false RETURNING id",
        role_id
    )


# ── User Roles ───────────────────────────────────────────────────────────────

async def get_users(pool: Pool):
    return await pool.fetch("SELECT id, username, email, created_at FROM users ORDER BY username")


async def create_user(pool: Pool, username: str, password: str, email: str = None):
    return await pool.fetchrow(
        """
        INSERT INTO users (username, password, email)
        VALUES ($1, $2, $3)
        RETURNING id, username, email, created_at
        """,
        username, password, email
    )


async def update_user(pool: Pool, user_id: str, email: str = None, password: str = None):
    if password:
        return await pool.fetchrow(
            "UPDATE users SET email = $1, password = $2 WHERE id = $3 RETURNING id, username, email, created_at",
            email, password, user_id
        )
    return await pool.fetchrow(
        "UPDATE users SET email = $1 WHERE id = $2 RETURNING id, username, email, created_at",
        email, user_id
    )


async def delete_user(pool: Pool, user_id: str):
    # user_roles cascade automatically
    await pool.execute("DELETE FROM page_versions WHERE page_id IN (SELECT id FROM pages WHERE user_id = $1)", user_id)
    await pool.execute("DELETE FROM pages WHERE user_id = $1", user_id)
    return await pool.fetchval("DELETE FROM users WHERE id = $1 RETURNING id", user_id)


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


# ── Branding ────────────────────────────────────────────────────────────────

async def get_branding(pool: Pool):
    return await pool.fetchrow("SELECT * FROM branding ORDER BY created_at LIMIT 1")


async def upsert_branding(pool: Pool, data: dict):
    """Insert or update the single branding row."""
    import json as _json
    palette = data.get("derived_palette")
    if palette is not None and not isinstance(palette, str):
        palette = _json.dumps(palette)

    existing = await get_branding(pool)
    if existing:
        return await pool.fetchrow(
            """
            UPDATE branding SET
              app_name = $1, logo_url = $2, icon_url = $3,
              color_primary = $4, color_secondary = $5, color_neutral = $6, color_mood = $7,
              color_background = $8, color_surface = $9,
              color_text = $10, color_text_secondary = $11,
              font_heading = $12, font_body = $13,
              border_radius = $14, density = $15, shadow_style = $16,
              scraped_from = $17, derived_palette = CASE WHEN $18::text IS NULL THEN NULL ELSE $18::jsonb END,
              default_style_preset = $20,
              updated_at = now()
            WHERE id = $19
            RETURNING *
            """,
            data.get("app_name"), data.get("logo_url"), data.get("icon_url"),
            data.get("color_primary"), data.get("color_secondary"),
            data.get("color_neutral"), data.get("color_mood"),
            data.get("color_background"), data.get("color_surface"),
            data.get("color_text"), data.get("color_text_secondary"),
            data.get("font_heading"), data.get("font_body"),
            data.get("border_radius", "medium"), data.get("density", "normal"),
            data.get("shadow_style", "subtle"),
            data.get("scraped_from"), palette,
            str(existing["id"]),
            data.get("default_style_preset")
        )
    return await pool.fetchrow(
        """
        INSERT INTO branding (
          app_name, logo_url, icon_url,
          color_primary, color_secondary, color_neutral, color_mood,
          color_background, color_surface,
          color_text, color_text_secondary,
          font_heading, font_body,
          border_radius, density, shadow_style,
          scraped_from, derived_palette, default_style_preset
        ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,
                  CASE WHEN $18::text IS NULL THEN NULL ELSE $18::jsonb END, $19)
        RETURNING *
        """,
        data.get("app_name"), data.get("logo_url"), data.get("icon_url"),
        data.get("color_primary"), data.get("color_secondary"),
        data.get("color_neutral"), data.get("color_mood"),
        data.get("color_background"), data.get("color_surface"),
        data.get("color_text"), data.get("color_text_secondary"),
        data.get("font_heading"), data.get("font_body"),
        data.get("border_radius", "medium"), data.get("density", "normal"),
        data.get("shadow_style", "subtle"),
        data.get("scraped_from"), palette,
        data.get("default_style_preset")
    )


async def delete_branding(pool: Pool, branding_id: str):
    return await pool.fetchval(
        "DELETE FROM branding WHERE id = $1 RETURNING id",
        branding_id
    )


# ── Settings ───────────────────────────────────────────────────────────────

async def get_all_settings(pool: Pool):
    rows = await pool.fetch("SELECT key, value FROM settings ORDER BY key")
    return {r["key"]: r["value"] for r in rows}


async def get_setting(pool: Pool, key: str):
    return await pool.fetchval("SELECT value FROM settings WHERE key = $1", key)


async def upsert_setting(pool: Pool, key: str, value: str):
    await pool.execute(
        """
        INSERT INTO settings (key, value, updated_at)
        VALUES ($1, $2, now())
        ON CONFLICT (key) DO UPDATE SET value = $2, updated_at = now()
        """,
        key, value
    )
