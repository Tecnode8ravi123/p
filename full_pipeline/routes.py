"""
Enhanced Full Pipeline API
- Creates pipeline sessions & jobs
- Kicks Celery tasks to orchestrate planning -> coding -> validation
- Streams job progress over WebSocket (via shared.websocket_manager)
- Provides detailed stage information and result aggregation
- Handles user input at any stage
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from shared.auth import get_current_user
from shared.database import Job, Session, User, get_db
from shared.websocket_manager import manager

from .models import (
    PipelineCreateRequest,
    PipelineResumeRequest,
    PipelineStateResponse,
    PipelineResult,
    PipelineStageName,
    PipelineStatus,
    StageState,
    QuestionResponse,
    PlanningOutputs,
    CodingOutputs,
    ValidationOutputs,
)
from .tasks import start_pipeline_task, resume_pipeline_task

router = APIRouter(prefix="/pipeline", tags=["Full Pipeline"])


# =====================================
# WebSocket Endpoints
# =====================================
@router.websocket("/ws/{user_id}")
async def websocket_endpoint(websocket: WebSocket, user_id: str):
    """
    Enhanced WebSocket endpoint for pipeline progress updates.
    Aggregates updates from all stages and provides pipeline-level progress.
    """
    try:
        await manager.connect(websocket, user_id)
        print(f"Pipeline WebSocket connected for user {user_id}")
        
        while True:
            # Keep connection alive and handle any client messages
            message = await websocket.receive_text()
            # Could handle client commands here if needed
            
    except WebSocketDisconnect:
        manager.disconnect(websocket, user_id)
        print(f"Pipeline WebSocket disconnected for user {user_id}")
    except Exception as e:
        # Don't crash server on WS noise
        print(f"Pipeline WebSocket error for user {user_id}: {e}")
        manager.disconnect(websocket, user_id)


# =====================================
# Pipeline Session Management
# =====================================
@router.post("/sessions", response_model=PipelineStateResponse)
async def create_pipeline_session(
    request: PipelineCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Create a new pipeline session and start the orchestration.
    Enhanced with better state initialization and validation.
    """
    try:
        pipeline_session_id = uuid.uuid4()

        # Enhanced initial pipeline state
        initial_state: Dict[str, any] = {
            "pipeline_status": PipelineStatus.INITIALIZING.value,
            "current_stage": PipelineStageName.PLANNING.value,
            "overall_progress": 0,
            "stages": {
                PipelineStageName.PLANNING.value: {
                    "stage": PipelineStageName.PLANNING.value,
                    "status": "pending", 
                    "session_id": None, 
                    "job_id": None, 
                    "waiting_for_user": False, 
                    "is_complete": False, 
                    "current_question": None, 
                    "error_message": None, 
                    "preview_artifacts": [],
                    "outputs": {},
                    "meta": {"inputs": request.planning_inputs}
                },
                PipelineStageName.CODING.value: {
                    "stage": PipelineStageName.CODING.value,
                    "status": "pending", 
                    "session_id": None, 
                    "job_id": None, 
                    "waiting_for_user": False, 
                    "is_complete": False, 
                    "current_question": None, 
                    "error_message": None, 
                    "preview_artifacts": [],
                    "outputs": {},
                    "meta": {"inputs": request.coding_inputs or {}}
                },
                PipelineStageName.VALIDATION.value: {
                    "stage": PipelineStageName.VALIDATION.value,
                    "status": "pending", 
                    "session_id": None, 
                    "job_id": None, 
                    "waiting_for_user": False, 
                    "is_complete": False, 
                    "current_question": None, 
                    "error_message": None, 
                    "preview_artifacts": [],
                    "outputs": {},
                    "meta": {"inputs": request.validation_inputs or {}}
                },
            },
        }

        # Create pipeline session
        pipeline_session = Session(
            id=pipeline_session_id,
            user_id=current_user.id,
            service_type="pipeline",
            status="active",
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow(),
            state_data=initial_state,
        )
        db.add(pipeline_session)
        await db.flush()  # Flush to get the session ID available for foreign key

        # Create pipeline job
        job_id = uuid.uuid4()
        job = Job(
            id=job_id,
            session_id=pipeline_session_id,
            user_id=current_user.id,
            task_name="pipeline.start",
            status="pending",
            progress=0,
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow(),
        )
        db.add(job)
        await db.commit()

        # Start pipeline orchestration
        async_task = start_pipeline_task.delay(
            job_id=str(job_id),
            pipeline_session_id=str(pipeline_session_id),
            user_id=str(current_user.id),
            planning_inputs=request.planning_inputs,
            coding_inputs=request.coding_inputs or {},
            validation_inputs=request.validation_inputs or {},
            options=request.options or {},
        )
        await db.execute(update(Job).where(Job.id == job_id).values(task_id=str(async_task.id), updated_at=datetime.utcnow()))
        await db.commit()

        # Return enhanced response
        return PipelineStateResponse(
            pipeline_session_id=str(pipeline_session_id),
            pipeline_status=PipelineStatus.INITIALIZING,
            current_stage=PipelineStageName.PLANNING,
            overall_progress=0,
            stages={
                PipelineStageName.PLANNING: StageState(
                    stage=PipelineStageName.PLANNING,
                    session_id=None, job_id=None,
                    status="pending", waiting_for_user=False, is_complete=False,
                    error_message=None, current_question=None, preview_artifacts=[], 
                    outputs={}, meta={"inputs": request.planning_inputs}
                ),
                PipelineStageName.CODING: StageState(
                    stage=PipelineStageName.CODING,
                    session_id=None, job_id=None,
                    status="pending", waiting_for_user=False, is_complete=False,
                    error_message=None, current_question=None, preview_artifacts=[], 
                    outputs={}, meta={"inputs": request.coding_inputs or {}}
                ),
                PipelineStageName.VALIDATION: StageState(
                    stage=PipelineStageName.VALIDATION,
                    session_id=None, job_id=None,
                    status="pending", waiting_for_user=False, is_complete=False,
                    error_message=None, current_question=None, preview_artifacts=[], 
                    outputs={}, meta={"inputs": request.validation_inputs or {}}
                ),
            },
            is_complete=False,
        )

    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to create pipeline: {e}")


