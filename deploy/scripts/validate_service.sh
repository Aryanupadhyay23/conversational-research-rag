#!/bin/bash
set -e

CONTAINER_NAME="research-paper-rag-container"
MAX_ATTEMPTS="${VALIDATE_MAX_ATTEMPTS:-30}"
SLEEP_SECONDS="${VALIDATE_SLEEP_SECONDS:-5}"

for attempt in $(seq 1 "${MAX_ATTEMPTS}"); do
    if ! docker container inspect "${CONTAINER_NAME}" >/dev/null 2>&1; then
        echo "Container ${CONTAINER_NAME} is not present." >&2
        exit 1
    fi

    status=$(docker inspect \
        --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}unknown{{end}}' \
        "${CONTAINER_NAME}")
    echo "Health check attempt ${attempt}/${MAX_ATTEMPTS}: ${status}"

    frontend_ok=false
    if curl -sf http://127.0.0.1:8502/_stcore/health >/dev/null 2>&1 || \
       curl -sf http://127.0.0.1:8502/research-rag/_stcore/health >/dev/null 2>&1 || \
       curl -sf http://127.0.0.1:8502/research-rag/ >/dev/null 2>&1 || \
       curl -sf http://127.0.0.1:8502/ >/dev/null 2>&1; then
        frontend_ok=true
    fi

    if [ "${status}" = "healthy" ] && [ "${frontend_ok}" = true ]; then
        echo "Research Paper RAG container is healthy."
        exit 0
    fi

    # Direct probe fallback: verify both co-located services are responding.
    backend_ok=false
    if docker exec "${CONTAINER_NAME}" curl -sf http://127.0.0.1:8000/health >/dev/null 2>&1; then
        backend_ok=true
    fi
    if [ "${backend_ok}" = true ] && [ "${frontend_ok}" = true ]; then
        echo "Direct backend and frontend probes succeeded. Container is online and responsive."
        exit 0
    fi

    sleep "${SLEEP_SECONDS}"
done

echo "Container did not become healthy within the validation window." >&2
docker logs --tail 200 "${CONTAINER_NAME}" >&2 || true
exit 1
