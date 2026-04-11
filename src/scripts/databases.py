"""
Database management script — list and clone Postgres databases on RDS.
Used as a Conjure script data connection in the EnvisionData admin instance.

No delete support — dropping databases is a manual operation only.
"""

import shutil
import subprocess
from src.db import _get_ssm_parameter, load_tenants, _tenants_by_id

_meta = {
    "description": (
        "Database management for the Conjure multi-tenant platform. Lists all conjure_* "
        "databases on the RDS instance with their sizes. Supports cloning a database from "
        "a template — this is how new tenant databases are provisioned. Cloning copies all "
        "schemas, tables, data, pages, and connections from the template. After cloning, "
        "connection configs are automatically updated to point at the new database. "
        "Delete is intentionally not supported — dropping databases is a manual-only operation. "
        "Build this as a table with a clone/create form."
    ),
    "hints": [
        "The clone form needs two fields: 'name' (new database name) and 'template' (source database to copy from)",
        "If the name doesn't start with 'conjure_' it will be prefixed automatically",
        "The 'template' field should be a dropdown populated from the existing database list",
        "The 'size' and 'size_bytes' fields are read-only — display but don't allow editing",
        "There is no update or delete operation — only list and create (clone)",
        "After a successful clone, show a message reminding the admin to: 1) Create an SSM parameter for the new database password, 2) Add a tenant entry in the tenant management screen",
    ],
}

# Default RDS connection info — reads from the first tenant entry
_DB_HOST = "conjure.db.internal"
_DB_PORT = 5432
_DB_USER = "postgres"
_DB_PASSWORD_SSM = "/conjure/db/_admin/postgres_password"


def _get_connection_info() -> dict:
    """Get RDS admin connection info.

    Always uses the postgres superuser — tenant app roles (conjure_app) lack
    CREATEDB. Host/port are taken from the first tenant so we hit the same RDS
    instance; credentials come from the dedicated admin SSM parameter.
    """
    if not _tenants_by_id:
        load_tenants()
    host = _DB_HOST
    port = _DB_PORT
    for config in _tenants_by_id.values():
        host = config.get("host", _DB_HOST)
        port = config.get("port", _DB_PORT)
        break
    return {
        "host": host,
        "port": port,
        "user": _DB_USER,
        "password": _get_ssm_parameter(_DB_PASSWORD_SSM),
    }


def _subprocess_env(password: str) -> dict:
    import os
    return {**os.environ, "PGPASSWORD": password, "PGSSLMODE": "require"}


def _find_pg_tool(name: str) -> str:
    """Find a Postgres CLI tool, checking common install locations."""
    found = shutil.which(name)
    if found:
        return found
    # Homebrew libpq on macOS
    brew_path = f"/usr/local/opt/libpq/bin/{name}"
    import os
    if os.path.exists(brew_path):
        return brew_path
    raise FileNotFoundError(f"Could not find '{name}'. Install postgresql-client or libpq.")


def _run_sql(sql: str) -> list[dict]:
    """Run a SQL query via psql and return rows as dicts."""
    conn = _get_connection_info()
    env = _subprocess_env(conn["password"])
    psql = _find_pg_tool("psql")
    result = subprocess.run(
        [
            psql,
            "-h", conn["host"],
            "-p", str(conn["port"]),
            "-U", conn["user"],
            "-d", "postgres",
            "-t", "-A", "-F", "\t",
            "-c", sql,
        ],
        capture_output=True, text=True, env=env,
    )
    if result.returncode != 0:
        raise RuntimeError(f"psql error: {result.stderr.strip()}")
    rows = []
    for line in result.stdout.strip().split("\n"):
        if line:
            rows.append(line.split("\t"))
    return rows


def list_all():
    """List all conjure_* databases on the RDS instance."""
    raw = _run_sql(
        "SELECT d.datname, "
        "pg_catalog.pg_size_pretty(pg_catalog.pg_database_size(d.datname)) as size, "
        "pg_catalog.pg_database_size(d.datname) as size_bytes "
        "FROM pg_catalog.pg_database d "
        "WHERE d.datname LIKE 'conjure_%' "
        "ORDER BY d.datname"
    )
    rows = []
    for cols in raw:
        if len(cols) >= 3:
            rows.append({
                "id": cols[0],
                "name": cols[0],
                "size": cols[1],
                "size_bytes": int(cols[2]),
            })
    return rows


