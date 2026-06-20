import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import click

from deployer.artifact_manager import check_artifact_exists, upload_artifact
from deployer.auth_module import authenticate
from deployer.config_manager import validate_configs
from deployer.job_manager import delete_job, deploy_job, find_job_by_tag
from deployer.trigger_monitor import trigger_and_monitor
from deployer.utils.logger import get_logger

_logger = get_logger("deployer.cli")


def _parse_vars(var_tuple: tuple[str, ...]) -> dict | None:
    """Parse --var KEY=VALUE arguments into a dict.

    Returns None if no vars were provided (so validate_configs uses default merge).
    """
    if not var_tuple:
        return None
    result = {}
    for item in var_tuple:
        if "=" not in item:
            raise click.BadParameter(
                f"Invalid --var format: '{item}'. Expected KEY=VALUE."
            )
        key, value = item.split("=", 1)
        result[key.strip()] = value.strip()
    return result


def _ensure_context(ctx, env, job, var):
    """Authenticate and validate configs if not already done by a parent command.

    Stores client, configs, and job_ids in ctx.obj for downstream commands.
    """
    if ctx.obj and ctx.obj.get("client"):
        return

    runtime_vars = _parse_vars(var)
    client = authenticate()

    _logger.info("Authenticated successfully")

    configs = validate_configs(
        env=env,
        job=job,
        runtime_vars=runtime_vars,
    )

    ctx.ensure_object(dict)
    ctx.obj["client"] = client
    ctx.obj["configs"] = configs
    ctx.obj["env"] = env
    ctx.obj["job_ids"] = {}


def _extract_artifact_paths(configs: list[dict]) -> list[str]:
    """Extract unique remote artifact paths (whl, jar) from all job configs."""
    paths = set()
    for entry in configs:
        for task in entry["job_config"].get("tasks", []):
            _collect_library_paths(task, paths)
            inner = task.get("for_each_task", {}).get("task", {})
            if inner:
                _collect_library_paths(inner, paths)
    return sorted(paths)


def _collect_library_paths(task: dict, paths: set) -> None:
    """Extract whl/jar paths from a single task's libraries."""
    for lib in task.get("libraries", []):
        if "whl" in lib:
            paths.add(lib["whl"])
        elif "jar" in lib:
            paths.add(lib["jar"])


def _upload_artifacts(client, configs, artifacts_dir):
    """Upload local artifacts referenced in job configs to Databricks Volumes."""
    remote_paths = _extract_artifact_paths(configs)

    if not remote_paths:
        _logger.info("No artifacts to upload")
        return

    artifacts_dir_path = Path(artifacts_dir)
    uploaded = set()

    for remote_path in remote_paths:
        artifact_name = Path(remote_path).name
        local_path = artifacts_dir_path / artifact_name

        if not local_path.exists():
            if check_artifact_exists(remote_path, client):
                _logger.info(
                    "Local artifact not found — verified present on volume",
                    extra={"artifact_name": artifact_name, "remote_path": remote_path},
                )
                continue
            raise FileNotFoundError(
                f"Artifact '{artifact_name}' not found locally in "
                f"'{artifacts_dir}' and not present on volume at "
                f"'{remote_path}'. Build the artifact or upload it manually."
            )

        upload_artifact(str(local_path), remote_path, client, uploaded)

    _logger.info(
        "Upload step complete",
        extra={
            "uploaded_count": len(uploaded),
            "skipped_count": len(remote_paths) - len(uploaded),
        },
    )


def _deploy_all_jobs(client, configs, env):
    """Create or update all jobs, return {job_key: job_id} mapping."""
    job_ids = {}

    for entry in configs:
        job_key = f"{entry['job_key']}_{env}"
        job_config = entry["job_config"]
        job_id = deploy_job(job_config, job_key, client)
        job_ids[job_key] = job_id

    _logger.info(
        "All jobs deployed",
        extra={"job_count": len(job_ids)},
    )
    return job_ids


def _trigger_all_jobs(client, job_ids):
    """Trigger and monitor all deployed jobs in parallel."""
    if not job_ids:
        return

    def _run_one(job_key, job_id):
        _logger.info(
            "Triggering job",
            extra={"job_key": job_key, "job_id": job_id},
        )
        run_id = trigger_and_monitor(job_id=job_id, client=client)
        _logger.info(
            "Job run completed",
            extra={"job_key": job_key, "job_id": job_id, "run_id": run_id},
        )
        return job_key, run_id

    with ThreadPoolExecutor(max_workers=len(job_ids)) as executor:
        futures = {
            executor.submit(_run_one, key, jid): key for key, jid in job_ids.items()
        }

        failures = []
        for future in as_completed(futures):
            job_key = futures[future]
            try:
                future.result()
            except Exception as exc:
                _logger.error(
                    "Job failed",
                    extra={"job_key": job_key, "error": str(exc)},
                )
                failures.append((job_key, exc))

        if failures:
            failed_keys = [k for k, _ in failures]
            raise RuntimeError(f"{len(failures)} job(s) failed: {failed_keys}")


@click.group()
def main():
    pass


