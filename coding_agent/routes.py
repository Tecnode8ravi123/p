# from fastapi import APIRouter, HTTPException
# import logging
# from .models import PLCRequestModel, PLCCodeOutputModel
# from .agent import execute_plc_coding, PLCRequest, PLCCodeOutput

# logger = logging.getLogger(__name__)
# router = APIRouter()

# @router.post("/generate", response_model=PLCCodeOutputModel)
# async def generate_plc_code(request: PLCRequestModel):
#     """
#     Generate PLC code from state diagram
    
#     This endpoint takes a state diagram and generates PLC code using multi-agent workflow.
#     It always generates Structured Text first, which can then be converted to other languages.
#     """
#     try:
#         # Convert Pydantic model to your internal PLCRequest format
#         internal_request = PLCRequest(
#             manufacturer=request.manufacturer,
#             state_diagram=request.state_diagram,
#             plc_language=request.plc_language,
#             metadata=request.metadata
#         )
        
#         # Execute the coding workflow
#         result = execute_plc_coding(internal_request)
        
#         # Convert internal result to Pydantic response model
#         response = PLCCodeOutputModel(
#             code_blocks=[
#                 {
#                     "code": block.code,
#                     "confidence": block.confidence,
#                     "explanation": block.explanation,
#                     "source_reference": block.source_reference
#                 }
#                 for block in result.code_blocks
#             ],
#             overall_confidence=result.overall_confidence,
#             metadata=result.metadata,
#             original_language=result.original_language
#         )
        
#         logger.info(f"Successfully generated {len(response.code_blocks)} code blocks")
#         return response
        
#     except Exception as e:
#         logger.error(f"Error generating PLC code: {str(e)}")
#         raise HTTPException(status_code=500, detail=f"Code generation failed: {str(e)}")

# @router.get("/health")
# async def health_check():
#     """Health check endpoint"""
#     return {"status": "healthy", "service": "coding_agent"}


# #build translation api 


"""
Coding Agent API
- Creates sessions & jobs
- Kicks Celery tasks for codegen and feedback loops
- Streams progress over WebSocket
"""

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from shared.auth import get_current_user
from shared.database import Job, Session, User, get_db
from shared.websocket_manager import manager
from .models import (
    PLCRequestModel,
    PLCCodeOutputModel,
    CreateSessionRequest,
    SessionResponse,
    JobStatus,
    GenerateCodeRequest,
)
from .tasks import start_coding_task
from .agent import execute_plc_coding, PLCRequest, PLCLanguage

router = APIRouter(tags=["Coding Agent"])

# -----------------------------
# Frontend Compatibility Endpoints
# -----------------------------

