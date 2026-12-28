# TestPilot AI — Local-first QA Workstation (v1.0.0)
# Single-user container image; binds loopback ports only via docker-compose.yml.

FROM python:3.12-slim

ARG INSTALL_PLAYWRIGHT=false
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    APP_HOST=127.0.0.1 \
    AI_PROVIDER=disabled \
    ENABLE_TELEMETRY=false \
    ALLOW_PRODUCTION=false

WORKDIR /app

COPY pyproject.toml README.md alembic.ini ./
COPY app ./app
COPY ui ./ui
COPY migrations ./migrations
COPY demo ./demo
COPY .streamlit ./.streamlit

RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir . \
    && if [ "$INSTALL_PLAYWRIGHT" = "true" ]; then \
         pip install --no-cache-dir playwright && playwright install --with-deps chromium; \
       fi

RUN mkdir -p /app/data

EXPOSE 8000 8501

CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 127.0.0.1 --port 8000"]
