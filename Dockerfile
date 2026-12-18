# Python 3.12 slim base
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    MOVIEHUB_ENVIRONMENT=production

WORKDIR /app

# Install uv for fast, locked dependency installs
COPY --from=ghcr.io/astral-sh/uv:latest /uv /bin/uv

# Install runtime dependencies from uv.lock (reproducible, no dev group).
# Skip the project itself: app/ is not in the build context yet, and its
# dynamic version is read from app/version.py.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# Copy application code. .git is not excluded by .dockerignore, so a git-checkout
# context records its exact commit; a platform that builds from a file snapshot
# (no .git) falls back to the GitHub head of the branch at build time.
COPY . .
RUN uv sync --frozen --no-dev

# CI can pass the exact commit (--build-arg GIT_COMMIT=$(git rev-parse HEAD));
# otherwise the build resolves it from .git or the GitHub branch head.
ARG GIT_COMMIT=
ARG GIT_BRANCH=
RUN uv run python -c "from app.services.system_info import write_build_info; write_build_info()" && rm -rf .git

# Apply migrations then launch the app
EXPOSE 8000
CMD ["sh", "-c", "uv run alembic -c app/alembic.ini upgrade head && uv run uvicorn app.main:app --host 0.0.0.0 --port 8000"]
