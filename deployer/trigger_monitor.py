import time

from deployer.utils.api_client import DatabricksClient
from deployer.utils.logger import get_logger

_logger = get_logger("deployer.trigger_monitor")

_TERMINAL_STATES = {"TERMINATED", "INTERNAL_ERROR", "SKIPPED"}
_PENDING_STATES = {"PENDING", "BLOCKED"}


class JobFailedError(RuntimeError):
    """ETL job terminated with a non-success result state."""

    pass


class JobSkippedError(RuntimeError):
    """Job run was skipped by Databricks."""

    pass


class InfrastructureError(RuntimeError):
    """Databricks INTERNAL_ERROR after all retries exhausted."""

    pass


def _trigger_run(job_id: int, client: DatabricksClient) -> int:
    """Trigger a job run and return the run_id."""
    response = client.post("/api/2.1/jobs/run-now", json={"job_id": job_id})
    run_id = response.json()["run_id"]
    _logger.info(
        "Job run triggered",
        extra={"job_id": job_id, "run_id": run_id},
    )
    return run_id


def _poll_run(run_id: int, client: DatabricksClient) -> dict:
    """Fetch the current state of a run."""
    response = client.get("/api/2.1/jobs/runs/get", params={"run_id": run_id})
    return response.json()


def _log_task_transitions(data: dict, task_states: dict, run_id: int) -> None:
    """Emit one log line per task whose life_cycle_state changed since last poll."""
    for task in data.get("tasks", []) or []:
        task_key = task.get("task_key", "<unknown>")
        state = task.get("state", {}) or {}
        current = state.get("life_cycle_state", "")
        result = state.get("result_state", "")
        msg = state.get("state_message", "")

        previous = task_states.get(task_key)
        if current == previous:
            continue

        extra = {
            "run_id": run_id,
            "task_key": task_key,
            "previous_state": previous,
            "life_cycle_state": current,
        }
        if result:
            extra["result_state"] = result
        if current == "TERMINATED":
            extra["setup_seconds"] = round(
                (task.get("setup_duration") or 0) / 1000.0, 1
            )
            extra["execution_seconds"] = round(
                (task.get("execution_duration") or 0) / 1000.0, 1
            )
        if msg and current in {"TERMINATED", "INTERNAL_ERROR", "SKIPPED"}:
            extra["state_message"] = msg

        _logger.info(
            f"Task {task_key}: {previous or 'NEW'} -> {current}"
            + (f" ({result})" if result else ""),
            extra=extra,
        )
        task_states[task_key] = current


def trigger_and_monitor(
    job_id: int,
    client: DatabricksClient,
    poll_interval_pending: int = 10,
    poll_interval_running: int = 30,
    timeout_minutes: int = 60,
    max_retries_on_internal_error: int = 2,
) -> int:
    """Trigger a Databricks job run and monitor it to completion.

    Polls the run status with dynamic intervals:
    - PENDING/BLOCKED: every poll_interval_pending seconds
    - RUNNING: every poll_interval_running seconds

    Raises TimeoutError if the run exceeds timeout_minutes.
    Retries automatically on INTERNAL_ERROR up to max_retries_on_internal_error.
    Includes state_message in all failure exceptions for CI/CD visibility.

    Args:
        job_id: Databricks job ID to trigger.
        client: Authenticated DatabricksClient instance.
        poll_interval_pending: Seconds between polls during cluster provisioning.
        poll_interval_running: Seconds between polls during task execution.
        timeout_minutes: Maximum minutes to wait before raising TimeoutError.
        max_retries_on_internal_error: Max automatic retries on INTERNAL_ERROR.

    Returns:
        run_id of the successful run.

    Raises:
        JobFailedError: Job terminated with FAILED or CANCELED result.
        JobSkippedError: Job run was skipped.
        InfrastructureError: INTERNAL_ERROR after all retries exhausted.
        TimeoutError: Run did not complete within timeout_minutes.
    """
    deadline = time.monotonic() + timeout_minutes * 60
    retries_left = max_retries_on_internal_error

    run_id = _trigger_run(job_id, client)
    task_states: dict = {}

    while True:
        if time.monotonic() > deadline:
            raise TimeoutError(
                f"Job run {run_id} did not complete within "
                f"{timeout_minutes} minutes."
            )

        data = _poll_run(run_id, client)
        _log_task_transitions(data, task_states, run_id)
        state = data.get("state", {})
        life_cycle_state = state.get("life_cycle_state", "")
        result_state = state.get("result_state", "")
        state_message = state.get("state_message", "")

        if life_cycle_state in _PENDING_STATES:
            _logger.info(
                "Waiting for cluster provisioning",
                extra={
                    "run_id": run_id,
                    "life_cycle_state": life_cycle_state,
                },
            )
            time.sleep(poll_interval_pending)
            continue

        if life_cycle_state == "RUNNING":
            _logger.info(
                "Job executing",
                extra={
                    "run_id": run_id,
                    "life_cycle_state": life_cycle_state,
                },
            )
            time.sleep(poll_interval_running)
            continue

        if life_cycle_state == "TERMINATED":
            if result_state == "SUCCESS":
                _logger.info(
                    "Job completed successfully",
                    extra={"run_id": run_id, "result_state": result_state},
                )
                return run_id

            raise JobFailedError(
                f"Job run {run_id} terminated with result '{result_state}': "
                f"{state_message}"
            )

        if life_cycle_state == "INTERNAL_ERROR":
            if retries_left > 0:
                retries_left -= 1
                _logger.warning(
                    "INTERNAL_ERROR — retrying run",
                    extra={
                        "job_id": job_id,
                        "failed_run_id": run_id,
                        "retries_left": retries_left,
                        "state_message": state_message,
                    },
                )
                run_id = _trigger_run(job_id, client)
                task_states = {}
                continue

            raise InfrastructureError(
                f"Job run {run_id} hit INTERNAL_ERROR after all retries "
                f"exhausted: {state_message}"
            )

        if life_cycle_state == "SKIPPED":
            raise JobSkippedError(f"Job run {run_id} was skipped: {state_message}")

        _logger.warning(
            "Unknown life_cycle_state — continuing to poll",
            extra={"run_id": run_id, "life_cycle_state": life_cycle_state},
        )
        time.sleep(poll_interval_pending)
