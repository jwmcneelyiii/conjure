"""Config templates for each connection type.
Defines what fields the admin UI should render when creating/editing a connection.
"""

TEMPLATES = {
    "postgres": {
        "label": "PostgreSQL",
        "fields": [
            {"key": "host", "label": "Host", "type": "text", "required": True, "placeholder": "localhost"},
            {"key": "port", "label": "Port", "type": "text", "default": "5432"},
            {"key": "database", "label": "Database", "type": "text", "required": True},
            {"key": "username", "label": "Username", "type": "text", "required": True},
            {"key": "password", "label": "Password", "type": "password", "required": True, "secret": True},
            {"key": "schema", "label": "Schema", "type": "text", "placeholder": "all schemas", "help": "Limit to a single schema (optional)"},
        ],
    },
    "api": {
        "label": "REST API",
        "fields": [
            {"key": "base_url", "label": "Base URL", "type": "text", "required": True, "placeholder": "https://api.example.com"},
            {"key": "path_template", "label": "Path Template", "type": "text", "default": "/{table}", "help": "Use {schema} and {table} as placeholders"},
            {"key": "bearer_token", "label": "Bearer Token", "type": "password", "secret": True},
            {"key": "api_key_header", "label": "API Key Header", "type": "text", "placeholder": "X-API-Key"},
            {"key": "api_key", "label": "API Key", "type": "password", "secret": True},
        ],
    },
    "aws": {
        "label": "AWS Service",
        "fields": [
            {"key": "region", "label": "Region", "type": "text", "default": "us-west-2"},
            {"key": "profile", "label": "AWS Profile", "type": "text", "placeholder": "default"},
            {"key": "service", "label": "Service", "type": "select", "required": True, "options": [
                {"value": "bedrock", "label": "Bedrock (Foundation Models)"},
                {"value": "s3", "label": "S3 (Object Storage)"},
                {"value": "dynamodb", "label": "DynamoDB"},
            ]},
        ],
    },
    "script": {
        "label": "Python Script",
        "fields": [
            {"key": "module", "label": "Module Path", "type": "text", "required": True,
             "placeholder": "src.scripts.my_script", "help": "Python module path (dot notation)"},
            {"key": "function", "label": "Function Name", "type": "text", "default": "list_all",
             "help": "Function that returns a list of dicts"},
        ],
    },
    "odata": {
        "label": "OData Service",
        "fields": [
            {"key": "service_url", "label": "Service URL", "type": "text", "required": True,
             "placeholder": "https://services.odata.org/V4/Northwind/Northwind.svc",
             "help": "Root URL of the OData service (no trailing /$metadata)"},
            {"key": "username", "label": "Username", "type": "text",
             "help": "For HTTP Basic auth (e.g. a FileMaker account name)"},
            {"key": "password", "label": "Password", "type": "password", "secret": True,
             "help": "Sent with the username as HTTP Basic auth"},
            {"key": "bearer_token", "label": "Bearer Token", "type": "password", "secret": True,
             "help": "Optional. Used instead of Basic auth; sent as Authorization: Bearer <token>"},
            {"key": "verify_ssl", "label": "Verify TLS Certificate", "type": "select", "default": "true",
             "options": [
                 {"value": "true", "label": "Yes (required certificate)"},
                 {"value": "false", "label": "No (allow self-signed — on-prem servers)"},
             ],
             "help": "Set to No only for on-prem servers with self-signed certificates"},
        ],
    },
    "mcp": {
        "label": "MCP Server",
        "fields": [
            {"key": "url", "label": "Server URL", "type": "text", "required": True,
             "placeholder": "http://127.0.0.1:8901/mcp",
             "help": "Streamable HTTP endpoint of the MCP server"},
            {"key": "auth_token", "label": "Bearer Token", "type": "password", "secret": True,
             "help": "Optional. Sent as Authorization: Bearer <token>"},
        ],
    },
}
