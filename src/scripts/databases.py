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
        "databases on the RDS instance with their sizes. Supports two ways to create a new "
        "tenant database: 1) Fresh — leave 'template' empty and a brand new database is created "
        "with all platform migrations applied (schema, seed data, grants, default branding, "
        "and a JWT secret). Ready to use immediately. 2) Clone — provide a 'template' database "
        "name to copy all schemas, tables, data, pages, and connections from an existing tenant. "
        "Connection configs are automatically updated to point at the new database. "
        "Delete is intentionally not supported — dropping databases is a manual-only operation. "
        "Build this as a table with a create form."
    ),
    "hints": [
        "The create form needs two fields: 'name' (new database name, required) and 'template' (optional — source database to clone from, leave empty for a fresh database)",
        "If the name doesn't start with 'conjure_' it will be prefixed automatically",
        "The 'template' field should be a dropdown populated from the existing database list, with an empty/blank option at the top for creating a fresh database",
        "The 'size' and 'size_bytes' fields are read-only — display but don't allow editing",
        "There is no update or delete operation — only list and create",
        "After a successful create, show a message reminding the admin to add a tenant entry in the tenant management screen to map a hostname to the new database",
    ],
}

# Default RDS connection info — reads from the first tenant entry
_DB_HOST = "conjure.db.internal"
_DB_PORT = 5432
_DB_USER = "conjure_admin"
_DB_PASSWORD_SSM = "/conjure/db/admin/password"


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
    """Create a new tenant database — either fresh from migrations or cloned from a template.

    If 'template' is provided, clones the template database (pg_dump | psql) and
    fixes connection configs. If 'template' is empty/omitted, creates a fresh
    database and runs the platform migrations to seed it.

    Required fields: name
    Optional fields: template
    """
    name = data.get("name", "").strip().lower()
    template = data.get("template", "").strip()

    if not name:
        raise ValueError("Database name is required")
    if not name.startswith("conjure_"):
        name = f"conjure_{name}"

    existing = [r["id"] for r in list_all()]
    if name in existing:
        raise ValueError(f"Database '{name}' already exists")

    conn = _get_connection_info()
    env = _subprocess_env(conn["password"])
    host_args = ["-h", conn["host"], "-p", str(conn["port"]), "-U", conn["user"]]

    createdb = _find_pg_tool("createdb")
    psql = _find_pg_tool("psql")

    # Create the empty database
    result = subprocess.run(
        [createdb] + host_args + [name],
        capture_output=True, text=True, env=env,
    )
    if result.returncode != 0:
        raise RuntimeError(f"createdb failed: {result.stderr.strip()}")

    if template:
        # ── Clone from template ────────────────────────────────────────
        if template not in existing:
            raise ValueError(f"Template database '{template}' not found")

        pg_dump = _find_pg_tool("pg_dump")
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

        _grant_app_role(host_args, env, name, "conjure_app")
        _fix_cloned_connections(conn, host_args, env, name, template)
        _reset_tenant_settings(host_args, env, name)
    else:
        # ── Fresh database from platform migrations ────────────────────
        _run_platform_migrations(host_args, env, name, psql)
        _reset_tenant_settings(host_args, env, name)

    return {"id": name, "name": name, "template": template or "(fresh)", "size": "new"}


def _run_platform_migrations(host_args, env, new_db: str, psql: str):
    """Run all platform migration SQL files against a fresh database."""
    from pathlib import Path
    migrations_dir = Path(__file__).resolve().parent.parent.parent / "migrations" / "platform"
    sql_files = sorted(migrations_dir.glob("*.sql"))
    if not sql_files:
        raise RuntimeError(f"No migration files found in {migrations_dir}")

    for sql_file in sql_files:
        result = subprocess.run(
            [psql] + host_args + ["-d", new_db, "-f", str(sql_file),
             "--set", "ON_ERROR_STOP=1"],
            capture_output=True, text=True, env=env,
        )
        if result.returncode != 0:
            raise RuntimeError(f"Migration {sql_file.name} failed: {result.stderr.strip()}")


