"""
Module schema browser — list modules_* schemas across all tenant databases.
Used as a Conjure script data connection.

Each row represents one module schema found in a tenant database,
with table count and table list for quick reference.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path
from src.db import _get_ssm_parameter

_meta = {
    "description": (
        "Module schema browser and copier. Lists all module_* schemas across every tenant database, "
        "showing table counts and associated pages. Supports copying a module schema (DDL, data, "
        "connection config, and pages) from one tenant to another — used for provisioning modules "
        "to new tenants."
    ),
    "hints": [
        "The 'id' field is a composite of database.schema_name — do not display directly",
        "The 'schema_name' field is the module schema (e.g. module_cj_core, module_crm)",
        "The 'tenant' field shows which tenant ID owns this schema instance",
        "The 'tables' field is a comma-separated list of tables in the schema",
        "The 'pages' field is a JSON array of pages referencing this schema — show as a nested list if needed",
        "The 'page_count' field is a quick indicator of how many pages use this module",
        "Create (copy) requires 'source_tenant', 'target_tenant', and 'schema_name' — it copies the full module",
        "The copy operation also copies associated pages and creates a connection record in the target tenant",
        "There is no update or delete — module schemas are managed by migrations or manual DDL",
    ],
}


def _find_pg_tool(name: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    brew_path = f"/usr/local/opt/libpq/bin/{name}"
    if os.path.exists(brew_path):
        return brew_path
    raise FileNotFoundError(f"Could not find '{name}'. Install postgresql-client or libpq.")


def _run_sql(host: str, port: int, user: str, password: str, database: str, sql: str) -> list[list[str]]:
    env = {**os.environ, "PGPASSWORD": password}
    psql = _find_pg_tool("psql")
    result = subprocess.run(
        [psql, "-h", host, "-p", str(port), "-U", user, "-d", database,
         "-t", "-A", "-F", "\t", "-c", sql],
        capture_output=True, text=True, env=env,
    )
    if result.returncode != 0:
        return []  # skip databases we can't connect to
    rows = []
    for line in result.stdout.strip().split("\n"):
        if line:
            rows.append(line.split("\t"))
    return rows


def _load_tenants() -> dict:
    path = Path(__file__).parent.parent.parent / "tenants.json"
    with open(path) as f:
        return json.load(f)


def list_all() -> list[dict]:
    """List all modules_* schemas across every tenant database."""
    tenants = _load_tenants()

    seen_databases = set()
    results = []

    for tenant_id, config in tenants.items():
        database = config["database"]
        if database in seen_databases:
            continue
        seen_databases.add(database)

        password = _get_ssm_parameter(config["password_ssm"])
        host = config["host"]
        port = config.get("port", 5432)
        user = config["username"]

        # Get module schemas with their table counts and table names
        rows = _run_sql(host, port, user, password, database, """
            SELECT s.schema_name,
                   count(t.table_name)::text,
                   coalesce(string_agg(t.table_name, ', ' ORDER BY t.table_name), '')
            FROM information_schema.schemata s
            LEFT JOIN information_schema.tables t
                ON t.table_schema = s.schema_name AND t.table_type = 'BASE TABLE'
            WHERE s.schema_name LIKE 'module_%'
            GROUP BY s.schema_name
            ORDER BY s.schema_name
        """)

        # Find pages referencing each module schema via connection catalogs
        page_rows = _run_sql(host, port, user, password, database, """
            SELECT s.value->>'name' as schema_name,
                   p.id::text,
                   p.title,
                   p.nav_path
            FROM connections c,
                 jsonb_array_elements(c.catalog->'schemas') s,
                 pages p,
                 jsonb_array_elements_text(p.connection_ids) cid
            WHERE s.value->>'name' LIKE 'module_%'
              AND cid = c.id::text
            ORDER BY s.value->>'name', p.title
        """)

        # Group pages by schema name
        pages_by_schema = {}
        for pr in page_rows:
            if len(pr) >= 4:
                schema_name = pr[0]
                pages_by_schema.setdefault(schema_name, []).append({
                    "page_id": pr[1],
                    "title": pr[2],
                    "nav_path": pr[3],
                })

        if rows:
            for row in rows:
                if len(row) >= 3:
                    schema_name = row[0]
                    page_list = pages_by_schema.get(schema_name, [])
                    results.append({
                        "id": f"{database}.{schema_name}",
                        "schema_name": schema_name,
                        "database": database,
                        "tenant": tenant_id,
                        "table_count": int(row[1]),
                        "tables": row[2],
                        "page_count": len(page_list),
                        "pages": json.dumps(page_list),
                    })
        else:
            results.append({
                "id": f"{database}.(none)",
                "schema_name": "(none)",
                "database": database,
                "tenant": tenant_id,
                "table_count": 0,
                "tables": "",
                "page_count": 0,
                "pages": "",
            })

    return results


def _get_tenant_conn(tenant_id: str) -> dict:
    """Return {host, port, user, password, password_ssm, database} for a tenant."""
    tenants = _load_tenants()
    config = tenants.get(tenant_id)
    if not config:
        raise ValueError(f"Unknown tenant: {tenant_id}")
    return {
        "host": config["host"],
        "port": config.get("port", 5432),
        "user": config["username"],
        "password": _get_ssm_parameter(config["password_ssm"]),
        "password_ssm": config["password_ssm"],
        "database": config["database"],
    }


def _run_sql_strict(host, port, user, password, database, sql):
    """Like _run_sql but raises on failure instead of returning []."""
    env = {**os.environ, "PGPASSWORD": password}
    psql = _find_pg_tool("psql")
    result = subprocess.run(
        [psql, "-h", host, "-p", str(port), "-U", user, "-d", database,
         "-t", "-A", "-F", "\t", "-c", sql],
        capture_output=True, text=True, env=env,
    )
    if result.returncode != 0:
        raise RuntimeError(f"SQL error: {result.stderr.strip()}")
    rows = []
    for line in result.stdout.strip().split("\n"):
        if line:
            rows.append(line.split("\t"))
    return rows


def _run_sql_json(host, port, user, password, database, sql):
    """Run a query and return results as a list of dicts via JSON output.
    Use this when fields may contain tabs/newlines (e.g. page code)."""
    wrapped = f"SELECT json_agg(row_to_json(t)) FROM ({sql}) t"
    env = {**os.environ, "PGPASSWORD": password}
    psql = _find_pg_tool("psql")
    result = subprocess.run(
        [psql, "-h", host, "-p", str(port), "-U", user, "-d", database,
         "-t", "-A", "-c", wrapped],
        capture_output=True, text=True, env=env,
    )
    if result.returncode != 0:
        raise RuntimeError(f"SQL error: {result.stderr.strip()}")
    text = result.stdout.strip()
    if not text:
        return []
    return json.loads(text)


def _run_psql(host, port, user, password, database, input_text):
    """Run raw SQL/dump output through psql."""
    env = {**os.environ, "PGPASSWORD": password}
    psql = _find_pg_tool("psql")
    result = subprocess.run(
        [psql, "-h", host, "-p", str(port), "-U", user, "-d", database],
        input=input_text, capture_output=True, text=True, env=env,
    )
    if result.returncode != 0:
        raise RuntimeError(f"psql error: {result.stderr.strip()}")
    return result.stdout


def create_module_copy(data: dict) -> dict:
    """Copy a module schema (and optionally pages) from one tenant database to another.

    Expected data:
        schema_name: str          — e.g. "module_crm"
        source_tenant: str        — tenant id from tenants.json, e.g. "dev"
        target_tenant: str        — tenant id, e.g. "demo"
        tables_with_data: list    — table names to copy data for (others get DDL only)
        page_ids: list            — specific page UUIDs to copy (empty = no pages)
    """
    schema_name = data.get("schema_name", "").strip()
    source_tenant = data.get("source_tenant", "").strip()
    target_tenant = data.get("target_tenant", "").strip()
    tables_with_data = data.get("tables_with_data", [])
    page_ids = data.get("page_ids", [])

    if not schema_name or not source_tenant or not target_tenant:
        raise ValueError("schema_name, source_tenant, and target_tenant are required")
    if source_tenant == target_tenant:
        raise ValueError("Source and target tenant must be different")

    src = _get_tenant_conn(source_tenant)
    tgt = _get_tenant_conn(target_tenant)
    pg_dump = _find_pg_tool("pg_dump")
    env_src = {**os.environ, "PGPASSWORD": src["password"]}
    log = []

    # ── 1. Dump schema DDL and load into target ──────────────────────────
    result = subprocess.run(
        [pg_dump, "-h", src["host"], "-p", str(src["port"]), "-U", src["user"],
         "--schema-only", "--no-owner", "--no-privileges",
         "-n", schema_name, src["database"]],
        capture_output=True, text=True, env=env_src,
    )
    if result.returncode != 0:
        raise RuntimeError(f"pg_dump DDL failed: {result.stderr.strip()}")
    ddl = result.stdout
    if not ddl.strip():
        raise RuntimeError(f"Schema '{schema_name}' not found in {src['database']}")

    _run_psql(tgt["host"], tgt["port"], tgt["user"], tgt["password"], tgt["database"], ddl)
    log.append(f"Schema DDL copied to {tgt['database']}")

    # ── 2. Copy data for selected tables ─────────────────────────────────
    for table in tables_with_data:
        result = subprocess.run(
            [pg_dump, "-h", src["host"], "-p", str(src["port"]), "-U", src["user"],
             "--data-only", "--no-owner", "--no-privileges",
             "-t", f"{schema_name}.{table}", src["database"]],
            capture_output=True, text=True, env=env_src,
        )
        if result.returncode != 0:
            log.append(f"WARNING: data dump failed for {table}: {result.stderr.strip()}")
            continue
        if result.stdout.strip():
            _run_psql(tgt["host"], tgt["port"], tgt["user"], tgt["password"],
                      tgt["database"], result.stdout)
            log.append(f"Data copied for {schema_name}.{table}")

    # ── 3. Create connection record in target DB ─────────────────────────
    # Config without password — will be updated with SSM path after insert
    placeholder_config = json.dumps({
        "host": tgt["host"],
        "port": str(tgt["port"]),
        "database": tgt["database"],
        "username": tgt["user"],
        "schema": schema_name,
    })

    # Build catalog from information_schema
    table_rows = _run_sql_strict(
        tgt["host"], tgt["port"], tgt["user"], tgt["password"], tgt["database"],
        f"""
        SELECT c.table_name, c.column_name, c.data_type, c.is_nullable, c.column_default
        FROM information_schema.columns c
        JOIN information_schema.tables t
            ON t.table_schema = c.table_schema AND t.table_name = c.table_name
        WHERE t.table_type = 'BASE TABLE' AND c.table_schema = '{schema_name}'
        ORDER BY c.table_name, c.ordinal_position
        """
    )

    tables_dict = {}
    for r in table_rows:
        tname = r[0]
        if tname not in tables_dict:
            tables_dict[tname] = {"name": tname, "description": "", "permissions": {}, "fields": []}
        tables_dict[tname]["fields"].append({
            "name": r[1],
            "data_type": r[2],
            "nullable": r[3] == "YES",
            "default": r[4] if len(r) > 4 else None,
            "description": "",
            "visibility": {},
        })

    catalog = json.dumps({
        "schemas": [{
            "name": schema_name,
            "tables": list(tables_dict.values()),
        }]
    })

    # Insert connection and get its new UUID
    new_conn_rows = _run_sql_strict(
        tgt["host"], tgt["port"], tgt["user"], tgt["password"], tgt["database"],
        f"""
        INSERT INTO connections (name, conn_type, config, catalog)
        VALUES ('{schema_name}', 'postgres', '{placeholder_config}'::jsonb, '{catalog}'::jsonb)
        RETURNING id::text
        """
    )
    new_conn_id = new_conn_rows[0][0]

    # Store password in SSM and update config with SSM path
    from src.db import _connection_ssm_path, _put_ssm_parameter
    ssm_path = _connection_ssm_path(new_conn_id, "password")
    _put_ssm_parameter(ssm_path, tgt["password"])
    final_config = json.dumps({
        "host": tgt["host"],
        "port": str(tgt["port"]),
        "database": tgt["database"],
        "username": tgt["user"],
        "password_ssm": ssm_path,
        "schema": schema_name,
    })
    _run_sql_strict(
        tgt["host"], tgt["port"], tgt["user"], tgt["password"], tgt["database"],
        f"UPDATE connections SET config = '{final_config}'::jsonb WHERE id = '{new_conn_id}'::uuid"
    )
    log.append(f"Connection created: {new_conn_id} (password in SSM)")

    # ── 4. Copy pages ────────────────────────────────────────────────────
    if page_ids:
        # Find source connection IDs for this schema (needed for UUID swap)
        src_conn_rows = _run_sql_strict(
            src["host"], src["port"], src["user"], src["password"], src["database"],
            f"""
            SELECT c.id::text
            FROM connections c, jsonb_array_elements(c.catalog->'schemas') s
            WHERE s.value->>'name' = '{schema_name}'
            """
        )
        src_conn_ids = [r[0] for r in src_conn_rows]

        if src_conn_ids:
            # Fetch only the selected pages
            page_id_list = "','".join(page_ids)
            pages = _run_sql_json(
                src["host"], src["port"], src["user"], src["password"], src["database"],
                f"""
                SELECT p.id::text as page_id, p.title, p.nav_path, p.code,
                       p.shared_annotations, p.group_annotations,
                       p.target_type, p.is_home, p.is_widget,
                       p.purpose, p.public_path, p.description,
                       p.connection_ids::text as connection_ids, p.embeds::text as embeds
                FROM pages p
                WHERE p.id::text IN ('{page_id_list}')
                """
            )

            # Get first user in target DB to own the pages
            user_rows = _run_sql_strict(
                tgt["host"], tgt["port"], tgt["user"], tgt["password"], tgt["database"],
                "SELECT id::text FROM users LIMIT 1"
            )
            if not user_rows:
                log.append("WARNING: No users in target DB, skipping page copy")
            else:
                target_user_id = user_rows[0][0]

                for pg in pages:
                    code = pg["code"]
                    conn_ids_str = pg["connection_ids"]

                    # Swap source connection UUIDs for the new target connection UUID
                    for src_id in src_conn_ids:
                        code = code.replace(src_id, new_conn_id)
                        conn_ids_str = conn_ids_str.replace(src_id, new_conn_id)

                    # Build the JSON payload with swapped values
                    page_payload = {
                        "title": pg["title"],
                        "nav_path": pg["nav_path"],
                        "code": code,
                        "shared_annotations": pg["shared_annotations"],
                        "group_annotations": pg["group_annotations"],
                        "target_type": pg["target_type"],
                        "is_home": pg["is_home"] or False,
                        "is_widget": pg["is_widget"] or False,
                        "purpose": pg["purpose"],
                        "public_path": pg["public_path"] or "",
                        "description": pg["description"] or "",
                        "connection_ids": conn_ids_str,
                        "embeds": pg["embeds"] or "",
                    }
                    payload_json = json.dumps(page_payload)

                    insert_sql = (
                        "INSERT INTO pages (user_id, title, nav_path, code,"
                        " shared_annotations, group_annotations, target_type,"
                        " is_home, is_widget, purpose, public_path, description,"
                        " connection_ids, embeds)"
                        " SELECT"
                        f" '{target_user_id}'::uuid,"
                        " (v->>'title')::text,"
                        " (v->>'nav_path')::text,"
                        " (v->>'code')::text,"
                        " (v->>'shared_annotations')::boolean,"
                        " (v->>'group_annotations')::boolean,"
                        " (v->>'target_type')::varchar,"
                        " (v->>'is_home')::boolean,"
                        " (v->>'is_widget')::boolean,"
                        " (v->>'purpose')::varchar,"
                        " NULLIF(v->>'public_path', '')::text,"
                        " (v->>'description')::text,"
                        " (v->>'connection_ids')::jsonb,"
                        " NULLIF(v->>'embeds', '')::jsonb"
                        f" FROM jsonb_array_elements($json$[{payload_json}]$json$) AS v"
                        " RETURNING id::text"
                    )

                    new_page_rows = _run_sql_strict(
                        tgt["host"], tgt["port"], tgt["user"], tgt["password"], tgt["database"],
                        insert_sql
                    )
                    new_page_id = new_page_rows[0][0]

                    # Create version 1 — also use JSON payload for safe code handling
                    ver_payload = json.dumps({
                        "code": code,
                        "prompt": f"Copied from {source_tenant}",
                        "label": "v1 — copied",
                    })
                    ver_sql = (
                        "INSERT INTO page_versions (page_id, version_num, code, prompt, label)"
                        " SELECT"
                        f" '{new_page_id}'::uuid, 1,"
                        " (v->>'code')::text,"
                        " (v->>'prompt')::text,"
                        " (v->>'label')::text"
                        f" FROM jsonb_array_elements($json$[{ver_payload}]$json$) AS v"
                    )
                    _run_sql_strict(
                        tgt["host"], tgt["port"], tgt["user"], tgt["password"], tgt["database"],
                        ver_sql
                    )
                    log.append(f"Page copied: {pg['title']} -> {new_page_id}")

    return {
        "id": f"{tgt['database']}.{schema_name}",
        "status": "success",
        "schema_name": schema_name,
        "source": src["database"],
        "target": tgt["database"],
        "connection_id": new_conn_id,
        "log": "; ".join(log),
    }
