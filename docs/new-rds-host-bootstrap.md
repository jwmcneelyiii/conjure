# New RDS host bootstrap

When you provision a new RDS host — first install, DR rebuild, splitting prod/staging onto separate instances, or scaling to a new instance class — there are **one-time-per-host** steps that the platform-migration runner and ansible can't do on their own (they require `rds_superuser`, which the migration tool doesn't have). This doc is the checklist.

If you skip any of these, pgbouncer will reject every per-tenant connection with `SASL authentication failed` and the app will return fast 500s on every request. (This is how the May 2026 outage happened. Don't be the next one.)

---

## Prerequisites

Before starting, you should already have:

- The new RDS instance provisioned and reachable on port 5432 from the EC2 app boxes (SG `prod-pg-ec2-to-rds` or equivalent, attached to the new RDS).
- **Master credentials** for the new instance — psql/pgAdmin/Beekeeper access as the RDS master user. The migration tool's user is *not* sufficient for the function setup; it lacks `SELECT` on `pg_catalog.pg_shadow`.
- The platform migration runner pointed at the new instance (or ready to point at it).
- `psql` installed locally, with `aws` CLI configured for the right region.

---

## The checklist

### 1. Generate the pgbouncer_auth_user password

```bash
openssl rand -base64 32
```

Copy the output. This is the password for **this RDS host**. Every RDS host gets its own; never reuse across instances.

### 2. Store the password in SSM

```bash
aws ssm put-parameter \
  --name /conjure/pgbouncer/auth_user_password \
  --value '<paste the password from step 1>' \
  --type SecureString \
  --region us-west-2
```

Verify:

```bash
aws ssm get-parameter --name /conjure/pgbouncer/auth_user_password \
  --with-decryption --region us-west-2 --query 'Parameter.Value' --output text
```

Should print back the password you just stored.

**Note**: this is a single SSM parameter shared across all app boxes pointing at this RDS. If you're splitting prod and staging onto separate RDS instances, use distinct paths (e.g. `/conjure/pgbouncer/prod_auth_user_password`, `/conjure/pgbouncer/stg_auth_user_password`) and update `ssm_pgbouncer_auth_user_password` in the relevant ansible `group_vars` accordingly.

### 3. Run platform migrations

Point the Superadmin → "Upgrade Platform" tool at the new host and run all migrations. The relevant one is `migrations/platform/029_pgbouncer_auth_user.sql` — it creates the cluster-level `pgbouncer_auth_user` role.

**Side effect to know about**: this migration also creates a `public.pgbouncer_get_auth()` function in whatever database you ran it against. That function will be **non-functional** because the migration runs as Conjure's normal platform user (not the master), and SECURITY DEFINER then inherits that user's lack of access to `pg_shadow`. That broken copy is harmless — pgbouncer is configured to never use it (see step 4). You can optionally drop it for tidiness:

```sql
DROP FUNCTION IF EXISTS public.pgbouncer_get_auth(TEXT);
```

### 4. Connect to RDS as the master user and run the bootstrap block

This is the part the migration tool can't do. Connect to RDS as the **RDS master user** (psql / pgAdmin / Beekeeper / whatever you use for direct DB access) and run this single block:

```sql
-- Switch to the postgres system database. The function MUST live here:
-- pgbouncer is configured with auth_dbname=postgres, so it will run the auth
-- query against this DB regardless of which tenant DB the client is asking for.
\c postgres

-- 4a. Set the password we generated in step 1 on the pgbouncer_auth_user role.
-- WITH LOGIN is required — without it the role can't log in even with a password.
ALTER ROLE pgbouncer_auth_user WITH LOGIN PASSWORD '<the password from step 1>';

-- 4b. Create the working SECURITY DEFINER function.
-- Owned by rds_superuser (you, the master) → escapes permissions → can read pg_shadow.
CREATE OR REPLACE FUNCTION public.pgbouncer_get_auth(p_usename TEXT)
  RETURNS TABLE(usename TEXT, passwd TEXT)
  LANGUAGE sql
  SECURITY DEFINER
  SET search_path = pg_catalog
AS $$
  SELECT usename::TEXT, passwd::TEXT
  FROM pg_catalog.pg_shadow
  WHERE usename = p_usename;
$$;

-- 4c. Lock down the function, grant only what pgbouncer needs.
REVOKE EXECUTE ON FUNCTION public.pgbouncer_get_auth(TEXT) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.pgbouncer_get_auth(TEXT) TO pgbouncer_auth_user;
GRANT CONNECT ON DATABASE postgres TO pgbouncer_auth_user;
GRANT USAGE ON SCHEMA public TO pgbouncer_auth_user;
```

After this, the `postgres` system DB contains a working `pgbouncer_get_auth()` function that pgbouncer can use to look up SCRAM hashes for any tenant role.

### 5. Verify pgbouncer's auth path actually works

From any box that can reach the RDS, log in as `pgbouncer_auth_user` and call the function. **Connect to the `postgres` database specifically** — that's where the working function lives:

```bash
PGPASSWORD='<password from step 1>' psql \
  "host=<rds-endpoint> port=5432 dbname=postgres user=pgbouncer_auth_user sslmode=require" \
  -c "SELECT * FROM public.pgbouncer_get_auth('<any-existing-tenant-role>');"
```

Expected results:

- Returns **one row** with the usename and a `SCRAM-SHA-256$...` password hash → working, proceed to step 6.
- Returns **zero rows but no error** → function works but the username you passed doesn't exist; try a real tenant role like `cj_envisiondata`.
- `permission denied for view pg_shadow` → step 4 didn't run as master, or you ran the SECURITY DEFINER `CREATE FUNCTION` from a non-superuser. Re-do step 4 as the master.
- `permission denied for function` → the GRANT EXECUTE in step 4c didn't run; rerun the GRANT.
- `permission denied for database postgres` → step 4c's `GRANT CONNECT ON DATABASE postgres` didn't run.

### 6. Run ansible

```bash
ansible-playbook -i ansible/inventory.ini ansible/deploy.yml
```

This will fetch the SSM password, render `pgbouncer.ini` with the `auth_user`/`auth_query`/`auth_dbname=postgres` config, render `userlist.txt` with just the auth_user entry, restart pgbouncer and conjure. Per-tenant credentials get validated dynamically by pgbouncer querying the `postgres` system DB via the `pgbouncer_get_auth()` function.

After ansible completes:

```bash
# Should show no auth_query errors, SSL established cleanly
sudo tail -30 /var/log/postgresql/pgbouncer.log

# Should show successful tenant pool init, no SASL errors
sudo journalctl -u conjure.service -n 30 --no-pager

# End-to-end test
curl -I https://envisiondata.com  # should be 200
```

---

## What's happening under the hood

This puts pgbouncer in **`auth_query` mode** instead of static `userlist.txt` mode. With per-tenant Postgres roles (each tenant has its own `cj_<tenant_id>` role with its own rotating password), a static userlist can't keep up — every new tenant or password rotation would require regenerating and redeploying the userlist.

In auth_query mode:

1. The static `userlist.txt` has just one entry: `pgbouncer_auth_user`.
2. When an app connects as `cj_envisiondata` (a per-tenant role), pgbouncer doesn't reject it.
3. Instead, pgbouncer opens a sidecar connection upstream **as `pgbouncer_auth_user` to the `postgres` system DB** (that's what `auth_dbname=postgres` in `[databases]` does — overrides the requested DB just for the auth lookup).
4. It calls `pgbouncer_get_auth('cj_envisiondata')`, gets back the SCRAM hash stored in `pg_shadow` for that role.
5. It validates the client's SCRAM handshake against that hash. The hash is a verifier — pgbouncer never sees plaintext passwords.
6. If valid, pgbouncer opens (or reuses) the actual backend connection **as `cj_envisiondata`** using the password the client sent, and proxies the session.

The actual data-plane connection is authenticated as the tenant role, with all its per-tenant grants and role-level isolation. `pgbouncer_auth_user` is a read-only credential-lookup helper — it never accesses tenant data.

The `SECURITY DEFINER` function exists because RDS doesn't allow `GRANT SELECT ON pg_shadow` directly — `pg_shadow` is restricted to superusers. The function runs as **its creator** (the RDS master user, who has access), but EXECUTE on it is granted only to `pgbouncer_auth_user`. This is why step 4 must be run as master: the migration tool's user can create the function but the resulting function inherits its lack of `pg_shadow` access, making it useless.

`auth_dbname=postgres` in `[databases]` is what ties it all together — it tells pgbouncer to always run the auth query against the `postgres` DB (where the function lives) regardless of which tenant DB the client wants. Without this, pgbouncer would try to find the function in `cj_envisiondata`, `cj_demo2`, etc. — where it doesn't exist.

---

## When this needs to be redone

**Re-run the whole checklist** when you:

- Provision a brand-new RDS instance.
- Restore from a snapshot to a new RDS instance (the role + function come with the snapshot, but the SSM password might be wrong if the source host's was different; the function in `postgres` should also come along, but verify with step 5).
- Split prod/staging onto separate RDS instances.

**Re-run only steps 1, 2, and 4a** (regenerate password, update SSM, ALTER ROLE) when:

- You want to rotate the `pgbouncer_auth_user` password itself. Rare — only do if you suspect the auth_user password was leaked. Coordinate the SSM `put-parameter` and the `ALTER ROLE` so pgbouncer doesn't have a window with mismatched creds (do them within a few seconds of each other, then `sudo systemctl restart pgbouncer` on each app box to force it to re-read the new password from SSM via ansible's next render — or do a fresh ansible run).

You do **NOT** need to re-run any of this when:

- Adding a new tenant — auth_query handles it automatically the first time the new tenant's role tries to connect.
- Rotating a per-tenant password — auth_query handles it automatically; pgbouncer fetches the fresh hash on the next client connect after the rotation.
- Adding a new EC2 app box — it just fetches the existing SSM parameter via ansible.
- Updating the conjure app code — no DB changes needed.

---

## Related files

- Migration: [`migrations/platform/029_pgbouncer_auth_user.sql`](../migrations/platform/029_pgbouncer_auth_user.sql) — creates the cluster-level role. (The function-creation SQL in this file is non-functional when run via the migration tool; see step 4 for the working version.)
- Ansible templates:
  - `ansible/roles/conjure/templates/pgbouncer.ini.j2` — has `auth_user`, `auth_query`, and `auth_dbname=postgres` in the `[databases]` wildcard
  - `ansible/roles/conjure/templates/userlist.txt.j2` — single entry for `pgbouncer_auth_user`
- Ansible tasks: `ansible/roles/conjure/tasks/pgbouncer.yml` — fetches the SSM password and renders the above templates
- Ansible vars: `ansible/group_vars/all.yml` — `ssm_pgbouncer_auth_user_password` points at the SSM path
- **OBSOLETE**: [`docs/pgBouncer_setup.md`](pgBouncer_setup.md) — documents the old single-shared-user pgbouncer setup. Replaced by this doc and the ansible automation. Should be deleted or rewritten as a pointer to this doc.
