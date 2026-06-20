"""Integration test — uploads a dummy artifact to Databricks Unity Catalog Volumes.

Creates a small test file at runtime, uploads it to the volume via the Files API,
verifies the upload succeeded, then deletes it. No local file mounting required.

Requires environment variables:
    DATABRICKS_HOST, DATABRICKS_CLIENT_ID,
    DATABRICKS_CLIENT_SECRET, AZURE_TENANT_ID
"""

from deployer.artifact_manager import check_artifact_exists, upload_artifact
from deployer.auth_module import authenticate
from deployer.utils.logger import get_logger

_logger = get_logger("deployer.integration.artifact")

REMOTE_PATH = (
    "/Volumes/de_internship_data_source/default/jars/"
    "deployer_engine_test_artifact.bin"
)


def test_upload_artifact_to_databricks_volume(tmp_path):
    """Create a dummy file, upload to Unity Catalog Volumes, verify, then delete."""
    dummy_file = tmp_path / "deployer_engine_test_artifact.bin"
    dummy_file.write_bytes(b"deployer-engine integration test artifact")

    client = authenticate()
    uploaded = set()

    remote_path = upload_artifact(str(dummy_file), REMOTE_PATH, client, uploaded)

    assert remote_path == REMOTE_PATH
    assert REMOTE_PATH in uploaded

    _logger.info(
        "Test artifact uploaded successfully — cleaning up",
        extra={"remote_path": remote_path},
    )

    # Verify check_artifact_exists returns True for the uploaded file
    assert check_artifact_exists(REMOTE_PATH, client) is True

    _logger.info(
        "check_artifact_exists confirmed file is present",
        extra={"remote_path": remote_path},
    )

    delete_response = client.delete(f"/api/2.0/fs/files{REMOTE_PATH}")
    assert delete_response.status_code in (200, 204)

    # Verify check_artifact_exists returns False after deletion
    assert check_artifact_exists(REMOTE_PATH, client) is False

    _logger.info(
        "Test artifact deleted — check_artifact_exists confirmed gone",
        extra={"remote_path": remote_path},
    )
