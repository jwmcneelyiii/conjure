# Conjure Platform Security Safeguards

This document describes the security architecture and safeguards implemented in Conjure. It is intended for IT administrators, security reviewers, and procurement teams evaluating the platform.

---

## Authentication

### Password Authentication
- Passwords are hashed using **bcrypt** with automatic salt generation. Plaintext passwords are never stored or logged.
- Authentication issues a signed **JWT** (HS256) with a configurable expiry (default 24 hours).
- JWT secrets are configured via environment variable (`JWT_SECRET`) and must be set to a strong, unique value in production.

### SAML SSO
- Conjure supports **SAML 2.0 Single Sign-On** for enterprise identity providers (tested with AWS IAM Identity Center).
- Users are auto-provisioned on first SSO login and assigned default roles.
- SAML assertion validation, signature requirements, and encryption settings are configurable per deployment.
- SP metadata is published at `/sso/metadata` for streamlined IdP configuration.

---

## Authorization

### Role-Based Access Control (RBAC)
- All data access is governed by a role-based permission system. Users are assigned one or more roles; each role defines granular permissions.
- **Table-level permissions**: Each role is granted or denied `read`, `create`, `update`, and `delete` operations per table.
- **Field-level visibility**: Individual fields can be hidden from specific roles, ensuring sensitive columns are only visible to authorized users.
- **System roles**: `Administrator`, `All Users`, and `Public` are built-in. Custom roles can be created for any organizational need.
- The `Public` role governs what unauthenticated visitors can access on published web pages — it has no elevated privileges by default.

### Admin Enforcement
- All administrative endpoints require the `Administrator` role. This is enforced server-side via a dependency injection guard on every admin route.

### Publishing Controls
- Pages can only be published to roles that the publishing user's own role explicitly permits (`can_publish_to`). A user cannot escalate access beyond what their role allows.

---

## SQL Injection Prevention

- **All database queries use parameterized statements** via asyncpg (`$1`, `$2`, etc.). User-submitted values are never interpolated into SQL strings.
- Table, schema, and column identifiers used in queries are resolved from the server-side catalog — they are not taken directly from user input.
- The catalog is validated at connection setup and only modified by administrators.

---

## Cross-Site Scripting (XSS) Prevention

### Input Sanitization
- **All string values submitted through the data API are sanitized server-side** before being written to the database. HTML tags are stripped from string inputs to prevent stored XSS attacks.
- This applies to both `create` and `update` operations across all data connections.

### Iframe Sandboxing
- AI-generated page code runs inside a **sandboxed iframe** with a restricted permission set (`allow-scripts allow-same-origin allow-downloads`).
- Pages are loaded via `blob:` URLs, not inline HTML, providing an additional layer of isolation.
- Popups, form submissions to external targets, and top-level navigation are all blocked by the sandbox.

### Security Headers
- **X-Content-Type-Options: nosniff** — prevents MIME-type sniffing attacks.
- **X-Frame-Options: SAMEORIGIN** — prevents clickjacking by blocking third-party framing.
- **X-XSS-Protection: 1; mode=block** — enables browser-level XSS filtering.
- **Referrer-Policy: strict-origin-when-cross-origin** — limits referrer information leakage.
- **Permissions-Policy** — disables FedCM and WebAuthn credential prompts.

---

## Data Isolation

### Connection-Level Isolation
- Each external data source (PostgreSQL database, API, AWS resource) is a separate **connection** with its own credentials and catalog.
- Connections are configured by administrators; end users never see or interact with raw credentials.

### Upload Isolation
- Uploaded spreadsheets are stored as tables in a dedicated `uploads` PostgreSQL schema.
- Table names are prefixed with the uploading user's identifier to prevent collisions.

### Annotation Isolation
- User annotations (custom field values added on top of source data) support both shared and per-user modes.
- In per-user mode, each user's annotations are isolated by `user_id` — users cannot see or modify each other's annotations.

---

## File Upload Security

- **Allowed types**: Only CSV and XLSX files are accepted for data uploads. Image uploads (PNG, JPEG) are accepted for branding and media.
- **Size limits**: Data uploads are capped at 10 MB. Branding images at 500 KB. Media uploads at 2 MB.
- **No filesystem storage**: Uploaded files are parsed and stored as structured database records (data uploads) or base64-encoded blobs (images). No raw files are written to the server filesystem.
- **Column and table name sanitization**: Names derived from uploaded files are stripped of special characters to prevent injection.

---

## Password Security

- Passwords are hashed with **bcrypt** (adaptive cost factor, automatic salt).
- Password verification uses constant-time comparison (`bcrypt.checkpw`) to prevent timing attacks.
- Plaintext passwords exist only in memory during the login request and are never persisted or logged.

---

## Transport Security

- Conjure is designed to run behind a **TLS-terminating reverse proxy** (e.g., nginx, AWS ALB, Cloudflare). All production deployments should enforce HTTPS at the proxy layer.
- SAML SSO endpoints auto-detect the request scheme and construct callback URLs accordingly.

---

## Secrets Management

- Application secrets (JWT signing key, database credentials, SAML certificates) are stored in **environment variables**, not in code or configuration files.
- Database connection credentials for external data sources are stored in PostgreSQL and are only accessible to administrators through the admin API.
- The `.env` file is excluded from version control via `.gitignore`.

---

## Error Handling

- API errors return structured JSON with HTTP status codes and generic error messages.
- Internal exception details are not exposed to end users in production error responses.
- Page-level errors from AI-generated code are captured and reported through a dedicated error tracking endpoint for administrator review.

---

## Dependency Management

- Dependencies are managed with **Poetry** and pinned via a lock file (`poetry.lock`) to ensure reproducible builds.
- Key security-relevant dependencies:
  - `fastapi` — web framework with automatic request validation
  - `asyncpg` — PostgreSQL driver with native parameterized query support
  - `bcrypt` — password hashing
  - `pyjwt` — JWT token handling
  - `python3-saml` — SAML 2.0 SSO

---

## AI-Generated Code Safety

- Pages are built by AI within a controlled prompt environment. The AI receives a **capability dictionary** that describes only the data and operations the target role is authorized to use.
- Generated code is rendered in a sandboxed iframe — it cannot access parent window state, navigate the top frame, or open popups.
- All data fetches from generated code pass through the same server-side permission checks as any other API request. The AI cannot bypass RBAC.

---

## Summary

| Category | Status |
|---|---|
| Authentication (password + SSO) | Implemented |
| Role-based access control | Implemented |
| SQL injection prevention | Parameterized queries throughout |
| XSS prevention (input sanitization) | Implemented |
| XSS prevention (iframe sandbox) | Implemented |
| Security headers | Implemented |
| File upload restrictions | Implemented |
| Password hashing (bcrypt) | Implemented |
| Data isolation | Implemented |
| Transport security (TLS) | Configured at proxy layer |
| Secrets management | Environment variables |
| Dependency management | Poetry with lock file |
| AI code sandboxing | Implemented |