def create_database(data: dict):
    """Clone a new database from a template database using pg_dump | psql.

    After cloning, updates all postgres connection configs so the database
    field points at the new database instead of the template. System connections
    get stripped to minimal config. Regular connections keep the template's
    password_ssm path (same RDS host, same credentials).

    Required fields: name, template
    """
    name = data.get("name", "").strip().lower()
    template = data.get("template", "").strip()

    if not name:
        raise ValueError("Database name is required")
    if not template:
        raise ValueError("Template database is required")
    if not name.startswith("conjure_"):
        name = f"conjure_{name}"

    # Verify template exists
    existing = [r["id"] for r in list_all()]
    if template not in existing:
        raise ValueError(f"Template database '{template}' not found")
    if name in existing:
        raise ValueError(f"Database '{name}' already exists")

    conn = _get_connection_info()
    env = _subprocess_env(conn["password"])
    host_args = ["-h", conn["host"], "-p", str(conn["port"]), "-U", conn["user"]]

    createdb = _find_pg_tool("createdb")
    pg_dump = _find_pg_tool("pg_dump")
    psql = _find_pg_tool("psql")

    # Create the empty database
    result = subprocess.run(
        [createdb] + host_args + [name],
        capture_output=True, text=True, env=env,
    )
    if result.returncode != 0:
        raise RuntimeError(f"createdb failed: {result.stderr.strip()}")

    # Clone: pg_dump template | psql new_db
    dump = subprocess.Popen(
        [pg_dump] + host_args + [template],
        stdout=subprocess.PIPE, env=env,
    )
    restore = subprocess.run(
        [psql] + host_args + [name],
        stdin=dump.stdout, capture_output=True, text=True, env=env,
    )
    dump.wait()

    if restore.returncode != 0:
        raise RuntimeError(f"Restore failed: {restore.stderr.strip()}")

    # ── Fix connection configs in the cloned DB ─────────────────────────
    _fix_cloned_connections(conn, host_args, env, name, template)

    return {"id": name, "name": name, "template": template, "size": "new"}


def _fix_cloned_connections(conn, host_args, env, new_db, template_db):
    """Update all postgres connection configs in the cloned DB.

    - System connections (Uploads): replace config with minimal {"schema": "..."}
      since they use the tenant pool at runtime — no credentials needed.
    - Regular connections: update database name, keep existing password_ssm
      (same RDS host, same credentials). Migrate any plain-text passwords to SSM.
    """
    import json
    psql = _find_pg_tool("psql")

    # Get all postgres connections from the new database
    result = subprocess.run(
        [psql] + host_args + ["-d", new_db, "-t", "-A", "-F", "\t", "-c",
         "SELECT id::text, is_system, config::text FROM connections WHERE conn_type = 'postgres'"],
        capture_output=True, text=True, env=env,
    )
    if result.returncode != 0:
        return

    for line in result.stdout.strip().split("\n"):
        if not line:
            continue
        parts = line.split("\t", 2)
        if len(parts) < 3:
            continue
        conn_id, is_system, config_str = parts

        if is_system == "t":
            # System connection — strip credentials, use minimal config
            config = json.loads(config_str)
            new_config = {"schema": config.get("schema", "uploads")}
        else:
            config = json.loads(config_str)

            # Update database name
            if config.get("database") == template_db:
                config["database"] = new_db

            # Migrate any lingering plain-text password to SSM
            if "password" in config and "password_ssm" not in config:
                from src.db import _connection_ssm_path, _put_ssm_parameter
                ssm_path = _connection_ssm_path(conn_id, "password")
                _put_ssm_parameter(ssm_path, config.pop("password"))
                config["password_ssm"] = ssm_path

            new_config = config

        safe_config = json.dumps(new_config).replace("'", "''")
        subprocess.run(
            [psql] + host_args + ["-d", new_db, "-c",
             f"UPDATE connections SET config = '{safe_config}'::jsonb WHERE id = '{conn_id}'::uuid"],
            capture_output=True, text=True, env=env,
        )
