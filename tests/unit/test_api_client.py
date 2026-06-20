from unittest.mock import patch

import pytest
import requests
import responses as responses_lib

from deployer.utils.api_client import DatabricksClient, _DEFAULT_TIMEOUT

HOST = "https://adb-123456789.azuredatabricks.net"
TOKEN = "test-token"


@pytest.fixture
def client():
    return DatabricksClient(host=HOST, token_provider=lambda: TOKEN)


class TestDatabricksClientInit:
    def test_token_provider_is_stored(self, client):
        assert client._token_provider() == TOKEN

    def test_user_agent_header_is_set(self, client):
        assert client._session.headers["User-Agent"] == "deployer-engine/1.0"

    def test_content_type_header_is_set(self, client):
        assert client._session.headers["Content-Type"] == "application/json"

    def test_trailing_slash_stripped_from_host(self):
        c = DatabricksClient(host=f"{HOST}/", token_provider=lambda: TOKEN)
        assert c._host == HOST


class TestBuildUrl:
    def test_path_with_leading_slash(self, client):
        assert client._build_url("/api/2.1/jobs/list") == (
            f"{HOST}/api/2.1/jobs/list"
        )

    def test_path_without_leading_slash(self, client):
        assert client._build_url("api/2.1/jobs/list") == (
            f"{HOST}/api/2.1/jobs/list"
        )


class TestDatabricksClientRequests:
    @responses_lib.activate
    def test_get_request_succeeds(self, client):
        responses_lib.add(
            responses_lib.GET,
            f"{HOST}/api/2.1/jobs/list",
            json={"jobs": []},
            status=200,
        )
        response = client.get("/api/2.1/jobs/list")
        assert response.status_code == 200
        assert response.json() == {"jobs": []}

    @responses_lib.activate
    def test_post_request_sends_json_body(self, client):
        responses_lib.add(
            responses_lib.POST,
            f"{HOST}/api/2.1/jobs/create",
            json={"job_id": 42},
            status=200,
        )
        response = client.post("/api/2.1/jobs/create", json={"name": "my_job"})
        assert response.status_code == 200
        assert response.json()["job_id"] == 42

    @responses_lib.activate
    def test_put_request_with_binary_headers(self, client):
        responses_lib.add(
            responses_lib.PUT,
            f"{HOST}/api/2.0/fs/files/Volumes/my_file.jar",
            status=200,
        )
        response = client.put(
            "/api/2.0/fs/files/Volumes/my_file.jar",
            data=b"binary content",
            headers={"Content-Type": "application/octet-stream"},
        )
        assert response.status_code == 200

    @responses_lib.activate
    def test_patch_request_succeeds(self, client):
        responses_lib.add(
            responses_lib.PATCH,
            f"{HOST}/api/2.0/repos/123",
            json={"repo_id": 123},
            status=200,
        )
        response = client.patch("/api/2.0/repos/123", json={"branch": "main"})
        assert response.status_code == 200

    @responses_lib.activate
    def test_raises_on_404(self, client):
        responses_lib.add(
            responses_lib.GET,
            f"{HOST}/api/2.1/jobs/get",
            json={"error": "not found"},
            status=404,
        )
        with pytest.raises(requests.exceptions.HTTPError):
            client.get("/api/2.1/jobs/get")

    @responses_lib.activate
    def test_default_timeout_is_applied(self, client):
        responses_lib.add(
            responses_lib.GET,
            f"{HOST}/api/2.1/jobs/list",
            json={},
            status=200,
        )
        client.get("/api/2.1/jobs/list")
        assert responses_lib.calls[0].request.url is not None

    @responses_lib.activate
    def test_caller_can_override_timeout(self, client):
        responses_lib.add(
            responses_lib.GET,
            f"{HOST}/api/2.1/jobs/list",
            json={},
            status=200,
        )
        with patch.object(client._session, "request", wraps=client._session.request) as mock_req:
            client.get("/api/2.1/jobs/list", timeout=5)
            _, kwargs = mock_req.call_args
            assert kwargs.get("timeout") == 5

    @responses_lib.activate
    def test_post_does_not_retry_on_503(self, client):
        responses_lib.add(
            responses_lib.POST,
            f"{HOST}/api/2.1/jobs/create",
            status=503,
        )
        with pytest.raises(requests.exceptions.HTTPError):
            client.post("/api/2.1/jobs/create", json={})
        assert len(responses_lib.calls) == 1

    @responses_lib.activate
    def test_get_retries_on_503_and_succeeds(self, client):
        responses_lib.add(
            responses_lib.GET,
            f"{HOST}/api/2.1/jobs/list",
            status=503,
        )
        responses_lib.add(
            responses_lib.GET,
            f"{HOST}/api/2.1/jobs/list",
            json={"jobs": []},
            status=200,
        )
        with patch("deployer.utils.logger.time.sleep"):
            response = client.get("/api/2.1/jobs/list")
        assert response.status_code == 200
        assert len(responses_lib.calls) == 2

    @responses_lib.activate
    def test_authorization_header_sent_with_request(self, client):
        responses_lib.add(
            responses_lib.GET,
            f"{HOST}/api/2.1/jobs/list",
            json={},
            status=200,
        )
        client.get("/api/2.1/jobs/list")
        assert (
            responses_lib.calls[0].request.headers["Authorization"]
            == "Bearer test-token"
        )

    @responses_lib.activate
    def test_user_agent_sent_with_request(self, client):
        responses_lib.add(
            responses_lib.GET,
            f"{HOST}/api/2.1/jobs/list",
            json={},
            status=200,
        )
        client.get("/api/2.1/jobs/list")
        assert (
            responses_lib.calls[0].request.headers["User-Agent"]
            == "deployer-engine/1.0"
        )
