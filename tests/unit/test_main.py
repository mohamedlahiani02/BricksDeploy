from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from deployer.main import (
    _extract_artifact_paths,
    _parse_vars,
    _upload_artifacts,
    main,
)


class TestParseVars:
    def test_empty_tuple_returns_none(self):
        assert _parse_vars(()) is None

    def test_single_var(self):
        assert _parse_vars(("catalog=my_catalog",)) == {"catalog": "my_catalog"}

    def test_multiple_vars(self):
        result = _parse_vars(("catalog=my_catalog", "min_workers=4"))
        assert result == {"catalog": "my_catalog", "min_workers": "4"}

    def test_value_with_equals_sign(self):
        result = _parse_vars(("conn=host=localhost;port=5432",))
        assert result == {"conn": "host=localhost;port=5432"}

    def test_strips_whitespace(self):
        result = _parse_vars((" key = value ",))
        assert result == {"key": "value"}

    def test_missing_equals_raises(self):
        with pytest.raises(Exception, match="Invalid --var format"):
            _parse_vars(("no_equals_here",))


class TestExtractArtifactPaths:
    def test_extracts_whl_and_jar(self):
        configs = [
            {
                "job_name": "test",
                "workspace_host": "https://host",
                "job_config": {
                    "tasks": [
                        {
                            "task_key": "t1",
                            "libraries": [
                                {"whl": "/Volumes/cat/default/wheels/app.whl"},
                                {"jar": "/Volumes/cat/default/jars/dq.jar"},
                            ],
                        }
                    ]
                },
            }
        ]
        paths = _extract_artifact_paths(configs)
        assert "/Volumes/cat/default/wheels/app.whl" in paths
        assert "/Volumes/cat/default/jars/dq.jar" in paths

    def test_deduplicates_paths(self):
        configs = [
            {
                "job_name": "j1",
                "workspace_host": "https://host",
                "job_config": {
                    "tasks": [
                        {"task_key": "t1", "libraries": [{"whl": "/same/path.whl"}]},
                        {"task_key": "t2", "libraries": [{"whl": "/same/path.whl"}]},
                    ]
                },
            }
        ]
        paths = _extract_artifact_paths(configs)
        assert len(paths) == 1

    def test_ignores_pypi_libraries(self):
        configs = [
            {
                "job_name": "j1",
                "workspace_host": "https://host",
                "job_config": {
                    "tasks": [
                        {
                            "task_key": "t1",
                            "libraries": [{"pypi": {"package": "pyyaml"}}],
                        }
                    ]
                },
            }
        ]
        assert _extract_artifact_paths(configs) == []

    def test_extracts_from_for_each_task(self):
        configs = [
            {
                "job_name": "j1",
                "workspace_host": "https://host",
                "job_config": {
                    "tasks": [
                        {
                            "task_key": "ingestion",
                            "for_each_task": {
                                "inputs": '["table_a"]',
                                "task": {
                                    "task_key": "inner",
                                    "libraries": [
                                        {"jar": "/Volumes/cat/default/jars/dq.jar"}
                                    ],
                                },
                            },
                        }
                    ]
                },
            }
        ]
        paths = _extract_artifact_paths(configs)
        assert "/Volumes/cat/default/jars/dq.jar" in paths

    def test_extracts_from_both_top_and_for_each(self):
        configs = [
            {
                "job_name": "j1",
                "workspace_host": "https://host",
                "job_config": {
                    "tasks": [
                        {
                            "task_key": "t1",
                            "libraries": [{"whl": "/Volumes/x/app.whl"}],
                        },
                        {
                            "task_key": "t2",
                            "for_each_task": {
                                "task": {
                                    "task_key": "inner",
                                    "libraries": [{"jar": "/Volumes/x/dq.jar"}],
                                },
                            },
                        },
                    ]
                },
            }
        ]
        paths = _extract_artifact_paths(configs)
        assert len(paths) == 2
        assert "/Volumes/x/app.whl" in paths
        assert "/Volumes/x/dq.jar" in paths

    def test_no_libraries_returns_empty(self):
        configs = [
            {
                "job_name": "j1",
                "workspace_host": "https://host",
                "job_config": {"tasks": [{"task_key": "t1"}]},
            }
        ]
        assert _extract_artifact_paths(configs) == []


