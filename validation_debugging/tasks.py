"""
Celery tasks for Validation & Debugging Agent.

This module handles:
- Starting validation sessions (transpile ST/IR → SMV, run NuSMV, analyze results)
- Applying user feedback (fix hints, property overrides), re-running checks
- Persisting session state to DB and streaming progress over WebSocket
"""

import asyncio
import os
import logging
import uuid
from datetime import datetime
from typing import Any, Dict, Optional

from celery import Task
from sqlalchemy import select, update

from shared.celery_app import celery_app, DatabaseManager
from shared.database import AsyncSessionLocal, Session, Job
from .agent import ValidationDebuggingAgent, execute_enhanced_debugging_workflow

# Configure logging
logger = logging.getLogger(__name__)

# ---- WebSocket publishing (support Notifier or manager fallback) ----
try:
    from shared.websocket_manager import WebSocketNotifier

    def publish_ws(user_id: str, job_id: str, progress: int, status: str, message: Optional[str] = None) -> None:
        """Publish WebSocket update using WebSocketNotifier"""
        WebSocketNotifier.publish_job_update(user_id, job_id, progress, status, message)

except Exception as e:
    logger.warning(f"WebSocketNotifier not available, using fallback: {e}")
    # Conservative fallback if only ConnectionManager is available
    from shared.websocket_manager import manager

    def publish_ws(user_id: str, job_id: str, progress: int, status: str, message: Optional[str] = None) -> None:
        """Publish WebSocket update using manager fallback"""
        try:
            payload = {
                "user_id": user_id, 
                "job_id": job_id, 
                "progress": progress, 
                "status": status, 
                "message": message
            }
            asyncio.run(manager.broadcast_to_user(user_id, payload))
        except Exception as e:
            logger.error(f"WebSocket publish failed: {e}")


# ---- Agent instance management ----
def _get_agent_instance() -> ValidationDebuggingAgent:
    """Get or create agent instance with proper configuration"""
    try:
        return ValidationDebuggingAgent(
            openai_api_key=os.getenv("OPENAI_API_KEY"),
            google_api_key=os.getenv("GOOGLE_API_KEY"),
            tavily_api_key=os.getenv("TAVILY_API_KEY"),
        )
    except Exception as e:
        logger.error(f"Failed to create agent instance: {e}")
        raise


# ---- Utility: DB state R/W ----
def _load_session_state_sync(session_id: str) -> Dict[str, Any]:
    """Load session state from database (synchronous for Celery)"""
    try:
        # Convert string to UUID if needed
        if isinstance(session_id, str):
            try:
                session_uuid = uuid.UUID(session_id)
            except ValueError:
                # If it's not a valid UUID, create a new one (for testing)
                logger.warning(f"Invalid UUID format: {session_id}, creating new UUID")
                session_uuid = uuid.uuid4()
        else:
            session_uuid = session_id
            
        # Use synchronous database operations for Celery
        from shared.database import SessionLocal
        with SessionLocal() as db:
            session = db.query(Session).filter(Session.id == session_uuid).first()
            if not session:
                raise ValueError(f"Session {session_uuid} not found")
            return session.state_data or {}
    except Exception as e:
        logger.error(f"Failed to load session state: {e}")
        raise


def _save_session_state_sync(session_id: str, new_state: Dict[str, Any], status: str) -> None:
    """Save session state to database (synchronous for Celery)"""
    try:
        # Convert string to UUID if needed
        if isinstance(session_id, str):
            try:
                session_uuid = uuid.UUID(session_id)
            except ValueError:
                # If it's not a valid UUID, create a new one (for testing)
                logger.warning(f"Invalid UUID format: {session_id}, creating new UUID")
                session_uuid = uuid.uuid4()
        else:
            session_uuid = session_id
            
        # Use synchronous database operations for Celery
        from shared.database import SessionLocal
        with SessionLocal() as db:
            session = db.query(Session).filter(Session.id == session_uuid).first()
            if session:
                session.state_data = new_state
                session.status = status
                session.updated_at = datetime.utcnow()
                if status == "completed":
                    session.completed_at = datetime.utcnow()
                db.commit()
            else:
                logger.warning(f"Session {session_uuid} not found for update")
    except Exception as e:
        logger.error(f"Failed to save session state: {e}")
        raise


# ---- Task Base with progress helpers ----
class ProgressTask(Task):
    """Base task class with progress tracking capabilities"""
    
    def update_progress(self, job_id: str, user_id: str, pct: int, message: Optional[str] = None, status: str = "running") -> None:
        """Update job progress and publish WebSocket update"""
        try:
            # Persist job status + progress
            asyncio.run(DatabaseManager.update_job_status(job_id, status, pct))
            # Push WS update
            publish_ws(user_id, job_id, pct, status, message)
        except Exception as e:
            logger.error(f"Failed to update progress: {e}")


