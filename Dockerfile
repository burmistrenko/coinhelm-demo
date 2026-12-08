# The frontend bundle is the same on every CPU, so it is built once on the build machine's
# own platform; only the Python stage is built per target platform.
FROM --platform=$BUILDPLATFORM node:22-alpine AS frontend-build
WORKDIR /build/frontend
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim AS application
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
WORKDIR /app
COPY backend/ /app/backend/
RUN pip install --no-cache-dir /app/backend
COPY backend/migrations/ /app/migrations/
COPY deploy/demo/ /app/demo/
COPY --from=frontend-build /build/frontend/dist/ /app/frontend/
COPY deploy/docker-entrypoint.sh /usr/local/bin/coinhelm-entrypoint
RUN chmod 755 /usr/local/bin/coinhelm-entrypoint
ENTRYPOINT ["coinhelm-entrypoint"]
