import json
import logging
from typing import Optional
from fastapi import APIRouter, Request, Form, HTTPException
from fastapi.responses import StreamingResponse

from backend.services import get_agent_service
from backend.database.redis import sanitize_username, thread_key

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Chat & Streaming"])


async def _extract_query_and_session(
    request: Request,
    query: Optional[str] = None,
    session_id: Optional[str] = None,
    username: Optional[str] = None,
) -> tuple[str, str, str, str]:
    """Helper to flexibly extract query, session_id, username, and prefixed thread_id."""
    if "application/json" in request.headers.get("content-type", "").lower():
        try:
            body = await request.json()
        except ValueError as exc:
            raise HTTPException(422, "Invalid JSON body.") from exc
        if not isinstance(body, dict):
            raise HTTPException(422, "Expected a JSON object.")
        query, session_id, username = (body.get(k) for k in ("query", "session_id", "username"))

    if not isinstance(query, str) or not query.strip():
        raise HTTPException(422, "A non-empty query is required.")
    if any(v is not None and not isinstance(v, str) for v in (session_id, username)):
        raise HTTPException(422, "Session ID and username must be strings.")
    user = sanitize_username(username or request.query_params.get("username"))
    session = (session_id or "").strip() or "default_session"
    return query.strip(), session, user, thread_key(user, session)


@router.post("/chat")
async def chat_query(
    request: Request,
    query: Optional[str] = Form(None),
    session_id: Optional[str] = Form(None),
    username: Optional[str] = Form(None),
):
    """Non-streaming JSON response endpoint."""
    user_query, s_id, user, thread_id = await _extract_query_and_session(request, query, session_id, username)
    service = get_agent_service()
    try:
        res = await service.aexecute_query(user_query, session_id=thread_id)
        return {
            "answer": res.answer,
            "route": res.route,
            "reflection_logs": res.reflection_logs,
            "sources": res.sources,
            "claim_analysis": res.claim_analysis,
            "metadata": res.metadata,
            "username": user,
            "session_id": s_id,
        }
    except Exception as e:
        logger.error(f"Error in chat endpoint: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/chat/stream")
async def chat_stream(
    request: Request,
    query: Optional[str] = Form(None),
    session_id: Optional[str] = Form(None),
    username: Optional[str] = Form(None),
):
    """
    Stream agent response, reasoning status, tokens, and final citations/metadata
    using Server-Sent Events (SSE).
    """
    user_query, s_id, user, thread_id = await _extract_query_and_session(request, query, session_id, username)
    service = get_agent_service()

    async def event_generator():
        try:
            async for event in service.astream_query(user_query, session_id=thread_id):
                yield f"data: {json.dumps(event)}\n\n"
            yield "data: [DONE]\n\n"
        except Exception as e:
            logger.error(f"Error during SSE streaming: {e}", exc_info=True)
            yield f"data: {json.dumps({'type': 'error', 'error': str(e)})}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no"
        }
    )
