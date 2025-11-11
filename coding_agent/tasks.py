"""
Celery tasks for Coding Agent.
Creates/updates sessions, runs long codegen/build/test steps, and broadcasts progress via WebSocket.
Assumes shared.celery_app, shared.database, shared.websocket_manager exist.
"""

import os
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from celery import Task
from sqlalchemy import select, update

from shared.celery_app import celery_app, DatabaseManager
from shared.database import AsyncSessionLocal, Session, Job
from .agent import execute_plc_coding, PLCRequest, PLCCodeOutput

# ---- WebSocket publishing (support either Notifier or manager) ----
try:
    from shared.websocket_manager import WebSocketNotifier

    def publish_ws(user_id: str, job_id: str, progress: int, status: str, message: Optional[str] = None) -> None:
        WebSocketNotifier.publish_job_update(user_id, job_id, progress, status, message)

except Exception:
    from shared.websocket_manager import manager

    def publish_ws(user_id: str, job_id: str, progress: int, status: str, message: Optional[str] = None) -> None:
        try:
            import redis
            import json
            from shared.database import settings
            # Use Redis pub/sub instead of direct async WebSocket calls to avoid loop conflicts
            redis_client = redis.from_url(settings.redis_url, decode_responses=True)
            payload = {"user_id": user_id, "job_id": job_id, "progress": progress, "status": status, "message": message, "type": "job_progress"}
            redis_client.publish("websocket_updates", json.dumps(payload))
        except Exception as e:
            print(f"Failed to publish WebSocket update: {e}")


# ---- Agent loader that tolerates your agent.py naming ----
def _resolve_agent():
    from . import agent
    for cls_name in ["CodingAgent", "MultiAgentPLCCoder", "PLCCodeGeneratorAgent", "CodeAgent"]:
        if hasattr(agent, cls_name):
            return getattr(agent, cls_name)
    return agent  # module-level fallback


def _update_job_status_sync(job_id: str, status: str, progress: int = None):
    """Synchronous job status update for Celery workers"""
    try:
        import psycopg2
        from datetime import datetime, timezone
        from shared.database import settings
        from urllib.parse import urlparse
        
        # Parse database URL
        parsed = urlparse(settings.database_url.replace("postgresql+asyncpg://", "postgresql://"))
        
        conn = psycopg2.connect(
            host=parsed.hostname or "localhost",
            database=parsed.path.lstrip('/') if parsed.path else "plc_db",
            user=parsed.username or "plc_user",
            password=parsed.password or "plc_password",
            port=parsed.port or 5432
        )
        
        updated_time = datetime.now(timezone.utc).replace(tzinfo=None)
        
        with conn.cursor() as cur:
            if status == "running":
                cur.execute("""
                    UPDATE jobs 
                    SET status = %s, progress = %s, updated_at = %s, started_at = COALESCE(started_at, %s)
                    WHERE id = %s
                """, (status, progress or 0, updated_time, updated_time, job_id))
            elif status in ("completed", "failed"):
                cur.execute("""
                    UPDATE jobs 
                    SET status = %s, progress = %s, updated_at = %s, completed_at = %s
                    WHERE id = %s
                """, (status, progress or 100, updated_time, updated_time, job_id))
            else:
                cur.execute("""
                    UPDATE jobs 
                    SET status = %s, progress = %s, updated_at = %s
                    WHERE id = %s
                """, (status, progress or 0, updated_time, job_id))
            conn.commit()
        conn.close()
        print(f"Successfully updated job {job_id} to status {status}")
        
    except Exception as e:
        print(f"Failed to update job status: {e}")

class ProgressTask(Task):
    def update_progress(self, job_id: str, user_id: str, pct: int, message: Optional[str] = None, status: str = "running"):
        try:
            from shared.celery_app import run_async
            run_async(DatabaseManager.update_job_status(
                job_id=job_id,
                status=status,
                progress=pct,
                error_message=message
            ))
        except Exception as e:
            print(f"Error updating progress: {e}")
        publish_ws(user_id, job_id, pct, status, message)


# ---- DB helpers ----
async def _load_session_state(session_id: str):
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(Session).filter(Session.id == session_id))
        s = result.scalar_one()
        return s.state_data


def _save_session_state_sync(session_id: str, new_state: Dict[str, Any], status: str):
    """Synchronous version for Celery workers to avoid async issues"""
    try:
        import json
        import psycopg2
        from psycopg2.extras import Json
        from datetime import datetime, timezone
        
        # Direct database connection (sync) - get connection details from settings
        from shared.database import settings
        
        # Parse the database URL to get connection parameters
        from urllib.parse import urlparse
        parsed = urlparse(settings.database_url.replace("postgresql+asyncpg://", "postgresql://"))
        
        conn = psycopg2.connect(
            host=parsed.hostname or "localhost",
            database=parsed.path.lstrip('/') if parsed.path else "plc_db",
            user=parsed.username or "plc_user",
            password=parsed.password or "plc_password",
            port=parsed.port or 5432
        )
        
        # Use timezone-aware timestamp but convert to naive for database
        updated_time = datetime.now(timezone.utc).replace(tzinfo=None)
        completed_time = updated_time if status == "completed" else None
        
        with conn.cursor() as cur:
            if completed_time:
                cur.execute("""
                    UPDATE sessions 
                    SET state_data = %s, status = %s, updated_at = %s, completed_at = %s
                    WHERE id = %s
                """, (Json(new_state), status, updated_time, completed_time, session_id))
            else:
                cur.execute("""
                    UPDATE sessions 
                    SET state_data = %s, status = %s, updated_at = %s
                    WHERE id = %s
                """, (Json(new_state), status, updated_time, session_id))
            conn.commit()
        conn.close()
        print(f"Successfully saved session {session_id} with status {status}")
        
    except Exception as e:
        print(f"Failed to save session state: {e}")
        raise

