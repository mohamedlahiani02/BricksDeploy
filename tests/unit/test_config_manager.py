import json
import os
from pathlib import Path

import pytest

from deployer.config_manager import (
    _load_job_params,
    _load_shared,
    _load_target,
    _merge_variables,
    _substitute_variables,
    _validate_semantics,
    validate_configs,
)

FIXTURES_DIR = Path(__file__).parent.parent / "fixtures"
CONFIGS_BASE = str(FIXTURES_DIR / "configs")
SCHEMA_PATH = str(FIXTURES_DIR / "json_job_validation" / "job_schema.json")


class TestLoadTarget:
    def test_loads_dev_target(self):
        target = _load_target("dev", CONFIGS_BASE)
        assert target["workspace_host"] == "https://adb-dev-xxxx.azuredatabricks.net"
        assert "variables" in target

    def test_loads_qa_target(self):
        target = _load_target("qa", CONFIGS_BASE)
        assert target["workspace_host"] == "https://adb-qa-xxxx.azuredatabricks.net"

    def test_raises_file_not_found_for_missing_env(self, tmp_path):
        with pytest.raises(FileNotFoundError, match="nonexistent"):
            _load_target("nonexistent", str(tmp_path))


class TestLoadJobParams:
    def test_loads_existing_job_params(self):
        params = _load_job_params("ingestion_pipeline", CONFIGS_BASE)
        assert params["job_name"] == "ingestion_pipeline"
        assert params["jar_main_class"] == "com.cognira.dq.SilverPipelineJob"

    def test_returns_empty_dict_when_file_missing(self, tmp_path):
        (tmp_path / "job_params").mkdir()
        result = _load_job_params("nonexistent_job", str(tmp_path))
        assert result == {}


class TestLoadShared:
    def test_loads_shared_variables(self):
        shared = _load_shared(CONFIGS_BASE)
        assert shared["variables"]["git_url"] == "https://bitbucket.org/cognira/mock-etl-repo"
        assert shared["variables"]["git_provider"] == "bitbucketCloud"

    def test_returns_empty_dict_when_no_shared_file(self, tmp_path):
        (tmp_path / "targets").mkdir()
        result = _load_shared(str(tmp_path))
        assert result == {}


class TestMergeVariables:
    def test_runtime_vars_override_job_params(self):
        merged = _merge_variables(
            shared_vars={},
            target_vars={"catalog": "dev_catalog"},
            job_params={"job_name": "my_job"},
            runtime_vars={"job_name": "overridden_job"},
        )
        assert merged["job_name"] == "overridden_job"

    def test_runtime_vars_override_target_vars(self):
        merged = _merge_variables(
            shared_vars={},
            target_vars={"catalog": "dev_catalog"},
            job_params={},
            runtime_vars={"catalog": "runtime_catalog"},
        )
        assert merged["catalog"] == "runtime_catalog"

    def test_job_params_override_target_vars(self):
        merged = _merge_variables(
            shared_vars={},
            target_vars={"tenant": "default"},
            job_params={"tenant": "job_tenant"},
            runtime_vars=None,
        )
        assert merged["tenant"] == "job_tenant"

    def test_none_runtime_vars_does_not_crash(self):
        merged = _merge_variables({}, {"a": 1}, {"b": 2}, None)
        assert merged == {"a": 1, "b": 2}

    def test_shared_vars_lowest_priority(self):
        merged = _merge_variables(
            shared_vars={"git_url": "shared_url", "catalog": "shared_catalog"},
            target_vars={"catalog": "target_catalog"},
            job_params={},
            runtime_vars=None,
        )
        assert merged["git_url"] == "shared_url"
        assert merged["catalog"] == "target_catalog"


class TestSubstituteVariables:
    def test_exact_string_substitution(self):
        result = _substitute_variables("${catalog}", {"catalog": "de_data"})
        assert result == "de_data"

    def test_exact_integer_substitution_preserves_type(self):
        result = _substitute_variables("${min_workers}", {"min_workers": 1})
        assert result == 1
        assert isinstance(result, int)

    def test_compound_string_substitution(self):
        result = _substitute_variables(
            "${catalog}.${silver_schema}",
            {"catalog": "de_data", "silver_schema": "silver"},
        )
        assert result == "de_data.silver"

    def test_databricks_input_expression_untouched(self):
        result = _substitute_variables("{{input}}", {"input": "should_not_replace"})
        assert result == "{{input}}"

    def test_databricks_job_parameter_expression_untouched(self):
        result = _substitute_variables(
            "{{job.start_time.iso_datetime}}", {"job": "should_not_replace"}
        )
        assert result == "{{job.start_time.iso_datetime}}"

    def test_unresolved_exact_placeholder_raises_value_error(self):
        with pytest.raises(ValueError, match="unknown_var"):
            _substitute_variables("${unknown_var}", {})

    def test_unresolved_compound_placeholder_raises_value_error(self):
        with pytest.raises(ValueError, match="missing_key"):
            _substitute_variables("${catalog}.${missing_key}", {"catalog": "de_data"})

    def test_non_string_node_returned_as_is(self):
        assert _substitute_variables(42, {}) == 42
        assert _substitute_variables(True, {}) is True
        assert _substitute_variables(None, {}) is None

    def test_dict_recursion(self):
        result = _substitute_variables(
            {"name": "${job_name}"}, {"job_name": "my_job"}
        )
        assert result == {"name": "my_job"}

    def test_list_recursion(self):
        result = _substitute_variables(
            ["${env}", "static"],
            {"env": "dev"},
        )
        assert result == ["dev", "static"]


