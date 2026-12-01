FROM node:24-bookworm-slim AS frontend-build
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/index.html frontend/tsconfig*.json frontend/vite.config.ts ./
COPY frontend/src/ ./src/
RUN npm run build

FROM python:3.12-slim-bookworm
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
# Use PGDG so the backup client major matches the PostgreSQL 16 server.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl gnupg \
    && install -d /usr/share/postgresql-common/pgdg \
    && curl -fsS https://www.postgresql.org/media/keys/ACCC4CF8.asc \
        -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc \
    && echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] https://apt.postgresql.org/pub/repos/apt bookworm-pgdg main" \
        > /etc/apt/sources.list.d/pgdg.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends postgresql-client-16 \
    && rm -rf /var/lib/apt/lists/*
ENV PATH="/usr/lib/postgresql/16/bin:${PATH}"
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
RUN groupadd --gid 10001 vibirding \
    && useradd --uid 10001 --gid vibirding --no-create-home vibirding \
    && install -d -o vibirding -g vibirding /app/media
COPY vibirding/ ./vibirding/
COPY alembic.ini ./
COPY migrations/ ./migrations/
COPY scripts/import_ebird_taxonomy.py scripts/backup.py ./scripts/
COPY --from=frontend-build /build/frontend/dist/ ./frontend/dist/

ARG VIBIRDING_BUILD_SHA=""
ENV VIBIRDING_BUILD_SHA=${VIBIRDING_BUILD_SHA}
USER vibirding
CMD ["python", "-m", "uvicorn", "vibirding.api.deployment:create_service_app", "--factory", "--host", "127.0.0.1", "--port", "8000", "--forwarded-allow-ips", "127.0.0.1"]
