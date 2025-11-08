"""
Celery tasks for the Full Pipeline (Planning -> Coding -> Validation/Debugging)

- Creates stage sessions & jobs directly (same DB schema you already use)
- Triggers each stage's Celery task
- Waits until a stage either completes or needs user input
- Persists pipeline state to DB and publishes WebSocket progress updates
- Enhanced input derivation between stages
- Better error handling and progress tracking
"""

from __future__ import annotations

import asyncio
import os
import time
import uuid
from datetime import datetime
from typing import Any, Dict, Optional, Tuple

from celery import Task

from sqlalchemy import select, update

from shared.celery_app import celery_app, DatabaseManager, WorkerSessionLocal, run_async
from shared.database import Session, Job
from shared.websocket_manager import WebSocketNotifier

from .models import (
    PipelineStageName,
    PipelineStatus,
    InputDerivationHelper,
    PipelineProgressUpdate,
    StageProgressUpdate,
)

# Import stage start tasks (these should exist in your 3 agent services)
from planning_agent.tasks import start_planning_task
from coding_agent.tasks import start_coding_task
from validation_debugging.tasks import start_validation_task


# -------------
# WS helper with enhanced pipeline updates
# -------------
def publish_ws(user_id: str, job_id: str, progress: int, status: str, message: Optional[str] = None) -> None:
    try:
        WebSocketNotifier.publish_job_update(user_id, job_id, progress, status, message)
    except Exception:
        # Don't crash tasks because WS failed
        pass


def publish_pipeline_progress(user_id: str, pipeline_session_id: str, current_stage: PipelineStageName, 
                            stage_progress: int, overall_progress: int, message: Optional[str] = None, 
                            status: str = "running") -> None:
    """Publish pipeline-specific progress update"""
    try:
        update_data = PipelineProgressUpdate(
            pipeline_session_id=pipeline_session_id,
            current_stage=current_stage,
            stage_progress=stage_progress,
            overall_progress=overall_progress,
            message=message,
            status=status,
            timestamp=str(time.time())
        )
        
        # Publish to WebSocket
        WebSocketNotifier.publish_job_update(
            user_id, 
            pipeline_session_id, 
            overall_progress, 
            status, 
            f"[{current_stage.value.upper()}] {message}" if message else None
        )
    except Exception as e:
        print(f"Failed to publish pipeline progress: {e}")


