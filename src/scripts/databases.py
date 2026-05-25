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

# Modules that are always applied during fresh creation (not user-selectable)
_ALWAYS_APPLY = {"platform", "cj_core"}

# Per-table definitions for multi-table introspection
_tables = {
    "databases": {
        "function": "list_all",
        "description": (
            "All conjure_* databases on the RDS instance with their sizes. "
            "Create a fresh database (leave template empty) or clone from an existing one."
        ),
        "can_create": True, "can_update": False, "can_delete": False,
        "fields": [
            {"name": "id", "data_type": "text"},
            {"name": "name", "data_type": "text"},
            {"name": "size", "data_type": "text"},
            {"name": "size_bytes", "data_type": "integer"},
        ],
        "ai_hints": [
            "The create form needs two fields: 'name' (required) and 'template' (optional dropdown from existing databases, empty = fresh)",
            "If the name doesn't start with 'conjure_' it will be prefixed automatically",
            "The 'size' and 'size_bytes' fields are read-only",
            "After a successful create, show a reminder to add a tenant entry in the tenant management screen",
        ],
    },
    "modules": {
        "function": "list_modules",
        "description": (
            "Available modules and their installation status per database. Each row represents "
            "a module/database combination showing whether the module is installed and how many "
            "migrations have been applied. Use create to install a module on a database."
        ),
        "can_create": True, "can_update": False, "can_delete": False,
        "fields": [
            {"name": "id", "data_type": "text", "description": "Composite key: database:module"},
            {"name": "database", "data_type": "text", "description": "The target database name"},
            {"name": "module", "data_type": "text", "description": "Module name (e.g. cj_store, cj_website)"},
            {"name": "installed", "data_type": "boolean", "description": "Whether any migrations have been applied"},
            {"name": "applied", "data_type": "integer", "description": "Number of migrations applied"},
            {"name": "total", "data_type": "integer", "description": "Total migrations available"},
            {"name": "pending", "data_type": "integer", "description": "Migrations not yet applied"},
        ],
        "ai_hints": [
            "The create form needs two fields: 'database' (dropdown from databases list) and 'module' (dropdown from available module names)",
            "Only show optional modules — platform and cj_core are always applied automatically and should not appear",
            "After installing, refresh the modules list to see updated status",
            "Filter or group by database to see all modules for a specific tenant",
        ],
    },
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


def _ensure_migrations_table(host_args, env, database: str, psql: str):
    """Create the _migrations tracking table if it doesn't exist."""
    ddl = """
    CREATE TABLE IF NOT EXISTS _migrations (
        id serial PRIMARY KEY,
        module text NOT NULL,
        filename text NOT NULL,
        applied_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE (module, filename)
    )
    """
    subprocess.run(
        [psql] + host_args + ["-d", database, "-c", ddl,
         "--set", "ON_ERROR_STOP=1"],
        capture_output=True, text=True, env=env, check=True,
    )


def _record_migration(host_args, env, database: str, psql: str, module: str, filename: str):
    """Record a migration as applied in the _migrations table."""
    result = subprocess.run(
        [psql] + host_args + ["-d", database, "-c",
         f"INSERT INTO _migrations (module, filename) VALUES ('{module}', '{filename}') "
         f"ON CONFLICT (module, filename) DO NOTHING"],
        capture_output=True, text=True, env=env,
    )
    if result.returncode != 0:
        raise RuntimeError(f"Failed to record migration {filename}: {result.stderr.strip()}")


def _run_platform_migrations(host_args, env, new_db: str, psql: str):
    """Run all platform migration SQL files against a fresh database."""
    from pathlib import Path
    migrations_dir = Path(__file__).resolve().parent.parent.parent / "migrations" / "platform"
    sql_files = sorted(migrations_dir.glob("*.sql"))
    if not sql_files:
        raise RuntimeError(f"No migration files found in {migrations_dir}")

    # Create _migrations table first so we can track everything
    _ensure_migrations_table(host_args, env, new_db, psql)

    for sql_file in sql_files:
        result = subprocess.run(
            [psql] + host_args + ["-d", new_db, "-f", str(sql_file),
             "--set", "ON_ERROR_STOP=1"],
            capture_output=True, text=True, env=env,
        )
        if result.returncode != 0:
            raise RuntimeError(f"Migration {sql_file.name} failed: {result.stderr.strip()}")
        _record_migration(host_args, env, new_db, psql, "platform", sql_file.name)


def _grant_app_role(host_args, env, new_db: str, app_role: str):
    """Grant the tenant app role broad CRUD privileges on every schema in the cloned DB.

    Runs as postgres. After this, the app role can connect and the role/priv grid
    in admin governs what tenant users can actually do.

    Role name is quoted via %I so identifiers containing hyphens or other
    characters that aren't bare-word safe still work. Inside the inline
    grants below, the role is double-quoted to match Postgres identifier
    quoting rules (any embedded `"` is doubled).
    """
    psql = _find_pg_tool("psql")
    quoted_role = '"' + app_role.replace('"', '""') + '"'

    # GRANT CONNECT must run against the 'postgres' maintenance DB
    subprocess.run(
        [psql] + host_args + ["-d", "postgres", "-v", "ON_ERROR_STOP=1", "-c",
         f'GRANT CONNECT ON DATABASE "{new_db}" TO {quoted_role}'],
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
            EXECUTE format('GRANT USAGE ON SCHEMA %I TO {quoted_role}', s);
            EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA %I TO {quoted_role}', s);
            EXECUTE format('GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA %I TO {quoted_role}', s);
            EXECUTE format('GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA %I TO {quoted_role}', s);
            EXECUTE format('ALTER DEFAULT PRIVILEGES IN SCHEMA %I GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {quoted_role}', s);
            EXECUTE format('ALTER DEFAULT PRIVILEGES IN SCHEMA %I GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO {quoted_role}', s);
            EXECUTE format('ALTER DEFAULT PRIVILEGES IN SCHEMA %I GRANT EXECUTE ON FUNCTIONS TO {quoted_role}', s);
            -- uploads schema needs CREATE so the app can make tables dynamically
            IF s = 'uploads' THEN
                EXECUTE format('GRANT CREATE ON SCHEMA %I TO {quoted_role}', s);
            END IF;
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
         "SELECT id::text, is_builtin, config::text FROM connections WHERE conn_type = 'postgres'"],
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
        conn_id, is_builtin, config_str = parts

        if is_builtin == "t":
            # Built-in connection — strip credentials, use minimal config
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


# ── Module management ──────────────────────────────────────────────────────

def _get_module_dirs() -> dict[str, "Path"]:
    """Return optional module directories (excludes platform and cj_core)."""
    from pathlib import Path
    migrations_dir = Path(__file__).resolve().parent.parent.parent / "migrations"
    modules = {}
    for d in sorted(migrations_dir.iterdir()):
        if d.is_dir() and any(d.glob("*.sql")) and d.name not in _ALWAYS_APPLY:
            modules[d.name] = d
    return modules


def _get_applied_migrations(host_args, env, database: str) -> dict[str, set[str]]:
    """Get applied migrations per module from a database's _migrations table."""
    psql = _find_pg_tool("psql")
    result = subprocess.run(
        [psql] + host_args + ["-d", database, "-t", "-A", "-F", "\t", "-c",
         "SELECT module, filename FROM _migrations"],
        capture_output=True, text=True, env=env,
    )
    applied = {}
    if result.returncode == 0:
        for line in result.stdout.strip().split("\n"):
            if not line:
                continue
            parts = line.split("\t", 1)
            if len(parts) == 2:
                applied.setdefault(parts[0], set()).add(parts[1])
    return applied


def list_modules():
    """List available modules and their installation status across all databases."""
    databases = list_all()
    module_dirs = _get_module_dirs()

    conn = _get_connection_info()
    env = _subprocess_env(conn["password"])
    host_args = ["-h", conn["host"], "-p", str(conn["port"]), "-U", conn["user"]]

    rows = []
    for db in databases:
        db_name = db["name"]
        applied = _get_applied_migrations(host_args, env, db_name)

        for mod_name, mod_dir in module_dirs.items():
            sql_files = sorted(f.name for f in mod_dir.glob("*.sql"))
            applied_files = applied.get(mod_name, set())
            applied_count = len(applied_files)
            total_count = len(sql_files)

            rows.append({
                "id": f"{db_name}:{mod_name}",
                "database": db_name,
                "module": mod_name,
                "installed": applied_count > 0,
                "applied": applied_count,
                "total": total_count,
                "pending": total_count - applied_count,
            })

    return rows


def create_module(data: dict):
    """Install a module on a database by running its pending migrations."""
    database = data.get("database", "").strip()
    module = data.get("module", "").strip()

    if not database:
        raise ValueError("Database name is required")
    if not module:
        raise ValueError("Module name is required")

    module_dirs = _get_module_dirs()
    if module not in module_dirs:
        raise ValueError(f"Unknown module: {module}. Available: {', '.join(module_dirs)}")

    # Verify database exists
    existing = [r["id"] for r in list_all()]
    if database not in existing:
        raise ValueError(f"Database '{database}' not found")

    conn = _get_connection_info()
    env = _subprocess_env(conn["password"])
    host_args = ["-h", conn["host"], "-p", str(conn["port"]), "-U", conn["user"]]
    psql = _find_pg_tool("psql")

    # Get already-applied migrations
    applied = _get_applied_migrations(host_args, env, database)
    applied_files = applied.get(module, set())

    # Run pending migrations
    mod_dir = module_dirs[module]
    sql_files = sorted(mod_dir.glob("*.sql"))
    pending = [f for f in sql_files if f.name not in applied_files]

    if not pending:
        raise ValueError(f"Module '{module}' is already fully installed on '{database}'")

    # Ensure _migrations table exists (safety net for databases created before tracking)
    _ensure_migrations_table(host_args, env, database, psql)

    for sql_file in pending:
        result = subprocess.run(
            [psql] + host_args + ["-d", database, "-f", str(sql_file),
             "--set", "ON_ERROR_STOP=1"],
            capture_output=True, text=True, env=env,
        )
        if result.returncode != 0:
            raise RuntimeError(f"Migration {sql_file.name} failed: {result.stderr.strip()}")

        _record_migration(host_args, env, database, psql, module, sql_file.name)

    return {
        "id": f"{database}:{module}",
        "database": database,
        "module": module,
        "installed": True,
        "applied": len(applied_files) + len(pending),
        "total": len(sql_files),
        "pending": 0,
    }
