# Python 3.12 slim base
FROM python:3.12-slim

# Commit/branch/build time shown on the admin System Information page. Build
# platforms often strip .git from the context, so pass these as build args:
#   docker build --build-arg GIT_COMMIT=$(git rev-parse HEAD) \
#                --build-arg GIT_BRANCH=$(git rev-parse --abbrev-ref HEAD) .
ARG GIT_COMMIT=unknown
ARG GIT_BRANCH=unknown
ARG BUILD_DATE=unknown

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    MOVIEHUB_ENVIRONMENT=production \
    GIT_COMMIT=${GIT_COMMIT} \
    GIT_BRANCH=${GIT_BRANCH} \
    BUILD_DATE=${BUILD_DATE}

WORKDIR /app

# Install uv for fast, locked dependency installs
COPY --from=ghcr.io/astral-sh/uv:latest /uv /bin/uv

# Install runtime dependencies from uv.lock (reproducible, no dev group)
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

# Copy application code
COPY . .

# Record what this image was built from (the System Information page reads it),
# then drop .git so it never ships.
RUN uv run python -c "from app.services.system_info import write_build_info; write_build_info()" && rm -rf .git

# Persist uploaded media outside the image layer
VOLUME /app/uploads

# Apply migrations then launch the app
EXPOSE 8000
CMD ["sh", "-c", "uv run alembic upgrade head && uv run uvicorn app.main:app --host 0.0.0.0 --port 8000"]
