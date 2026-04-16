---
name: Tenant provisioning automation
description: Checklist of steps to automate for instant tenant spin-up, discovered 2026-04-16
type: project
---

Goal: new tenant is up, running, and looking fabulous immediately after provisioning — no manual steps.

Steps to automate (in order):

1. **Create the database** on RDS (as conjure_admin)
2. **Run 000_initialize.sql** — schema, tables, views
3. **Run 001_seed.sql** — tenant_settings, system roles, admin user + role assignment, Team Directory connection
4. **Run 002_grants.sql** — conjure_app permissions on all schemas
5. **Generate JWT secret** and store in SSM at `/conjure/tenant/{tenant_id}/jwt_secret`
6. **Update tenant_settings.jwt_secret_ssm** to the real SSM path (seed uses CHANGEME placeholder)
7. **Create DB password** in SSM at `/conjure/db/{tenant_id}/password` (if not already there)
8. **Add tenant entry to S3 tenants.json** with correct hostname, database, password_ssm
9. **Seed branding** — at minimum app_name; ideally scrape customer URL for colors/logo (ties into branding feature)
10. **Set admin password** to something real (seed uses "admin")
11. **DNS record** — point hostname to load balancer
12. **Restart/notify app** so new tenant routing takes effect

**Why:** Jim wants this exposed as a data source on envisiondata.com/internal so he can manage tenant provisioning from the Conjure admin UI itself.

**How to apply:** When building provisioning tooling, cover ALL of these steps. The migration script handles 2-4 but everything else is manual today. The seed's CHANGEME placeholder for jwt_secret_ssm is a known gap — consider parameterizing it.
