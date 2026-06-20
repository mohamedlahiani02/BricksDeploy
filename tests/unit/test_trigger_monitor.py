from unittest.mock import patch

import pytest
import responses as responses_lib

from deployer.trigger_monitor import (
    InfrastructureError,
    JobFailedError,
    JobSkippedError,
    trigger_and_monitor,
)
from deployer.utils.api_client import DatabricksClient

HOST = "https://adb-123456789.azuredatabricks.net"
RUN_NOW_URL = f"{HOST}/api/2.1/jobs/run-now"
RUNS_GET_URL = f"{HOST}/api/2.1/jobs/runs/get"
JOB_ID = 123
RUN_ID = 456


@pytest.fixture
def client():
    return DatabricksClient(host=HOST, token_provider=lambda: "test-token")


def _run_state(life_cycle_state, result_state="", state_message=""):
    return {
        "state": {
            "life_cycle_state": life_cycle_state,
            "result_state": result_state,
            "state_message": state_message,
        }
    }


def _trigger_response(run_id=RUN_ID):
    return {"run_id": run_id}


class TestTriggerAndMonitor:
    @responses_lib.activate
    def test_successful_run_returns_run_id(self, client):
        responses_lib.add(
            responses_lib.POST, RUN_NOW_URL,
            json=_trigger_response(),
            status=200,
        )
        responses_lib.add(
            responses_lib.GET, RUNS_GET_URL,
            json=_run_state("TERMINATED", "SUCCESS"),
            status=200,
        )
        with patch("deployer.trigger_monitor.time.sleep"):
            result = trigger_and_monitor(JOB_ID, client)
        assert result == RUN_ID

    @responses_lib.activate
    def test_pending_then_running_then_success(self, client):
        responses_lib.add(
            responses_lib.POST, RUN_NOW_URL,
            json=_trigger_response(),
            status=200,
        )
        responses_lib.add(
            responses_lib.GET, RUNS_GET_URL,
            json=_run_state("PENDING"),
            status=200,
        )
        responses_lib.add(
            responses_lib.GET, RUNS_GET_URL,
            json=_run_state("RUNNING"),
            status=200,
        )
        responses_lib.add(
            responses_lib.GET, RUNS_GET_URL,
            json=_run_state("TERMINATED", "SUCCESS"),
            status=200,
        )
        with patch("deployer.trigger_monitor.time.sleep"):
            result = trigger_and_monitor(JOB_ID, client)
        assert result == RUN_ID
        assert len(responses_lib.calls) == 4

    @responses_lib.activate
    def test_failed_run_raises_job_failed_error(self, client):
        responses_lib.add(
            responses_lib.POST, RUN_NOW_URL,
            json=_trigger_response(),
            status=200,
        )
        responses_lib.add(
            responses_lib.GET, RUNS_GET_URL,
            json=_run_state("TERMINATED", "FAILED", "NullPointerException"),
            status=200,
        )
        with patch("deployer.trigger_monitor.time.sleep"):
            with pytest.raises(JobFailedError, match="NullPointerException"):
                trigger_and_monitor(JOB_ID, client)

    @responses_lib.activate
    def test_canceled_run_raises_job_failed_error(self, client):
        responses_lib.add(
            responses_lib.POST, RUN_NOW_URL,
            json=_trigger_response(),
            status=200,
        )
        responses_lib.add(
            responses_lib.GET, RUNS_GET_URL,
            json=_run_state("TERMINATED", "CANCELED", "Manually canceled"),
            status=200,
        )
        with patch("deployer.trigger_monitor.time.sleep"):
            with pytest.raises(JobFailedError, match="CANCELED"):
                trigger_and_monitor(JOB_ID, client)

    @responses_lib.activate
    def test_skipped_raises_job_skipped_error(self, client):
        responses_lib.add(
            responses_lib.POST, RUN_NOW_URL,
            json=_trigger_response(),
            status=200,
        )
        responses_lib.add(
            responses_lib.GET, RUNS_GET_URL,
            json=_run_state("SKIPPED", state_message="Concurrency limit reached"),
            status=200,
        )
        with patch("deployer.trigger_monitor.time.sleep"):
            with pytest.raises(JobSkippedError, match="Concurrency limit"):
                trigger_and_monitor(JOB_ID, client)

    @responses_lib.activate
    def test_internal_error_retries_and_succeeds(self, client):
        responses_lib.add(
            responses_lib.POST, RUN_NOW_URL,
            json=_trigger_response(run_id=1),
            status=200,
        )
        responses_lib.add(
            responses_lib.GET, RUNS_GET_URL,
            json=_run_state("INTERNAL_ERROR", state_message="Node failure"),
            status=200,
        )
        responses_lib.add(
            responses_lib.POST, RUN_NOW_URL,
            json=_trigger_response(run_id=2),
            status=200,
        )
        responses_lib.add(
            responses_lib.GET, RUNS_GET_URL,
            json=_run_state("TERMINATED", "SUCCESS"),
            status=200,
        )
        with patch("deployer.trigger_monitor.time.sleep"):
            result = trigger_and_monitor(JOB_ID, client)
        assert result == 2

    @responses_lib.activate
    def test_internal_error_raises_after_retries_exhausted(self, client):
        for _ in range(3):
            responses_lib.add(
                responses_lib.POST, RUN_NOW_URL,
                json=_trigger_response(),
                status=200,
            )
            responses_lib.add(
                responses_lib.GET, RUNS_GET_URL,
                json=_run_state("INTERNAL_ERROR", state_message="Infra down"),
                status=200,
            )
        with patch("deployer.trigger_monitor.time.sleep"):
            with pytest.raises(InfrastructureError, match="Infra down"):
                trigger_and_monitor(JOB_ID, client, max_retries_on_internal_error=2)

    @responses_lib.activate
    def test_state_message_included_in_job_failed_error(self, client):
        responses_lib.add(
            responses_lib.POST, RUN_NOW_URL,
            json=_trigger_response(),
            status=200,
        )
        responses_lib.add(
            responses_lib.GET, RUNS_GET_URL,
            json=_run_state("TERMINATED", "FAILED", "Division by zero at line 42"),
            status=200,
        )
        with patch("deployer.trigger_monitor.time.sleep"):
            with pytest.raises(JobFailedError, match="Division by zero at line 42"):
                trigger_and_monitor(JOB_ID, client)

    @responses_lib.activate
    def test_timeout_raises_timeout_error(self, client):
        responses_lib.add(
            responses_lib.POST, RUN_NOW_URL,
            json=_trigger_response(),
            status=200,
        )
        responses_lib.add(
            responses_lib.GET, RUNS_GET_URL,
            json=_run_state("PENDING"),
            status=200,
        )
        with patch("deployer.trigger_monitor.time.sleep"):
            with patch(
                "deployer.trigger_monitor.time.monotonic",
                side_effect=[0, 0, float("inf")],
            ):
                with pytest.raises(TimeoutError, match="did not complete"):
                    trigger_and_monitor(JOB_ID, client, timeout_minutes=1)

    @responses_lib.activate
    def test_pending_uses_short_poll_interval(self, client):
        responses_lib.add(
            responses_lib.POST, RUN_NOW_URL,
            json=_trigger_response(),
            status=200,
        )
        responses_lib.add(
            responses_lib.GET, RUNS_GET_URL,
            json=_run_state("PENDING"),
            status=200,
        )
        responses_lib.add(
            responses_lib.GET, RUNS_GET_URL,
            json=_run_state("TERMINATED", "SUCCESS"),
            status=200,
        )
        with patch("deployer.trigger_monitor.time.sleep") as mock_sleep:
            trigger_and_monitor(JOB_ID, client, poll_interval_pending=10)
        mock_sleep.assert_any_call(10)

    @responses_lib.activate
    def test_running_uses_long_poll_interval(self, client):
        responses_lib.add(
            responses_lib.POST, RUN_NOW_URL,
            json=_trigger_response(),
            status=200,
        )
        responses_lib.add(
            responses_lib.GET, RUNS_GET_URL,
            json=_run_state("RUNNING"),
            status=200,
        )
        responses_lib.add(
            responses_lib.GET, RUNS_GET_URL,
            json=_run_state("TERMINATED", "SUCCESS"),
            status=200,
        )
        with patch("deployer.trigger_monitor.time.sleep") as mock_sleep:
            trigger_and_monitor(JOB_ID, client, poll_interval_running=30)
        mock_sleep.assert_any_call(30)
