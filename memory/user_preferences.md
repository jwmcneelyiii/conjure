---
name: User Preferences
description: How Jim likes to work and collaborate
type: user
---

Jim McNeely — founder/builder at EnvisionData. Experienced engineer, very direct.

**No ORMs.** Raw SQL only. Don't suggest SQLAlchemy or similar.
**No over-engineering.** Build the MVD (minimum viable demo). Don't add features not asked for.
**Trust Jim's judgment.** When he says "go for it, I trust you", just do it.
**He'll interrupt if something is wrong.** Don't ask permission for obvious next steps.
**Poetry for Python deps.** Always use `poetry run` prefix for Python commands.
**Responses should be short and direct.** He can read the diff; don't summarize what you just did.
**TablePlus is unreliable** — called it "TableFuck". Use migrate.py for all schema changes.
**SSH tunnel must be active** for any local DB operations (tunnels to RDS via EC2 jump host).
