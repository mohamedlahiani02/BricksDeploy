import responses as responses_lib
import pytest

from deployer.job_manager import deploy_job, delete_job, find_job_by_tag, _inject_tags
from deployer.utils.api_client import DatabricksClient

HOST = "https://adb-123456789.azuredatabricks.net"
LIST_URL = f"{HOST}/api/2.1/jobs/list"
CREATE_URL = f"{HOST}/api/2.1/jobs/create"
RESET_URL = f"{HOST}/api/2.1/jobs/reset"

JOB_NAME = "ingestion_pipeline"
JOB_CONFIG = {
    "name": "ingestion_pipeline",
    "tasks": [{"task_key": "t1"}],
    "tags": {"project": "etl"},
}


@pytest.fixture
def client():
    return DatabricksClient(host=HOST, token_provider=lambda: "test-token")


def _list_response(jobs, has_more=False, next_page_token=None):
    body = {"jobs": jobs}
    if has_more:
        body["has_more"] = True
        body["next_page_token"] = next_page_token
    else:
        body["has_more"] = False
    return body


def _tagged_job(job_id, job_name):
    return {
        "job_id": job_id,
        "settings": {
            "tags": {"deployer_job_id": job_name, "managed_by": "deployer-engine"}
        },
    }


def _untagged_job(job_id):
    return {"job_id": job_id, "settings": {"tags": {}}}


class TestInjectTags:
    def test_adds_deployer_job_id_tag(self):
        config = _inject_tags({"name": "my_job", "tags": {}}, "my_job")
        assert config["tags"]["deployer_job_id"] == "my_job"

    def test_adds_managed_by_tag(self):
        config = _inject_tags({"name": "my_job"}, "my_job")
        assert config["tags"]["managed_by"] == "deployer-engine"

    def test_preserves_existing_tags(self):
        config = _inject_tags({"tags": {"project": "etl"}}, "my_job")
        assert config["tags"]["project"] == "etl"
        assert config["tags"]["deployer_job_id"] == "my_job"

    def test_does_not_mutate_original(self):
        original = {"name": "job", "tags": {"project": "etl"}}
        _inject_tags(original, "job")
        assert "deployer_job_id" not in original["tags"]


class TestFindJobByTag:
    @responses_lib.activate
    def test_returns_none_when_no_jobs(self, client):
        responses_lib.add(
            responses_lib.GET,
            LIST_URL,
            json=_list_response([]),
            status=200,
        )
        assert find_job_by_tag(JOB_NAME, client) is None

    @responses_lib.activate
    def test_returns_job_id_when_tag_matches(self, client):
        responses_lib.add(
            responses_lib.GET,
            LIST_URL,
            json=_list_response([_tagged_job(42, JOB_NAME)]),
            status=200,
        )
        assert find_job_by_tag(JOB_NAME, client) == 42

    @responses_lib.activate
    def test_returns_none_when_no_tag_matches(self, client):
        responses_lib.add(
            responses_lib.GET,
            LIST_URL,
            json=_list_response([_untagged_job(99)]),
            status=200,
        )
        assert find_job_by_tag(JOB_NAME, client) is None

    @responses_lib.activate
    def test_raises_on_duplicate_tags(self, client):
        responses_lib.add(
            responses_lib.GET,
            LIST_URL,
            json=_list_response(
                [
                    _tagged_job(1, JOB_NAME),
                    _tagged_job(2, JOB_NAME),
                ]
            ),
            status=200,
        )
        with pytest.raises(RuntimeError, match="Duplicate state detected"):
            find_job_by_tag(JOB_NAME, client)

    @responses_lib.activate
    def test_follows_pagination(self, client):
        responses_lib.add(
            responses_lib.GET,
            LIST_URL,
            json=_list_response(
                [_untagged_job(1)],
                has_more=True,
                next_page_token="token_page2",
            ),
            status=200,
        )
        responses_lib.add(
            responses_lib.GET,
            LIST_URL,
            json=_list_response([_tagged_job(42, JOB_NAME)]),
            status=200,
        )
        assert find_job_by_tag(JOB_NAME, client) == 42
        assert len(responses_lib.calls) == 2

    @responses_lib.activate
    def test_stops_paginating_early_when_found(self, client):
        responses_lib.add(
            responses_lib.GET,
            LIST_URL,
            json=_list_response(
                [_tagged_job(42, JOB_NAME)],
                has_more=True,
                next_page_token="token_page2",
            ),
            status=200,
        )
        result = find_job_by_tag(JOB_NAME, client)
        assert result == 42
        assert len(responses_lib.calls) == 1

    @responses_lib.activate
    def test_expand_tasks_false_in_request(self, client):
        responses_lib.add(
            responses_lib.GET,
            LIST_URL,
            json=_list_response([]),
            status=200,
        )
        find_job_by_tag(JOB_NAME, client)
        assert "expand_tasks=false" in responses_lib.calls[0].request.url


