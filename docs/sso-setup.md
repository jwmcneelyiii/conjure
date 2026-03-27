# SAML SSO Setup

Conjure supports SAML 2.0 SSO for authentication. This guide covers setup with AWS Identity Center, but the same process applies to any SAML IdP (Okta, Azure AD, Google Workspace, etc.).

## Architecture

```
User clicks "Sign in with SSO"
  → Browser redirects to IdP (AWS Identity Center)
  → User authenticates
  → IdP POSTs SAML assertion to /sso/acs
  → Conjure validates assertion, creates/finds user, issues JWT
  → Browser redirects to /internal or /admin with token
```

## Endpoints

| Endpoint | Method | Purpose |
|---|---|---|
| `/sso/login` | GET | Initiates SAML flow — redirects to IdP |
| `/sso/acs` | POST | Assertion Consumer Service — receives SAML response |
| `/sso/metadata` | GET | SP metadata XML — give this to your IdP |

## Environment Variables

Add these to your `.env` file:

```env
SAML_SP_BASE_URL=http://localhost:8000      # Your app's public URL
SAML_SP_ENTITY_ID=conjure                    # SP entity ID (any string, must match IdP config)
SAML_IDP_ENTITY_ID=                          # From IdP metadata XML: entityID attribute
SAML_IDP_SSO_URL=                            # From IdP metadata XML: SingleSignOnService Location
SAML_IDP_CERT=                               # From IdP metadata XML: X509Certificate (base64, no headers)
```

## AWS Identity Center Setup

### 1. Create the Application

- Go to **AWS Identity Center** → **Applications** → **Add application**
- Choose **Custom SAML 2.0 application**
- Application name: `Conjure` (or whatever you like)

### 2. Configure the Application

You have two options:

**Option A — Upload SP metadata (recommended):**
- Start your Conjure server
- Download metadata from `http://localhost:8000/sso/metadata`
- Upload that XML file as the SP metadata in AWS

**Option B — Manual configuration:**
- Application ACS URL: `http://localhost:8000/sso/acs`
- Application SAML audience (Entity ID): `conjure`

### 3. Configure Attribute Mappings

Map these attributes so Conjure can identify users:

| Application attribute | Maps to | Format |
|---|---|---|
| `Subject` (NameID) | `${user:email}` | emailAddress |
| `email` | `${user:email}` | unspecified |
| `username` | `${user:email}` | unspecified |

### 4. Get IdP Metadata

- In the application settings, find **IAM Identity Center SAML metadata file** and download it
- Open the XML and extract these values for your `.env`:

**SAML_IDP_ENTITY_ID** — the `entityID` attribute on the root `<EntityDescriptor>` element:
```xml
<EntityDescriptor entityID="https://portal.sso.us-east-1.amazonaws.com/saml/assertion/abc123">
```

**SAML_IDP_SSO_URL** — the `Location` attribute on the `<SingleSignOnService>` element:
```xml
<SingleSignOnService ... Location="https://portal.sso.us-east-1.amazonaws.com/saml/assertion/abc123"/>
```

**SAML_IDP_CERT** — the content of the `<X509Certificate>` element (base64 block, no `-----BEGIN CERTIFICATE-----` headers). Paste as a single line in `.env`.

### 5. Assign Users

- In Identity Center → **Applications** → **Conjure** → **Assign users**
- Assign the users or groups that should have access

## User Auto-Provisioning

When a user authenticates via SSO for the first time and doesn't already exist in Conjure, they are automatically created with:
- **Username**: derived from the `username` attribute or the email prefix
- **Email**: from the SAML assertion
- **Password**: set to `__sso__` (SSO users don't use password login)

The new user won't have any roles assigned yet — an admin needs to assign roles via the admin panel.

## Other Identity Providers

The same setup works with any SAML 2.0 IdP. The three values you need are always the same:
- **IdP Entity ID**
- **IdP SSO URL**
- **IdP X509 Certificate**

These are found in the IdP's metadata XML, which every provider offers as a download.

### Okta
- Create a new SAML 2.0 app integration
- Set ACS URL to `http://yourhost/sso/acs` and Audience to `conjure`
- Download IdP metadata from the app's "Sign On" tab

### Azure AD (Entra ID)
- Enterprise Applications → New → Non-gallery → Set up single sign-on → SAML
- Set Reply URL to `http://yourhost/sso/acs` and Identifier to `conjure`
- Download Federation Metadata XML

### Google Workspace
- Admin console → Apps → Web and mobile apps → Add custom SAML app
- Set ACS URL to `http://yourhost/sso/acs` and Entity ID to `conjure`
- Download IdP metadata from step 1 of the wizard
