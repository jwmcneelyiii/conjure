import asyncpg
from asyncpg import Pool, Connection


async def _unique_nav_path(conn: Connection, user_id: str, nav_path: str, exclude_page_id: str = None) -> str:
    """Ensure nav_path is unique for this user's personal pages. Appends -2, -3, etc. if needed."""
    candidate = nav_path
    suffix = 2
    while True:
        if exclude_page_id:
            existing = await conn.fetchval(
                "SELECT id FROM pages WHERE user_id = $1 AND nav_path = $2 AND role_id IS NULL AND id != $3",
                user_id, candidate, exclude_page_id
            )
        else:
            existing = await conn.fetchval(
                "SELECT id FROM pages WHERE user_id = $1 AND nav_path = $2 AND role_id IS NULL",
                user_id, candidate
            )
        if not existing:
            return candidate
        candidate = f"{nav_path}-{suffix}"
        suffix += 1


async def create_user(pool: Pool, username: str, password: str, email: str = None):
    return await pool.fetchrow(
        """
        INSERT INTO users (username, password, email)
        VALUES ($1, $2, $3)
        RETURNING *
        """,
        username, password, email
    )


async def get_user_by_username(pool: Pool, username: str):
    return await pool.fetchrow(
        "SELECT * FROM users WHERE username = $1",
        username
    )


async def get_user_by_id(pool: Pool, user_id: str):
    return await pool.fetchrow(
        "SELECT * FROM users WHERE id = $1",
        user_id
    )


async def create_draft_page(pool: Pool, user_id: str):
    """Create a blank draft page row for the user. No initial page_versions row —
    the first version is generated on first Build. Used by the + New flow so
    Design Mode and the schema browser have a real page_id to anchor to from
    the moment the user clicks New."""
    async with pool.acquire() as conn:
        async with conn.transaction():
            nav_path = await _unique_nav_path(conn, user_id, "untitled")
            page = await conn.fetchrow(
                """
                INSERT INTO pages (user_id, title, nav_path, code, target_type)
                VALUES ($1, 'Untitled', $2, NULL, 'self')
                RETURNING *
                """,
                user_id, nav_path,
            )
            return page


async def create_page(pool: Pool, user_id: str, title: str, nav_path: str, code: str,
                      target_type: str = "self", target_role_id: str = None,
                      prompt: str = None, version_label: str = None, notes: str = None,
                      design_image: str = None, system_prompt: str = None,
                      build_time_ms: int = None):
    async with pool.acquire() as conn:
        async with conn.transaction():
            nav_path = await _unique_nav_path(conn, user_id, nav_path)
            page = await conn.fetchrow(
                """
                INSERT INTO pages (user_id, title, nav_path, code, target_type, target_role_id)
                VALUES ($1, $2, $3, $4, $5, $6)
                RETURNING *
                """,
                user_id, title, nav_path, code, target_type, target_role_id
            )
            # Snapshot the wireframe alongside the code (per project_wireframe_
            # is_product). Brand-new pages typically have NULL wireframe at
            # this moment — that's fine, the version row records that state
            # accurately.
            await conn.execute(
                """
                INSERT INTO page_versions (page_id, version_num, code, prompt, label, notes, design_image, system_prompt, build_time_ms, wireframe_doc, created_by)
                VALUES ($1, 1, $2, $3, $4, $5, $6, $7, $8,
                        (SELECT wireframe_doc FROM pages WHERE id = $1), $9)
                """,
                page["id"], code, prompt, version_label or "Initial version", notes, design_image, system_prompt, build_time_ms, user_id
            )
            return page


