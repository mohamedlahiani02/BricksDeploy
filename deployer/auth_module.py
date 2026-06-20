import os
from typing import Optional

import msal

from deployer.utils.api_client import DatabricksClient
from deployer.utils.logger import get_logger

_logger = get_logger("deployer.auth")

_DATABRICKS_SCOPE = "2ff814a6-3304-4ab8-85cb-cd0e6f879c1d/.default"

_REQUIRED_ENV_VARS = [
    "DATABRICKS_HOST",
    "DATABRICKS_CLIENT_ID",
    "DATABRICKS_CLIENT_SECRET",
    "AZURE_TENANT_ID",
]

_msal_app: Optional[msal.ConfidentialClientApplication] = None


class MissingConfigurationError(ValueError):
    """Raised when a required environment variable is missing."""

    pass


def _load_env_vars() -> dict[str, str]:
    """Read and validate all required environment variables.

    Raises MissingConfigurationError immediately if any variable is missing.
    """
    missing = [var for var in _REQUIRED_ENV_VARS if not os.environ.get(var)]

    if missing:
        raise MissingConfigurationError(
            f"Missing required environment variables: {', '.join(missing)}"
        )

    return {var: os.environ[var] for var in _REQUIRED_ENV_VARS}


def _get_msal_app(
    client_id: str,
    client_secret: str,
    tenant_id: str,
) -> msal.ConfidentialClientApplication:
    """Return the singleton MSAL app, creating it on first call.

    Reusing the same instance preserves MSAL's internal token cache,
    so expired tokens are refreshed automatically without re-authenticating.
    """
    global _msal_app

    if _msal_app is None:
        authority = f"https://login.microsoftonline.com/{tenant_id}"
        _msal_app = msal.ConfidentialClientApplication(
            client_id=client_id,
            client_credential=client_secret,
            authority=authority,
        )

    return _msal_app


def _make_token_provider(
    client_id: str,
    client_secret: str,
    tenant_id: str,
) -> callable:
    """Return a callable that always provides a valid Bearer token.

    The callable is passed to DatabricksClient and invoked before every
    request. MSAL returns the cached token if still valid, or fetches a
    new one transparently when it expires.
    """
    app = _get_msal_app(client_id, client_secret, tenant_id)

    def token_provider() -> str:
        result = app.acquire_token_for_client(scopes=[_DATABRICKS_SCOPE])

        if "access_token" not in result:
            error = result.get("error", "unknown_error")
            description = result.get("error_description", "no description")
            raise RuntimeError(
                f"Failed to acquire token from Azure AD: {error} — {description}"
            )

        return result["access_token"]

    return token_provider


def authenticate() -> DatabricksClient:
    """Authenticate with Azure AD and return a configured DatabricksClient.

    Reads credentials from environment variables, builds an MSAL token
    provider, and returns a client that refreshes its token automatically.

    Raises:
        MissingConfigurationError: if any required environment variable is missing.
        RuntimeError: if Azure AD does not return a valid token.
    """
    _logger.info("Starting authentication", extra={"operation": "authenticate"})

    env = _load_env_vars()

    token_provider = _make_token_provider(
        client_id=env["DATABRICKS_CLIENT_ID"],
        client_secret=env["DATABRICKS_CLIENT_SECRET"],
        tenant_id=env["AZURE_TENANT_ID"],
    )

    _logger.info(
        "Authentication successful",
        extra={"operation": "authenticate", "host": env["DATABRICKS_HOST"]},
    )

    return DatabricksClient(host=env["DATABRICKS_HOST"], token_provider=token_provider)
