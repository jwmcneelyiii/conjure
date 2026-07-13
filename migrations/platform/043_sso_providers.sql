-- Named SSO providers: a tenant can have several IdPs (envisionData staff
-- SSO + one or more client IdPs). Each provider gets its own ACS endpoint
-- (/sso/acs/<id>) and shows as its own "Log in with <name>" button.
--
-- idp_cert is the IdP's x509 PUBLIC certificate (PEM body, no BEGIN/END
-- markers) — not a secret, stored plain like tenant_settings.saml_idp_cert.
--
-- auto_provision / default_role_id are the per-provider provisioning
-- policy: whether an assertion for an unknown identity creates a user, and
-- which role that new user gets. Critical before pointing a large client
-- directory (a university) at a tenant.
--
-- The legacy tenant_settings.saml_* columns keep working for the original
-- /sso/login and /sso/acs paths (the IdP configured against them needs no
-- change); the INSERT below copies that config in as the first named row.

CREATE TABLE IF NOT EXISTS public.sso_providers (
    id              uuid        DEFAULT gen_random_uuid() PRIMARY KEY,
    name            text,
    idp_entity_id   text,
    idp_sso_url     text,
    idp_cert        text,
    sp_entity_id    text,
    enabled         boolean     DEFAULT true,
    auto_provision  boolean     DEFAULT true,
    default_role_id uuid,
    created_at      timestamptz DEFAULT now()
);

INSERT INTO public.sso_providers (name, idp_entity_id, idp_sso_url, idp_cert, sp_entity_id)
SELECT 'Default SSO', saml_idp_entity_id, saml_idp_sso_url, saml_idp_cert, saml_sp_entity_id
FROM public.tenant_settings
WHERE id = 1
  AND saml_idp_entity_id IS NOT NULL
  AND saml_idp_sso_url  IS NOT NULL
  AND saml_idp_cert     IS NOT NULL
  AND NOT EXISTS (SELECT 1 FROM public.sso_providers);
