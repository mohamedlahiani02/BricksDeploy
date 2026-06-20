"""Integration test — creates, updates, and deletes a real Databricks job
using tag-based idempotency.

Requires environment variables:
    DATABRICKS_HOST, DATABRICKS_CLIENT_ID,
    DATABRICKS_CLIENT_SECRET, AZURE_TENANT_ID
"""

from pathlib import Path

from deployer.auth_module import authenticate
from deployer.config_manager import validate_configs
from deployer.job_manager import deploy_job, find_job_by_tag
from deployer.utils.logger import get_logger

_logger = get_logger("deployer.integration.job_manager")

FIXTURES_DIR = Path(__file__).parent.parent / "fixtures"
CONFIGS_BASE = str(FIXTURES_DIR / "configs")
SCHEMA_PATH = str(FIXTURES_DIR / "json_job_validation" / "job_schema.json")


def test_deploy_job_create_then_reset():
    """Deploy wheel_test job twice — first call creates, second call resets."""
    client = authenticate()

    configs = validate_configs(
        env="dev",
        job="wheel_test",
        configs_base_path=CONFIGS_BASE,
        schema_path=SCHEMA_PATH,
    )
    job_config = configs[0]["job_config"]
    job_name = configs[0]["job_name"]

    # First deploy — should CREATE
    job_id = deploy_job(job_config, job_name, client)
    assert isinstance(job_id, int)

    _logger.info(
        "Job created on first deploy",
        extra={"job_name": job_name, "job_id": job_id},
    )

    # Second deploy — should RESET (same job_id returned)
    job_id_second = deploy_job(job_config, job_name, client)
    assert job_id_second == job_id

    _logger.info(
        "Job reset on second deploy",
        extra={"job_name": job_name, "job_id": job_id_second},
    )

    # Cleanup
    client.post("/api/2.1/jobs/delete", json={"job_id": job_id})

    _logger.info(
        "Test job deleted",
        extra={"job_name": job_name, "job_id": job_id},
    )


_JOB_KEY = "deployer_rename_test"

_SIMPLE_CONFIG = {
    "name": "Original Display Name",
    "tasks": [
        {
            "task_key": "t1",
            "notebook_task": {
                "notebook_path": "/Users/mohamed.lahiani@cognira.com/dummy",
                "source": "WORKSPACE",
            },
            "existing_cluster_id": "0223-111904-7yrsod1c",
        }
    ],
    "tags": {"project": "deployer-test"},
}


def test_rename_display_name_keeps_same_job():
    """Deploy with job_key, rename display name, verify same job_id (no duplicate)."""
    client = authenticate()

    # Clean up stale job from a previous failed run
    stale_id = find_job_by_tag(_JOB_KEY, client)
    if stale_id is not None:
        client.post("/api/2.1/jobs/delete", json={"job_id": stale_id})

    # Deploy with original display name
    job_id_1 = deploy_job(_SIMPLE_CONFIG, _JOB_KEY, client)
    assert isinstance(job_id_1, int)

    _logger.info(
        "Job created with original name",
        extra={"job_key": _JOB_KEY, "job_id": job_id_1},
    )

    # Deploy again with DIFFERENT display name but SAME job_key
    renamed_config = dict(_SIMPLE_CONFIG)
    renamed_config["name"] = "Renamed Display Name"
    job_id_2 = deploy_job(renamed_config, _JOB_KEY, client)

    # Must be the same job — no duplicate created
    assert job_id_2 == job_id_1

    _logger.info(
        "Job updated with new name — same job_id, no duplicate",
        extra={"job_key": _JOB_KEY, "job_id": job_id_2},
    )

    # Verify the display name actually changed
    response = client.get("/api/2.1/jobs/get", params={"job_id": job_id_2})
    actual_name = response.json()["settings"]["name"]
    assert actual_name == "Renamed Display Name"

    _logger.info(
        "Display name verified on workspace",
        extra={"actual_name": actual_name},
    )

    # Cleanup
    client.post("/api/2.1/jobs/delete", json={"job_id": job_id_1})

    _logger.info(
        "Test job deleted",
        extra={"job_key": _JOB_KEY, "job_id": job_id_1},
    )