def publish_stage_progress(user_id: str, pipeline_session_id: str, stage: PipelineStageName,
                         stage_session_id: str, progress: int, message: Optional[str] = None,
                         status: str = "running") -> None:
    """Publish stage-specific progress update"""
    try:
        update_data = StageProgressUpdate(
            pipeline_session_id=pipeline_session_id,
            stage=stage,
            stage_session_id=stage_session_id,
            progress=progress,
            message=message,
            status=status,
            timestamp=str(time.time())
        )
        
        # Calculate overall progress based on stage
        stage_weights = {
            PipelineStageName.PLANNING: (0, 33),
            PipelineStageName.CODING: (33, 66),
            PipelineStageName.VALIDATION: (66, 100)
        }
        
        start_pct, end_pct = stage_weights.get(stage, (0, 100))
        overall_progress = start_pct + (progress * (end_pct - start_pct) // 100)
        
        publish_pipeline_progress(user_id, pipeline_session_id, stage, progress, overall_progress, message, status)
    except Exception as e:
        print(f"Failed to publish stage progress: {e}")


# -------------
# DB helpers
# -------------
async def _get_session(session_id: str) -> Session:
    async with WorkerSessionLocal() as db:
        result = await db.execute(select(Session).where(Session.id == session_id))
        s = result.scalar_one()
        return s


async def _save_session_state(session_id: str, state_data: Dict[str, Any], status: str) -> None:
    async with WorkerSessionLocal() as db:
        await db.execute(
            update(Session)
            .where(Session.id == session_id)
            .values(
                state_data=state_data,
                status=status,
                updated_at=datetime.utcnow(),
                completed_at=(datetime.utcnow() if status == "completed" else None),
            )
        )
        await db.commit()


async def _create_stage_session_job(
    user_id: str,
    service_type: str,
    initial_state: Dict[str, Any],
    task_name: str,
) -> Tuple[str, str]:
    """
    Create a stage Session + Job row and return (session_id, job_id)
    """
    async with WorkerSessionLocal() as db:
        session_id = uuid.uuid4()
        stage_session = Session(
            id=session_id,
            user_id=user_id,
            service_type=service_type,
            status="active",
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow(),
            state_data=initial_state,
        )
        db.add(stage_session)

        job_id = uuid.uuid4()
        stage_job = Job(
            id=job_id,
            session_id=session_id,
            user_id=user_id,
            task_name=task_name,
            status="pending",
            progress=0,
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow(),
        )
        db.add(stage_job)
        await db.commit()
        return str(session_id), str(job_id)


async def _set_job_task_id(job_id: str, task_id: str) -> None:
    async with WorkerSessionLocal() as db:
        await db.execute(
            update(Job)
            .where(Job.id == job_id)
            .values(task_id=task_id, updated_at=datetime.utcnow())
        )
        await db.commit()


async def _read_stage_flags(session_id: str) -> Dict[str, Any]:
    """
    Read the current 'waiting_for_user' and 'is_complete' flags
    from the stage's Session.state_data JSON.
    Enhanced to extract more stage output data.
    """
    s = await _get_session(session_id)
    sd = s.state_data or {}
    return {
        "waiting_for_user": bool(sd.get("waiting_for_user", False)),
        "is_complete": bool(sd.get("is_complete", False)),
        "current_question": sd.get("current_question"),
        "error_message": sd.get("error_message"),
        "artifacts": sd.get("artifacts", []),
        "state_diagram": sd.get("state_diagram"),
        "mermaid_diagram": sd.get("mermaid_diagram"),
        "metadata": sd.get("metadata", {}),
        "report": sd.get("report", {}),
        "st_code": sd.get("st_code"),
        "code": sd.get("code"),
        "fixed_code": sd.get("fixed_code"),
        "validation_status": sd.get("validation_status"),
        # Include full state data for comprehensive output extraction
        "full_state": sd,
    }


# -------------
# Task base
# -------------
class PipelineTask(Task):
    def update_progress(self, job_id: str, user_id: str, pct: int, message: Optional[str] = None, status: str = "running"):
        run_async(DatabaseManager.update_job_status(job_id, status, pct))
        publish_ws(user_id, job_id, pct, status, message)


# -------------
# Enhanced Orchestration
# -------------
def _max_wait_seconds(options: Dict[str, Any], default: int) -> int:
    v = options.get("max_wait_seconds")
    try:
        return int(v) if v is not None else default
    except Exception:
        return default


def _sleep_interval(options: Dict[str, Any], default: float) -> float:
    v = options.get("poll_interval_seconds")
    try:
        return float(v) if v is not None else default
    except Exception:
        return default


async def _persist_pipeline_state(pipeline_session_id: str, state: Dict[str, Any], status: PipelineStatus) -> None:
    await _save_session_state(pipeline_session_id, state, status.value if isinstance(status, PipelineStatus) else str(status))


def _seed_pipeline_state(planning_inputs: Dict[str, Any], coding_inputs: Optional[Dict[str, Any]], validation_inputs: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    return {
        "pipeline_status": PipelineStatus.INITIALIZING.value,
        "current_stage": PipelineStageName.PLANNING.value,
        "overall_progress": 0,
        "stages": {
            PipelineStageName.PLANNING.value: {
                "stage": PipelineStageName.PLANNING.value,
                "session_id": None,
                "job_id": None,
                "status": "pending",
                "waiting_for_user": False,
                "is_complete": False,
                "error_message": None,
                "current_question": None,
                "preview_artifacts": [],
                "outputs": {},
                "meta": {"inputs": planning_inputs or {}},
            },
            PipelineStageName.CODING.value: {
                "stage": PipelineStageName.CODING.value,
                "session_id": None,
                "job_id": None,
                "status": "pending",
                "waiting_for_user": False,
                "is_complete": False,
                "error_message": None,
                "current_question": None,
                "preview_artifacts": [],
                "outputs": {},
                "meta": {"inputs": coding_inputs or {}},
            },
            PipelineStageName.VALIDATION.value: {
                "stage": PipelineStageName.VALIDATION.value,
                "session_id": None,
                "job_id": None,
                "status": "pending",
                "waiting_for_user": False,
                "is_complete": False,
                "error_message": None,
                "current_question": None,
                "preview_artifacts": [],
                "outputs": {},
                "meta": {"inputs": validation_inputs or {}},
            },
        },
    }


def _update_stage_preview_from_flags(stage_state: Dict[str, Any], flags: Dict[str, Any]) -> None:
    """Enhanced stage state update with output extraction"""
    stage_state["waiting_for_user"] = bool(flags.get("waiting_for_user"))
    stage_state["is_complete"] = bool(flags.get("is_complete"))
    stage_state["error_message"] = flags.get("error_message")
    cq = flags.get("current_question")
    stage_state["current_question"] = cq if isinstance(cq, dict) else None
    
    # Extract preview artifacts
    preview = []
    for a in (flags.get("artifacts") or []):
        if isinstance(a, dict) and a.get("filename"):
            preview.append(a["filename"])
    stage_state["preview_artifacts"] = preview
    
    # Extract stage outputs for next stage
    outputs = {}
    
    # Common outputs
    if flags.get("state_diagram"):
        outputs["state_diagram"] = flags["state_diagram"]
    if flags.get("mermaid_diagram"):
        outputs["mermaid_diagram"] = flags["mermaid_diagram"]
    if flags.get("metadata"):
        outputs["metadata"] = flags["metadata"]
    if flags.get("artifacts"):
        outputs["artifacts"] = flags["artifacts"]
    if flags.get("st_code"):
        outputs["st_code"] = flags["st_code"]
    if flags.get("code"):
        outputs["code"] = flags["code"]
    if flags.get("fixed_code"):
        outputs["fixed_code"] = flags["fixed_code"]
    if flags.get("report"):
        outputs["report"] = flags["report"]
    if flags.get("validation_status"):
        outputs["validation_status"] = flags["validation_status"]
        
    stage_state["outputs"] = outputs


def _wait_for_stage(session_id: str, timeout_s: int, interval_s: float) -> Dict[str, Any]:
    """
    Poll the stage session until it either waits for user or completes.
    Returns the flags dict from _read_stage_flags.
    """
    start = time.time()
    while True:
        flags = run_async(_read_stage_flags(session_id))
        if flags["waiting_for_user"] or flags["is_complete"]:
            return flags
        if time.time() - start > timeout_s:
            raise TimeoutError("Stage did not reach a terminal/waiting state in time.")
        time.sleep(interval_s)


# -----------------------------
# Enhanced Celery Tasks
# -----------------------------
@celery_app.task(bind=True, base=PipelineTask, name="pipeline.start_pipeline_task")
def start_pipeline_task(self, job_id: str, pipeline_session_id: str, user_id: str, planning_inputs: Dict[str, Any], coding_inputs: Optional[Dict[str, Any]] = None, validation_inputs: Optional[Dict[str, Any]] = None, options: Optional[Dict[str, Any]] = None):
    """
    Enhanced pipeline orchestration with better input derivation and progress tracking.
    
    Start the full pipeline:
      1) Planning -> wait (complete or waiting_for_user)
      2) Coding   -> wait (complete or waiting_for_user)  
      3) Validation -> wait until complete
    If any stage needs user input, we persist state and EXIT (status waiting_for_input).
    Client can call /pipeline/sessions/{id}/resume to continue later.
    """
    options = options or {}
    try:
        self.update_progress(job_id, user_id, 3, "Initializing pipeline...")
        publish_pipeline_progress(user_id, pipeline_session_id, PipelineStageName.PLANNING, 0, 3, "Initializing pipeline...")
        
        state = _seed_pipeline_state(planning_inputs, coding_inputs, validation_inputs)
        run_async(_persist_pipeline_state(pipeline_session_id, state, PipelineStatus.INITIALIZING))

        max_wait = _max_wait_seconds(options, default=1800)         # 30 minutes
        interval = _sleep_interval(options, default=2.0)            # poll every 2s

        # ---------- STAGE 1: PLANNING ----------
        self.update_progress(job_id, user_id, 8, "Starting planning stage...")
        publish_pipeline_progress(user_id, pipeline_session_id, PipelineStageName.PLANNING, 10, 8, "Starting planning stage...")
        
        plan_init_state = {
            "base_inputs": (planning_inputs or {}),
            "workflow_status": "initializing",
            "current_step": 0,
            "waiting_for_user": False,
            "is_complete": False,
            "error_message": None,
            "current_question": None,
        }
        plan_session_id, plan_job_id = run_async(_create_stage_session_job(user_id, "planning", plan_init_state, "start_planning_workflow"))

        async_task = start_planning_task.delay(
            job_id=plan_job_id, session_id=plan_session_id, user_id=user_id, base_inputs=planning_inputs or {}
        )
        run_async(_set_job_task_id(plan_job_id, str(async_task.id)))

        # Persist stage refs in pipeline state
        state["pipeline_status"] = PipelineStatus.RUNNING.value
        state["current_stage"] = PipelineStageName.PLANNING.value
        s_planning = state["stages"][PipelineStageName.PLANNING.value]
        s_planning.update({"session_id": plan_session_id, "job_id": plan_job_id, "status": "running"})
        run_async(_persist_pipeline_state(pipeline_session_id, state, PipelineStatus.RUNNING))

        # Wait for planning result
        publish_pipeline_progress(user_id, pipeline_session_id, PipelineStageName.PLANNING, 50, 25, "Planning in progress...")
        flags = _wait_for_stage(plan_session_id, max_wait, interval)
        _update_stage_preview_from_flags(s_planning, flags)
        s_planning["status"] = "waiting_for_user" if flags["waiting_for_user"] else "completed"
        
        if flags["waiting_for_user"]:
            state["pipeline_status"] = PipelineStatus.WAITING_FOR_INPUT.value
            run_async(_persist_pipeline_state(pipeline_session_id, state, PipelineStatus.WAITING_FOR_INPUT))
            publish_pipeline_progress(user_id, pipeline_session_id, PipelineStageName.PLANNING, 100, 30, "Planning needs your input.", "waiting_for_input")
            self.update_progress(job_id, user_id, 30, "Planning needs your input.", "completed")
            return {"status": "waiting_for_user", "stage": "planning", "planning_session_id": plan_session_id}

        # ---------- STAGE 2: CODING ----------
        publish_pipeline_progress(user_id, pipeline_session_id, PipelineStageName.CODING, 0, 35, "Starting coding stage...")
        self.update_progress(job_id, user_id, 35, "Starting coding stage...")
        
        # Enhanced input derivation
        coding_inputs = InputDerivationHelper.derive_coding_inputs(flags, coding_inputs or {})
        
        code_init_state = {
            "base_inputs": (coding_inputs or {}),
            "workflow_status": "initializing",
            "current_step": 0,
            "waiting_for_user": False,
            "is_complete": False,
            "error_message": None,
            "current_question": None,
            "artifacts": [],
            "logs": [],
            "warnings": [],
            "errors": [],
        }
        code_session_id, code_job_id = run_async(_create_stage_session_job(user_id, "coding", code_init_state, "start_coding"))
        async_task = start_coding_task.delay(
            job_id=code_job_id, session_id=code_session_id, user_id=user_id, base_inputs=coding_inputs or {}
        )
        run_async(_set_job_task_id(code_job_id, str(async_task.id)))

        state["current_stage"] = PipelineStageName.CODING.value
        s_coding = state["stages"][PipelineStageName.CODING.value]
        s_coding.update({"session_id": code_session_id, "job_id": code_job_id, "status": "running"})
        run_async(_persist_pipeline_state(pipeline_session_id, state, PipelineStatus.RUNNING))

        publish_pipeline_progress(user_id, pipeline_session_id, PipelineStageName.CODING, 50, 50, "Coding in progress...")
        flags_c = _wait_for_stage(code_session_id, max_wait, interval)
        _update_stage_preview_from_flags(s_coding, flags_c)
        s_coding["status"] = "waiting_for_user" if flags_c["waiting_for_user"] else "completed"
        
        if flags_c["waiting_for_user"]:
            state["pipeline_status"] = PipelineStatus.WAITING_FOR_INPUT.value
            run_async(_persist_pipeline_state(pipeline_session_id, state, PipelineStatus.WAITING_FOR_INPUT))
            publish_pipeline_progress(user_id, pipeline_session_id, PipelineStageName.CODING, 100, 65, "Coding needs your feedback.", "waiting_for_input")
            self.update_progress(job_id, user_id, 65, "Coding needs your feedback.", "completed")
            return {"status": "waiting_for_user", "stage": "coding", "coding_session_id": code_session_id}

        # ---------- STAGE 3: VALIDATION ----------
        publish_pipeline_progress(user_id, pipeline_session_id, PipelineStageName.VALIDATION, 0, 70, "Starting validation stage...")
        self.update_progress(job_id, user_id, 70, "Starting validation stage...")
        
        # Enhanced input derivation for validation
        validation_inputs = InputDerivationHelper.derive_validation_inputs(flags_c, flags, validation_inputs or {})
        
        val_init_state = {
            "base_inputs": (validation_inputs or {}),
            "workflow_status": "initializing",
            "current_step": 0,
            "waiting_for_user": False,
            "is_complete": False,
            "error_message": None,
            "current_question": None,
            "artifacts": [],
            "logs": [],
            "warnings": [],
            "errors": [],
            "report": {},
        }
        val_session_id, val_job_id = run_async(_create_stage_session_job(user_id, "validation_debugging", val_init_state, "start_validation"))
        async_task = start_validation_task.delay(
            job_id=val_job_id, session_id=val_session_id, user_id=user_id, base_inputs=validation_inputs or {}
        )
        run_async(_set_job_task_id(val_job_id, str(async_task.id)))

        state["current_stage"] = PipelineStageName.VALIDATION.value
        s_validation = state["stages"][PipelineStageName.VALIDATION.value]
        s_validation.update({"session_id": val_session_id, "job_id": val_job_id, "status": "running"})
        run_async(_persist_pipeline_state(pipeline_session_id, state, PipelineStatus.RUNNING))

        publish_pipeline_progress(user_id, pipeline_session_id, PipelineStageName.VALIDATION, 50, 85, "Validation in progress...")
        flags_v = _wait_for_stage(val_session_id, max_wait, interval)
        _update_stage_preview_from_flags(s_validation, flags_v)
        s_validation["status"] = "completed" if flags_v["is_complete"] else ("waiting_for_user" if flags_v["waiting_for_user"] else "running")

        # Should be complete at this point
        all_done = bool(flags_v["is_complete"])
        state["pipeline_status"] = PipelineStatus.COMPLETE.value if all_done else PipelineStatus.RUNNING.value
        state["overall_progress"] = 100 if all_done else 90
        run_async(_persist_pipeline_state(pipeline_session_id, state, PipelineStatus.COMPLETE if all_done else PipelineStatus.RUNNING))

        final_status = "completed" if all_done else "partial"
        final_message = "Pipeline finished successfully!" if all_done else "Validation incomplete."
        publish_pipeline_progress(user_id, pipeline_session_id, PipelineStageName.VALIDATION, 100, 100 if all_done else 90, final_message, final_status)
        self.update_progress(job_id, user_id, 100, final_message, "completed")
        
        return {
            "status": "success" if all_done else "partial",
            "planning_session_id": plan_session_id,
            "coding_session_id": code_session_id,
            "validation_session_id": val_session_id,
            "is_complete": all_done,
        }

    except Exception as e:
        # Mark pipeline error
        try:
            # best-effort read and mark
            s = run_async(_get_session(pipeline_session_id))
            sd = s.state_data or {}
            sd["pipeline_status"] = PipelineStatus.ERROR.value
            sd["error_message"] = str(e)
            sd["overall_progress"] = 0
            run_async(_persist_pipeline_state(pipeline_session_id, sd, PipelineStatus.ERROR))
            publish_pipeline_progress(user_id, pipeline_session_id, PipelineStageName.PLANNING, 0, 0, f"Pipeline failed: {e}", "failed")
        except Exception:
            pass
        self.update_progress(job_id, user_id, 0, f"Pipeline failed: {e}", "failed")
        raise


@celery_app.task(bind=True, base=PipelineTask, name="pipeline.resume_pipeline_task")
def resume_pipeline_task(self, job_id: str, pipeline_session_id: str, user_id: str, options: Optional[Dict[str, Any]] = None):
    """
    Enhanced resume pipeline with better stage management and input derivation.
    
    Resume the pipeline after user input on the blocked stage.
    We look at which stage is waiting, and continue forward.
    """
    options = options or {}
    try:
        self.update_progress(job_id, user_id, 5, "Resuming pipeline...")

        s = run_async(_get_session(pipeline_session_id))
        state = s.state_data or {}
        current_stage = state.get("current_stage", PipelineStageName.PLANNING.value)
        stages = state.get("stages", {})

        max_wait = _max_wait_seconds(options, default=1800)
        interval = _sleep_interval(options, default=2.0)

        # Helper to check and move past a stage if it's done
        def _resume_stage(stage_key: str, next_progress: int, next_message: str):
            ss = stages[stage_key]
            session_id = ss.get("session_id")
            if not session_id:
                raise RuntimeError(f"Pipeline inconsistent: missing {stage_key} session_id")
            
            stage_enum = PipelineStageName(stage_key)
            publish_pipeline_progress(user_id, pipeline_session_id, stage_enum, 50, next_progress - 10, f"Resuming {stage_key}...")
            
            flags = _wait_for_stage(session_id, max_wait, interval)
            _update_stage_preview_from_flags(ss, flags)
            ss["status"] = "waiting_for_user" if flags["waiting_for_user"] else ("completed" if flags["is_complete"] else "running")
            state["pipeline_status"] = PipelineStatus.WAITING_FOR_INPUT.value if flags["waiting_for_user"] else PipelineStatus.RUNNING.value
            run_async(_persist_pipeline_state(pipeline_session_id, state, PipelineStatus.WAITING_FOR_INPUT if flags["waiting_for_user"] else PipelineStatus.RUNNING))
            
            if flags["waiting_for_user"]:
                publish_pipeline_progress(user_id, pipeline_session_id, stage_enum, 100, next_progress, f"{stage_key} still waiting for input.", "waiting_for_input")
                self.update_progress(job_id, user_id, next_progress, f"{stage_key} still waiting for input.", "completed")
                return False
            
            publish_pipeline_progress(user_id, pipeline_session_id, stage_enum, 100, next_progress, next_message)
            self.update_progress(job_id, user_id, next_progress, next_message)
            return True

        # Progressively resume from the recorded current stage
        order = [PipelineStageName.PLANNING.value, PipelineStageName.CODING.value, PipelineStageName.VALIDATION.value]
        start_index = order.index(current_stage) if current_stage in order else 0

        # Advance through any remaining stages
        for idx in range(start_index, len(order)):
            stage_key = order[idx]
            if not _resume_stage(stage_key, next_progress=30 + idx * 30, next_message=f"{stage_key} stage advanced."):
                return {"status": "waiting_for_user", "stage": stage_key}

            # If we just finished planning, ensure coding exists and started
            if stage_key == PipelineStageName.PLANNING.value and idx + 1 < len(order):
                next_key = order[idx + 1]
                # If coding not created yet, start it.
                ss = stages[next_key]
                if not ss.get("session_id"):
                    # Build coding inputs from planning outputs if not present
                    plan_flags = run_async(_read_stage_flags(stages[PipelineStageName.PLANNING.value]["session_id"]))
                    coding_inputs = InputDerivationHelper.derive_coding_inputs(plan_flags, ss.get("meta", {}).get("inputs") or {})
                    
                    code_init_state = {
                        "base_inputs": coding_inputs or {},
                        "workflow_status": "initializing",
                        "current_step": 0,
                        "waiting_for_user": False,
                        "is_complete": False,
                        "error_message": None,
                        "current_question": None,
                        "artifacts": [],
                        "logs": [],
                        "warnings": [],
                        "errors": [],
                    }
                    code_session_id, code_job_id = run_async(_create_stage_session_job(user_id, "coding", code_init_state, "start_coding"))
                    async_task = start_coding_task.delay(
                        job_id=code_job_id, session_id=code_session_id, user_id=user_id, base_inputs=coding_inputs or {}
                    )
                    run_async(_set_job_task_id(code_job_id, str(async_task.id)))
                    ss.update({"session_id": code_session_id, "job_id": code_job_id, "status": "running"})
                    state["current_stage"] = PipelineStageName.CODING.value
                    run_async(_persist_pipeline_state(pipeline_session_id, state, PipelineStatus.RUNNING))

            # If we just finished coding, ensure validation exists and started
            if stage_key == PipelineStageName.CODING.value and idx + 1 < len(order):
                next_key = order[idx + 1]
                ss = stages[next_key]
                if not ss.get("session_id"):
                    code_flags = run_async(_read_stage_flags(stages[PipelineStageName.CODING.value]["session_id"]))
                    plan_flags = run_async(_read_stage_flags(stages[PipelineStageName.PLANNING.value]["session_id"]))
                    validation_inputs = InputDerivationHelper.derive_validation_inputs(code_flags, plan_flags, ss.get("meta", {}).get("inputs") or {})
                    
                    val_init_state = {
                        "base_inputs": validation_inputs or {},
                        "workflow_status": "initializing",
                        "current_step": 0,
                        "waiting_for_user": False,
                        "is_complete": False,
                        "error_message": None,
                        "current_question": None,
                        "artifacts": [],
                        "logs": [],
                        "warnings": [],
                        "errors": [],
                        "report": {},
                    }
                    val_session_id, val_job_id = run_async(_create_stage_session_job(user_id, "validation_debugging", val_init_state, "start_validation"))
                    async_task = start_validation_task.delay(
                        job_id=val_job_id, session_id=val_session_id, user_id=user_id, base_inputs=validation_inputs or {}
                    )
                    run_async(_set_job_task_id(val_job_id, str(async_task.id)))
                    ss.update({"session_id": val_session_id, "job_id": val_job_id, "status": "running"})
                    state["current_stage"] = PipelineStageName.VALIDATION.value
                    run_async(_persist_pipeline_state(pipeline_session_id, state, PipelineStatus.RUNNING))

        # After loop, final validation must be completed
        state["pipeline_status"] = PipelineStatus.COMPLETE.value
        state["overall_progress"] = 100
        run_async(_persist_pipeline_state(pipeline_session_id, state, PipelineStatus.COMPLETE))
        publish_pipeline_progress(user_id, pipeline_session_id, PipelineStageName.VALIDATION, 100, 100, "Pipeline complete.", "completed")
        self.update_progress(job_id, user_id, 100, "Pipeline complete.", "completed")
        return {"status": "success", "is_complete": True}

    except Exception as e:
        try:
            s = run_async(_get_session(pipeline_session_id))
            sd = s.state_data or {}
            sd["pipeline_status"] = PipelineStatus.ERROR.value
            sd["error_message"] = str(e)
            sd["overall_progress"] = 0
            run_async(_persist_pipeline_state(pipeline_session_id, sd, PipelineStatus.ERROR))
            publish_pipeline_progress(user_id, pipeline_session_id, PipelineStageName.PLANNING, 0, 0, f"Resume failed: {e}", "failed")
        except Exception:
            pass
        self.update_progress(job_id, user_id, 0, f"Resume failed: {e}", "failed")
        raise