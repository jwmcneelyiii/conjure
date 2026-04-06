---
name: No plain text passwords ever
description: All secrets (passwords, API keys, tokens) must go through SSM Parameter Store, never stored in DB or config
type: feedback
---

Never store passwords, API keys, bearer tokens, or any credential in plain text — not in the database, not in config fields, not anywhere.

**Why:** Plain-text DB passwords in the connections table caused a production incident on demo.envisiondata.com. Uploads broke across tenants and required manual UUID surgery to fix. This is especially critical for infrastructure passwords like the main DB connection.

**How to apply:** All secrets must be stored in AWS SSM Parameter Store as SecureString params. The DB should only contain SSM path references (e.g. `password_ssm: "/conjure/connections/{id}/password"`). Use `store_connection_secrets()` on write, `resolve_connection_secrets()` on read, and `mask_connection_secrets()` for the admin UI. This applies to every connection type — postgres passwords, REST API keys, bearer tokens, everything.