async def clone_page(pool: Pool, page_id: str, user_id: str):
    async with pool.acquire() as conn:
        async with conn.transaction():
            source = await conn.fetchrow("SELECT * FROM pages WHERE id = $1", page_id)
            if not source:
                return None
            nav_path = await _unique_nav_path(conn, user_id, source["nav_path"] + "-copy")
            title = source["title"] + " (Copy)"
            # Carry the source's wireframe to the clone — both as the working
            # draft (pages.wireframe_doc) and as the initial version snapshot
            # (page_versions.wireframe_doc). Without this, a clone starts with
            # an empty design canvas even though the code came from a real
            # wireframe-built page.
            src_wf = source["wireframe_doc"]
            page = await conn.fetchrow(
                """
                INSERT INTO pages (user_id, title, nav_path, code, target_type, target_role_id, available_media, wireframe_doc)
                VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb, $8)
                RETURNING *
                """,
                user_id, title, nav_path, source["code"],
                source["target_type"], source["target_role_id"],
                source["available_media"] if source["available_media"] is not None else '[]',
                src_wf,
            )
            await conn.execute(
                """
                INSERT INTO page_versions (page_id, version_num, code, label, wireframe_doc, created_by)
                VALUES ($1, 1, $2, 'Cloned from ' || $3, $4, $5)
                """,
                page["id"], source["code"], source["title"], src_wf, user_id,
            )
            return page


async def get_pages_for_user(pool: Pool, user_id: str, role_ids: list[str] = None):
    """Get personal pages + published pages for the user's roles, deduplicated.
    Author sees their personal draft (for editing). Consumers see published pages.
    Published pages only appear if the user has no personal page at the same nav_path.
    """
    if role_ids:
        return await pool.fetch(
            """
            -- All personal pages (exclude published copies)
            SELECT * FROM pages WHERE user_id = $1 AND role_id IS NULL
            UNION ALL
            -- Published pages for user's roles, only where this user has no draft at that nav_path.
            -- IS DISTINCT FROM (not !=) so app-installed pages with user_id IS NULL
            -- aren't silently filtered out by three-valued logic.
            SELECT p.* FROM pages p
            WHERE p.role_id = ANY($2) AND p.user_id IS DISTINCT FROM $1
              AND NOT EXISTS (
                SELECT 1 FROM pages p2 WHERE p2.user_id = $1 AND p2.nav_path = p.nav_path
              )
            ORDER BY nav_path
            """,
            user_id, role_ids
        )
    return await pool.fetch(
        "SELECT * FROM pages WHERE user_id = $1 ORDER BY nav_path",
        user_id
    )


async def publish_page(pool: Pool, page_id: str, role_id: str, group_annotations: bool = False):
    """Publish a page to a role. Creates a copy with role_id set.
    Uses published_version_id to serve a pinned version's code (or latest if NULL).
    """
    source = await pool.fetchrow("SELECT * FROM pages WHERE id = $1", page_id)
    if not source:
        return None
    # Determine which code to publish: pinned version or latest
    pub_vid = source["published_version_id"]
    if pub_vid:
        ver = await pool.fetchrow("SELECT code FROM page_versions WHERE id = $1", pub_vid)
        pub_code = ver["code"] if ver else source["code"]
    else:
        pub_code = source["code"]
    # Check if already published to this role from this source page
    existing = await pool.fetchrow(
        "SELECT id FROM pages WHERE role_id = $1 AND source_page_id = $2",
        role_id, page_id
    )
    # Sync group_annotations flag to source + all published copies
    await pool.execute(
        "UPDATE pages SET group_annotations = $1 WHERE id = $2 OR source_page_id = $2",
        group_annotations, page_id
    )

    if existing:
        return await pool.fetchrow(
            """
            UPDATE pages SET code = $1, title = $2, group_annotations = $3, nav_path = $4, updated_at = now()
            WHERE id = $5
            RETURNING *
            """,
            pub_code, source["title"], group_annotations, source["nav_path"], existing["id"]
        )
    else:
        return await pool.fetchrow(
            """
            INSERT INTO pages (user_id, title, nav_path, code, role_id, group_annotations, source_page_id)
            VALUES ($1, $2, $3, $4, $5, $6, $7)
            RETURNING *
            """,
            source["user_id"], source["title"], source["nav_path"], pub_code, role_id, group_annotations, page_id
        )


