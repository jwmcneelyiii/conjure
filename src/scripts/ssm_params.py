"""
SSM Parameter Store management script — CRUD operations on /conjure/* parameters.
Used as a Conjure script data connection for managing secrets.
"""

import boto3

_meta = {
    "description": (
        "SSM Parameter Store secret manager. This is an admin tool for managing "
        "encrypted credentials (database passwords, API keys) stored in AWS SSM "
        "Parameter Store. All parameters live under the /conjure/ namespace. "
        "These secrets are referenced by other systems — tenant database configs "
        "in tenants.json use password_ssm paths, and data connections store "
        "password_ssm references instead of plain-text passwords. "
        "Build this as a simple CRUD table with inline editing."
    ),
    "hints": [
        "The 'value' field should use a password input — never display the actual secret value",
        "The 'name' field is the full SSM path (e.g. /conjure/db/demo/password) — read-only on edit",
        "IDs are pipe-encoded SSM paths (slashes replaced with |) — do not modify or display them directly, use the 'name' field for display",
        "When creating, if the name doesn't start with /conjure/ it will be prefixed automatically",
        "The 'last_modified' and 'type' fields are read-only metadata from AWS — display but don't allow editing",
        "On the create form, only show 'name', 'value', and 'description' fields",
        "On the edit form, show 'name' as read-only, and allow editing 'value' and 'description'",
    ],
}


def _get_client():
    return boto3.client("ssm")


def _encode_id(name: str) -> str:
    """Encode SSM param name to be URL-safe (replace / with |)."""
    return name.replace("/", "|")


def _decode_id(encoded: str) -> str:
    """Decode URL-safe ID back to SSM param name."""
    return encoded.replace("|", "/")


def list_all() -> list[dict]:
    """List all /conjure/* SSM parameters (values masked)."""
    client = _get_client()
    params = []
    paginator = client.get_paginator("describe_parameters")
    for page in paginator.paginate(
        ParameterFilters=[{"Key": "Name", "Option": "BeginsWith", "Values": ["/conjure/"]}]
    ):
        for p in page.get("Parameters", []):
            params.append({
                "id": _encode_id(p["Name"]),
                "name": p["Name"],
                "type": p.get("Type", ""),
                "last_modified": str(p.get("LastModifiedDate", "")),
                "description": p.get("Description", ""),
                "value": "",
            })
    return params


def create_param(data: dict) -> dict:
    """Create a new SSM SecureString parameter."""
    name = data.get("name", "").strip()
    value = data.get("value", "").strip()
    description = data.get("description", "").strip()

    if not name:
        raise ValueError("Parameter name is required")
    if not value:
        raise ValueError("Parameter value is required")
    if not name.startswith("/conjure/"):
        name = f"/conjure/{name}"

    client = _get_client()

    # Check if it already exists
    try:
        client.get_parameter(Name=name)
        raise ValueError(f"Parameter '{name}' already exists. Use update to change its value.")
    except client.exceptions.ParameterNotFound:
        pass

    client.put_parameter(
        Name=name,
        Value=value,
        Type="SecureString",
        Description=description,
    )

    # Clear the in-process cache so the new value is picked up
    from src.db import _ssm_cache
    _ssm_cache[name] = value

    return {"id": _encode_id(name), "name": name, "type": "SecureString", "description": description}


def update_param(row_id: str, data: dict) -> dict:
    """Update an existing SSM parameter's value or description."""
    client = _get_client()
    name = _decode_id(row_id)

    # Verify it exists
    try:
        client.get_parameter(Name=name)
    except client.exceptions.ParameterNotFound:
        raise ValueError(f"Parameter '{name}' not found")

    value = data.get("value", "").strip()
    description = data.get("description", "").strip()

    if not value:
        raise ValueError("Parameter value is required")

    kwargs = {
        "Name": name,
        "Value": value,
        "Type": "SecureString",
        "Overwrite": True,
    }
    if description:
        kwargs["Description"] = description

    client.put_parameter(**kwargs)

    # Update the in-process cache
    from src.db import _ssm_cache
    _ssm_cache[name] = value

    return {"id": _encode_id(name), "name": name, "type": "SecureString", "description": description}


def delete_param(row_id: str) -> bool:
    """Delete an SSM parameter."""
    client = _get_client()
    name = _decode_id(row_id)
    try:
        client.delete_parameter(Name=name)
    except client.exceptions.ParameterNotFound:
        raise ValueError(f"Parameter '{name}' not found")

    # Clear from in-process cache
    from src.db import _ssm_cache
    _ssm_cache.pop(name, None)

    return True
