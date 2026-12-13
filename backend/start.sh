#!/bin/sh
# Starts the API. With RUN_WORKER=1 and REDIS_URL set, also starts the background parsing worker
# in the same container: hosting free tiers often don't include separate worker services.
# On a paid plan, run the worker as its own service instead (`rq worker parsing --url $REDIS_URL`)
# so it can be scaled and restarted separately from the API.
set -e

if [ "${RUN_WORKER:-0}" = "1" ] && [ -n "${REDIS_URL:-}" ]; then
  rq worker parsing --url "$REDIS_URL" &
fi

exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" --proxy-headers --forwarded-allow-ips="*"
