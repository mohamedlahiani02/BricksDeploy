from pathlib import Path

from requests import HTTPError

from deployer.utils.api_client import DatabricksClient
from deployer.utils.logger import get_logger

_logger = get_logger("deployer.artifact_manager")


def check_artifact_exists(remote_path: str, client: DatabricksClient) -> bool:
    """Check if a remote artifact exists on Databricks Volumes.

    Uses a HEAD request to the Files API — no data is downloaded.
    Returns True if the file exists, False if it returns 404.
    Raises on any other HTTP error.
    """
    try:
        client.head(f"/api/2.0/fs/files{remote_path}")
        return True
    except HTTPError as e:
        if e.response is not None and e.response.status_code == 404:
            return False
        raise


def upload_artifact(
    local_path: str,
    remote_path: str,
    client: DatabricksClient,
    uploaded: set | None = None,
) -> str:
    """Upload a local file to Databricks Unity Catalog Volumes via the Files API.

    Streams the file chunk-by-chunk — never loads the full binary into memory.
    Skips upload if remote_path was already uploaded in this run (deduplication).

    Args:
        local_path: Absolute path to the local file inside the container.
        remote_path: Full destination path in the volume,
                     e.g. /Volumes/catalog/default/jars/app.jar
        client: Authenticated DatabricksClient instance.
        uploaded: Shared set of already-uploaded remote paths within this run.
                  Pass the same set across all upload_artifact calls to deduplicate.

    Returns:
        remote_path — ready to use as ${jar_path} or ${wheel_path} in job configs.
    """
    if uploaded is None:
        uploaded = set()

    if remote_path in uploaded:
        _logger.info(
            "Skipping already uploaded artifact",
            extra={"remote_path": remote_path},
        )
        return remote_path

    local = Path(local_path)
    if not local.exists():
        raise FileNotFoundError(f"Local artifact not found: {local_path}")

    size_kb = round(local.stat().st_size / 1024, 1)

    _logger.info(
        "Uploading artifact",
        extra={
            "artifact_name": local.name,
            "size_kb": size_kb,
            "remote_path": remote_path,
        },
    )

    with local.open("rb") as f:
        client.put(
            f"/api/2.0/fs/files{remote_path}?overwrite=true",
            data=f,
            headers={"Content-Type": "application/octet-stream"},
        )

    _logger.info(
        "Artifact uploaded",
        extra={"artifact_name": local.name, "remote_path": remote_path},
    )

    uploaded.add(remote_path)
    return remote_path
