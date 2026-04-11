# Conjure Ansible provisioning

Turns a fresh Ubuntu EC2 instance into a working Conjure app server: Python 3.12, poetry, the repo at `/opt/conjure`, pgBouncer on `127.0.0.1:6432`, and a systemd unit for uvicorn. Idempotent — safe to re-run.

## Prerequisites

- Ansible 2.14+ on your workstation (`pipx install ansible`)
- SSH access to the target EC2 box as `ubuntu` with your key
- The EC2 instance must have an IAM role that grants `ssm:GetParameter` on the Conjure parameter paths (and, if `tenants_source: s3`, `s3:GetObject` on the config bucket). These are fetched at provision time on the target, not from your laptop.
- Ubuntu 22.04 (jammy) or 24.04 (noble) on the target

## First run against a fresh box

1. Copy the example inventory and edit:

   ```bash
   cp inventory.example.ini inventory.ini
   # edit ansible_host + key path
   ```

2. Review `group_vars/all.yml` — every value marked `TODO` is worth a second look. In particular:
   - `conjure_repo_url` — the Git URL the box will clone from
   - `rds_host` — how `pgbouncer.ini` reaches RDS (private Route53 record is cleanest; `/etc/hosts` works for now)
   - `ssm_conjure_db_password` — the SSM parameter path for `conjure_app`'s DB password
   - `ssm_deploy_secret` — where the Github webhook secret lives; leave as-is and it'll be skipped if the parameter doesn't exist
   - `tenants_source` — `repo` (current behavior: whatever is in the branch) or `s3` (pulled at provision time)

3. Dry-run to see what will change:

   ```bash
   ansible-playbook -i inventory.ini site.yml --check --diff
   ```

4. Apply:

   ```bash
   ansible-playbook -i inventory.ini site.yml
   ```

## What it installs and where

| Thing | Location | Notes |
| --- | --- | --- |
| Conjure repo | `/opt/conjure` | Owned by `ubuntu`, checked out at `production` branch |
| Poetry venv | `/home/ubuntu/.cache/pypoetry/virtualenvs/...` | Managed by poetry, not Ansible |
| Env file | `/opt/conjure/.env.conjure` | Loaded by systemd `EnvironmentFile=` |
| systemd unit | `/etc/systemd/system/conjure.service` | Runs `poetry run uvicorn src.main:app` |
| Sudoers drop-in | `/etc/sudoers.d/conjure-deploy` | Lets the app user restart itself for the deploy webhook |
| pgBouncer config | `/etc/pgbouncer/pgbouncer.ini` | Transaction pooling, wildcard forwards to RDS |
| pgBouncer userlist | `/etc/pgbouncer/userlist.txt` | Password pulled from SSM at provision time |

## Secrets

Secrets never touch your workstation or the playbook. The `aws ssm get-parameter` calls run on the target EC2 instance using its attached IAM role. Tasks that handle secret values set `no_log: true` so they don't leak into Ansible output.

If `conjure_app`'s password rotates, re-run the playbook and it'll regenerate `userlist.txt` and restart pgBouncer.

## Multi-host

The inventory supports more than one host. To add a second app server behind your ALB target group:

```ini
[conjure]
conjure-1 ansible_host=1.2.3.4 ansible_user=ubuntu
conjure-2 ansible_host=5.6.7.8 ansible_user=ubuntu
```

Run the playbook and both boxes end up identical. Caveats to think about before you add the second host:

- **tenants.json divergence**: with `tenants_source: repo`, both hosts will only stay in sync when you push and re-deploy. If you add a tenant live, you need to either re-run Ansible or move tenants.json to S3/Postgres. See the TODO in `app.yml`.
- **RDS connection ceiling**: each host runs its own pgBouncer, so RDS sees `N * default_pool_size` peak backend connections. Size your RDS instance (or lower `pgbouncer_default_pool_size`) accordingly.
- **Deploy webhook**: Github only calls one URL. Either keep pointing it at the ALB and let one box handle each push (the box that happens to get routed), or move deploy out of the app entirely (e.g. a small Lambda that SSM-runs `deploy.sh` on every instance in the target group).

## What's NOT covered

This role provisions **inside-the-box** state only. AWS infra (VPC, security groups, ALB, target group, RDS, Route53, IAM role) is out of scope — use your boto3 scripts for that. The split is deliberate: infra lifecycle and config lifecycle move at different speeds.

## TODOs baked into the playbook

Search for `TODO` across `ansible/` — each one is a place where I guessed based on the repo and conversation, and should be confirmed on first run:

- `group_vars/all.yml` — `conjure_repo_url`, `rds_host`
- `tasks/app.yml` — tenants.json source-of-truth decision

Once those are locked in, delete the comments.