@router.get("/sessions/{pipeline_session_id}", response_model=PipelineStateResponse)
async def get_pipeline_session(
    pipeline_session_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Get current pipeline session state with enhanced stage information.
    """
    result = await db.execute(
        select(Session).where(Session.id == pipeline_session_id, Session.user_id == current_user.id)
    )
    s = result.scalar_one_or_none()
    if not s:
        raise HTTPException(status_code=404, detail="Pipeline session not found")

    state = s.state_data or {}
    
    try:
        status = PipelineStatus(state.get("pipeline_status", PipelineStatus.INITIALIZING.value))
    except Exception:
        status = PipelineStatus.INITIALIZING

    current_stage_value = state.get("current_stage", PipelineStageName.PLANNING.value)
    try:
        current_stage = PipelineStageName(current_stage_value)
    except Exception:
        current_stage = PipelineStageName.PLANNING

    # Convert stage data to StageState models
    stages_data = state.get("stages", {})
    stages = {}
    
    for stage_name, stage_data in stages_data.items():
        try:
            stage_enum = PipelineStageName(stage_name)
            stages[stage_enum] = StageState(
                stage=stage_enum,
                session_id=stage_data.get("session_id"),
                job_id=stage_data.get("job_id"),
                status=stage_data.get("status", "pending"),
                waiting_for_user=stage_data.get("waiting_for_user", False),
                is_complete=stage_data.get("is_complete", False),
                error_message=stage_data.get("error_message"),
                current_question=QuestionResponse(**stage_data["current_question"]) if stage_data.get("current_question") else None,
                preview_artifacts=stage_data.get("preview_artifacts", []),
                outputs=stage_data.get("outputs", {}),
                meta=stage_data.get("meta", {}),
            )
        except Exception as e:
            print(f"Error converting stage {stage_name}: {e}")
            continue

    return PipelineStateResponse(
        pipeline_session_id=str(s.id),
        pipeline_status=status,
        current_stage=current_stage,
        overall_progress=state.get("overall_progress", 0),
        stages=stages,
        error_message=state.get("error_message"),
        is_complete=(status == PipelineStatus.COMPLETE),
    )


@router.post("/sessions/{pipeline_session_id}/resume", response_model=PipelineStateResponse)
async def resume_pipeline(
    pipeline_session_id: str,
    request: PipelineResumeRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Resume pipeline after user has provided input to a blocked stage.
    Enhanced with better state validation.
    """
    # Verify pipeline session exists
    result = await db.execute(
        select(Session).where(Session.id == pipeline_session_id, Session.user_id == current_user.id)
    )
    s = result.scalar_one_or_none()
    if not s:
        raise HTTPException(status_code=404, detail="Pipeline session not found")
    
    state = s.state_data or {}
    if state.get("pipeline_status") != PipelineStatus.WAITING_FOR_INPUT.value:
        raise HTTPException(status_code=400, detail="Pipeline is not waiting for input")

    # Create a resume job
    job_id = uuid.uuid4()
    job = Job(
        id=job_id,
        session_id=pipeline_session_id,
        user_id=current_user.id,
        task_name="pipeline.resume",
        status="pending",
        progress=0,
        created_at=datetime.utcnow(),
        updated_at=datetime.utcnow(),
    )
    db.add(job)
    await db.commit()

    async_task = resume_pipeline_task.delay(
        job_id=str(job_id),
        pipeline_session_id=str(pipeline_session_id),
        user_id=str(current_user.id),
        options={},
    )
    await db.execute(update(Job).where(Job.id == job_id).values(task_id=str(async_task.id), updated_at=datetime.utcnow()))
    await db.commit()

    # Return current snapshot (will be updated by the task)
    return await get_pipeline_session(pipeline_session_id, current_user, db)


# =====================================
# Pipeline Results and Artifacts
# =====================================
@router.get("/sessions/{pipeline_session_id}/result", response_model=PipelineResult)
async def get_pipeline_result(
    pipeline_session_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Get comprehensive pipeline results with outputs from all stages.
    Enhanced with structured output extraction.
    """
    result = await db.execute(
        select(Session).where(Session.id == pipeline_session_id, Session.user_id == current_user.id)
    )
    s = result.scalar_one_or_none()
    if not s:
        raise HTTPException(status_code=404, detail="Pipeline session not found")

    state = s.state_data or {}
    stages = state.get("stages", {})
    
    # Extract session IDs
    planning_session_id = (stages.get(PipelineStageName.PLANNING.value) or {}).get("session_id")
    coding_session_id = (stages.get(PipelineStageName.CODING.value) or {}).get("session_id")
    validation_session_id = (stages.get(PipelineStageName.VALIDATION.value) or {}).get("session_id")

    try:
        status = PipelineStatus(state.get("pipeline_status", PipelineStatus.INITIALIZING.value))
    except Exception:
        status = PipelineStatus.INITIALIZING

    # Extract structured outputs from each stage
    planning_outputs = None
    coding_outputs = None
    validation_outputs = None
    
    planning_stage = stages.get(PipelineStageName.PLANNING.value, {})
    if planning_stage.get("outputs"):
        try:
            planning_outputs = PlanningOutputs(
                state_diagram=planning_stage["outputs"].get("state_diagram"),
                metadata=planning_stage["outputs"].get("metadata", {}),
                is_complete=planning_stage.get("is_complete", False),
                error_message=planning_stage.get("error_message")
            )
        except Exception as e:
            print(f"Error extracting planning outputs: {e}")
    
    coding_stage = stages.get(PipelineStageName.CODING.value, {})
    if coding_stage.get("outputs"):
        try:
            coding_outputs = CodingOutputs(
                st_code=coding_stage["outputs"].get("st_code") or coding_stage["outputs"].get("code"),
                artifacts=coding_stage["outputs"].get("artifacts", []),
                is_complete=coding_stage.get("is_complete", False),
                error_message=coding_stage.get("error_message")
            )
        except Exception as e:
            print(f"Error extracting coding outputs: {e}")
    
    validation_stage = stages.get(PipelineStageName.VALIDATION.value, {})
    if validation_stage.get("outputs"):
        try:
            validation_outputs = ValidationOutputs(
                validation_status=validation_stage["outputs"].get("validation_status", "pending"),
                fixed_code=validation_stage["outputs"].get("fixed_code"),
                artifacts=validation_stage["outputs"].get("artifacts", []),
                report=validation_stage["outputs"].get("report", {}),
                is_complete=validation_stage.get("is_complete", False),
                error_message=validation_stage.get("error_message")
            )
        except Exception as e:
            print(f"Error extracting validation outputs: {e}")

    # Create summary
    summary = {
        "current_stage": state.get("current_stage"),
        "overall_progress": state.get("overall_progress", 0),
        "stages": {
            "planning": {
                "session_id": planning_session_id,
                "status": planning_stage.get("status"),
                "artifacts_count": len(planning_stage.get("preview_artifacts", []))
            },
            "coding": {
                "session_id": coding_session_id,
                "status": coding_stage.get("status"),
                "artifacts_count": len(coding_stage.get("preview_artifacts", []))
            },
            "validation": {
                "session_id": validation_session_id,
                "status": validation_stage.get("status"),
                "artifacts_count": len(validation_stage.get("preview_artifacts", []))
            },
        },
    }

    return PipelineResult(
        pipeline_session_id=str(s.id),
        pipeline_status=status,
        planning_session_id=planning_session_id,
        coding_session_id=coding_session_id,
        validation_session_id=validation_session_id,
        planning_outputs=planning_outputs,
        coding_outputs=coding_outputs,
        validation_outputs=validation_outputs,
        summary=summary,
        error_message=state.get("error_message"),
        is_complete=(status == PipelineStatus.COMPLETE),
    )


# =====================================
# Stage-Specific Endpoints
# =====================================
@router.get("/sessions/{pipeline_session_id}/stages/{stage_name}")
async def get_stage_details(
    pipeline_session_id: str,
    stage_name: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Get detailed information about a specific stage within the pipeline.
    Allows drilling down into individual stage sessions.
    """
    # Verify pipeline session
    result = await db.execute(
        select(Session).where(Session.id == pipeline_session_id, Session.user_id == current_user.id)
    )
    pipeline_session = result.scalar_one_or_none()
    if not pipeline_session:
        raise HTTPException(status_code=404, detail="Pipeline session not found")
    
    # Validate stage name
    try:
        stage_enum = PipelineStageName(stage_name)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Invalid stage name: {stage_name}")
    
    state = pipeline_session.state_data or {}
    stages = state.get("stages", {})
    stage_data = stages.get(stage_name)
    
    if not stage_data:
        raise HTTPException(status_code=404, detail=f"Stage {stage_name} not found in pipeline")
    
    stage_session_id = stage_data.get("session_id")
    if not stage_session_id:
        return {
            "stage": stage_name,
            "status": "not_started",
            "pipeline_session_id": pipeline_session_id,
            "stage_session_id": None,
            "details": stage_data
        }
    
    # Get stage session details
    stage_result = await db.execute(
        select(Session).where(Session.id == stage_session_id, Session.user_id == current_user.id)
    )
    stage_session = stage_result.scalar_one_or_none()
    
    return {
        "stage": stage_name,
        "status": stage_data.get("status", "unknown"),
        "pipeline_session_id": pipeline_session_id,
        "stage_session_id": stage_session_id,
        "stage_session_data": stage_session.state_data if stage_session else None,
        "pipeline_stage_data": stage_data
    }


# =====================================
# Pipeline Management
# =====================================
@router.delete("/sessions/{pipeline_session_id}")
async def cancel_pipeline(
    pipeline_session_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Cancel a running pipeline and all its stage jobs.
    Enhanced with better cleanup and error handling.
    """
    # Fetch pipeline session + collect any stage jobs to cancel
    result = await db.execute(
        select(Session).where(Session.id == pipeline_session_id, Session.user_id == current_user.id)
    )
    s = result.scalar_one_or_none()
    if not s:
        raise HTTPException(status_code=404, detail="Pipeline session not found")

    stages = (s.state_data or {}).get("stages", {})

    # Best effort: revoke celery tasks (pipeline + stage jobs)
    from shared.celery_app import celery_app as _celery
    
    # Cancel pipeline jobs
    pj = await db.execute(select(Job).where(Job.session_id == pipeline_session_id, Job.status.in_(["pending", "running"])))
    cancelled_tasks = []
    
    for j in pj.scalars():
        if j.task_id:
            try:
                _celery.control.revoke(j.task_id, terminate=True)
                cancelled_tasks.append(j.task_id)
            except Exception as e:
                print(f"Failed to revoke pipeline task {j.task_id}: {e}")

    # Cancel stage jobs
    for key in [PipelineStageName.PLANNING.value, PipelineStageName.CODING.value, PipelineStageName.VALIDATION.value]:
        sid = (stages.get(key) or {}).get("session_id")
        if not sid:
            continue
        q = await db.execute(select(Job).where(Job.session_id == sid, Job.status.in_(["pending", "running"])))
        for j in q.scalars():
            if j.task_id:
                try:
                    _celery.control.revoke(j.task_id, terminate=True)
                    cancelled_tasks.append(j.task_id)
                except Exception as e:
                    print(f"Failed to revoke stage task {j.task_id}: {e}")

    # Mark jobs/sessions cancelled
    await db.execute(
        update(Job)
        .where(Job.session_id == pipeline_session_id, Job.status.in_(["pending", "running"]))
        .values(status="cancelled", updated_at=datetime.utcnow())
    )
    
    for key in [PipelineStageName.PLANNING.value, PipelineStageName.CODING.value, PipelineStageName.VALIDATION.value]:
        sid = (stages.get(key) or {}).get("session_id")
        if sid:
            await db.execute(
                update(Job)
                .where(Job.session_id == sid, Job.status.in_(["pending", "running"]))
                .values(status="cancelled", updated_at=datetime.utcnow())
            )
            await db.execute(
                update(Session)
                .where(Session.id == sid)
                .values(status="cancelled", updated_at=datetime.utcnow())
            )

    await db.execute(
        update(Session).where(Session.id == pipeline_session_id).values(status="cancelled", updated_at=datetime.utcnow())
    )
    await db.commit()
    
    return {
        "message": "Pipeline cancelled successfully",
        "cancelled_tasks": cancelled_tasks,
        "pipeline_session_id": pipeline_session_id
    }


# =====================================
# Health and Info Endpoints
# =====================================
@router.get("/health")
async def health_check():
    """Pipeline health check"""
    return {
        "status": "healthy",
        "service": "full_pipeline",
        "version": "2.0-enhanced",
        "features": ["orchestration", "live_streaming", "stage_management", "input_derivation"]
    }


@router.get("/info")
async def get_pipeline_info():
    """Get pipeline service information"""
    return {
        "name": "Full Pipeline Orchestrator",
        "version": "2.0-enhanced",
        "description": "Orchestrates planning -> coding -> validation workflow with live streaming and user interaction",
        "stages": [
            {
                "name": "planning",
                "description": "Multi-agent PLC planning with gap analysis and user interaction",
                "service_type": "planning"
            },
            {
                "name": "coding", 
                "description": "PLC code generation with deep search and RAG",
                "service_type": "coding"
            },
            {
                "name": "validation_debugging",
                "description": "ST code validation and debugging with NuSMV verification", 
                "service_type": "validation_debugging"
            }
        ],
        "features": [
            "Sequential stage orchestration",
            "Automatic input derivation between stages",
            "Live progress streaming via WebSocket",
            "User interaction handling at any stage",
            "Comprehensive error handling and recovery",
            "Stage-level result aggregation",
            "Pipeline state persistence"
        ],
        "endpoints": {
            "create": "POST /sessions - Create and start pipeline",
            "get": "GET /sessions/{id} - Get pipeline state",
            "resume": "POST /sessions/{id}/resume - Resume after user input",
            "result": "GET /sessions/{id}/result - Get final results",
            "stage_details": "GET /sessions/{id}/stages/{stage} - Get stage details",
            "cancel": "DELETE /sessions/{id} - Cancel pipeline",
            "websocket": "WS /ws/{user_id} - Live progress updates",
            "health": "GET /health - Health check",
            "info": "GET /info - Service information"
        }
    }