_MOCK_CONFIGS = [
    {
        "job_name": "my_job",
        "job_key": "my_job",
        "workspace_host": "https://host",
        "job_config": {
            "tasks": [
                {
                    "task_key": "t1",
                    "libraries": [{"whl": "/Volumes/x/app.whl"}],
                }
            ]
        },
    }
]


def _setup_ctx(ctx, env, job, var):
    """Helper to populate ctx.obj as _ensure_context would."""
    ctx.ensure_object(dict)
    ctx.obj["client"] = MagicMock()
    ctx.obj["configs"] = _MOCK_CONFIGS
    ctx.obj["env"] = env
    ctx.obj["job_ids"] = {}


class TestAuthCommand:
    @patch("deployer.main._ensure_context", side_effect=_setup_ctx)
    def test_auth_calls_ensure_context(self, mock_ensure):
        runner = CliRunner()
        result = runner.invoke(main, ["auth", "--env", "dev"])
        assert result.exit_code == 0
        mock_ensure.assert_called_once()


class TestUploadCommand:
    @patch("deployer.main._upload_artifacts")
    @patch("deployer.main._ensure_context", side_effect=_setup_ctx)
    def test_upload_delegates_to_upload_artifacts(self, mock_ensure, mock_upload):
        runner = CliRunner()
        result = runner.invoke(main, ["upload", "--env", "dev"])
        assert result.exit_code == 0
        mock_upload.assert_called_once()

    @patch("deployer.main.upload_artifact")
    @patch("deployer.main._ensure_context", side_effect=_setup_ctx)
    def test_upload_calls_upload_artifact_for_local_file(
        self, mock_ensure, mock_upload, tmp_path
    ):
        local_file = tmp_path / "app.whl"
        local_file.write_bytes(b"fake wheel")

        runner = CliRunner()
        result = runner.invoke(
            main, ["upload", "--env", "dev", "--artifacts-dir", str(tmp_path)]
        )
        assert result.exit_code == 0
        mock_upload.assert_called_once()


class TestUploadArtifactsFailEarly:
    @patch("deployer.main.check_artifact_exists", return_value=False)
    def test_raises_when_artifact_missing_locally_and_on_volume(
        self, mock_check, tmp_path
    ):
        configs = [
            {
                "job_name": "j1",
                "job_key": "j1",
                "workspace_host": "https://host",
                "job_config": {
                    "tasks": [
                        {
                            "task_key": "t1",
                            "libraries": [{"whl": "/Volumes/x/missing.whl"}],
                        }
                    ]
                },
            }
        ]
        client = MagicMock()
        with pytest.raises(FileNotFoundError, match="missing.whl"):
            _upload_artifacts(client, configs, str(tmp_path))

    @patch("deployer.main.check_artifact_exists", return_value=True)
    def test_skips_when_artifact_missing_locally_but_on_volume(
        self, mock_check, tmp_path
    ):
        configs = [
            {
                "job_name": "j1",
                "job_key": "j1",
                "workspace_host": "https://host",
                "job_config": {
                    "tasks": [
                        {
                            "task_key": "t1",
                            "libraries": [{"whl": "/Volumes/x/remote.whl"}],
                        }
                    ]
                },
            }
        ]
        client = MagicMock()
        _upload_artifacts(client, configs, str(tmp_path))
        mock_check.assert_called_once()


class TestDeployJobsCommand:
    @patch("deployer.main.deploy_job", return_value=42)
    @patch("deployer.main._ensure_context", side_effect=_setup_ctx)
    def test_deploy_jobs_calls_deploy_job_for_each_config(
        self, mock_ensure, mock_deploy
    ):
        runner = CliRunner()
        result = runner.invoke(main, ["deploy-jobs", "--env", "dev"])
        assert result.exit_code == 0
        mock_deploy.assert_called_once()


