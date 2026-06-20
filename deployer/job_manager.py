from deployer.utils.api_client import DatabricksClient
from deployer.utils.logger import get_logger

_logger = get_logger("deployer.job_manager")

_TAG_KEY = "deployer_job_id"
_MANAGED_BY_TAG = "managed_by"
_MANAGED_BY_VALUE = "deployer-engine"
_PAGE_LIMIT = 100


def find_job_by_tag(job_key: str, client: DatabricksClient) -> int | None:
    """Search all jobs for one tagged with deployer_job_id=job_key.

    Uses pagination and expand_tasks=false for efficiency.
    Raises RuntimeError if more than one job matches — duplicate state
    requires human intervention.

    Returns job_id if found, None if not found.
    """
    matches = []
    params = {"expand_tasks": "false", "limit": _PAGE_LIMIT}

    while True:
        response = client.get("/api/2.1/jobs/list", params=params)
        data = response.json()

        for job in data.get("jobs", []):
            tags = job.get("settings", {}).get("tags", {})
            if tags.get(_TAG_KEY) == job_key:
                matches.append(job["job_id"])
                if len(matches) > 1:
                    raise RuntimeError(
                        f"Found {len(matches)} jobs tagged with "
                        f"'{_TAG_KEY}={job_key}'. "
                        f"Duplicate state detected — remove the extra job "
                        f"manually before redeploying."
                    )

        if matches:
            break

        if not data.get("has_more", False):
            break

        params["page_token"] = data["next_page_token"]

    return matches[0] if matches else None


def _inject_tags(job_config: dict, job_key: str) -> dict:
    """Inject deployer management tags into job_config without mutating the original."""
    config = dict(job_config)
    existing_tags = dict(config.get("tags", {}))
    existing_tags[_TAG_KEY] = job_key
    existing_tags[_MANAGED_BY_TAG] = _MANAGED_BY_VALUE
    config["tags"] = existing_tags
    return config


def _create_job(job_config: dict, job_key: str, client: DatabricksClient) -> int:
    """Create a new job and return its job_id."""
    config = _inject_tags(job_config, job_key)
    response = client.post("/api/2.1/jobs/create", json=config)
    job_id = response.json()["job_id"]
    _logger.info(
        "Job created",
        extra={"job_key": job_key, "job_id": job_id},
    )
    return job_id


def _reset_job(
    job_id: int, job_config: dict, job_key: str, client: DatabricksClient
) -> None:
    """Reset an existing job with the new config."""
    config = _inject_tags(job_config, job_key)
    client.post(
        "/api/2.1/jobs/reset",
        json={"job_id": job_id, "new_settings": config},
    )
    _logger.info(
        "Job updated",
        extra={"job_key": job_key, "job_id": job_id},
    )


def delete_job(job_key: str, client: DatabricksClient) -> None:
    """Delete a Databricks job by its deployer_job_id tag.

    Args:
        job_key: Stable job identifier (tag value) to find and delete.
        client: Authenticated DatabricksClient instance.

    Raises:
        RuntimeError: If the job is not found or multiple matches exist.
    """
    job_id = find_job_by_tag(job_key, client)

    if job_id is None:
        raise RuntimeError(
            f"Cannot delete job '{job_key}': no job found with tag "
            f"'{_TAG_KEY}={job_key}'"
        )

    client.post("/api/2.1/jobs/delete", json={"job_id": job_id})

    _logger.info(
        "Job deleted",
        extra={"job_key": job_key, "job_id": job_id},
    )


def deploy_job(
    job_config: dict,
    job_key: str,
    client: DatabricksClient,
) -> int:
    """Create or update a Databricks job using tag-based idempotency.

    Looks up the job by its deployer_job_id tag. If found, resets it with
    the new config. If not found, creates it and applies the tag.

    Args:
        job_config: Fully rendered and validated job definition dict.
        job_key: Stable job identifier used as the idempotency tag value.
        client: Authenticated DatabricksClient instance.

    Returns:
        job_id of the created or updated job.

    Raises:
        RuntimeError: If more than one job is found with the same tag.
    """
    _logger.info(
        "Deploying job",
        extra={"job_key": job_key},
    )

    job_id = find_job_by_tag(job_key, client)

    if job_id is not None:
        _reset_job(job_id, job_config, job_key, client)
    else:
        job_id = _create_job(job_config, job_key, client)

    return job_id
