FROM python:3.14.11-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /usr/local/bin/uv
WORKDIR /srv
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

FROM python:3.14.11-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg tzdata && rm -rf /var/lib/apt/lists/* && useradd --uid 1000 --create-home videobot && install -d -o videobot -g videobot /data/database /data/backups /data/downloads
WORKDIR /srv
COPY --from=build /srv/.venv .venv
COPY alembic.ini .
COPY alembic alembic
COPY app app
ENV PATH="/srv/.venv/bin:$PATH" PYTHONDONTWRITEBYTECODE=1
USER videobot
ENTRYPOINT ["python","-m","app.main"]
