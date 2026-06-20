# Deployer Engine

A Python-based deployment tool for Databricks Jobs. Authenticates against Azure AD with a Service Principal, uploads artifacts (wheels, JARs, notebooks) to Unity Catalog Volumes, then creates or resets jobs idempotently through the Databricks REST API.

Used by Cognira's ETL pipelines as the deployment step in their Jenkins CI/CD flow.

## Repository Layout

- `deployer/` — Python package (auth, config, artifact, job, trigger modules + CLI)
- `tests/` — unit and integration test suites
- `json_job_validation/` — JSON Schema definitions for Databricks job specs
- `Dockerfile` — builds the runtime image consumed by ETL pipelines
- `Jenkinsfile` — CI/CD for the deployer itself (unit tests + image build/push)

## Prerequisites

- **Cognira VPN connection** — required to reach the Databricks workspace, Bitbucket, and the Azure Container Registry. Connect before running any command that talks to these services.
- **Python 3.11** and [`uv`](https://github.com/astral-sh/uv) for local development.
- **Docker** for building the runtime image.
- **Azure CLI** (`az`) authenticated against the Cognira subscription, only needed for inspecting the ACR.

## Local Development

```bash
uv sync
uv run pytest tests/unit/
```

Lint runs automatically via pre-commit hooks (`black`, `isort`, `flake8`). Install once with `pre-commit install`.

## Running the Deployer CLI

The deployer exposes a single entry point, `python -m deployer.main`, which groups several subcommands. The four credentials below must be exported in the environment before any command is run:

```bash
export DATABRICKS_HOST=https://adb-<workspace-id>.<region>.azuredatabricks.net
export DATABRICKS_CLIENT_ID=<service-principal-app-id>
export DATABRICKS_CLIENT_SECRET=<service-principal-secret>
export AZURE_TENANT_ID=<tenant-id>
```

Inside the container, configs are read from `/app/configs` and artifacts from `/app/artifacts`. The same paths apply when running through Jenkins; locally, mount your `deployer_configs/` directory at `/app/configs`.

### Subcommands

All subcommands accept the same common options:

| Option | Description |
|---|---|
| `--env dev\|qa` | **Required.** Target Databricks workspace. |
| `--job NAME` | Optional. Restrict the action to a single job; defaults to every job in the config directory. |
| `--var KEY=VALUE` | Optional, repeatable. Runtime variable injection (e.g. `--var scala_hash=ab12cd3 --var python_hash=f4e5d6b`). |

| Command | Purpose |
|---|---|
| `auth` | Authenticate against Entra ID and validate every job config (JSON Schema + semantic checks). Use as a dry run before deploying. |
| `upload` | Upload local JAR / wheel artifacts to Unity Catalog Volumes. Accepts `--artifacts-dir PATH` (default `/app/artifacts`). |
| `deploy-jobs` | Create or reset Databricks jobs idempotently, using the `deployer_job_id` tag to detect existing jobs. |
| `trigger` | Trigger every deployed job and monitor each run to completion in parallel. Jobs are resolved by tag — no prior `deploy-jobs` call needed in the same session. |
| `delete` | Delete deployed jobs from the workspace by tag. Used by the Jenkins `post` block for cleanup. |
| `deploy` | One-shot pipeline that chains `auth` → `upload` → `deploy-jobs` → `trigger`. The command used by Jenkins. |
| `diff` | Placeholder for a future dry-run command (not yet implemented). |

### Examples

Validate every config for the Dev workspace without deploying anything:

```bash
python -m deployer.main auth --env dev
```

Upload artifacts only:

```bash
python -m deployer.main upload --env dev \
    --artifacts-dir ./artifacts \
    --var scala_hash=ab12cd3 --var python_hash=f4e5d6b
```

Full pipeline for a single job:

```bash
python -m deployer.main deploy --env dev \
    --job intern_pipeline_test \
    --artifacts-dir ./artifacts \
    --var scala_hash=ab12cd3 --var python_hash=f4e5d6b
```

Tear down a deployed job:

```bash
python -m deployer.main delete --env dev --job intern_pipeline_test
```

## How to Release a New Deployer Image

Releases are fully automated. Every merge to `main` triggers the Jenkins pipeline, which:

1. Runs unit tests inside the deployer container.
2. Builds the image with Kaniko (no Docker daemon required on the cluster).
3. Pushes the image to Cognira's private Azure Container Registry, tagged with the short git commit SHA:

```
cognirainternships.azurecr.io/deployer:<short-sha>
```

For example, a merge whose commit SHA starts with `eac573e...` produces:

```
cognirainternships.azurecr.io/deployer:eac573e
```

There is no `:latest` tag and no manual `docker push` step. Every published image is uniquely identified by the commit it was built from, which gives full traceability and trivial rollback (just point a consumer at an older SHA).

### Verifying the Image Was Published

```bash
az acr login --name cognirainternships
az acr repository show-tags --name cognirainternships --repository deployer --output table
```

The new short SHA should appear in the list.

### Consuming a New Release

Consumers (currently the ETL pipeline in `2k26_de_internship`) pin a specific SHA in their own `Jenkinsfile`:

```yaml
image: cognirainternships.azurecr.io/deployer:<short-sha>
```

To adopt a new deployer release, bump the SHA in the consumer's `Jenkinsfile` via a one-line PR and merge after the pipeline passes. This makes every adoption of a new deployer version an explicit, reviewable change.

## Pull Requests

PRs against `main` trigger the same pipeline as merges, but the build stage runs with `--no-push` — the image is built and validated, then discarded. Only merges to `main` produce a published image.