# ---- Celery tasks ----
@celery_app.task(bind=True, base=ProgressTask, name="validation.start_validation_task")
def start_validation_task(self, job_id: str, session_id: str, user_id: str, base_inputs: Dict[str, Any]) -> Dict[str, Any]:
    """
    Start validation workflow until waiting for input or completion.
    
    Args:
        job_id: Celery job ID
        session_id: Session ID
        user_id: User ID
        base_inputs: Validation request inputs
        
    Returns:
        Task result dictionary
    """
    try:
        logger.info(f"Starting validation task for session {session_id}")
        self.update_progress(job_id, user_id, 5, "Starting validation workflow...")

        # Debug: Log the inputs
        logger.info(f"DEBUG: base_inputs = {base_inputs}")
        logger.info(f"DEBUG: base_inputs type = {type(base_inputs)}")
        logger.info(f"DEBUG: base_inputs keys = {list(base_inputs.keys()) if isinstance(base_inputs, dict) else 'Not a dict'}")
        
        # Get agent instance
        agent = _get_agent_instance()

        self.update_progress(job_id, user_id, 20, "Preparing & transpiling (if needed)...")

        # Execute validation workflow - ensure synchronous execution
        logger.info("DEBUG: About to call execute_enhanced_debugging_workflow")
        try:
            state = agent.execute_enhanced_debugging_workflow(base_inputs=base_inputs, prev_state=None)
            logger.info(f"DEBUG: Workflow execution result state = {state}")
            logger.info(f"DEBUG: Workflow execution result state type = {type(state)}")
            logger.info(f"DEBUG: Workflow execution result state keys = {list(state.keys()) if isinstance(state, dict) else 'Not a dict'}")
        except Exception as workflow_error:
            logger.error(f"Workflow execution failed: {workflow_error}")
            state = {
                "error_message": str(workflow_error),
                "is_complete": False,
                "waiting_for_user": False,
                "workflow_status": "error"
            }
        
        # Determine status based on workflow result
        logger.info(f"DEBUG: Analyzing workflow result for status determination")
        logger.info(f"DEBUG: state.get('error_message') = {state.get('error_message')}")
        logger.info(f"DEBUG: state.get('waiting_for_user') = {state.get('waiting_for_user')}")
        logger.info(f"DEBUG: state.get('is_complete') = {state.get('is_complete')}")

        if state.get("error_message"):
            status = "error"
        elif state.get("waiting_for_user"):
            status = "waiting_for_user"
        elif state.get("is_complete"):
            status = "completed"
        else:
            status = "active"

        logger.info(f"DEBUG: Determined status = {status}")

        # Save session state
        _save_session_state_sync(session_id, state, status)

        # Update progress
        progress_message = "Waiting for your input..." if status == "waiting_for_user" else "Validation complete"
        self.update_progress(job_id, user_id, 100, progress_message, "completed")

        logger.info(f"Validation task completed for session {session_id}")
        result_dict = {
            "status": "success",
            "waiting_for_user": bool(state.get("waiting_for_user")),
            "is_complete": bool(state.get("is_complete")),
            "workflow_status": state.get("workflow_status"),
            "error_message": state.get("error_message")
        }
        logger.info(f"DEBUG: Returning result_dict = {result_dict}")
        return result_dict
        
    except Exception as e:
        logger.error(f"Validation task failed: {e}")
        self.update_progress(job_id, user_id, 0, f"Validation failed: {e}", "failed")
        raise


@celery_app.task(bind=True, base=ProgressTask, name="validation.process_feedback_task")
def process_feedback_task(self, job_id: str, session_id: str, user_id: str, feedback: Dict[str, Any]) -> Dict[str, Any]:
    """
    Apply user feedback/fixes and re-run validation checks.
    
    Args:
        job_id: Celery job ID
        session_id: Session ID
        user_id: User ID
        feedback: User feedback data
        
    Returns:
        Task result dictionary
    """
    try:
        logger.info(f"Processing feedback for session {session_id}")
        self.update_progress(job_id, user_id, 10, "Applying your feedback & regenerating...")
        
        # Load current session state
        current_state = _load_session_state_sync(session_id)
        
        # Get agent instance
        agent = _get_agent_instance()
        
        self.update_progress(job_id, user_id, 35, "Re-running verification...")
        
        # Apply feedback using agent
        new_state = agent.apply_feedback(current_state=current_state, feedback=feedback)
        
        # Determine status
        if new_state.get("error_message"):
            status = "error"
        elif new_state.get("is_complete"):
            status = "completed"
        else:
            status = "waiting_for_user"
        
        # Save updated state
        _save_session_state_sync(session_id, new_state, status)
        
        self.update_progress(job_id, user_id, 100, "Update complete", "completed")
        
        logger.info(f"Feedback processing completed for session {session_id}")
        return {
            "status": "success",
            "is_complete": bool(new_state.get("is_complete")),
            "waiting_for_user": bool(new_state.get("waiting_for_user")),
            "workflow_status": new_state.get("workflow_status"),
            "error_message": new_state.get("error_message")
        }
        
    except Exception as e:
        logger.error(f"Feedback processing failed: {e}")
        self.update_progress(job_id, user_id, 0, f"Failed to process feedback: {e}", "failed")
        raise


# ---- Additional utility tasks ----
@celery_app.task(bind=True, base=ProgressTask, name="validation.cancel_session_task")
def cancel_session_task(self, job_id: str, session_id: str, user_id: str) -> Dict[str, Any]:
    """
    Cancel a validation session and clean up resources.
    
    Args:
        job_id: Celery job ID
        session_id: Session ID
        user_id: User ID
        
    Returns:
        Task result dictionary
    """
    try:
        logger.info(f"Cancelling session {session_id}")
        self.update_progress(job_id, user_id, 10, "Cancelling session...")
        
        # Update session status to cancelled
        async def _cancel_session():
            async with AsyncSessionLocal() as db:
                await db.execute(
                    update(Session)
                    .where(Session.id == session_id)
                    .values(
                        status="cancelled",
                        updated_at=datetime.utcnow()
                    )
                )
                await db.commit()
        
        asyncio.run(_cancel_session())
        
        self.update_progress(job_id, user_id, 100, "Session cancelled", "completed")
        
        return {
            "status": "success",
            "message": "Session cancelled successfully"
        }
        
    except Exception as e:
        logger.error(f"Session cancellation failed: {e}")
        self.update_progress(job_id, user_id, 0, f"Failed to cancel session: {e}", "failed")
        raise