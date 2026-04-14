# Conjure Ansible Playbook

Provisions a fresh Ubuntu 24.04 EC2 instance into a fully working Conjure app server. This playbook replicates the exact setup of the production instance — apt packages, PostgreSQL client, pgBouncer, AWS CLI v2, Poetry, the Conjure app itself, and its systemd service.

## Prerequisites

1. **Ansible installed locally**: `pipx install ansible-core`
2. **SSH access**: You need the `.pem` key for the target EC2 instance
3. **GitHub SSH access**: Your local machine must be able to `ssh -T git@github.com` — the playbook uses SSH agent forwarding to clone the repo on the remote instance without storing any keys there
4. **AWS SSM parameters**: The following must exist in the same region as the instance:
   - `/conjure/db/password` — the PostgreSQL password for the `conjure_app` user
   - `/conjure/deploy/secret` — the GitHub webhook secret (used to verify deploy pushes)
5. **EC2 IAM role**: The instance must have an IAM role with `ssm:GetParameter` permission for the above parameters

## Setup

```bash
cd ansible

# Create your inventory from the example
cp inventory.example.ini inventory.ini

# Edit inventory.ini — fill in:
#   - ansible_host: your EC2 public IP or DNS
#   - ansible_ssh_private_key_file: path to your .pem key
```

Then edit `group_vars/all.yml` and set the real values for:
- `conjure_repo_url` — the SSH clone URL of your repo
- `rds_host` — your RDS instance endpoint

## Run

```bash
cd ansible
ansible-playbook site.yml
```

## What it does (in order)

1. **Packages** — Adds the PostgreSQL PGDG apt repo, installs system packages (git, chrony, pgbouncer, postgresql-client-17, SAML/XML libs), installs AWS CLI v2 via the bundled installer, installs Poetry via pipx
2. **App** — Clones the repo to `/opt/conjure` on the `production` branch, runs `poetry install`, fetches secrets from AWS SSM, renders the `.env.conjure` environment file
3. **pgBouncer** — Templates `pgbouncer.ini` and `userlist.txt` with the RDS endpoint and credentials, enables the service
4. **Systemd** — Templates and enables `conjure.service` (uvicorn on port 8000), sets up a sudoers entry so the deploy webhook can restart the service, cleans up any orphaned services

## Files

```
ansible/
├── ansible.cfg                 # config (inventory path, pipelining)
├── inventory.example.ini       # template — copy to inventory.ini
├── group_vars/all.yml          # all variables for your environment
├── site.yml                    # playbook entrypoint
└── roles/conjure/
    ├── defaults/main.yml       # apt package list, poetry version pin
    ├── handlers/main.yml       # service restart handlers
    ├── tasks/
    │   ├── main.yml            # imports task files in order
    │   ├── packages.yml        # repos, apt, AWS CLI, Poetry
    │   ├── app.yml             # git clone, poetry install, SSM, env
    │   ├── pgbouncer.yml       # pooler config and service
    │   └── systemd.yml         # conjure service, sudoers, cleanup
    └── templates/
        ├── conjure.service.j2  # systemd unit
        ├── conjure.env.j2      # app environment variables
        ├── pgbouncer.ini.j2    # connection pooler config
        └── userlist.txt.j2     # pgbouncer credentials
```

## Notes

- **No secrets in the repo.** DB password and deploy secret are fetched from AWS SSM at provision time. The SSH key for GitHub never leaves your local machine (agent forwarding).
- **inventory.ini is gitignored** — it contains your instance IP and key path, so it stays local.
- The deploy webhook (`/deploy` endpoint in the app) auto-deploys when you push to the `production` branch. See `deploy_dev/DEPLOY.md` for details.
