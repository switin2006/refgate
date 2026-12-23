FROM python:3.13-slim-trixie AS base
# RefGate depends on exact Git behaviour, so the Git version is pinned.
RUN apt-get update \
    && apt-get install -y --no-install-recommends "git=1:2.47.*" \
    && rm -rf /var/lib/apt/lists/*
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
RUN useradd --create-home --uid 10001 refgate \
    && install -d -o refgate -g refgate /data
ENV REFGATE_DATA_DIR=/data
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

FROM base AS test
COPY requirements-dev.txt ./
RUN pip install --no-cache-dir -r requirements-dev.txt
COPY pyproject.toml ./
COPY refgate ./refgate
COPY tests ./tests
USER refgate
CMD ["sh", "-c", "ruff check --no-cache . && ruff format --no-cache --check . && pytest"]

FROM base AS app
COPY refgate ./refgate
USER refgate
EXPOSE 8000
CMD ["sh", "-c", "python -m refgate.db.migrate && exec uvicorn --factory refgate.api.app:create_app --host 0.0.0.0 --port 8000"]
