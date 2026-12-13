FROM python:3.15-slim AS base

# uv installs the exact versions from uv.lock.
COPY --from=ghcr.io/astral-sh/uv:0.13.15 /uv /usr/local/bin/uv

ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_PYTHON_DOWNLOADS=never \
    UV_CACHE_DIR=/tmp/uv-cache \
    PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

ARG UID=1000
ARG GID=1000
# -o: the IDs may already be taken in the image (CI runners use their own).
RUN groupadd -o -g ${GID} app && useradd -o -u ${UID} -g app -m app

WORKDIR /app

FROM base

COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-install-project && rm -rf /tmp/uv-cache

USER app
ENTRYPOINT ["python", "-m", "paperbot"]
