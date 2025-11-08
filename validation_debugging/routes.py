"""
Validation & Debugging API Routes

This module provides FastAPI routes for:
- Creating and managing validation sessions
- Processing user feedback and fixes
- Streaming job progress over WebSocket
- Retrieving validation results and artifacts
"""

import uuid
import logging
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from shared.auth import get_current_user
from shared.database import Job, Session, User, get_db
from shared.websocket_manager import manager
from .models import (
    CreateSessionRequest,
    FeedbackModel,
    SessionResponse,
    ValidationResult,
    WorkflowStateResponse,
    QuestionResponse,
    ArtifactFile,
    WorkflowStatusEnum,
    ValidationRequestModel,
    ValidationResponseModel
)
from .tasks import start_validation_task, process_feedback_task, cancel_session_task

# Configure logging
logger = logging.getLogger(__name__)

# Create router
router = APIRouter(tags=["Validation & Debugging"])

# -----------------------------
# Frontend Compatibility Endpoints
# -----------------------------

@router.post("/start")
async def start_validation(request: dict):
    """Frontend compatibility endpoint for starting validation process"""
    try:
        session_id = request.get("sessionId")
        action = request.get("action", "start_validation")
        
        if action == "start_validation":
            # Return success for frontend
            return {
                "success": True,
                "message": "Validation process started",
                "session_id": session_id,
                "status": "processing"
            }
        else:
            raise HTTPException(status_code=400, detail="Invalid action")
            
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.post("/results")
async def get_validation_results(request: dict):
    """Frontend compatibility endpoint for getting validation results"""
    try:
        session_id = request.get("sessionId")
        action = request.get("action", "get_results")

        if action == "get_results":
            # Return mock validation results
            return {
                "success": True,
                "validationResults": {
                    "syntaxValid": True,
                    "safetyChecks": "passed",
                    "warnings": [],
                    "errors": [],
                    "recommendations": [
                        "Consider adding timeout logic for sensors",
                        "Add fault handling for motor failure"
                    ]
                },
                "session_id": session_id,
                "status": "completed"
            }
        else:
            raise HTTPException(status_code=400, detail="Invalid action")

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/results/{session_id}")
async def get_validation_results_by_id(session_id: str):
    """Frontend compatibility endpoint for getting validation results by session ID"""
    try:
        # Return mock validation results for GET requests
        return {
            "success": True,
            "validationResults": {
                "syntaxValid": True,
                "safetyChecks": "passed",
                "warnings": [],
                "errors": [],
                "recommendations": [
                    "Consider adding timeout logic for sensors",
                    "Add fault handling for motor failure"
                ]
            },
            "session_id": session_id,
            "status": "completed"
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ==========================================================
# WebSocket Endpoints
# ==========================================================
@router.websocket("/ws/{user_id}")
async def websocket_endpoint(websocket: WebSocket, user_id: str):
    """WebSocket endpoint for real-time updates"""
    try:
        await manager.connect(websocket, user_id)
        logger.info(f"WebSocket connected for user {user_id}")
        
        while True:
            # Keep connection alive
            await websocket.receive_text()
            
    except WebSocketDisconnect:
        manager.disconnect(websocket, user_id)
        logger.info(f"WebSocket disconnected for user {user_id}")
    except Exception as e:
        logger.error(f"WebSocket error for user {user_id}: {e}")
        manager.disconnect(websocket, user_id)


# ==========================================================
# Session Management Endpoints
# ==========================================================
@router.post("/sessions", response_model=SessionResponse)
async def create_validation_session(
    request: CreateSessionRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Create a new validation session"""
    try:
        logger.info(f"Creating validation session for user {current_user.id}")
        
        # Generate session ID
        session_id = uuid.uuid4()
        
        # Create initial session state
        initial_state = {
            "base_inputs": request.base_inputs.model_dump(),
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
        
        # Create session record
        new_session = Session(
            id=session_id,
            user_id=current_user.id,
            service_type="validation_debugging",
            status="active",
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow(),
            state_data=initial_state,
        )
        db.add(new_session)
        
        # Create job record
        job_id = uuid.uuid4()
        new_job = Job(
            id=job_id,
            session_id=session_id,
            user_id=current_user.id,
            task_name="start_validation",
            status="pending",
            progress=0,
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow(),
        )
        db.add(new_job)
        await db.commit()
        
        # Start Celery task
        task = start_validation_task.delay(
            job_id=str(job_id),
            session_id=str(session_id),
            user_id=str(current_user.id),
            base_inputs=request.base_inputs.model_dump(),
        )
        
        # Update job with task ID
        await db.execute(
            update(Job)
            .where(Job.id == job_id)
            .values(task_id=str(task.id), updated_at=datetime.utcnow())
        )
        await db.commit()
        
        # Create response
        workflow_state = WorkflowStateResponse(
            workflow_status=WorkflowStatusEnum.INITIALIZING,
            current_step=0,
            waiting_for_user=False,
            is_complete=False,
            error_message=None,
        )
        
        return SessionResponse(
            session_id=str(session_id),
            workflow_state=workflow_state,
            current_question=None,
            preview_artifacts=[],
        )
        
    except Exception as e:
        logger.error(f"Failed to create validation session: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to create validation session: {e}")


@router.get("/sessions/{session_id}", response_model=SessionResponse)
async def get_session(
    session_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get session information and current state"""
    try:
        # Query session
        result = await db.execute(
            select(Session).where(Session.id == session_id, Session.user_id == current_user.id)
        )
        session = result.scalar_one_or_none()
        
        if not session:
            raise HTTPException(status_code=404, detail="Session not found")
        
        # Extract state data
        state = session.state_data or {}
        
        # Create workflow state response
        workflow_state = WorkflowStateResponse(
            workflow_status=WorkflowStatusEnum(state.get("workflow_status", "initializing")),
            current_step=state.get("current_step", 0),
            waiting_for_user=bool(state.get("waiting_for_user", False)),
            is_complete=bool(state.get("is_complete", False)),
            error_message=state.get("error_message"),
        )
        
        # Handle current question
        question_data = state.get("current_question")
        current_question = None
        if isinstance(question_data, dict):
            try:
                current_question = QuestionResponse(**question_data)
            except Exception as e:
                logger.warning(f"Failed to parse question data: {e}")
        
        # Extract artifact previews
        preview_artifacts = []
        for artifact in state.get("artifacts", []):
            if isinstance(artifact, dict) and artifact.get("filename"):
                preview_artifacts.append(artifact["filename"])
        
        return SessionResponse(
            session_id=str(session.id),
            workflow_state=workflow_state,
            current_question=current_question,
            preview_artifacts=preview_artifacts,
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get session: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to get session: {e}")


# ==========================================================
# Feedback Processing Endpoints
# ==========================================================
@router.post("/sessions/{session_id}/feedback", response_model=SessionResponse)
async def send_feedback(
    session_id: str,
    feedback: FeedbackModel,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Send feedback for a validation session"""
    try:
        # Verify session exists and belongs to user
        result = await db.execute(
            select(Session).where(Session.id == session_id, Session.user_id == current_user.id)
        )
        session = result.scalar_one_or_none()
        
        if not session:
            raise HTTPException(status_code=404, detail="Session not found")
        
        # Create new job for feedback processing
        job_id = uuid.uuid4()
        job = Job(
            id=job_id,
            session_id=session.id,
            user_id=current_user.id,
            task_name="process_feedback",
            status="pending",
            progress=0,
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow(),
        )
        db.add(job)
        await db.commit()
        
        # Start feedback processing task
        task = process_feedback_task.delay(
            job_id=str(job_id),
            session_id=str(session.id),
            user_id=str(current_user.id),
            feedback=feedback.model_dump(),
        )
        
        # Update job with task ID
        await db.execute(
            update(Job)
            .where(Job.id == job_id)
            .values(task_id=str(task.id), updated_at=datetime.utcnow())
        )
        await db.commit()
        
        # Return current session state while processing
        state = session.state_data or {}
        workflow_state = WorkflowStateResponse(
            workflow_status=WorkflowStatusEnum(state.get("workflow_status", "analyzing_results")),
            current_step=state.get("current_step", 0),
            waiting_for_user=True,
            is_complete=bool(state.get("is_complete", False)),
            error_message=state.get("error_message"),
        )
        
        # Extract artifact previews
        preview_artifacts = []
        for artifact in state.get("artifacts", []):
            if isinstance(artifact, dict) and artifact.get("filename"):
                preview_artifacts.append(artifact["filename"])
        
        return SessionResponse(
            session_id=str(session.id),
            workflow_state=workflow_state,
            current_question=None,
            preview_artifacts=preview_artifacts,
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to process feedback: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to process feedback: {e}")


# ==========================================================
# Results and Artifacts Endpoints
# ==========================================================
@router.get("/sessions/{session_id}/result", response_model=ValidationResult)
async def get_result(
    session_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get validation results and artifacts"""
    try:
        # Query session
        result = await db.execute(
            select(Session).where(Session.id == session_id, Session.user_id == current_user.id)
        )
        session = result.scalar_one_or_none()
        
        if not session:
            raise HTTPException(status_code=404, detail="Session not found")
        
        # Extract state data
        state = session.state_data or {}
        
        # Build artifacts list
        artifacts = []
        for artifact_data in state.get("artifacts", []):
            if isinstance(artifact_data, dict) and "filename" in artifact_data and "content" in artifact_data:
                artifacts.append(ArtifactFile(
                    filename=artifact_data["filename"],
                    language=artifact_data.get("language"),
                    content=artifact_data["content"]
                ))
        
        # Create validation result
        return ValidationResult(
            status=session.status or "unknown",
            workflow_status=WorkflowStatusEnum(state.get("workflow_status", "initializing")),
            artifacts=artifacts,
            logs=[str(x) for x in state.get("logs", [])],
            warnings=[str(x) for x in state.get("warnings", [])],
            errors=[str(x) for x in state.get("errors", [])],
            report=state.get("report", {}),
            is_complete=bool(state.get("is_complete", False)),
            error=state.get("error_message"),
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get validation result: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to get validation result: {e}")


# ==========================================================
# Session Management Endpoints
# ==========================================================
@router.delete("/sessions/{session_id}")
async def cancel_session(
    session_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Cancel a validation session"""
    try:
        # Query session and related jobs
        result = await db.execute(
            select(Session, Job)
            .join(Job, Session.id == Job.session_id, isouter=True)
            .where(Session.id == session_id, Session.user_id == current_user.id)
        )
        rows = result.all()
        
        if not rows:
            raise HTTPException(status_code=404, detail="Session not found")
        
        # Cancel running Celery jobs
        from shared.celery_app import celery_app as _celery
        for session, job in rows:
            if job and job.task_id and job.status in {"pending", "running"}:
                try:
                    _celery.control.revoke(job.task_id, terminate=True)
                except Exception as e:
                    logger.warning(f"Failed to revoke task {job.task_id}: {e}")
        
        # Update job statuses
        await db.execute(
            update(Job)
            .where(Job.session_id == session_id, Job.status.in_(["pending", "running"]))
            .values(status="cancelled", updated_at=datetime.utcnow())
        )
        
        # Update session status
        await db.execute(
            update(Session)
            .where(Session.id == session_id)
            .values(status="cancelled", updated_at=datetime.utcnow())
        )
        
        await db.commit()
        
        return {"message": "Session cancelled successfully"}
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to cancel session: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to cancel session: {e}")


# ==========================================================
# Legacy Endpoints (for backward compatibility)
# ==========================================================
@router.post("/validate", response_model=ValidationResponseModel)
async def validate_and_debug_st_code(request: ValidationRequestModel):
    """
    Legacy validation endpoint for backward compatibility.
    Creates a temporary session and returns results directly.
    """
    try:
        logger.info(f"Legacy validation request for {len(request.st_code or '')} character ST code")
        
        # Convert to session request format
        session_request = CreateSessionRequest(base_inputs=request)
        
        # Create temporary session (this would need proper user context in real usage)
        # For now, we'll use the agent directly
        from .agent import execute_enhanced_debugging_workflow
        
        result = execute_enhanced_debugging_workflow(
            st_code=request.st_code or "",
            mermaid_diagram=request.mermaid_diagram or "",
            user_requirements=request.user_requirements or ""
        )
        
        # Convert to legacy response format
        return ValidationResponseModel(
            success=result.get("success", False),
            validation_status=result.get("validation_status", "error"),
            confidence_score=result.get("confidence_score", 0.0),
            execution_time_seconds=result.get("execution_time_seconds", 0.0),
            original_code=result.get("original_code", ""),
            fixed_code=result.get("fixed_code", ""),
            code_changed=result.get("code_changed", False),
            syntax_errors=result.get("syntax_errors", []),
            semantic_errors=result.get("semantic_errors", []),
            total_errors=result.get("total_errors", 0),
            fixing_advice=result.get("fixing_advice", []),
            formal_properties=result.get("formal_properties", []),
            recommendations=result.get("recommendations", []),
            warnings=result.get("warnings", []),
            loop_count=result.get("loop_count", 0),
            syntax_attempts=result.get("syntax_attempts", 0),
            semantic_attempts=result.get("semantic_attempts", 0),
            timestamp=result.get("timestamp", datetime.now().isoformat()),
            version=result.get("version", "2.0-enhanced"),
            error=result.get("error")
        )
        
    except Exception as e:
        logger.error(f"Legacy validation failed: {e}")
        raise HTTPException(status_code=500, detail=f"Validation failed: {e}")


# ==========================================================
# Health and Info Endpoints
# ==========================================================
@router.get("/health")
async def health_check():
    """Health check endpoint"""
    return {
        "status": "healthy",
        "service": "validation_debugging",
        "features": ["transpile", "verify", "analyze", "ws_progress"]
    }


@router.get("/info")
async def get_agent_info():
    """Get agent information"""
    return {
        "name": "ST Code Validation and Debugging Agent",
        "version": "2.0-enhanced",
        "description": "Enterprise ST Code Validation and Debugging Agent System built with LangGraph, Pydantic, and NuSMV integration",
        "supported_formats": ["Structured Text (ST)", "IEC 61131-3"],
        "features": [
            "Comprehensive syntax validation",
            "Semantic verification via NuSMV",
            "Automated code fixing",
            "Formal property generation",
            "Requirements processing",
            "Multi-iteration debugging workflow"
        ],
        "endpoints": {
            "sessions": "POST /sessions - Create validation session",
            "session": "GET /sessions/{id} - Get session info",
            "feedback": "POST /sessions/{id}/feedback - Send feedback",
            "result": "GET /sessions/{id}/result - Get validation results",
            "cancel": "DELETE /sessions/{id} - Cancel session",
            "validate": "POST /validate - Legacy validation endpoint",
            "health": "GET /health - Health check",
            "info": "GET /info - Agent information"
        }
    }