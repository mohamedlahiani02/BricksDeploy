from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import responses as responses_lib

from deployer.artifact_manager import check_artifact_exists, upload_artifact
from deployer.utils.api_client import DatabricksClient

HOST = "https://adb-123456789.azuredatabricks.net"
REMOTE_PATH = "/Volumes/de_internship_data_source/default/jars/app-abc123.jar"
API_URL = f"{HOST}/api/2.0/fs/files{REMOTE_PATH}?overwrite=true"
HEAD_URL = f"{HOST}/api/2.0/fs/files{REMOTE_PATH}"


@pytest.fixture
def client():
    return DatabricksClient(host=HOST, token_provider=lambda: "test-token")


@pytest.fixture
def local_jar(tmp_path):
    jar = tmp_path / "app-abc123.jar"
    jar.write_bytes(b"fake jar binary content")
    return str(jar)


class TestUploadArtifact:
    @responses_lib.activate
    def test_upload_succeeds_and_returns_remote_path(self, client, local_jar):
        responses_lib.add(responses_lib.PUT, API_URL, status=200)

        result = upload_artifact(local_jar, REMOTE_PATH, client)

        assert result == REMOTE_PATH

    @responses_lib.activate
    def test_upload_adds_remote_path_to_uploaded_set(self, client, local_jar):
        responses_lib.add(responses_lib.PUT, API_URL, status=200)
        uploaded = set()

        upload_artifact(local_jar, REMOTE_PATH, client, uploaded)

        assert REMOTE_PATH in uploaded

    @responses_lib.activate
    def test_skips_upload_if_already_in_uploaded_set(self, client, local_jar):
        uploaded = {REMOTE_PATH}

        upload_artifact(local_jar, REMOTE_PATH, client, uploaded)

        assert len(responses_lib.calls) == 0

    @responses_lib.activate
    def test_skips_returns_correct_remote_path(self, client, local_jar):
        uploaded = {REMOTE_PATH}

        result = upload_artifact(local_jar, REMOTE_PATH, client, uploaded)

        assert result == REMOTE_PATH

    def test_raises_file_not_found_for_missing_local_file(self, client):
        with pytest.raises(FileNotFoundError, match="nonexistent.jar"):
            upload_artifact("/nonexistent/path/nonexistent.jar", REMOTE_PATH, client)

    @responses_lib.activate
    def test_content_type_header_is_octet_stream(self, client, local_jar):
        responses_lib.add(responses_lib.PUT, API_URL, status=200)

        upload_artifact(local_jar, REMOTE_PATH, client)

        assert (
            responses_lib.calls[0].request.headers["Content-Type"]
            == "application/octet-stream"
        )

    @responses_lib.activate
    def test_overwrite_param_in_url(self, client, local_jar):
        responses_lib.add(responses_lib.PUT, API_URL, status=200)

        upload_artifact(local_jar, REMOTE_PATH, client)

        assert "overwrite=true" in responses_lib.calls[0].request.url

    @responses_lib.activate
    def test_binary_content_sent_correctly(self, client, local_jar):
        responses_lib.add(responses_lib.PUT, API_URL, status=200)

        upload_artifact(local_jar, REMOTE_PATH, client)

        assert responses_lib.calls[0].request.body == b"fake jar binary content"

    @responses_lib.activate
    def test_second_upload_of_same_file_is_skipped(self, client, local_jar):
        responses_lib.add(responses_lib.PUT, API_URL, status=200)
        uploaded = set()

        upload_artifact(local_jar, REMOTE_PATH, client, uploaded)
        upload_artifact(local_jar, REMOTE_PATH, client, uploaded)

        assert len(responses_lib.calls) == 1

    @responses_lib.activate
    def test_two_different_files_both_uploaded(self, client, tmp_path):
        jar = tmp_path / "app.jar"
        jar.write_bytes(b"jar content")
        wheel = tmp_path / "promo.whl"
        wheel.write_bytes(b"wheel content")

        remote_jar = "/Volumes/catalog/default/jars/app.jar"
        remote_wheel = "/Volumes/catalog/default/wheels/promo.whl"

        responses_lib.add(
            responses_lib.PUT,
            f"{HOST}/api/2.0/fs/files{remote_jar}?overwrite=true",
            status=200,
        )
        responses_lib.add(
            responses_lib.PUT,
            f"{HOST}/api/2.0/fs/files{remote_wheel}?overwrite=true",
            status=200,
        )

        uploaded = set()
        upload_artifact(str(jar), remote_jar, client, uploaded)
        upload_artifact(str(wheel), remote_wheel, client, uploaded)

        assert len(responses_lib.calls) == 2
        assert remote_jar in uploaded
        assert remote_wheel in uploaded

    @responses_lib.activate
    def test_none_uploaded_set_does_not_crash(self, client, local_jar):
        responses_lib.add(responses_lib.PUT, API_URL, status=200)

        result = upload_artifact(local_jar, REMOTE_PATH, client, uploaded=None)

        assert result == REMOTE_PATH


class TestCheckArtifactExists:
    @responses_lib.activate
    def test_returns_true_when_file_exists(self, client):
        responses_lib.add(responses_lib.HEAD, HEAD_URL, status=200)

        assert check_artifact_exists(REMOTE_PATH, client) is True

    @responses_lib.activate
    def test_returns_false_when_file_not_found(self, client):
        responses_lib.add(responses_lib.HEAD, HEAD_URL, status=404)

        assert check_artifact_exists(REMOTE_PATH, client) is False

    @responses_lib.activate
    def test_raises_on_other_http_errors(self, client):
        responses_lib.add(responses_lib.HEAD, HEAD_URL, status=500)

        with pytest.raises(Exception):
            check_artifact_exists(REMOTE_PATH, client)
