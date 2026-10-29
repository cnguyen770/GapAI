FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app
COPY pyproject.toml ./
COPY app/ app/
RUN pip install .
COPY alembic.ini ./
COPY alembic/ alembic/
COPY scripts/ scripts/

RUN useradd --create-home --uid 1000 worker
USER worker

CMD ["python", "-m", "app.worker"]
