import os
from unittest.mock import MagicMock, patch

import pytest

from deployer.auth_module import (
    MissingConfigurationError,
    authenticate,
)
from deployer.utils.api_client import DatabricksClient

_ENV = {
    "DATABRICKS_HOST": "https://adb-123456789.azuredatabricks.net",
    "DATABRICKS_CLIENT_ID": "test-client-id",
    "DATABRICKS_CLIENT_SECRET": "test-client-secret",
    "AZURE_TENANT_ID": "test-tenant-id",
}

_VALID_TOKEN_RESPONSE = {"access_token": "eyJ0test"}
_FAILED_TOKEN_RESPONSE = {
    "error": "invalid_client",
    "error_description": "Invalid client secret",
}


@pytest.fixture(autouse=True)
def reset_msal_singleton():
    """Reset the module-level MSAL singleton between tests."""
    import deployer.auth_module as auth_module

    auth_module._msal_app = None
    yield
    auth_module._msal_app = None


class TestAuthenticate:
    def _mock_msal(self, token_response):
        mock_app = MagicMock()
        mock_app.acquire_token_for_client.return_value = token_response
        return patch(
            "deployer.auth_module.msal.ConfidentialClientApplication",
            return_value=mock_app,
        )

    def test_returns_databricks_client(self):
        with patch.dict(os.environ, _ENV):
            with self._mock_msal(_VALID_TOKEN_RESPONSE):
                client = authenticate()
        assert isinstance(client, DatabricksClient)

    def test_client_has_correct_host(self):
        with patch.dict(os.environ, _ENV):
            with self._mock_msal(_VALID_TOKEN_RESPONSE):
                client = authenticate()
        assert client._host == _ENV["DATABRICKS_HOST"]

    def test_token_provider_returns_access_token(self):
        with patch.dict(os.environ, _ENV):
            with self._mock_msal(_VALID_TOKEN_RESPONSE):
                client = authenticate()
        assert client._token_provider() == "eyJ0test"

    def test_msal_called_with_correct_authority(self):
        with patch.dict(os.environ, _ENV):
            with self._mock_msal(_VALID_TOKEN_RESPONSE) as mock_msal:
                authenticate()
        mock_msal.assert_called_once_with(
            client_id=_ENV["DATABRICKS_CLIENT_ID"],
            client_credential=_ENV["DATABRICKS_CLIENT_SECRET"],
            authority=(
                f"https://login.microsoftonline.com/{_ENV['AZURE_TENANT_ID']}"
            ),
        )

    def test_msal_called_with_databricks_scope(self):
        with patch.dict(os.environ, _ENV):
            with self._mock_msal(_VALID_TOKEN_RESPONSE) as mock_msal:
                client = authenticate()
                client._token_provider()
        mock_msal.return_value.acquire_token_for_client.assert_called_with(
            scopes=["2ff814a6-3304-4ab8-85cb-cd0e6f879c1d/.default"]
        )

    def test_msal_app_is_reused_across_calls(self):
        with patch.dict(os.environ, _ENV):
            with self._mock_msal(_VALID_TOKEN_RESPONSE) as mock_msal:
                authenticate()
                authenticate()
        assert mock_msal.call_count == 1

    def test_raises_missing_configuration_error_when_host_missing(self):
        env = {k: v for k, v in _ENV.items() if k != "DATABRICKS_HOST"}
        with patch.dict(os.environ, env, clear=True):
            with pytest.raises(MissingConfigurationError, match="DATABRICKS_HOST"):
                authenticate()

    def test_raises_missing_configuration_error_when_client_id_missing(self):
        env = {k: v for k, v in _ENV.items() if k != "DATABRICKS_CLIENT_ID"}
        with patch.dict(os.environ, env, clear=True):
            with pytest.raises(MissingConfigurationError, match="DATABRICKS_CLIENT_ID"):
                authenticate()

    def test_error_lists_all_missing_vars(self):
        with patch.dict(os.environ, {}, clear=True):
            with pytest.raises(MissingConfigurationError) as exc_info:
                authenticate()
        for var in _ENV:
            assert var in str(exc_info.value)

    def test_missing_configuration_error_is_value_error(self):
        with patch.dict(os.environ, {}, clear=True):
            with pytest.raises(ValueError):
                authenticate()

    def test_raises_runtime_error_when_token_missing(self):
        with patch.dict(os.environ, _ENV):
            with self._mock_msal(_FAILED_TOKEN_RESPONSE):
                client = authenticate()
                with pytest.raises(RuntimeError, match="Failed to acquire token"):
                    client._token_provider()

    def test_runtime_error_includes_azure_error_description(self):
        with patch.dict(os.environ, _ENV):
            with self._mock_msal(_FAILED_TOKEN_RESPONSE):
                client = authenticate()
                with pytest.raises(RuntimeError, match="invalid_client"):
                    client._token_provider()