async def unpublish_page(pool: Pool, page_id: str):
    """Unpublish a page by deleting published copies that reference this source page."""
    source = await pool.fetchrow("SELECT * FROM pages WHERE id = $1", page_id)
    if not source:
        return None
    await pool.execute(
        "DELETE FROM pages WHERE source_page_id = $1",
        page_id
    )
    return source


async def get_page_by_id(pool: Pool, page_id: str):
    return await pool.fetchrow(
        "SELECT * FROM pages WHERE id = $1",
        page_id
    )


async def _auto_version_meta(conn, page_id: str, new_wf: dict, origin: str):
    """(label, notes) from the deterministic wireframe diff against the last
    version that snapshotted a wireframe (text/code builds leave it NULL, so
    walk back to the latest non-null one — same rule restore uses)."""
    import json as _json
    from . import wireframe_diff
    prev_raw = await conn.fetchval(
        """
        SELECT wireframe_doc FROM page_versions
        WHERE page_id = $1 AND wireframe_doc IS NOT NULL
        ORDER BY version_num DESC LIMIT 1
        """,
        page_id,
    )
    prev = _json.loads(prev_raw) if isinstance(prev_raw, str) else prev_raw
    return wireframe_diff.version_meta(prev, new_wf, origin=origin)


async def update_page_code(pool: Pool, page_id: str, code: str, prompt: str = None,
                           label: str = None, notes: str = None, system_prompt: str = None,
                           build_time_ms: int = None, user_id: str = None,
                           wireframe_doc: dict | None = None):
    # A page_versions row stores what was *freshly* saved at this version:
    # design-mode build (wireframe_doc passed) populates both code and wireframe;
    # text/code-mode build (wireframe_doc omitted) populates code and leaves
    # wireframe_doc NULL, and does NOT touch pages.wireframe_doc — the live
    # canvas carries forward. Restore walks back per field to assemble the
    # effective state at any version.
    import json as _json
    wf_payload = _json.dumps(wireframe_doc) if wireframe_doc is not None else None
    async with pool.acquire() as conn:
        async with conn.transaction():
            next_version = await conn.fetchval(
                "SELECT COALESCE(MAX(version_num), 0) + 1 FROM page_versions WHERE page_id = $1",
                page_id
            )
            # Deterministic changelog: when the caller supplies no label/notes
            # for a design-mode build, derive them from the wireframe diff
            # against the previous version. Caller-supplied values (explicit
            # user labels, AI-path notes) always win.
            if wireframe_doc is not None and (label is None or notes is None):
                auto_label, auto_notes = await _auto_version_meta(
                    conn, page_id, wireframe_doc, origin='Design canvas build')
                label = label if label is not None else auto_label
                notes = notes if notes is not None else auto_notes
            await conn.execute(
                """
                INSERT INTO page_versions (page_id, version_num, code, prompt, label, notes, system_prompt, build_time_ms, wireframe_doc, created_by)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9::jsonb, $10)
                """,
                page_id, next_version, code, prompt, label, notes, system_prompt, build_time_ms,
                wf_payload, user_id,
            )
            if wireframe_doc is not None:
                # Build emitted from a wireframe → design page. COALESCE pins
                # the mode on first commit and is a no-op once set, so a
                # pre-redesign page that already has a mode keeps it.
                return await conn.fetchrow(
                    """
                    UPDATE pages SET code = $1, wireframe_doc = $2::jsonb,
                                     mode = COALESCE(mode, 'design'),
                                     updated_at = now()
                    WHERE id = $3
                    RETURNING *
                    """,
                    code, wf_payload, page_id,
                )
            # Plain code build → vibe-code page. Same COALESCE rule.
            return await conn.fetchrow(
                """
                UPDATE pages SET code = $1,
                                 mode = COALESCE(mode, 'code'),
                                 updated_at = now()
                WHERE id = $2
                RETURNING *
                """,
                code, page_id,
            )


