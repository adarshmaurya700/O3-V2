FROM node:22-bookworm-slim AS frontend
WORKDIR /build
ENV NEXT_TELEMETRY_DISABLED=1
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/app ./app
COPY frontend/public ./public
COPY frontend/next.config.mjs frontend/postcss.config.cjs frontend/tailwind.config.cjs frontend/tsconfig.json ./
RUN npm run build

FROM python:3.12-slim-bookworm
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 O3V2_DEPLOYMENT=1 \
    OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 \
    O3V2_DB=/app/.runtime/campus.sqlite
COPY requirements-lock.txt ./
RUN pip install --disable-pip-version-check --no-cache-dir -r requirements-lock.txt
RUN mkdir -p /app/.runtime
COPY local_runtime.py analyst_cases.py analyst_identity.py api.py arena.py campus.py console_api.py deployment_access.py detection.py foresight.py gateway_investigation.py graph_engine.py graph_lab.py o3.py operations.py response_interlock.py telemetry.py temporal.py ./
COPY results/final/study/benchmark.json ./results/benchmark.json
COPY --from=frontend /build/out ./frontend/out
EXPOSE 10000
CMD ["sh", "-c", "exec python -m uvicorn api:app --host 0.0.0.0 --port \"${PORT:-10000}\" --workers 1"]
