# One image for both Fly processes: the API (which also serves the web app) and the Telegram bot.
FROM node:22-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
# Public values, baked into the bundle. VITE_DEV_LOGIN stays unset in production.
ARG VITE_TELEGRAM_BOT_USERNAME=""
ARG VITE_TELEGRAM_APP_SHORT_NAME=""
RUN npm run build

FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /srv
COPY backend/pyproject.toml ./
COPY backend/app ./app
RUN pip install --no-cache-dir ".[postgres]"
COPY backend/alembic.ini ./
COPY backend/migrations ./migrations
COPY --from=web /web/dist ./web
ENV Z2_WEB_DIST=/srv/web
RUN useradd --system app
USER app
EXPOSE 8000
# WebSocket URLs carry the user's JWT, and uvicorn logs them at INFO even without the access log.
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--log-level", "warning"]