async def save_design(pool: Pool, page_id: str, wireframe_doc: dict,
                      label: str = None, user_id: str = None):
    """User-gesture canvas save (Save / Save & Exit). Inserts a version row
    with code=NULL and the new wireframe, and updates pages.wireframe_doc so
    the live draft reflects what was saved."""
    import json as _json
    wf_payload = _json.dumps(wireframe_doc) if wireframe_doc is not None else None
    async with pool.acquire() as conn:
        async with conn.transaction():
            next_version = await conn.fetchval(
                "SELECT COALESCE(MAX(version_num), 0) + 1 FROM page_versions WHERE page_id = $1",
                page_id
            )
            # Deterministic changelog when the user didn't type a label —
            # same diff machinery as design-mode builds.
            notes = None
            if wireframe_doc is not None and label is None:
                label, notes = await _auto_version_meta(
                    conn, page_id, wireframe_doc, origin='Canvas save')
            await conn.execute(
                """
                INSERT INTO page_versions (page_id, version_num, code, label, notes, wireframe_doc, created_by)
                VALUES ($1, $2, NULL, $3, $4, $5::jsonb, $6)
                """,
                page_id, next_version, label, notes, wf_payload, user_id,
            )
            return await conn.fetchrow(
                """
                UPDATE pages SET wireframe_doc = $1::jsonb,
                                 mode = COALESCE(mode, 'design'),
                                 updated_at = now()
                WHERE id = $2
                RETURNING *
                """,
                wf_payload, page_id,
            )


async def rename_version(pool: Pool, page_id: str, version_id: str, label: str):
    """Update the human-facing label on a specific version row. Returns None
    if the version doesn't belong to this page."""
    return await pool.fetchrow(
        """
        UPDATE page_versions SET label = $1
        WHERE id = $2 AND page_id = $3
        RETURNING *
        """,
        label, version_id, page_id,
    )


async def set_landing_page(pool: Pool, user_id: str, page_id: str):
    return await pool.fetchrow(
        "UPDATE users SET landing_page_id = $1 WHERE id = $2 RETURNING *",
        page_id, user_id
    )


async def update_page_meta(pool: Pool, page_id: str, title: str, nav_path: str):
    return await pool.fetchrow(
        """
        UPDATE pages SET title = $1, nav_path = $2, updated_at = now()
        WHERE id = $3
        RETURNING *
        """,
        title, nav_path, page_id
    )


async def delete_page(pool: Pool, page_id: str):
    # Always deletes the exact row by UUID. If that row is a personal draft
    # (role_id IS NULL), also delete any published copies (source_page_id = this page)
    # so "delete" really means "gone for everyone the owner shared it with."
    row = await pool.fetchrow(
        "SELECT user_id, nav_path, role_id FROM pages WHERE id = $1", page_id
    )
    if not row:
        return
    ids = [page_id]
    if row["role_id"] is None:
        published = await pool.fetch(
            "SELECT id FROM pages WHERE source_page_id = $1",
            page_id
        )
        ids.extend(r["id"] for r in published)
    await pool.execute("UPDATE pages SET published_version_id = NULL WHERE id = ANY($1)", ids)
    await pool.execute("DELETE FROM page_versions WHERE page_id = ANY($1)", ids)
    await pool.execute("DELETE FROM pages WHERE id = ANY($1)", ids)


async def get_page_versions(pool: Pool, page_id: str):
    """Return all versions of a page, newest first.

    Includes `build_tokens` per version: the sum of tokens recorded for
    this page in the time window between the prior version's created_at
    (exclusive) and this version's created_at (inclusive). The very first
    version's window has no lower bound, so it captures every page-scoped
    token spent before the first save.

    If migration 025 hasn't run (no page_id column on token_usage) the
    query falls back to the plain version list with build_tokens omitted.
    """
    try:
        return await pool.fetch(
            """
            WITH bounded AS (
                SELECT pv.*,
                       LAG(pv.created_at) OVER (PARTITION BY pv.page_id ORDER BY pv.version_num) AS _prev_at
                FROM page_versions pv
                WHERE pv.page_id = $1
            )
            SELECT b.*,
                   COALESCE((
                       SELECT SUM(t.input_tokens + t.output_tokens
                                + t.cache_read_tokens + t.cache_write_tokens)
                       FROM token_usage t
                       WHERE t.page_id    = b.page_id
                         AND t.created_at <= b.created_at
                         AND (b._prev_at IS NULL OR t.created_at > b._prev_at)
                   ), 0) AS build_tokens
            FROM bounded b
            ORDER BY b.version_num DESC
            """,
            page_id,
        )
    except (asyncpg.exceptions.UndefinedColumnError,
            asyncpg.exceptions.UndefinedTableError):
        return await pool.fetch(
            "SELECT * FROM page_versions WHERE page_id = $1 ORDER BY version_num DESC",
            page_id,
        )


