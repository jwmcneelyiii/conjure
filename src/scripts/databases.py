"""
Database management script — list and clone Postgres databases on RDS.
Used as a Conjure script data connection in the EnvisionData admin instance.

No delete support — dropping databases is a manual operation only.
"""

import shutil
import subprocess
from src.db import _get_ssm_parameter, load_tenants, _tenants_by_id

# Default RDS connection info — reads from the first tenant entry
_DB_HOST = "conjure.db.internal"
_DB_PORT = 5432
_DB_USER = "postgres"
_DB_PASSWORD_SSM = "/conjure/db/envisiondata/password"


def _get_connection_info() -> dict:
    """Get RDS connection info from the envisiondata tenant config."""
    if not _tenants_by_id:
        load_tenants()
    # Use the envisiondata tenant's connection info as the admin connection
    for config in _tenants_by_id.values():
        return {
            "host": config.get("host", _DB_HOST),
            "port": config.get("port", _DB_PORT),
            "user": config.get("username", _DB_USER),
            "password": _get_ssm_parameter(config.get("password_ssm", _DB_PASSWORD_SSM)),
        }
    # Fallback
    return {
        "host": _DB_HOST,
        "port": _DB_PORT,
        "user": _DB_USER,
        "password": _get_ssm_parameter(_DB_PASSWORD_SSM),
    }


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
    env = {**__import__("os").environ, "PGPASSWORD": conn["password"]}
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
    """Clone a new database from a template database using pg_dump | psql."""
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
    env = {**__import__("os").environ, "PGPASSWORD": conn["password"]}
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

    return {"id": name, "name": name, "template": template, "size": "new"}
