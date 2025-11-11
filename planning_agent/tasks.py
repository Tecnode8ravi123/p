"""
Celery tasks for Planning Service
- Runs long workflows and streams progress to users via WebSocket + DB.
"""
import asyncio
import os
from datetime import datetime
from typing import Any, Dict
from shared.json_utils import to_jsonable
from celery import Task
from shared.celery_app import celery_app, DatabaseManager
from shared.websocket_manager import WebSocketNotifier
from shared.celery_app import celery_app, WorkerSessionLocal, run_async
from shared.database import Session, Job
from sqlalchemy import select, update
from .agent import MultiAgentPLCPlanner
from uuid import UUID

class CallbackTask(Task):
    """Base Celery task that knows how to publish progress to DB + WS."""

    def update_progress(self, job_id: str, user_id: str, progress: int,
                        message: str | None = None, status: str = "running") -> None:
        # Update DB
        run_async(DatabaseManager.update_job_status(job_id, status, progress, error_message=message))
        # Push over WS
        WebSocketNotifier.publish_job_update(user_id, job_id, progress, status, message)


@celery_app.task(bind=True, base=CallbackTask, name="planning.start_planning_task")
def start_planning_task(self, job_id: str, session_id: str, user_id: str, base_inputs: Dict[str, Any]):
    """Kick off the planning workflow until it either needs user input or finishes."""
    try:
        self.update_progress(job_id, user_id, 10, "Initializing planning workflow...")

        # Lazy import to keep worker light at boot
        from .agent import MultiAgentPLCPlanner , DynamicQuestion, InformationGap

        planner = MultiAgentPLCPlanner(
            openai_api_key=os.getenv("OPENAI_API_KEY"),
            google_api_key=os.getenv("GOOGLE_API_KEY"),
            tavily_api_key=os.getenv("TAVILY_API_KEY"),
        )

        self.update_progress(job_id, user_id, 25, "Preparing initial state...")
        initial_state = planner.initialize_state(base_inputs)

        self.update_progress(job_id, user_id, 45, "Running agents (gap analysis, enrichment, question generation)...")
        state = planner._auto_continue_workflow(initial_state)
        safe_state = to_jsonable(state)
        # Persist session state
        async def _save_state():
            async with WorkerSessionLocal() as db:
                safe_state = to_jsonable(state) 
                sid = UUID(session_id) 
                await db.execute(
                    update(Session)
                    .where(Session.id == sid)
                    .values(
                        state_data=safe_state,
                        status="waiting_for_user" if state.get("waiting_for_user") else ("completed" if state.get("is_complete") else "active"),
                        completed_at=datetime.utcnow() if state.get("is_complete") else None,
                        updated_at=datetime.utcnow(),
                    )
                )
                await db.commit()

        run_async(_save_state())

        # Final progress
        self.update_progress(
        job_id,
        user_id,
        100,
        "Waiting for your input..." if state.get("waiting_for_user") else "Done",
        "completed"
    )
    #     if state.get("waiting_for_user"):
    #         self.update_progress(job_id, user_id, 100, "Waiting for your input...", "completed")
    #     else:
    #         self.update_progress(job_id, user_id, 100, "Planning workflow completed.", "completed")

    #     return {
    #         "status": "success",
    #         "waiting_for_user": bool(state.get("waiting_for_user")),
    #         "current_question": state.get("current_question"),
    #     }

    except Exception as e:
        self.update_progress(job_id, user_id, 0, f"Planning failed: {e}", "failed")
        raise


@celery_app.task(bind=True, base=CallbackTask, name="planning.process_user_response_task")
def process_user_response_task(self, job_id: str, session_id: str, user_id: str, user_response: Dict[str, Any]):
    """Continue the workflow after the user answers a question."""
    try:
        self.update_progress(job_id, user_id, 10, "Processing your response...")

        # Load current session state
        async def _load_state():
            async with WorkerSessionLocal() as db:
                sid = UUID(session_id) 
                result = await db.execute(select(Session).filter(Session.id == sid))
                session = result.scalar_one()
                return session.state_data

        current_state = run_async(_load_state())

        self.update_progress(job_id, user_id, 35, "Updating plan and re-running agents...")

        from .agent import MultiAgentPLCPlanner
        planner = MultiAgentPLCPlanner(
            openai_api_key=os.getenv("OPENAI_API_KEY"),
            google_api_key=os.getenv("GOOGLE_API_KEY"),
            tavily_api_key=os.getenv("TAVILY_API_KEY"),
        )

        # Apply user's answer
        updated_state = planner.provide_user_response(
            state=current_state,
            selected_option=user_response.get("selected_option"),
            option_index=user_response.get("option_index"),
            manual_input=user_response.get("manual_input"),
        )

        # Drive workflow forward
        final_state = planner._auto_continue_workflow(updated_state)

        # Persist new state
        async def _save_state():
            async with WorkerSessionLocal() as db:
                safe_state = to_jsonable(final_state) 
                sid = UUID(session_id) 
                await db.execute(
                    update(Session)
                    .where(Session.id == sid)
                    .values(
                        state_data=safe_state,
                        status="completed" if final_state.get("is_complete") else "waiting_for_user",
                        completed_at=datetime.utcnow() if final_state.get("is_complete") else None,
                        updated_at=datetime.utcnow(),
                    )
                )
                await db.commit()

        run_async(_save_state())

        self.update_progress(job_id, user_id, 100, "Step saved.", "completed")

        # return {
        #     "status": "success",
        #     "is_complete": bool(final_state.get("is_complete")),
        #     "waiting_for_user": bool(final_state.get("waiting_for_user")),
        # }

    except Exception as e:
        self.update_progress(job_id, user_id, 0, f"Failed to process response: {e}", "failed")
        raise