class TestLoadConfigs:
    def test_happy_path_returns_correct_structure(self):
        results = validate_configs(
            env="dev",
            job="ingestion_pipeline",
            runtime_vars={"jar_path": "/Volumes/test/main/job.jar", "wheel_path": "/Volumes/test/main/job.whl"},
            configs_base_path=CONFIGS_BASE,
            schema_path=SCHEMA_PATH,
        )
        assert len(results) == 1
        result = results[0]
        assert result["job_name"] == "ingestion_pipeline"
        assert result["workspace_host"] == "https://adb-dev-xxxx.azuredatabricks.net"
        assert "job_config" in result
        assert result["job_config"]["name"] == "ingestion_pipeline"

    def test_happy_path_task_count_correct(self):
        results = validate_configs(
            env="dev",
            job="ingestion_pipeline",
            runtime_vars={"jar_path": "/Volumes/test/main/job.jar", "wheel_path": "/Volumes/test/main/job.whl"},
            configs_base_path=CONFIGS_BASE,
            schema_path=SCHEMA_PATH,
        )
        assert len(results[0]["job_config"]["tasks"]) == 3

    def test_integer_variables_preserved_as_integers(self):
        results = validate_configs(
            env="dev",
            job="ingestion_pipeline",
            runtime_vars={"jar_path": "/Volumes/test/main/job.jar", "wheel_path": "/Volumes/test/main/job.whl"},
            configs_base_path=CONFIGS_BASE,
            schema_path=SCHEMA_PATH,
        )
        autoscale = results[0]["job_config"]["job_clusters"][0]["new_cluster"]["autoscale"]
        assert autoscale["min_workers"] == 1
        assert isinstance(autoscale["min_workers"], int)

    def test_compound_variable_substituted_correctly(self):
        results = validate_configs(
            env="dev",
            job="ingestion_pipeline",
            runtime_vars={"jar_path": "/Volumes/test/main/job.jar", "wheel_path": "/Volumes/test/main/job.whl"},
            configs_base_path=CONFIGS_BASE,
            schema_path=SCHEMA_PATH,
        )
        named_params = results[0]["job_config"]["tasks"][2]["python_wheel_task"]["named_parameters"]
        assert named_params["silver_db"] == "de_internship_data_source.silver"
        assert named_params["gold_db"] == "de_internship_data_source.gold"

    def test_databricks_input_expression_preserved(self):
        results = validate_configs(
            env="dev",
            job="ingestion_pipeline",
            runtime_vars={"jar_path": "/Volumes/test/main/job.jar", "wheel_path": "/Volumes/test/main/job.whl"},
            configs_base_path=CONFIGS_BASE,
            schema_path=SCHEMA_PATH,
        )
        base_params = results[0]["job_config"]["tasks"][0]["for_each_task"]["task"]["notebook_task"]["base_parameters"]
        assert base_params["table_name"] == "{{input}}"

    def test_databricks_timestamp_expression_preserved(self):
        results = validate_configs(
            env="dev",
            job="ingestion_pipeline",
            runtime_vars={"jar_path": "/Volumes/test/main/job.jar", "wheel_path": "/Volumes/test/main/job.whl"},
            configs_base_path=CONFIGS_BASE,
            schema_path=SCHEMA_PATH,
        )
        params = results[0]["job_config"]["parameters"]
        timestamp_param = next(p for p in params if p["name"] == "timestamp")
        assert timestamp_param["default"] == "{{job.start_time.iso_datetime}}"

    def test_runtime_var_overrides_job_params(self):
        results = validate_configs(
            env="dev",
            job="ingestion_pipeline",
            runtime_vars={
                "jar_path": "/Volumes/test/main/job.jar",
                "wheel_path": "/Volumes/test/main/job.whl",
                "tenant": "overridden-tenant",
            },
            configs_base_path=CONFIGS_BASE,
            schema_path=SCHEMA_PATH,
        )
        params = results[0]["job_config"]["parameters"]
        tenant_param = next(p for p in params if p["name"] == "tenant")
        assert tenant_param["default"] == "overridden-tenant"

    def test_missing_targets_file_raises_file_not_found(self, tmp_path):
        (tmp_path / "jobs").mkdir()
        with pytest.raises(FileNotFoundError, match="nonexistent"):
            validate_configs(
                env="nonexistent",
                configs_base_path=str(tmp_path),
                schema_path=SCHEMA_PATH,
            )

    def test_schema_violation_raises_value_error(self, tmp_path):
        configs = tmp_path / "configs"
        (configs / "targets").mkdir(parents=True)
        (configs / "jobs").mkdir(parents=True)

        (configs / "targets" / "dev.json").write_text(
            json.dumps({"workspace_host": "https://host.com", "variables": {}})
        )
        (configs / "jobs" / "bad_job.json").write_text(
            json.dumps({"tasks": []})
        )

        with pytest.raises(ValueError, match="Schema validation failed"):
            validate_configs(
                env="dev",
                job="bad_job",
                configs_base_path=str(configs),
                schema_path=SCHEMA_PATH,
            )

    def test_no_job_flag_loads_all_jobs(self):
        results = validate_configs(
            env="dev",
            runtime_vars={"jar_path": "/Volumes/test/main/job.jar", "wheel_path": "/Volumes/test/main/job.whl"},
            configs_base_path=CONFIGS_BASE,
            schema_path=SCHEMA_PATH,
        )
        assert len(results) >= 1
        job_names = [r["job_name"] for r in results]
        assert "ingestion_pipeline" in job_names

    def test_job_flag_loads_only_specified_job(self):
        results = validate_configs(
            env="dev",
            job="ingestion_pipeline",
            runtime_vars={"jar_path": "/Volumes/test/main/job.jar", "wheel_path": "/Volumes/test/main/job.whl"},
            configs_base_path=CONFIGS_BASE,
            schema_path=SCHEMA_PATH,
        )
        assert len(results) == 1
        assert results[0]["job_name"] == "ingestion_pipeline"

    def test_job_params_file_optional(self, tmp_path):
        configs = tmp_path / "configs"
        (configs / "targets").mkdir(parents=True)
        (configs / "jobs").mkdir(parents=True)

        (configs / "targets" / "dev.json").write_text(
            json.dumps({"workspace_host": "https://host.com", "variables": {}})
        )
        (configs / "jobs" / "simple_job.json").write_text(
            json.dumps({"name": "simple_job", "tasks": [{"task_key": "t1"}]})
        )

        results = validate_configs(
            env="dev",
            job="simple_job",
            configs_base_path=str(configs),
            schema_path=SCHEMA_PATH,
        )
        assert results[0]["job_name"] == "simple_job"


