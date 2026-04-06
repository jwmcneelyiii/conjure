"""
Copy tables (DDL + data) from one schema in a source database
to a different schema in a target database, one table at a time
with a pause between each so you can inspect.

Usage: poetry run python scratch/copy_schema.py
"""
import os
import subprocess
import sys

# ── Configuration ──────────────────────────────────────────────
DB_HOST = "conjure.db.internal"
DB_USER = "postgres"
DB_PASSWORD = "Josh#$#$#3304"

SOURCE_DB = "crm_demo"
SOURCE_SCHEMA = "public"

TARGET_DB = "conjure_dev"
TARGET_SCHEMA = "module_crm"

# List the tables you want to copy (in order, respecting FK deps)
TABLES = [
    "activities",
    "companies",
    "contacts",
    "deal_contacts",
    "deal_stages",
    "deals"
    # add more tables here...
]
# ───────────────────────────────────────────────────────────────

PSQL = ["psql", "-h", DB_HOST, "-U", DB_USER]
PG_DUMP = ["pg_dump", "-h", DB_HOST, "-U", DB_USER, "--no-owner", "--no-privileges"]


def run(cmd, input_text=None):
    env = {**os.environ, "PGPASSWORD": DB_PASSWORD}
    result = subprocess.run(cmd, input=input_text, capture_output=True, text=True, env=env)
    if result.returncode != 0:
        print(f"ERROR: {result.stderr}")
        sys.exit(1)
    return result.stdout


def ensure_target_schema():
    print(f"\n>> Creating schema '{TARGET_SCHEMA}' in '{TARGET_DB}' if not exists...")
    run(PSQL + [TARGET_DB, "-c", f"CREATE SCHEMA IF NOT EXISTS {TARGET_SCHEMA};"])
    print("   OK")


def dump_table(table):
    print(f"\n>> Dumping {SOURCE_SCHEMA}.{table} from {SOURCE_DB}...")
    sql = run(PG_DUMP + ["-t", f"{SOURCE_SCHEMA}.{table}", SOURCE_DB])
    print(f"   Got {len(sql)} bytes")
    return sql


def load_table(table, sql):
    print(f">> Loading into {TARGET_SCHEMA}.{table} in {TARGET_DB}...")
    # Replace explicit schema qualifiers from the dump
    sql = sql.replace(f"{SOURCE_SCHEMA}.", f"{TARGET_SCHEMA}.")
    sql = sql.replace(f"SCHEMA {SOURCE_SCHEMA}", f"SCHEMA {TARGET_SCHEMA}")
    run(PSQL + [TARGET_DB], input_text=sql)
    print("   OK")


def main():
    ensure_target_schema()

    for table in TABLES:
        sql = dump_table(table)

        print(f"\n{'='*60}")
        print(f"  Ready to load: {table}")
        print(f"  Source: {SOURCE_DB}.{SOURCE_SCHEMA}.{table}")
        print(f"  Target: {TARGET_DB}.{TARGET_SCHEMA}.{table}")
        print(f"{'='*60}")

        resp = input("  Press Enter to load, 's' to skip, 'q' to quit: ").strip().lower()
        if resp == "q":
            print("Quitting.")
            sys.exit(0)
        elif resp == "s":
            print(f"  Skipping {table}.")
            continue

        load_table(table, sql)

    print("\nAll done!")


if __name__ == "__main__":
    main()
