"""Parse a SAML IdP metadata XML file and write the values into .env.

Usage:
    python scripts/parse_idp_metadata.py path/to/idp-metadata.xml
"""

import sys
import xml.etree.ElementTree as ET
from pathlib import Path

if len(sys.argv) < 2:
    print("Usage: python scripts/parse_idp_metadata.py <metadata.xml>")
    sys.exit(1)

tree = ET.parse(sys.argv[1])
root = tree.getroot()

ns = {
    "md": "urn:oasis:names:tc:SAML:2.0:metadata",
    "ds": "http://www.w3.org/2000/09/xmldsig#",
}

entity_id = root.attrib.get("entityID", "")

sso_el = root.find(".//md:IDPSSODescriptor/md:SingleSignOnService[@Binding='urn:oasis:names:tc:SAML:2.0:bindings:HTTP-Redirect']", ns)
sso_url = sso_el.attrib["Location"] if sso_el is not None else ""

cert_el = root.find(".//md:IDPSSODescriptor/md:KeyDescriptor/ds:KeyInfo/ds:X509Data/ds:X509Certificate", ns)
cert = cert_el.text.strip().replace("\n", "").replace(" ", "") if cert_el is not None else ""

if not entity_id or not sso_url or not cert:
    print("WARNING: Could not find all values in the metadata XML.")
    print(f"  Entity ID: {'found' if entity_id else 'MISSING'}")
    print(f"  SSO URL:   {'found' if sso_url else 'MISSING'}")
    print(f"  Cert:      {'found' if cert else 'MISSING'}")

# Update .env
env_path = Path(__file__).resolve().parent.parent / ".env"
env_text = env_path.read_text()

replacements = {
    "SAML_IDP_ENTITY_ID=": f"SAML_IDP_ENTITY_ID={entity_id}",
    "SAML_IDP_SSO_URL=": f"SAML_IDP_SSO_URL={sso_url}",
    "SAML_IDP_CERT=": f"SAML_IDP_CERT={cert}",
}

for prefix, new_line in replacements.items():
    lines = env_text.split("\n")
    env_text = "\n".join(
        new_line if line.startswith(prefix) else line
        for line in lines
    )

env_path.write_text(env_text)

print(f"Updated {env_path}:")
print(f"  SAML_IDP_ENTITY_ID = {entity_id[:60]}...")
print(f"  SAML_IDP_SSO_URL   = {sso_url}")
print(f"  SAML_IDP_CERT      = {cert[:40]}...({len(cert)} chars)")
