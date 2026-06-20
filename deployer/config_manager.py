import json
import re
from pathlib import Path
from typing import Any

from jsonschema import Draft7Validator

from deployer.utils.logger import get_logger

_logger = get_logger("deployer.config_manager")

_EXACT_PLACEHOLDER = re.compile(r"^\$\{(\w+)\}$")
_ANY_PLACEHOLDER = re.compile(r"\$\{(\w+)\}")


def _load_shared(base_path: str) -> dict:
    """Load configs/targets/shared.json if it exists, else return empty dict.

    shared.json holds variables common to all environments (e.g. git_url,
    catalog, storage_account). It is optional — absence is not an error.
    """
    path = Path(base_path) / "targets" / "shared.json"
    if not path.exists():
        return {}
    with path.open() as f:
        return json.load(f)


def _load_target(env: str, base_path: str) -> dict:
    """Load configs/targets/{env}.json and return workspace_host + variables."""
    path = Path(base_path) / "targets" / f"{env}.json"
    if not path.exists():
        raise FileNotFoundError(
            f"Target config not found for environment '{env}': {path}"
        )
    with path.open() as f:
        return json.load(f)


def _load_job_params(job: str, base_path: str) -> dict:
    """Load configs/job_params/{job}.json if it exists, else return empty dict.

    job_params are optional — simple jobs with no template variables do not
    need a params file. Missing variables are caught by _substitute_variables.
    """
    path = Path(base_path) / "job_params" / f"{job}.json"
    if not path.exists():
        return {}
    with path.open() as f:
        return json.load(f)


def _merge_variables(
    shared_vars: dict,
    target_vars: dict,
    job_params: dict,
    runtime_vars: dict | None,
) -> dict:
    """Merge variables with priority: runtime_vars > job_params > target_vars > shared_vars."""
    merged = {}
    merged.update(shared_vars)
    merged.update(target_vars)
    merged.update(job_params)
    if runtime_vars:
        merged.update(runtime_vars)
    return merged


def _load_job_template(job: str, base_path: str) -> dict:
    """Load configs/jobs/{job}.json as a parsed JSON dict."""
    path = Path(base_path) / "jobs" / f"{job}.json"
    if not path.exists():
        raise FileNotFoundError(f"Job template not found for job '{job}': {path}")
    with path.open() as f:
        return json.load(f)


def _substitute_variables(node: Any, variables: dict) -> Any:
    """Recursively substitute ${key} placeholders in a JSON tree.

    - Exact match "${key}" → typed value from variables (int stays int)
    - Compound "${catalog}.${schema}" → string replacement for each ${key}
    - Databricks expressions "{{input}}", "{{job.parameters.x}}" → untouched
    - Unknown "${key}" → raises ValueError immediately (never deploy broken config)
    - Non-string nodes → return as-is
    """
    if isinstance(node, dict):
        return {k: _substitute_variables(v, variables) for k, v in node.items()}

    if isinstance(node, list):
        return [_substitute_variables(item, variables) for item in node]

    if isinstance(node, str):
        exact = _EXACT_PLACEHOLDER.match(node)
        if exact:
            key = exact.group(1)
            if key in variables:
                return variables[key]
            raise ValueError(
                f"Unresolved variable placeholder: '${{{key}}}'. "
                f"Add '{key}' to targets, job_params, or --var args."
            )

        if _ANY_PLACEHOLDER.search(node):
            result = node
            for key in _ANY_PLACEHOLDER.findall(node):
                if key in variables:
                    result = result.replace(f"${{{key}}}", str(variables[key]))
                else:
                    raise ValueError(
                        f"Unresolved variable placeholder: '${{{key}}}' in '{node}'. "
                        f"Add '{key}' to targets, job_params, or --var args."
                    )
            return result

        return node

    return node


def _load_validator(schema_path: str) -> Draft7Validator:
    """Load and instantiate the JSON Schema validator once."""
    path = Path(schema_path)
    if not path.exists():
        raise FileNotFoundError(f"JSON Schema not found: {schema_path}")
    with path.open() as f:
        schema = json.load(f)
    return Draft7Validator(schema)


def _validate_schema(job_dict: dict, validator: Draft7Validator) -> None:
    """Validate job_dict against the pre-loaded validator.

    Logs all validation errors before raising ValueError.
    """
    errors = list(validator.iter_errors(job_dict))

    if errors:
        for error in errors:
            path = " -> ".join(str(p) for p in error.absolute_path) or "root"
            _logger.error(
                "Schema validation error",
                extra={
                    "path": path,
                    "rule": error.validator,
                    "error_message": error.message,
                },
            )
        raise ValueError(f"JSON Schema validation failed with {len(errors)} error(s)")