@main.command("auth")
@click.option(
    "--env",
    required=True,
    type=click.Choice(["dev", "qa"]),
    help="Target environment",
)
@click.option("--job", default=None, help="Job name (optional)")
@click.option("--var", multiple=True, metavar="KEY=VALUE", help="Runtime variables")
@click.pass_context
def auth(ctx, env, job, var):
    """Authenticate to Databricks and load + validate job configs."""
    _ensure_context(ctx, env, job, var)

    _logger.info(
        "Auth complete",
        extra={
            "environment": env,
            "job_count": len(ctx.obj["configs"]),
        },
    )


@main.command("upload")
@click.option(
    "--env",
    required=True,
    type=click.Choice(["dev", "qa"]),
    help="Target environment",
)
@click.option("--job", default=None, help="Job name (optional)")
@click.option("--var", multiple=True, metavar="KEY=VALUE", help="Runtime variables")
@click.option(
    "--artifacts-dir",
    default="/app/artifacts",
    help="Local directory containing artifacts to upload",
)
@click.pass_context
def upload(ctx, env, job, var, artifacts_dir):
    """Upload local artifacts (wheels, jars) to Databricks Volumes."""
    _ensure_context(ctx, env, job, var)
    _upload_artifacts(ctx.obj["client"], ctx.obj["configs"], artifacts_dir)


@main.command("deploy-jobs")
@click.option(
    "--env",
    required=True,
    type=click.Choice(["dev", "qa"]),
    help="Target environment",
)
@click.option("--job", default=None, help="Job name (optional)")
@click.option("--var", multiple=True, metavar="KEY=VALUE", help="Runtime variables")
@click.pass_context
def deploy_jobs(ctx, env, job, var):
    """Create or update Databricks jobs using tag-based idempotency."""
    _ensure_context(ctx, env, job, var)
    ctx.obj["job_ids"] = _deploy_all_jobs(ctx.obj["client"], ctx.obj["configs"], env)


@main.command("trigger")
@click.option(
    "--env",
    required=True,
    type=click.Choice(["dev", "qa"]),
    help="Target environment",
)
@click.option("--job", default=None, help="Job name (optional)")
@click.option("--var", multiple=True, metavar="KEY=VALUE", help="Runtime variables")
@click.pass_context
def trigger(ctx, env, job, var):
    """Trigger deployed jobs and monitor them to completion.

    Finds jobs by their deployer_job_id tag — no prior deploy-jobs needed.
    """
    _ensure_context(ctx, env, job, var)

    client = ctx.obj["client"]
    configs = ctx.obj["configs"]

    env = ctx.obj["env"]
    job_ids = {}
    for entry in configs:
        job_key = f"{entry['job_key']}_{env}"
        job_id = find_job_by_tag(job_key, client)
        if job_id is None:
            _logger.error(
                "Job not found on workspace — deploy it first",
                extra={"job_key": job_key},
            )
            sys.exit(1)
        job_ids[job_key] = job_id

    _trigger_all_jobs(client, job_ids)


@main.command("delete")
@click.option(
    "--env",
    required=True,
    type=click.Choice(["dev", "qa"]),
    help="Target environment",
)
@click.option("--job", default=None, help="Job name (optional)")
@click.option("--var", multiple=True, metavar="KEY=VALUE", help="Runtime variables")
@click.pass_context
def delete(ctx, env, job, var):
    """Delete deployed jobs from Databricks by their deployer_job_id tag."""
    _ensure_context(ctx, env, job, var)

    client = ctx.obj["client"]
    configs = ctx.obj["configs"]
    env = ctx.obj["env"]

    for entry in configs:
        job_key = f"{entry['job_key']}_{env}"
        delete_job(job_key, client)

    _logger.info(
        "All jobs deleted",
        extra={"job_count": len(configs)},
    )


@main.command("diff")
@click.option(
    "--env",
    required=True,
    type=click.Choice(["dev", "qa"]),
    help="Target environment",
)
@click.option("--job", default=None, help="Job name (optional)")
@click.option("--var", multiple=True, metavar="KEY=VALUE", help="Runtime variables")
@click.pass_context
def diff(ctx, env, job, var):
    """Show what would change without applying (not yet implemented)."""
    _logger.warning("diff command is not yet implemented")


@main.command("deploy")
@click.option(
    "--env",
    required=True,
    type=click.Choice(["dev", "qa"]),
    help="Target environment",
)
@click.option("--job", default=None, help="Job name (optional)")
@click.option("--var", multiple=True, metavar="KEY=VALUE", help="Runtime variables")
@click.option(
    "--artifacts-dir",
    default="/app/artifacts",
    help="Local directory containing artifacts to upload",
)
def deploy(env, job, var, artifacts_dir):
    """Full pipeline: auth -> upload -> deploy-jobs -> trigger."""
    runtime_vars = _parse_vars(var)
    client = authenticate()

    _logger.info("Authenticated successfully")

    configs = validate_configs(env=env, job=job, runtime_vars=runtime_vars)

    _logger.info(
        "Configs loaded",
        extra={"environment": env, "job_count": len(configs)},
    )

    _upload_artifacts(client, configs, artifacts_dir)
    job_ids = _deploy_all_jobs(client, configs, env)
    _trigger_all_jobs(client, job_ids)

    _logger.info("Deploy pipeline complete")


if __name__ == "__main__":
    main()
