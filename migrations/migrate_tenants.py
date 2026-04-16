"""Apply SQL migrations across all tenant databases.

Reads tenants from S3 (TENANTS_S3_BUCKET), pulls each tenant's DB
password from SSM, then executes raw .sql files via psycopg2.
Migration tracking lives in a `_migrations` table inside each
tenant DB — re-runs are safe.

Migration layout:
  migrations/platform/   — always applied (includes cj_core substrate)
  migrations/cj_core/    — always applied (future changes to core contacts/orgs)
  migrations/cj_store/   — optional module
  migrations/cj_website/ — optional module

Usage:
  python migrations/migrate_tenants.py list
  python migrations/migrate_tenants.py apply --tenant dev2
  python migrations/migrate_tenants.py apply --module cj_store --tenant dev2
  python migrations/migrate_tenants.py apply --dry-run
  python migrations/migrate_tenants.py mark-applied --tenant dev
"""

import argparse
import os
import secrets
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
MIGRATIONS_ROOT = Path(__file__).resolve().parent

from dotenv import load_dotenv
load_dotenv(REPO_ROOT / ".env")

import boto3
import psycopg2

sys.path.insert(0, str(REPO_ROOT))
from src.tenants_store import read_tenants

ALWAYS_APPLY = {"platform", "cj_core"}

ADMIN_USER = "conjure_admin"
ADMIN_PASSWORD_SSM = os.environ.get(
    "CONJURE_ADMIN_PASSWORD_SSM", "/conjure/db/admin/password"
)


def get_password(ssm_path: str) -> str:
    ssm = boto3.client("ssm")
    return ssm.get_parameter(Name=ssm_path, WithDecryption=True)["Parameter"]["Value"]


_admin_pw: str | None = None

def admin_password() -> str:
    global _admin_pw
    if _admin_pw is None:
        _admin_pw = get_password(ADMIN_PASSWORD_SSM)
    return _admin_pw


def connect(tenant: dict):
    return psycopg2.connect(
        host=tenant["host"],
        port=tenant["port"],
        dbname=tenant["database"],
        user=ADMIN_USER,
        password=admin_password(),
    )


def run_sql_file(tenant: dict, sql_file: Path) -> None:
    env = os.environ.copy()
    env["PGPASSWORD"] = admin_password()
    result = subprocess.run(
        [
            "psql",
            "-h", tenant["host"],
            "-p", str(tenant["port"]),
            "-U", ADMIN_USER,
            "-d", tenant["database"],
            "-f", str(sql_file),
            "--set", "ON_ERROR_STOP=1",
        ],
        env=env,
        capture_output=True,
        text=True,
    )
    if result.stdout:
        print(result.stdout)
    if result.stderr:
        print(result.stderr)
    if result.returncode != 0:
        raise SystemExit(f"Migration failed: {sql_file.name}")


