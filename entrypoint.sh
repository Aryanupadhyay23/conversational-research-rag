#!/bin/bash
set -euo pipefail

# Keep the API private to the container. Streamlit is the only public process.
uvicorn api:app --host 127.0.0.1 --port 8000 &
BACKEND_PID=$!

cleanup() {
    if [ -n "${FRONTEND_PID:-}" ]; then
        kill "${FRONTEND_PID}" 2>/dev/null || true
    fi
    kill "${BACKEND_PID}" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

# Do not expose a UI that cannot reach its API.
STARTUP_ATTEMPTS="${BACKEND_STARTUP_ATTEMPTS:-30}"
for attempt in $(seq 1 "${STARTUP_ATTEMPTS}"); do
    if curl --fail --silent http://127.0.0.1:8000/health >/dev/null; then
        break
    fi
    if ! kill -0 "${BACKEND_PID}" 2>/dev/null; then
        echo "FastAPI backend exited during startup." >&2
        wait "${BACKEND_PID}" || true
        exit 1
    fi
    if [ "${attempt}" = "${STARTUP_ATTEMPTS}" ]; then
        echo "FastAPI backend did not become healthy in time." >&2
        exit 1
    fi
    sleep 1
done

STREAMLIT_ARGS=(run app.py --server.port 7860 --server.address 0.0.0.0)
if [ -n "${STREAMLIT_SERVER_BASE_URL_PATH:-}" ]; then
    STREAMLIT_ARGS+=(--server.baseUrlPath "${STREAMLIT_SERVER_BASE_URL_PATH}")
fi

streamlit "${STREAMLIT_ARGS[@]}" &
FRONTEND_PID=$!
wait "${FRONTEND_PID}"