def _validate_semantics(job_dict: dict) -> None:
    """Run semantic checks that JSON Schema cannot express.

    Collects all errors before raising so the user sees every problem at once.

    Checks:
      1. No duplicate task_key values
      2. depends_on references only defined task_keys
      3. No circular dependencies (topological sort)
      4. Every job_cluster_key used in tasks is defined in job_clusters
    """
    tasks = job_dict.get("tasks", [])
    errors = []

    # Check 1 — no duplicate task keys
    task_keys = [t["task_key"] for t in tasks if "task_key" in t]
    seen = set()
    for key in task_keys:
        if key in seen:
            errors.append(f"Duplicate task_key: '{key}'")
        seen.add(key)

    valid_task_keys = set(task_keys)

    # Check 2 — depends_on references valid task keys
    for task in tasks:
        for dep in task.get("depends_on", []):
            ref = dep.get("task_key")
            if ref and ref not in valid_task_keys:
                errors.append(
                    f"Task '{task['task_key']}' depends_on unknown task_key: '{ref}'"
                )

    # Check 3 — no circular dependencies (Kahn's algorithm)
    adjacency = {t["task_key"]: set() for t in tasks if "task_key" in t}
    for task in tasks:
        for dep in task.get("depends_on", []):
            ref = dep.get("task_key")
            if ref and ref in adjacency:
                adjacency[task["task_key"]].add(ref)

    in_degree = {key: 0 for key in adjacency}
    for key, deps in adjacency.items():
        for dep in deps:
            in_degree[key] += 1

    queue = [k for k, v in in_degree.items() if v == 0]
    visited = 0
    while queue:
        node = queue.pop()
        visited += 1
        for key, deps in adjacency.items():
            if node in deps:
                in_degree[key] -= 1
                if in_degree[key] == 0:
                    queue.append(key)

    if visited != len(adjacency):
        errors.append("Circular dependency detected in task graph")

    # Check 4 — job_cluster_key in tasks must be defined in job_clusters
    defined_cluster_keys = {
        c["job_cluster_key"]
        for c in job_dict.get("job_clusters", [])
        if "job_cluster_key" in c
    }
    for task in tasks:
        ref = task.get("job_cluster_key")
        if ref and defined_cluster_keys and ref not in defined_cluster_keys:
            errors.append(
                f"Task '{task.get('task_key')}' references undefined "
                f"job_cluster_key: '{ref}'"
            )

    if errors:
        for error in errors:
            _logger.error(
                "Semantic validation error",
                extra={"error_message": error},
            )
        raise ValueError(
            f"Semantic validation failed with {len(errors)} error(s):\n"
            + "\n".join(errors)
        )


def validate_configs(
    env: str,
    job: str | None = None,
    runtime_vars: dict | None = None,
    configs_base_path: str = "/app/configs",
    schema_path: str = "/app/json_job_validation/job_schema.json",
) -> list[dict]:
    """Load, render, validate and return job configs for the given environment.

    Args:
        env: Target environment (dev or qa).
        job: Job name to deploy. If None, all jobs in configs/jobs/ are loaded.
        runtime_vars: Variables injected by CI/CD (--var args).
        configs_base_path: Base path for config files (injected for testing).
        schema_path: Path to JSON Schema file (injected for testing).

    Returns:
        List of dicts: [{"job_name": str, "workspace_host": str, "job_config": dict}]
    """
    shared_vars = _load_shared(configs_base_path)
    target = _load_target(env, configs_base_path)
    workspace_host = target["workspace_host"]
    target_vars = target.get("variables", {})

    validator = _load_validator(schema_path)

    if job:
        job_names = [job]
    else:
        jobs_dir = Path(configs_base_path) / "jobs"
        job_names = [p.stem for p in sorted(jobs_dir.glob("*.json"))]

    results = []

    for job_name in job_names:
        job_params = _load_job_params(job_name, configs_base_path)
        variables = _merge_variables(shared_vars, target_vars, job_params, runtime_vars)
        template = _load_job_template(job_name, configs_base_path)
        resolved = _substitute_variables(template, variables)
        _validate_schema(resolved, validator)
        _validate_semantics(resolved)

        task_count = len(resolved.get("tasks", []))
        _logger.info(
            "Job config ready",
            extra={
                "job_name": job_name,
                "task_count": task_count,
                "workspace_host": workspace_host,
                "environment": env,
            },
        )

        job_key = job_params.get("job_key", job_name)

        results.append(
            {
                "job_name": job_name,
                "job_key": job_key,
                "workspace_host": workspace_host,
                "job_config": resolved,
            }
        )

    return results
