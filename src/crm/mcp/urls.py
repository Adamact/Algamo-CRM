"""Where the Claude connector lives (#391). Everything is under APP_BASE_URL:

    /api/mcp                                              the MCP endpoint (the resource)
    /api/mcp/oauth                                        the OAuth issuer
    /api/mcp/oauth/{authorize,token,register,revoke}      its endpoints
    /.well-known/oauth-protected-resource/api/mcp         RFC 9728 metadata
    /.well-known/oauth-authorization-server/api/mcp/oauth RFC 8414 metadata
    /connect/claude?request=...                           the consent page (the SPA)

The issuer has a path, so its endpoints stay under /api (proxied to the API) and never
collide with the SPA's routes.
"""

from urllib.parse import urlencode, urlsplit

from crm.core.config import Settings

MCP_PATH = "/api/mcp"
ISSUER_PATH = "/api/mcp/oauth"
CONSENT_PATH = "/connect/claude"
PROTECTED_RESOURCE_METADATA = "/.well-known/oauth-protected-resource"
AUTHORIZATION_SERVER_METADATA = "/.well-known/oauth-authorization-server"


def resource_url(settings: Settings) -> str:
    return settings.app_base_url + MCP_PATH


def issuer_url(settings: Settings) -> str:
    return settings.app_base_url + ISSUER_PATH


def consent_url(settings: Settings, request_token: str) -> str:
    return f"{settings.app_base_url}{CONSENT_PATH}?{urlencode({'request': request_token})}"


def same_resource(given: str, ours: str) -> bool:
    """RFC 8707 resource indicators compared as URLs: scheme and host case-insensitive,
    the default port spelled or not, a trailing slash aside."""

    def key(url: str) -> tuple[str, str, int | None, str]:
        parts = urlsplit(url.strip())
        scheme = parts.scheme.lower()
        try:
            port = parts.port or {"https": 443, "http": 80}.get(scheme)
        except ValueError:
            return ("", "", None, url)
        return (scheme, (parts.hostname or "").lower(), port, parts.path.rstrip("/"))

    return key(given) == key(ours) and not urlsplit(given).query