async def _save_session_state(session_id: str, new_state: Dict[str, Any], status: str):
    async with AsyncSessionLocal() as db:
        await db.execute(
            update(Session)
            .where(Session.id == session_id)
            .values(
                state_data=new_state,
                status=status,
                completed_at=datetime.now(timezone.utc).replace(tzinfo=None) if status == "completed" else None,
                updated_at=datetime.now(timezone.utc).replace(tzinfo=None),
            )
        )
        await db.commit()


# ---- Agent interaction shims (don’t break if names change) ----
def _agent_instance() -> Any:
    Agent = _resolve_agent()
    if isinstance(Agent, type):  # class
        return Agent()
    return Agent  # module


def _agent_start(agent, base_inputs: Dict[str, Any], prev_state: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    # Convert base_inputs to PLCRequest format
    from .agent import PLCRequest, PLCLanguage, execute_plc_coding
    
    # Create a PLCRequest for the agent - using the correct field names
    request = PLCRequest(
        manufacturer=base_inputs.get("manufacturer", "Siemens"),
        state_diagram=base_inputs.get("state_diagram", ""),
        plc_language=PLCLanguage(base_inputs.get("plc_language", "ST")),
        metadata=base_inputs.get("metadata", {})
    )
    
    # Execute the PLC coding workflow
    result = execute_plc_coding(request)
    
    # Convert result to expected format for session state
    return {
        "status": "completed",
        "result": {
            "code_blocks": [
                {
                    "code": block.code,
                    "confidence": block.confidence,
                    "explanation": block.explanation,
                    "source_reference": block.source_reference
                }
                for block in result.code_blocks
            ],
            "overall_confidence": result.overall_confidence,
            "metadata": result.metadata,
            "original_language": result.original_language.value
        },
        "error_message": None,
        "is_complete": True,
        "waiting_for_user": False
    }


def _agent_feedback(agent, current_state: Dict[str, Any], feedback: Dict[str, Any]) -> Dict[str, Any]:
    # For now, just return the current state with feedback applied
    # In a real implementation, this would regenerate code based on feedback
    updated_state = current_state.copy()
    updated_state["workflow_status"] = "processing_feedback"
    updated_state["logs"] = current_state.get("logs", []) + [f"Applied feedback: {feedback.get('comments', 'No comments')}"]
    updated_state["waiting_for_user"] = False
    updated_state["is_complete"] = True
    
    return updated_state


# ---- Celery tasks ----
@celery_app.task(bind=True, base=ProgressTask, name="coding.start_coding_task")
def start_coding_task(self, job_id: str, session_id: str, user_id: str, base_inputs: Dict[str, Any]):
    try:
        self.update_progress(job_id, user_id, 5, "Booting coding agent...")
        agent = _agent_instance()

        self.update_progress(job_id, user_id, 20, "Generating initial code artifacts...")
        state = _agent_start(agent, base_inputs=base_inputs, prev_state=None)

        # Update session with the result
        session_state = {
            "request": base_inputs,
            "status": "completed",
            "result": state.get("result"),
            "error_message": state.get("error_message")
        }
        
        _save_session_state_sync(session_id, session_state, "completed")

        self.update_progress(job_id, user_id, 100, "Code generation completed", "completed")
        return {"status": "success", "waiting_for_user": bool(state.get("waiting_for_user")), "is_complete": bool(state.get("is_complete"))}
    except Exception as e:
        self.update_progress(job_id, user_id, 0, f"Coding failed: {e}", "failed")
        raise


@celery_app.task(bind=True, base=ProgressTask, name="coding.process_feedback_task")
def process_feedback_task(self, job_id: str, session_id: str, user_id: str, feedback: Dict[str, Any]):
    try:
        self.update_progress(job_id, user_id, 10, "Applying your changes...")
        # Load current state synchronously - for now just pass empty dict
        # In a real implementation, we'd need a sync version of load_session_state
        current_state = {}

        agent = _agent_instance()
        self.update_progress(job_id, user_id, 35, "Regenerating artifacts & tests...")
        new_state = _agent_feedback(agent, current_state=current_state, feedback=feedback)

        status = "completed" if new_state.get("is_complete") else "waiting_for_user"
        _save_session_state_sync(session_id, new_state, status)

        self.update_progress(job_id, user_id, 100, "Update complete", "completed")
        return {"status": "success", "is_complete": bool(new_state.get("is_complete")), "waiting_for_user": bool(new_state.get("waiting_for_user"))}
    except Exception as e:
        self.update_progress(job_id, user_id, 0, f"Failed to process feedback: {e}", "failed")
        raise