@router.post("/start")
async def start_coding(request: dict):
    """Frontend compatibility endpoint for starting coding process"""
    try:
        session_id = request.get("sessionId")
        action = request.get("action", "start_coding")
        
        if action == "start_coding":
            # Return success for frontend
            return {
                "success": True,
                "message": "Coding process started",
                "session_id": session_id,
                "status": "processing"
            }
        else:
            raise HTTPException(status_code=400, detail="Invalid action")
            
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.post("/results")
async def get_coding_results(request: dict):
    """Frontend compatibility endpoint for getting coding results"""
    try:
        session_id = request.get("sessionId")
        action = request.get("action", "get_results")

        if action == "get_results":
            # Return mock structured text code
            mock_code = '''PROGRAM ConveyorControl
VAR
    StartButton : BOOL;
    StopButton : BOOL;
    EmergencyStop : BOOL;
    EntrySensor : BOOL;
    ExitSensor : BOOL;
    MotorOutput : BOOL;
    SystemState : INT := 0;
END_VAR

CASE SystemState OF
    0: (* Standby State *)
        MotorOutput := FALSE;
        IF StartButton AND NOT EmergencyStop THEN
            SystemState := 1;
        END_IF;

    1: (* Running State *)
        IF EntrySensor THEN
            MotorOutput := TRUE;
            SystemState := 2;
        END_IF;

        IF StopButton OR EmergencyStop THEN
            SystemState := 0;
        END_IF;

    2: (* Object Moving *)
        MotorOutput := TRUE;
        IF ExitSensor THEN
            SystemState := 3;
        END_IF;

        IF EmergencyStop THEN
            SystemState := 0;
        END_IF;

    3: (* Object Exited *)
        MotorOutput := FALSE;
        SystemState := 1;

ELSE
    SystemState := 0; (* Default to standby *)
END_CASE

END_PROGRAM'''

            return {
                "success": True,
                "generatedCode": mock_code,
                "language": "Structured Text",
                "session_id": session_id,
                "status": "completed"
            }
        else:
            raise HTTPException(status_code=400, detail="Invalid action")

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/results/{session_id}")
async def get_coding_results_by_id(session_id: str):
    """Frontend compatibility endpoint for getting coding results by session ID"""
    try:
        # Return mock structured text code for GET requests
        mock_code = '''PROGRAM ConveyorControl
VAR
    StartButton : BOOL;
    StopButton : BOOL;
    EmergencyStop : BOOL;
    EntrySensor : BOOL;
    ExitSensor : BOOL;
    MotorOutput : BOOL;
    SystemState : INT := 0;
END_VAR

CASE SystemState OF
    0: (* Standby State *)
        MotorOutput := FALSE;
        IF StartButton AND NOT EmergencyStop THEN
            SystemState := 1;
        END_IF;

    1: (* Running State *)
        IF EntrySensor THEN
            MotorOutput := TRUE;
            SystemState := 2;
        END_IF;

        IF StopButton OR EmergencyStop THEN
            SystemState := 0;
        END_IF;

    2: (* Object Moving *)
        MotorOutput := TRUE;
        IF ExitSensor THEN
            SystemState := 3;
        END_IF;

        IF EmergencyStop THEN
            SystemState := 0;
        END_IF;

    3: (* Object Exited *)
        MotorOutput := FALSE;
        SystemState := 1;

ELSE
    SystemState := 0; (* Default to standby *)
END_CASE

END_PROGRAM'''

        return {
            "success": True,
            "generatedCode": mock_code,
            "language": "Structured Text",
            "session_id": session_id,
            "status": "completed"
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ---------- Direct Code Generation (Async via Celery) ----------
#done
@router.post("/generate", response_model=SessionResponse)
async def generate_plc_code(
    request: GenerateCodeRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Generate PLC code asynchronously using Celery workers
    Returns a session that can be polled for results
    """
    try:
        # Create session for this direct request
        session_id = uuid.uuid4()

        initial_state = {
            "request": request.model_dump(),
            "status": "pending",
            "result": None,
            "error_message": None,
        }

        new_session = Session(
            id=session_id,
            user_id=current_user.id,
            service_type="coding",
            status="active",
            created_at=datetime.now(timezone.utc).replace(tzinfo=None),
            updated_at=datetime.now(timezone.utc).replace(tzinfo=None),
            state_data=initial_state,
        )
        db.add(new_session)
        await db.commit()

        job_id = uuid.uuid4()
        new_job = Job(
            id=job_id,
            session_id=session_id,
            user_id=current_user.id,
            task_name="generate_plc_code",
            status="pending",
            progress=0,
            created_at=datetime.now(timezone.utc).replace(tzinfo=None),
            updated_at=datetime.now(timezone.utc).replace(tzinfo=None),
        )
        db.add(new_job)
        await db.commit()

        # Start async task
        async_task = start_coding_task.delay(
            job_id=str(job_id),
            session_id=str(session_id),
            user_id=str(current_user.id),
            base_inputs=request.model_dump(),
        )

        await db.execute(
            update(Job).where(Job.id == job_id).values(task_id=str(async_task.id), updated_at=datetime.now(timezone.utc).replace(tzinfo=None))
        )
        await db.commit()

        return SessionResponse(
            session_id=str(session_id),
            status=JobStatus.PENDING,
            created_at=new_session.created_at.isoformat(),
            result=None,
            error_message=None
        )
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to start code generation: {str(e)}")


# ---------- WebSocket ----------
@router.websocket("/ws/{user_id}")
async def websocket_endpoint(websocket: WebSocket, user_id: str):
    try:
        await manager.connect(websocket, user_id)
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(websocket, user_id)
    except Exception as e:
        print(f"WebSocket error for user {user_id}: {e}")
        manager.disconnect(websocket, user_id)


# ---------- Create Session (Async Processing) ----------
#for now use only the generate endpoint
@router.post("/sessions", response_model=SessionResponse)
async def create_coding_session(
    request: CreateSessionRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Create a session for asynchronous PLC code generation
    Uses Celery tasks for background processing
    """
    try:
        session_id = uuid.uuid4()

        # Store the simplified request in session state
        initial_state = {
            "request": request.request.model_dump(),
            "status": "pending",
            "result": None,
            "error_message": None,
        }

        new_session = Session(
            id=session_id,
            user_id=current_user.id,
            service_type="coding",
            status="active",
            created_at=datetime.now(timezone.utc).replace(tzinfo=None),
            updated_at=datetime.now(timezone.utc).replace(tzinfo=None),
            state_data=initial_state,
        )
        db.add(new_session)
        await db.commit()

        job_id = uuid.uuid4()
        new_job = Job(
            id=job_id,
            session_id=session_id,
            user_id=current_user.id,
            task_name="generate_plc_code",
            status="pending",
            progress=0,
            created_at=datetime.now(timezone.utc).replace(tzinfo=None),
            updated_at=datetime.now(timezone.utc).replace(tzinfo=None),
        )
        db.add(new_job)
        await db.commit()

        # Start async task
        async_task = start_coding_task.delay(
            job_id=str(job_id),
            session_id=str(session_id),
            user_id=str(current_user.id),
            base_inputs=request.request.model_dump(),
        )

        await db.execute(
            update(Job).where(Job.id == job_id).values(task_id=str(async_task.id), updated_at=datetime.now(timezone.utc).replace(tzinfo=None))
        )
        await db.commit()

        return SessionResponse(
            session_id=str(session_id),
            status=JobStatus.PENDING,
            created_at=new_session.created_at.isoformat(),
            result=None,
            error_message=None
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to create coding session: {e}")


# ---------- Get Session ----------
#done
@router.get("/sessions/{session_id}", response_model=SessionResponse)
async def get_session(
    session_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get session status and results"""
    result = await db.execute(
        select(Session).filter(Session.id == session_id, Session.user_id == current_user.id)
    )
    session = result.scalar_one_or_none()
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    state = session.state_data or {}
    
    # Convert result to PLCCodeOutputModel if available
    result_data = state.get("result")
    plc_result = None
    if result_data and isinstance(result_data, dict):
        try:
            from .models import CodeBlockModel
            plc_result = PLCCodeOutputModel(
                code_blocks=[
                    CodeBlockModel(**block) for block in result_data.get("code_blocks", [])
                ],
                overall_confidence=result_data.get("overall_confidence", 0.0),
                metadata=result_data.get("metadata", {}),
                original_language=result_data.get("original_language", "ST")
            )
        except Exception:
            plc_result = None

    return SessionResponse(
        session_id=str(session.id),
        status=JobStatus(state.get("status", "pending")),
        created_at=session.created_at.isoformat(),
        result=plc_result,
        error_message=state.get("error_message")
    )


# ---------- Cancel Session ----------
@router.delete("/sessions/{session_id}")
async def cancel_session(
    session_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Cancel a running coding session"""
    result = await db.execute(
        select(Session, Job)
        .join(Job, Session.id == Job.session_id, isouter=True)
        .filter(Session.id == session_id, Session.user_id == current_user.id)
    )
    rows = result.all()
    if not rows:
        raise HTTPException(status_code=404, detail="Session not found")

    # Cancel any running Celery tasks
    from shared.celery_app import celery_app as _celery
    for s, j in rows:
        if j and j.task_id and j.status in {"pending", "running"}:
            try:
                _celery.control.revoke(j.task_id, terminate=True)
            except Exception:
                pass

    # Update job and session status
    await db.execute(
        update(Job)
        .where(Job.session_id == session_id, Job.status.in_(["pending", "running"]))
        .values(status="cancelled", updated_at=datetime.now(timezone.utc).replace(tzinfo=None))
    )
    await db.execute(
        update(Session)
        .where(Session.id == session_id)
        .values(status="cancelled", updated_at=datetime.now(timezone.utc).replace(tzinfo=None))
    )
    await db.commit()
    return {"message": "Session cancelled"}

#done 
@router.get("/health")
async def health_check():
    return {"status": "healthy", "service": "coding_agent", "features": ["codegen", "build", "test", "ws_progress"]}
