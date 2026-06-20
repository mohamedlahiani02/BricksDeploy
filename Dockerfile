FROM ghcr.io/astral-sh/uv:python3.14-bookworm AS builder

WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN uv sync --no-dev --frozen


FROM ghcr.io/astral-sh/uv:python3.14-bookworm AS runtime

RUN apt-get update \
    && groupadd --system app \
    && useradd --system --gid app --create-home --home-dir /home/app app \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY --from=builder /app/.venv ./.venv
COPY . .

RUN mkdir -p /app/configs /app/artifacts && chown -R app:app /app
USER app

ENTRYPOINT [".venv/bin/python", "-m", "deployer.main"]
