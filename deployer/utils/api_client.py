from typing import Callable

import requests

from deployer.utils.logger import get_logger, retry_with_backoff

_logger = get_logger("deployer.api_client")

_DEFAULT_TIMEOUT = 30


class DatabricksClient:
    """HTTP wrapper for the Databricks REST API.

    All HTTP communication goes through this class.
    Handles authentication, logging, and retries centrally.

    Accepts a token_provider callable instead of a static token string.
    The provider is called before every request so MSAL can return a
    cached token or transparently refresh an expired one.
    """

    def __init__(self, host: str, token_provider: Callable[[], str]) -> None:
        self._host = host.rstrip("/")
        self._token_provider = token_provider
        self._session = requests.Session()
        self._session.headers.update(
            {
                "User-Agent": "deployer-engine/1.0",
                "Content-Type": "application/json",
            }
        )

    def _build_url(self, path: str) -> str:
        if not path.startswith("/"):
            path = f"/{path}"
        return f"{self._host}{path}"

    def _request(self, method: str, path: str, **kwargs) -> requests.Response:
        kwargs.setdefault("timeout", _DEFAULT_TIMEOUT)
        url = self._build_url(path)

        self._session.headers["Authorization"] = f"Bearer {self._token_provider()}"

        _logger.info(
            "API request",
            extra={"method": method, "path": path},
        )

        response = self._session.request(method, url, **kwargs)

        _logger.info(
            "API response",
            extra={
                "method": method,
                "path": path,
                "status_code": response.status_code,
                "elapsed_ms": round(response.elapsed.total_seconds() * 1000),
            },
        )

        if not response.ok:
            _logger.error(
                "API error",
                extra={
                    "method": method,
                    "path": path,
                    "status_code": response.status_code,
                    "response_body": response.text,
                },
            )
        response.raise_for_status()
        return response

    @retry_with_backoff()
    def head(self, path: str, **kwargs) -> requests.Response:
        return self._request("HEAD", path, **kwargs)

    @retry_with_backoff()
    def get(self, path: str, **kwargs) -> requests.Response:
        return self._request("GET", path, **kwargs)

    def post(self, path: str, **kwargs) -> requests.Response:
        return self._request("POST", path, **kwargs)

    @retry_with_backoff()
    def put(self, path: str, **kwargs) -> requests.Response:
        return self._request("PUT", path, **kwargs)

    @retry_with_backoff()
    def patch(self, path: str, **kwargs) -> requests.Response:
        return self._request("PATCH", path, **kwargs)

    def delete(self, path: str, **kwargs) -> requests.Response:
        return self._request("DELETE", path, **kwargs)
