"""Connection-UUID placeholder substitution for app bundles.

When an app is published, every connection UUID in page code is replaced
with a placeholder of the form `__CONN_<module_name>__`. When an app is
installed on a destination tenant, the placeholders are replaced with
the destination's connection UUIDs (found by matching the module schema
the connection exposes).

This is the only string-replace step in the entire install path. Connection
UUIDs are unambiguous (cryptographic UUIDs) so substring substitution is
collision-free.
"""

import json
import re
from typing import Optional

# Standard UUID v4 / v1 pattern (8-4-4-4-12 hex, hyphenated, case-insensitive).
UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)


def placeholder_for(module_name: str) -> str:
    return f"__CONN_{module_name}__"


def module_for_connection(catalog) -> Optional[str]:
    """Return the module_cj_* schema name exposed by a connection's catalog.

    A connection exposes one module per Conjure convention; the first
    matching schema wins. Returns None if no module schema is present
    (e.g., a connection over the uploads schema or a third-party DB).
    """
    if isinstance(catalog, str):
        catalog = json.loads(catalog)
    if not catalog:
        return None
    for schema in catalog.get("schemas", []) or []:
        name = schema.get("name", "")
        if name.startswith("module_cj_"):
            return name
    return None


def replace_uuids_with_placeholders(code: str,
                                    conn_uuid_to_module: dict) -> tuple[str, list[dict]]:
    """Walk page code, replace any known connection UUID with its module placeholder.

    Returns (rewritten_code, refs) where refs is a deduplicated list of
    {placeholder, module} dicts for every connection UUID that was
    substituted. Unknown UUIDs (not in conn_uuid_to_module) are left
    untouched — they're likely media IDs or other identifiers, not
    connection IDs.
    """
    refs_by_placeholder: dict[str, dict] = {}

    def _sub(match: re.Match) -> str:
        u = match.group(0).lower()
        module = conn_uuid_to_module.get(u)
        if module is None:
            return match.group(0)
        placeholder = placeholder_for(module)
        refs_by_placeholder[placeholder] = {"placeholder": placeholder, "module": module}
        return placeholder

    rewritten = UUID_RE.sub(_sub, code)
    return rewritten, list(refs_by_placeholder.values())


def substitute_placeholders(code: str, module_to_conn_uuid: dict) -> str:
    """Replace every `__CONN_<module>__` placeholder in code with the
    destination tenant's connection UUID for that module.

    Raises ValueError if a placeholder is unresolved (caller should
    have verified required_modules already; this is a safety net).
    """
    placeholder_re = re.compile(r"__CONN_(module_cj_[a-z0-9_]+)__")

    def _sub(match: re.Match) -> str:
        module = match.group(1)
        uuid = module_to_conn_uuid.get(module)
        if uuid is None:
            raise ValueError(f"No destination connection found for module {module}")
        return uuid

    return placeholder_re.sub(_sub, code)