class TestValidateSemantics:
    def _job(self, tasks, job_clusters=None):
        job = {"name": "test", "tasks": tasks}
        if job_clusters:
            job["job_clusters"] = job_clusters
        return job

    def test_valid_job_passes(self):
        _validate_semantics(self._job([
            {"task_key": "a"},
            {"task_key": "b", "depends_on": [{"task_key": "a"}]},
        ]))

    def test_duplicate_task_key_raises(self):
        with pytest.raises(ValueError, match="Duplicate task_key"):
            _validate_semantics(self._job([
                {"task_key": "a"},
                {"task_key": "a"},
            ]))

    def test_depends_on_unknown_task_key_raises(self):
        with pytest.raises(ValueError, match="unknown task_key"):
            _validate_semantics(self._job([
                {"task_key": "a", "depends_on": [{"task_key": "nonexistent"}]},
            ]))

    def test_circular_dependency_raises(self):
        with pytest.raises(ValueError, match="Circular dependency"):
            _validate_semantics(self._job([
                {"task_key": "a", "depends_on": [{"task_key": "b"}]},
                {"task_key": "b", "depends_on": [{"task_key": "a"}]},
            ]))

    def test_three_task_cycle_raises(self):
        with pytest.raises(ValueError, match="Circular dependency"):
            _validate_semantics(self._job([
                {"task_key": "a", "depends_on": [{"task_key": "c"}]},
                {"task_key": "b", "depends_on": [{"task_key": "a"}]},
                {"task_key": "c", "depends_on": [{"task_key": "b"}]},
            ]))

    def test_undefined_job_cluster_key_raises(self):
        with pytest.raises(ValueError, match="undefined job_cluster_key"):
            _validate_semantics(self._job(
                tasks=[{"task_key": "a", "job_cluster_key": "ghost_cluster"}],
                job_clusters=[{"job_cluster_key": "real_cluster"}],
            ))

    def test_valid_job_cluster_key_passes(self):
        _validate_semantics(self._job(
            tasks=[{"task_key": "a", "job_cluster_key": "main_cluster"}],
            job_clusters=[{"job_cluster_key": "main_cluster"}],
        ))

    def test_existing_cluster_id_skips_cluster_check(self):
        _validate_semantics(self._job(
            tasks=[{"task_key": "a", "existing_cluster_id": "0223-xxx"}],
            job_clusters=[],
        ))

    def test_collects_multiple_errors_before_raising(self):
        with pytest.raises(ValueError, match="2 error"):
            _validate_semantics(self._job([
                {"task_key": "a"},
                {"task_key": "a"},
                {"task_key": "b", "depends_on": [{"task_key": "ghost"}]},
            ]))