class TestTriggerCommand:
    @patch("deployer.main.trigger_and_monitor", return_value=999)
    @patch("deployer.main.find_job_by_tag", return_value=42)
    @patch("deployer.main._ensure_context", side_effect=_setup_ctx)
    def test_trigger_finds_job_by_tag_and_monitors(
        self, mock_ensure, mock_find, mock_trigger
    ):
        runner = CliRunner()
        result = runner.invoke(main, ["trigger", "--env", "dev"])
        assert result.exit_code == 0
        mock_find.assert_called_once_with(
            "my_job_dev", mock_ensure.call_args[0][0].obj["client"]
        )
        mock_trigger.assert_called_once()

    @patch("deployer.main.find_job_by_tag", return_value=None)
    @patch("deployer.main._ensure_context", side_effect=_setup_ctx)
    def test_trigger_exits_when_job_not_found(self, mock_ensure, mock_find):
        runner = CliRunner()
        result = runner.invoke(main, ["trigger", "--env", "dev"])
        assert result.exit_code != 0


class TestDeleteCommand:
    @patch("deployer.main.delete_job")
    @patch("deployer.main._ensure_context", side_effect=_setup_ctx)
    def test_delete_calls_delete_job_for_each_config(self, mock_ensure, mock_delete):
        runner = CliRunner()
        result = runner.invoke(main, ["delete", "--env", "dev"])
        assert result.exit_code == 0
        mock_delete.assert_called_once_with(
            "my_job_dev", mock_ensure.call_args[0][0].obj["client"]
        )

    @patch("deployer.main.delete_job", side_effect=RuntimeError("no job found"))
    @patch("deployer.main._ensure_context", side_effect=_setup_ctx)
    def test_delete_fails_when_job_not_found(self, mock_ensure, mock_delete):
        runner = CliRunner()
        result = runner.invoke(main, ["delete", "--env", "dev"])
        assert result.exit_code != 0


class TestDeployCommand:
    @patch("deployer.main._trigger_all_jobs")
    @patch("deployer.main._deploy_all_jobs", return_value={"my_job": 42})
    @patch("deployer.main._upload_artifacts")
    @patch("deployer.main.authenticate")
    @patch("deployer.main.validate_configs")
    def test_deploy_chains_all_steps(
        self, mock_load, mock_auth, mock_upload, mock_deploy, mock_trigger
    ):
        mock_client = MagicMock()
        mock_auth.return_value = mock_client
        mock_load.return_value = [
            {
                "job_name": "my_job",
                "job_key": "my_job",
                "workspace_host": "https://host",
                "job_config": {"tasks": [{"task_key": "t1", "libraries": []}]},
            }
        ]

        runner = CliRunner()
        result = runner.invoke(main, ["deploy", "--env", "dev", "--job", "my_job"])
        assert result.exit_code == 0
        mock_auth.assert_called_once()
        mock_load.assert_called_once()
        mock_upload.assert_called_once()
        mock_deploy.assert_called_once()
        mock_trigger.assert_called_once_with(mock_client, {"my_job": 42})

    @patch("deployer.main._trigger_all_jobs")
    @patch("deployer.main._deploy_all_jobs", return_value={"my_job": 42})
    @patch("deployer.main._upload_artifacts")
    @patch("deployer.main.authenticate")
    @patch("deployer.main.validate_configs")
    def test_deploy_passes_runtime_vars(
        self, mock_load, mock_auth, mock_upload, mock_deploy, mock_trigger
    ):
        mock_auth.return_value = MagicMock()
        mock_load.return_value = []

        runner = CliRunner()
        result = runner.invoke(
            main,
            ["deploy", "--env", "dev", "--var", "catalog=test", "--var", "min=1"],
        )
        assert result.exit_code == 0
        mock_load.assert_called_once_with(
            env="dev",
            job=None,
            runtime_vars={"catalog": "test", "min": "1"},
        )
