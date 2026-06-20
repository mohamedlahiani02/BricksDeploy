"""Integration test — clones the wheel test job, triggers and monitors it,
then deletes it.

Creates an exact clone of the existing "wheel test" job using the deployer's
job_manager, triggers it, monitors it to completion, then cleans up.

Requires environment variables:
    DATABRICKS_HOST, DATABRICKS_CLIENT_ID,
    DATABRICKS_CLIENT_SECRET, AZURE_TENANT_ID
"""

from deployer.auth_module import authenticate
from deployer.job_manager import find_job_by_tag, deploy_job
from deployer.trigger_monitor import trigger_and_monitor
from deployer.utils.logger import get_logger

_logger = get_logger("deployer.integration.trigger_monitor")

_JOB_NAME = "wheel_test_deployer_clone"

_JOB_CONFIG = {
    "name": "wheel test — deployer clone",
    "email_notifications": {"no_alert_for_skipped_runs": False},
    "webhook_notifications": {},
    "timeout_seconds": 0,
    "max_concurrent_runs": 1,
    "job_clusters": [
        {
            "job_cluster_key": "test_cluster",
            "new_cluster": {
                "policy_id": "00113BF124D5352C",
                "spark_version": "16.4.x-scala2.12",
                "node_type_id": "Standard_F4",
                "num_workers": 1,
                "custom_tags": {
                    "customer": "ga",
                    "sub_env": "dev",
                },
                "azure_attributes": {
                    "availability": "SPOT_AZURE",
                },
                "data_security_mode": "SINGLE_USER",
            },
        }
    ],
    "tasks": [
        {
            "task_key": "Test_wheel",
            "run_if": "ALL_SUCCESS",
            "job_cluster_key": "test_cluster",
            "python_wheel_task": {
                "package_name": "promo_metrics",
                "entry_point": "run_gold_metrics",
                "named_parameters": {
                    "silver_db": "de_internship_data_source.silver",
                    "gold_db": "de_internship_data_source.gold",
                },
            },
            "libraries": [
                {
                    "whl": "/Volumes/de_internship_data_source/default/wheels/"
                    "promo_metrics-0.2.0-py3-none-any.whl"
                }
            ],
            "timeout_seconds": 0,
            "email_notifications": {},
            "webhook_notifications": {},
        }
    ],
    "queue": {"enabled": True},
}


def test_clone_trigger_and_monitor_wheel_test_job():
    """Clone wheel test job, trigger it, monitor to completion, then delete."""
    client = authenticate()

    # Clean up stale job from a previous failed run (if any)
    stale_id = find_job_by_tag(_JOB_NAME, client)
    if stale_id is not None:
        _logger.info(
            "Deleting stale job from previous run",
            extra={"job_name": _JOB_NAME, "job_id": stale_id},
        )
        client.post("/api/2.1/jobs/delete", json={"job_id": stale_id})

    job_id = deploy_job(_JOB_CONFIG, _JOB_NAME, client)

    _logger.info(
        "Clone job deployed — triggering run",
        extra={"job_name": _JOB_NAME, "job_id": job_id},
    )

    run_id = trigger_and_monitor(
        job_id=job_id,
        client=client,
        poll_interval_pending=10,
        poll_interval_running=30,
        timeout_minutes=30,
    )

    assert isinstance(run_id, int)

    _logger.info(
        "Run completed successfully — cleaning up",
        extra={"job_id": job_id, "run_id": run_id},
    )

    client.post("/api/2.1/jobs/delete", json={"job_id": job_id})

    _logger.info(
        "Clone job deleted",
        extra={"job_name": _JOB_NAME, "job_id": job_id},
    )
