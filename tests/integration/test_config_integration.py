"""Integration test — renders a real job config and validates it against Databricks.

Authenticates with real credentials, renders the wheel_test job config via
config_manager, creates the job on Databricks, asserts it was accepted,
then immediately deletes it.

Requires environment variables:
    DATABRICKS_HOST, DATABRICKS_CLIENT_ID,
    DATABRICKS_CLIENT_SECRET, AZURE_TENANT_ID
"""

import os
from pathlib import Path

from deployer.auth_module import authenticate
from deployer.config_manager import validate_configs
from deployer.utils.logger import get_logger

_logger = get_logger("deployer.integration.config")

FIXTURES_DIR = Path(__file__).parent.parent / "fixtures"
CONFIGS_BASE = str(FIXTURES_DIR / "configs")
SCHEMA_PATH = str(FIXTURES_DIR / "json_job_validation" / "job_schema.json")


def test_config_manager_renders_and_creates_real_job():
    """Render wheel_test job config and create it on Databricks, then delete it."""
    real_host = os.environ["DATABRICKS_HOST"]

    configs = validate_configs(
        env="dev",
        job="wheel_test",
        configs_base_path=CONFIGS_BASE,
        schema_path=SCHEMA_PATH,
    )

    assert len(configs) == 1
    config = configs[0]
    assert config["job_name"] == "wheel_test"

    job_config = config["job_config"]
    assert job_config["name"] == "wheel_test_deployer_engine"
    assert job_config["tasks"][0]["python_wheel_task"]["package_name"] == "promo_metrics"

    named_params = job_config["tasks"][0]["python_wheel_task"]["named_parameters"]
    assert named_params["silver_db"] == "de_internship_data_source.silver"
    assert named_params["gold_db"] == "de_internship_data_source.gold"

    client = authenticate()

    _logger.info(
        "Creating test job on Databricks",
        extra={"job_name": job_config["name"], "host": real_host},
    )

    create_response = client.post("/api/2.1/jobs/create", json=job_config)
    assert create_response.status_code == 200
    job_id = create_response.json()["job_id"]
    assert isinstance(job_id, int)

    _logger.info(
        "Job created successfully",
        extra={"job_name": job_config["name"], "job_id": job_id},
    )

    delete_response = client.post("/api/2.1/jobs/delete", json={"job_id": job_id})
    assert delete_response.status_code == 200

    _logger.info(
        "Test job deleted",
        extra={"job_name": job_config["name"], "job_id": job_id},
    )
