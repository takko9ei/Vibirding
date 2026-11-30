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
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
RUN groupadd --gid 10001 vibirding \
    && useradd --uid 10001 --gid vibirding --no-create-home vibirding \
    && install -d -o vibirding -g vibirding /app/media
COPY vibirding/ ./vibirding/
COPY alembic.ini ./
COPY migrations/ ./migrations/
COPY scripts/import_ebird_taxonomy.py ./scripts/
COPY --from=frontend-build /build/frontend/dist/ ./frontend/dist/

ARG VIBIRDING_BUILD_SHA=""
ENV VIBIRDING_BUILD_SHA=${VIBIRDING_BUILD_SHA}
USER vibirding
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "vibirding.api.deployment:create_service_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
