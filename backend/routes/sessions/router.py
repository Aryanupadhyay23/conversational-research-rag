import logging
from typing import Optional
from fastapi import APIRouter, HTTPException, Query

from backend.services import get_agent_service
from backend.database import (
    sanitize_username,
    aget_user_sessions_from_redis,
    asave_user_sessions_to_redis,
    adelete_user_session_from_redis,
    aclear_user_all_sessions_from_redis,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Sessions & Redis Memory"])


@router.get("/user/{username}/sessions")
async def get_user_sessions_endpoint(username: str):
    """Fetch stored conversation sessions for a given user from Upstash Redis asynchronously."""
    clean_user = sanitize_username(username)
    sessions = await aget_user_sessions_from_redis(clean_user)
    return {"status": "success", "username": clean_user, "sessions": sessions}


@router.post("/user/{username}/sessions")
async def save_user_sessions_endpoint(username: str, payload: dict):
    """Save or update conversation sessions list for a user in Upstash Redis asynchronously."""
    clean_user = sanitize_username(username)
    sessions = payload.get("sessions", payload)
    if not isinstance(sessions, dict) or any(
        not isinstance(item, dict) or not isinstance(item.get("messages", []), list)
        for item in sessions.values()
    ):
        raise HTTPException(422, "Expected a dictionary of chat sessions.")

    success = await asave_user_sessions_to_redis(clean_user, sessions)
    if not success:
        raise HTTPException(503, "Could not save sessions.")
    return {"status": "success", "username": clean_user}


@router.delete("/user/{username}/session/{session_id}")
async def delete_user_session_endpoint(username: str, session_id: str):
    """Delete a single session, its checkpointer memory, and its retriever from Upstash Redis and AgentService asynchronously."""
    clean_user = sanitize_username(username)
    service = get_agent_service()
    success = await adelete_user_session_from_redis(clean_user, session_id, checkpointer=service.checkpointer)
    if not success:
        raise HTTPException(503, "Could not delete session.")
    service.remove_session_retriever(session_id=session_id, username=clean_user)
    return {"status": "success", "username": clean_user, "session_id": session_id}


@router.post("/user/{username}/clear")
async def clear_user_sessions_endpoint(username: str):
    """Clear all conversation sessions, checkpointer memory, and retrievers for a user from Upstash Redis and AgentService asynchronously."""
    clean_user = sanitize_username(username)
    service = get_agent_service()
    success = await aclear_user_all_sessions_from_redis(clean_user, checkpointer=service.checkpointer)
    if not success:
        raise HTTPException(503, "Could not clear sessions.")
    service.clear_user_retrievers(username=clean_user)
    return {"status": "success", "username": clean_user}


@router.post("/session/{session_id}/clear")
async def clear_session_memory(session_id: str, username: Optional[str] = Query(None)):
    """Clear conversational memory checkpointer and retriever for the specified session asynchronously."""
    service = get_agent_service()
    clean_user = sanitize_username(username)
    await service.aclear_memory(session_id=session_id, username=clean_user)
    service.remove_session_retriever(session_id=session_id, username=clean_user)
    return {"status": "success", "session_id": session_id, "message": "Memory checkpointer and retriever cleared."}