class TestDeployJob:
    @responses_lib.activate
    def test_creates_job_when_not_found(self, client):
        responses_lib.add(
            responses_lib.GET,
            LIST_URL,
            json=_list_response([]),
            status=200,
        )
        responses_lib.add(
            responses_lib.POST,
            CREATE_URL,
            json={"job_id": 99},
            status=200,
        )
        job_id = deploy_job(JOB_CONFIG, JOB_NAME, client)
        assert job_id == 99

    @responses_lib.activate
    def test_resets_job_when_found(self, client):
        responses_lib.add(
            responses_lib.GET,
            LIST_URL,
            json=_list_response([_tagged_job(42, JOB_NAME)]),
            status=200,
        )
        responses_lib.add(
            responses_lib.POST,
            RESET_URL,
            json={},
            status=200,
        )
        job_id = deploy_job(JOB_CONFIG, JOB_NAME, client)
        assert job_id == 42

    @responses_lib.activate
    def test_reset_payload_has_correct_wrapper(self, client):
        responses_lib.add(
            responses_lib.GET,
            LIST_URL,
            json=_list_response([_tagged_job(42, JOB_NAME)]),
            status=200,
        )
        responses_lib.add(
            responses_lib.POST,
            RESET_URL,
            json={},
            status=200,
        )
        deploy_job(JOB_CONFIG, JOB_NAME, client)
        import json

        body = json.loads(responses_lib.calls[1].request.body)
        assert body["job_id"] == 42
        assert "new_settings" in body

    @responses_lib.activate
    def test_tags_injected_on_create(self, client):
        responses_lib.add(
            responses_lib.GET,
            LIST_URL,
            json=_list_response([]),
            status=200,
        )
        responses_lib.add(
            responses_lib.POST,
            CREATE_URL,
            json={"job_id": 99},
            status=200,
        )
        deploy_job(JOB_CONFIG, JOB_NAME, client)
        import json

        body = json.loads(responses_lib.calls[1].request.body)
        assert body["tags"]["deployer_job_id"] == JOB_NAME
        assert body["tags"]["managed_by"] == "deployer-engine"

    @responses_lib.activate
    def test_raises_on_duplicate_tags(self, client):
        responses_lib.add(
            responses_lib.GET,
            LIST_URL,
            json=_list_response(
                [
                    _tagged_job(1, JOB_NAME),
                    _tagged_job(2, JOB_NAME),
                ]
            ),
            status=200,
        )
        with pytest.raises(RuntimeError, match="Duplicate state detected"):
            deploy_job(JOB_CONFIG, JOB_NAME, client)


DELETE_URL = f"{HOST}/api/2.1/jobs/delete"


class TestDeleteJob:
    @responses_lib.activate
    def test_deletes_job_when_found(self, client):
        responses_lib.add(
            responses_lib.GET,
            LIST_URL,
            json=_list_response([_tagged_job(42, JOB_NAME)]),
            status=200,
        )
        responses_lib.add(
            responses_lib.POST,
            DELETE_URL,
            json={},
            status=200,
        )
        delete_job(JOB_NAME, client)
        import json

        body = json.loads(responses_lib.calls[1].request.body)
        assert body["job_id"] == 42

    @responses_lib.activate
    def test_raises_when_job_not_found(self, client):
        responses_lib.add(
            responses_lib.GET,
            LIST_URL,
            json=_list_response([]),
            status=200,
        )
        with pytest.raises(RuntimeError, match="no job found"):
            delete_job(JOB_NAME, client)