def _grant_app_role(host_args, env, new_db: str, app_role: str):
    """Grant the tenant app role broad CRUD privileges on every schema in the cloned DB.

    Runs as postgres. After this, the app role can connect and the role/priv grid
    in admin governs what tenant users can actually do.
    """
    psql = _find_pg_tool("psql")

    # GRANT CONNECT must run against the 'postgres' maintenance DB
    subprocess.run(
        [psql] + host_args + ["-d", "postgres", "-v", "ON_ERROR_STOP=1", "-c",
         f'GRANT CONNECT ON DATABASE "{new_db}" TO {app_role}'],
        capture_output=True, text=True, env=env, check=True,
    )

    grant_sql = f"""
    DO $$
    DECLARE s text;
    BEGIN
        FOR s IN
            SELECT nspname FROM pg_namespace
            WHERE nspname NOT IN ('pg_catalog','information_schema','pg_toast')
              AND nspname NOT LIKE 'pg_temp_%'
              AND nspname NOT LIKE 'pg_toast_temp_%'
        LOOP
            EXECUTE format('GRANT USAGE ON SCHEMA %I TO {app_role}', s);
            EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA %I TO {app_role}', s);
            EXECUTE format('GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA %I TO {app_role}', s);
            EXECUTE format('GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA %I TO {app_role}', s);
            EXECUTE format('ALTER DEFAULT PRIVILEGES IN SCHEMA %I GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {app_role}', s);
            EXECUTE format('ALTER DEFAULT PRIVILEGES IN SCHEMA %I GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO {app_role}', s);
            EXECUTE format('ALTER DEFAULT PRIVILEGES IN SCHEMA %I GRANT EXECUTE ON FUNCTIONS TO {app_role}', s);
        END LOOP;
    END $$;
    """
    subprocess.run(
        [psql] + host_args + ["-d", new_db, "-v", "ON_ERROR_STOP=1", "-c", grant_sql],
        capture_output=True, text=True, env=env, check=True,
    )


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


def _reset_tenant_settings(host_args, env, new_db: str):
    """Clear tenant-specific settings in a cloned DB so it starts fresh.

    Resets SSO config, generates a new JWT secret (stored in SSM), and
    clears store settings if the module exists.
    """
    import secrets
    from src.db import _put_ssm_parameter

    psql = _find_pg_tool("psql")

    # Generate a new JWT secret and store in SSM
    jwt_secret = secrets.token_urlsafe(48)
    jwt_ssm_path = f"/conjure/jwt/{new_db}/secret"
    _put_ssm_parameter(jwt_ssm_path, jwt_secret)

    # Reset tenant_settings: clear SSO, set new JWT secret path
    reset_sql = """
    UPDATE tenant_settings SET
        saml_sp_entity_id   = NULL,
        saml_idp_entity_id  = NULL,
        saml_idp_sso_url    = NULL,
        saml_idp_cert       = NULL,
        jwt_secret_ssm      = '{jwt_ssm}'
    WHERE id = 1
    """.replace("{jwt_ssm}", jwt_ssm_path)

    subprocess.run(
        [psql] + host_args + ["-d", new_db, "-v", "ON_ERROR_STOP=1", "-c", reset_sql],
        capture_output=True, text=True, env=env,
    )

    # Reset store settings if the schema exists
    store_reset_sql = """
    DO $$
    BEGIN
        IF EXISTS (SELECT FROM pg_namespace WHERE nspname = 'module_cj_store') THEN
            UPDATE module_cj_store.store_settings SET
                stripe_publishable_key    = NULL,
                stripe_secret_key_ssm     = NULL,
                stripe_webhook_secret_ssm = NULL,
                store_from_email           = NULL
            WHERE id = 1;
        END IF;
    END $$;
    """
    subprocess.run(
        [psql] + host_args + ["-d", new_db, "-v", "ON_ERROR_STOP=1", "-c", store_reset_sql],
        capture_output=True, text=True, env=env,
    )