async def restore_version(pool: Pool, page_id: str, version_id: str, user_id: str = None):
    """Restore a page to a previous version. Walks back per field: the
    effective code is the latest non-NULL `code` from the target row or any
    earlier row; the effective wireframe is the latest non-NULL
    `wireframe_doc` from the target row or any earlier row. This always
    yields a coherent (code, wireframe) state, even when the target row
    only owns one of the two fields (a Save Design row or a text-mode
    build row). Inserts a restore-marker row with both effective values
    populated and updates pages to match."""
    async with pool.acquire() as conn:
        async with conn.transaction():
            target = await conn.fetchrow(
                "SELECT version_num, label FROM page_versions WHERE id = $1 AND page_id = $2",
                version_id, page_id
            )
            if not target:
                return None
            target_vnum = target["version_num"]
            eff_code = await conn.fetchval(
                """
                SELECT code FROM page_versions
                WHERE page_id = $1 AND version_num <= $2 AND code IS NOT NULL
                ORDER BY version_num DESC LIMIT 1
                """,
                page_id, target_vnum,
            )
            eff_wireframe = await conn.fetchval(
                """
                SELECT wireframe_doc FROM page_versions
                WHERE page_id = $1 AND version_num <= $2 AND wireframe_doc IS NOT NULL
                ORDER BY version_num DESC LIMIT 1
                """,
                page_id, target_vnum,
            )
            next_version = await conn.fetchval(
                "SELECT COALESCE(MAX(version_num), 0) + 1 FROM page_versions WHERE page_id = $1",
                page_id
            )
            restore_label = f"Restore — {target['label'] or f'version {target_vnum}'}"
            await conn.execute(
                """
                INSERT INTO page_versions (page_id, version_num, code, label, wireframe_doc, created_by)
                VALUES ($1, $2, $3, $4, $5, $6)
                """,
                page_id, next_version, eff_code, restore_label, eff_wireframe, user_id,
            )
            return await conn.fetchrow(
                """
                UPDATE pages SET code = $1, wireframe_doc = $2, updated_at = now()
                WHERE id = $3
                RETURNING *
                """,
                eff_code, eff_wireframe, page_id,
            )


async def set_published_version(pool: Pool, page_id: str, version_id: str = None):
    """Pin a specific version as the published version, or NULL to publish latest.
    Also pushes the pinned version's code to any published copies.
    """
    if version_id:
        # Verify version belongs to this page
        ver = await pool.fetchrow(
            "SELECT id, code FROM page_versions WHERE id = $1 AND page_id = $2",
            version_id, page_id
        )
        if not ver:
            return None
    page = await pool.fetchrow(
        """
        UPDATE pages SET published_version_id = $1, updated_at = now()
        WHERE id = $2
        RETURNING *
        """,
        version_id, page_id
    )
    if page:
        # Push to published copies
        pub_code = ver["code"] if version_id and ver else page["code"]
        await pool.execute(
            """
            UPDATE pages SET code = $1, title = $2, nav_path = $3, updated_at = now()
            WHERE source_page_id = $4
            """,
            pub_code, page["title"], page["nav_path"], page_id
        )
    return page


async def create_page_error(pool: Pool, page_id: str, user_id: str,
                            error_type: str, message: str, detail: dict):
    import json
    return await pool.fetchrow(
        """
        INSERT INTO page_errors (page_id, user_id, error_type, message, detail)
        VALUES ($1, $2, $3, $4, $5::jsonb)
        RETURNING *
        """,
        page_id, user_id, error_type, message, json.dumps(detail)
    )
