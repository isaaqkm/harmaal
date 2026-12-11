#!/usr/bin/env bash
set -e

# The Compose migration service applies schema changes before this container starts.
echo "Initializing roles, root account, and development demo data..."
python -m api.bootstrap

echo "Starting Harmaal API with Gunicorn and Uvicorn workers on :8000..."
exec gunicorn api.main:app \
  --worker-class uvicorn.workers.UvicornWorker \
  --workers "${WEB_CONCURRENCY:-2}" \
  --bind 0.0.0.0:8000 \
  --access-logfile - \
  --error-logfile -