def ensure_migrations_table(conn) -> None:
    with conn.cursor() as cur:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS _migrations (
                id serial PRIMARY KEY,
                module text NOT NULL,
                filename text NOT NULL,
                applied_at timestamptz NOT NULL DEFAULT now(),
                UNIQUE (module, filename)
            )
        """)
    conn.commit()


def get_applied(conn, module: str) -> set[str]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT filename FROM _migrations WHERE module = %s",
            (module,),
        )
        return {row[0] for row in cur.fetchall()}


def get_pending(mod_dir: Path, applied: set[str]) -> list[Path]:
    all_files = sorted(mod_dir.glob("*.sql"))
    return [f for f in all_files if f.name not in applied]


def module_dirs(only: str | None) -> list[Path]:
    dirs = sorted(
        p for p in MIGRATIONS_ROOT.iterdir()
        if p.is_dir() and any(p.glob("*.sql"))
    )
    if only:
        dirs = [p for p in dirs if p.name == only]
        if not dirs:
            raise SystemExit(f"No migrations directory named '{only}'")
    else:
        dirs = [p for p in dirs if p.name in ALWAYS_APPLY]
    return dirs


def ensure_jwt_secret(tenant_id: str, conn) -> None:
    """If tenant_settings still has the CHANGEME placeholder, generate a
    real JWT secret, store it in SSM, and update the row."""
    with conn.cursor() as cur:
        cur.execute("SELECT jwt_secret_ssm FROM tenant_settings WHERE id = 1")
        row = cur.fetchone()
        if not row:
            return
        current_ssm_path = row[0]
        if "CHANGEME" not in current_ssm_path:
            return

    ssm_path = f"/conjure/tenant/{tenant_id}/jwt_secret"
    jwt_secret = secrets.token_hex(32)

    ssm = boto3.client("ssm")
    try:
        ssm.put_parameter(
            Name=ssm_path,
            Value=jwt_secret,
            Type="SecureString",
            Overwrite=True,
        )
        print(f"  [jwt] created SSM parameter: {ssm_path}")
    except Exception as e:
        print(f"  [jwt] ERROR creating SSM parameter: {e}")
        return

    with conn.cursor() as cur:
        cur.execute(
            "UPDATE tenant_settings SET jwt_secret_ssm = %s WHERE id = 1",
            (ssm_path,),
        )
    print(f"  [jwt] updated tenant_settings.jwt_secret_ssm → {ssm_path}")


def apply_to_tenant(
    tenant_id: str,
    tenant: dict,
    modules: list[Path],
    dry_run: bool,
) -> None:
    print(f"\n=== {tenant_id} ({tenant['database']} @ {tenant['host']}) ===")
    conn = connect(tenant)
    conn.autocommit = True
    ensure_migrations_table(conn)
    for mod_dir in modules:
        applied = get_applied(conn, mod_dir.name)
        pending = get_pending(mod_dir, applied)
        if not pending:
            print(f"  [{mod_dir.name}] up to date")
            continue
        for sql_file in pending:
            verb = "would apply" if dry_run else "applying"
            print(f"  [{mod_dir.name}] {verb}: {sql_file.name}")
            if not dry_run:
                run_sql_file(tenant, sql_file)
                with conn.cursor() as cur:
                    cur.execute(
                        "INSERT INTO _migrations (module, filename) VALUES (%s, %s)",
                        (mod_dir.name, sql_file.name),
                    )
    if not dry_run:
        ensure_jwt_secret(tenant_id, conn)
    conn.close()


def mark_applied_for_tenant(
    tenant_id: str,
    tenant: dict,
    modules: list[Path],
) -> None:
    print(f"\n=== {tenant_id} ({tenant['database']} @ {tenant['host']}) ===")
    conn = connect(tenant)
    conn.autocommit = True
    ensure_migrations_table(conn)
    for mod_dir in modules:
        applied = get_applied(conn, mod_dir.name)
        pending = get_pending(mod_dir, applied)
        if not pending:
            print(f"  [{mod_dir.name}] already tracked")
            continue
        for sql_file in pending:
            print(f"  [{mod_dir.name}] marking applied: {sql_file.name}")
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO _migrations (module, filename) VALUES (%s, %s)",
                    (mod_dir.name, sql_file.name),
                )
    conn.close()


def list_status(tenants: dict, modules: list[Path]) -> None:
    for tenant_id, tenant in tenants.items():
        print(f"\n=== {tenant_id} ({tenant['database']} @ {tenant['host']}) ===")
        try:
            conn = connect(tenant)
            conn.autocommit = True
            ensure_migrations_table(conn)
        except Exception as e:
            print(f"  ERROR: {e}")
            continue
        for mod_dir in modules:
            applied = get_applied(conn, mod_dir.name)
            all_files = sorted(mod_dir.glob("*.sql"))
            pending = [f for f in all_files if f.name not in applied]
            status = "up to date" if not pending else f"{len(pending)} pending"
            print(f"  [{mod_dir.name}] {len(all_files) - len(pending)}/{len(all_files)} applied — {status}")
            for f in pending:
                print(f"      pending: {f.name}")
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Apply SQL migrations across tenant databases."
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_list = sub.add_parser("list", help="show migration status across tenants")
    p_list.add_argument("--tenant", help="restrict to one tenant key")
    p_list.add_argument("--module", help="restrict to one module dir")

    p_apply = sub.add_parser("apply", help="apply pending migrations")
    p_apply.add_argument("--tenant", help="restrict to one tenant key")
    p_apply.add_argument("--module", help="restrict to one module dir")
    p_apply.add_argument("--dry-run", action="store_true", help="list pending without applying")

    p_mark = sub.add_parser(
        "mark-applied",
        help="record migrations as applied without running them (for existing DBs)",
    )
    p_mark.add_argument("--tenant", help="restrict to one tenant key")
    p_mark.add_argument("--module", help="restrict to one module dir")

    args = parser.parse_args()

    tenants = read_tenants()
    if args.tenant:
        if args.tenant not in tenants:
            raise SystemExit(f"Unknown tenant '{args.tenant}'. Known: {sorted(tenants)}")
        tenants = {args.tenant: tenants[args.tenant]}

    modules = module_dirs(args.module)

    if args.cmd == "list":
        list_status(tenants, modules)
    elif args.cmd == "mark-applied":
        for tenant_id, tenant in tenants.items():
            mark_applied_for_tenant(tenant_id, tenant, modules)
    else:
        for tenant_id, tenant in tenants.items():
            apply_to_tenant(tenant_id, tenant, modules, args.dry_run)


if __name__ == "__main__":
    main()
