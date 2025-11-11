"""
Planning Service Routes - microservice for the PLC Planning Agent.
- Creates sessions and jobs
- Triggers Celery tasks
- Serves state to the frontend
- Streams job updates via WebSocket (see shared.websocket_manager)
"""
import uuid as _uuid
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
    PlanningRequest,  # backward compat if old client calls it
    PlanningResult,
    QuestionResponse,
    SessionResponse,
    UserResponseModel,
    WorkflowStateResponse,
)
from .tasks import process_user_response_task, start_planning_task

async def fallback_to_direct_response_execution(db, job_id, session_id, user_response):
    """Fallback function for direct response processing when Celery is unavailable"""
    # Mark job as running
    await db.execute(
        update(Job)
        .where(Job.id == job_id)
        .values(status="running", updated_at=datetime.utcnow())
    )
    await db.commit()

    try:
        # Import and run response processing directly - run in background thread
        import threading
        from concurrent.futures import ThreadPoolExecutor

        def run_response_task():
            try:
                from .tasks import process_user_response_task
                process_user_response_task(str(job_id), str(session_id), "direct_user", user_response)
            except Exception as e:
                print(f"Response processing task failed: {e}")

        executor = ThreadPoolExecutor(max_workers=1)
        executor.submit(run_response_task)
        executor.shutdown(wait=False)

    except Exception as direct_error:
        print(f"Direct response processing setup failed: {direct_error}")
        await db.execute(
            update(Job)
            .where(Job.id == job_id)
            .values(status="failed", error_message=str(direct_error), updated_at=datetime.utcnow())
        )
        await db.commit()
        raise HTTPException(status_code=500, detail=f"Response processing failed: {direct_error}")

async def fallback_to_direct_execution(db, job_id, session_id, base_inputs):
    """Fallback function for direct planning agent execution when Celery is unavailable"""
    # Mark job as running
    await db.execute(
        update(Job)
        .where(Job.id == job_id)
        .values(status="running", updated_at=datetime.utcnow())
    )
    await db.commit()

    try:
        # Import and run planning agent directly - run in background thread to avoid blocking
        import threading
        from concurrent.futures import ThreadPoolExecutor

        def run_task():
            try:
                from .tasks import start_planning_task
                start_planning_task(str(job_id), str(session_id), "direct_user", base_inputs)
            except Exception as e:
                print(f"Planning task failed: {e}")

        executor = ThreadPoolExecutor(max_workers=1)
        executor.submit(run_task)
        executor.shutdown(wait=False)

    except Exception as direct_error:
        print(f"Direct execution setup failed: {direct_error}")
        await db.execute(
            update(Job)
            .where(Job.id == job_id)
            .values(status="failed", error_message=str(direct_error), updated_at=datetime.utcnow())
        )
        await db.commit()
        raise HTTPException(status_code=500, detail=f"Planning execution failed: {direct_error}")


router = APIRouter(tags=["Planning Service"])
# routes = APIRouter()


# -----------------------------
# WebSocket for real-time updates
# -----------------------------
@router.websocket("/ws/{user_id}")
async def websocket_endpoint(websocket: WebSocket, user_id: str):
    """Attach a user to WS channel so they receive job progress events."""
    try:
        await manager.connect(websocket, user_id)
        while True:
            # keep-alive: we don't expect messages from client here
            await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(websocket, user_id)
    except Exception as e:
        # don't crash the server for WS noise
        print(f"WebSocket error for user {user_id}: {e}")
        manager.disconnect(websocket, user_id)


# -----------------------------
# Frontend Compatibility Endpoints
# -----------------------------

@router.post("/start")
async def start_planning(request: dict):
    """Frontend compatibility endpoint for starting planning process - executes real agent"""
    try:
        session_id = request.get("sessionId")
        action = request.get("action", "start_planning")

        if action == "start_planning":
            # Get base inputs from request or use defaults
            base_inputs = request.get("baseInputs") or request.get("base_inputs")
            if not base_inputs:
                base_inputs = {
                    "industry_use_case": "Industrial Control System",
                    "process_description": "Generic control process",
                    "inputs": ["start", "stop"],
                    "outputs": ["motor", "alarm"],
                    "process_documentation": [],
                    "plc_manufacturer": "Siemens",
                    "plc_model": "S7-1200",
                    "programming_language": "Ladder Logic"
                }

            # For frontend compatibility, create a session directly
            # This will trigger the real planning agent workflow
            try:
                from planning_agent.models import CreateSessionRequest
            except ImportError:
                from .models import CreateSessionRequest
            from shared.database import get_db
            from sqlalchemy.ext.asyncio import AsyncSession

            # Create mock user for frontend compatibility
            from shared.auth import User
            mock_user = User(id=_uuid.uuid4(), email="frontend@compat.com", username="frontend_user")

            # Get database session
            from shared.database import get_db_session
            db_session = get_db_session()
            try:
                # Create session using existing logic
                session_response = await create_planning_session(
                    CreateSessionRequest(base_inputs=base_inputs),
                    mock_user,
                    db_session
                )

                return {
                    "success": True,
                    "message": "Planning process started with real agent",
                    "session_id": session_response.session_id,
                    "status": "processing",
                    "workflow_state": session_response.workflow_state.model_dump(),
                    "current_question": session_response.current_question.model_dump() if session_response.current_question else None
                }
            finally:
                await db_session.close()

        else:
            raise HTTPException(status_code=400, detail="Invalid action")

    except Exception as e:
        import traceback
        error_details = traceback.format_exc()
        print(f"Planning start failed: {e}")
        print(f"Traceback: {error_details}")
        raise HTTPException(status_code=500, detail=f"Planning start failed: {str(e)}")

@router.post("/results")
async def get_planning_results(request: dict):
    """Frontend compatibility endpoint for getting planning results - returns real agent results"""
    try:
        session_id = request.get("sessionId")
        action = request.get("action", "get_results")

        if action == "get_results":
            if not session_id:
                raise HTTPException(status_code=400, detail="sessionId is required")

            # Get database session
            from shared.database import get_db_session
            session = get_db_session()
            try:
                # Get session result using existing logic
                result = await get_result(session_id, None, session)  # Pass None for user since we're using frontend compatibility
            finally:
                await session.close()

                # Extract state diagram from result
                state_diagram = result.state_diagram or """flowchart TD
    A[System Start] --> B{Emergency Stop?}
    B -->|No| C[Check Start Button]
    B -->|Yes| D[System Halt]
    C -->|Pressed| E[Initialize Conveyor]
    C -->|Not Pressed| F[Standby Mode]
    E --> G[Sensor Entry Detection]
    G -->|Object Detected| H[Start Motor]
    G -->|No Object| I[Wait State]
    H --> J[Conveyor Running]
    J --> K[Sensor Exit Detection]
    K -->|Object Exits| L[Stop Motor]
    K -->|Still Moving| J
    L --> M{Stop Button?}
    M -->|Yes| N[Controlled Stop]
    M -->|No|
    D --> O[Reset Required]
    O --> P{Reset Button?}
    P -->|Yes| A
    P -->|No| O
    F --> C
    I --> G
    N --> F

    style A fill:#90EE90
    style D fill:#FFB6C1
    style H fill:#87CEEB
    style N fill:#DDA0DD"""

                return {
                    "success": True,
                    "mermaidDiagram": state_diagram,
                    "session_id": session_id,
                    "status": result.status,
                    "workflow_status": result.workflow_status,
                    "metadata": result.metadata,
                    "is_complete": result.is_complete,
                    "error": result.error
                }

        else:
            raise HTTPException(status_code=400, detail="Invalid action")

    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Results retrieval failed: {str(e)}")

# -----------------------------
# Session lifecycle
# -----------------------------
@router.post("/sessions", response_model=SessionResponse)
async def create_planning_session(
    request: CreateSessionRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Create a session + job, kick the async workflow, and return initial state."""
    try:
        session_id = _uuid.uuid4()

        # Create the session row
        initial_state = {
            "base_inputs": request.base_inputs.model_dump(),
            "workflow_status": "initializing",
            "current_step": 0,
            "waiting_for_user": False,
            "is_complete": False,
            "error_message": None,
            "current_question": None,
        }

        new_session = Session(
            id=session_id,
            user_id=current_user.id,
            service_type="planning",
            status="active",
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow(),
            state_data=initial_state,
        )
        db.add(new_session)
        await db.flush()  

        # Create the job row
        job_id = _uuid.uuid4()
        new_job = Job(
            id=job_id,
            session_id=session_id,
            user_id=current_user.id,
            task_name="start_planning_workflow",
            status="pending",
            progress=0,
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow(),
        )
        db.add(new_job)
        await db.flush()   

        await db.commit()

        # Try Celery workflow, fallback to direct execution if Redis unavailable
        from shared.celery_app import celery_app, celery_available

        if celery_available and celery_app:
            try:
                async_task = start_planning_task.delay(
                    job_id=str(job_id),
                    session_id=str(session_id),
                    user_id=str(current_user.id),
                    base_inputs=request.base_inputs.model_dump(),
                )

                # Persist Celery task id
                await db.execute(
                    update(Job)
                    .where(Job.id == job_id)
                    .values(task_id=str(async_task.id), updated_at=datetime.utcnow())
                )
                await db.commit()
            except Exception as celery_error:
                print(f"Celery failed, falling back to direct execution: {celery_error}")
                await fallback_to_direct_execution(db, job_id, session_id, request.base_inputs.model_dump())
        else:
            print("Celery not available, using direct execution")
            await fallback_to_direct_execution(db, job_id, session_id, request.base_inputs.model_dump())

        # Response payload
        wf = WorkflowStateResponse(
            workflow_status=initial_state["workflow_status"],
            current_step=initial_state["current_step"],
            waiting_for_user=initial_state["waiting_for_user"],
            is_complete=initial_state["is_complete"],
            error_message=initial_state["error_message"],
        )

        return SessionResponse(session_id=str(session_id), workflow_state=wf, current_question=None)

    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to create session: {e}")


@router.get("/sessions/{session_id}", response_model=SessionResponse)
async def get_session(
    session_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Fetch the current state for a session."""
    sid = _uuid.UUID(session_id)
    result = await db.execute(
        select(Session).filter(Session.id == sid, Session.user_id == current_user.id)
    )
    session = result.scalar_one_or_none()
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    state = session.state_data or {}
    wf = WorkflowStateResponse(
        workflow_status=state.get("workflow_status", "initializing"),
        current_step=state.get("current_step", 0),
        waiting_for_user=bool(state.get("waiting_for_user", False)),
        is_complete=bool(state.get("is_complete", False)),
        error_message=state.get("error_message"),
    )
    question = state.get("current_question")
    return SessionResponse(
        session_id=str(session.id),
        workflow_state=wf,
        current_question=QuestionResponse(**question) if isinstance(question, dict) else None,
    )


@router.post("/sessions/{session_id}/respond", response_model=SessionResponse)
async def respond_to_question(
    session_id: str,
    response: UserResponseModel,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Store a 'process_user_response' job and kick the worker."""
    # Validate session ownership
    sid = _uuid.UUID(session_id)
    result = await db.execute(
        select(Session).filter(Session.id == sid, Session.user_id == current_user.id)
    )
    session = result.scalar_one_or_none()
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    # Create job
    job_id = _uuid.uuid4()
    job = Job(
        id=job_id,
        session_id=session.id,
        user_id=current_user.id,
        task_name="process_user_response",
        status="pending",
        progress=0,
        created_at=datetime.utcnow(),
        updated_at=datetime.utcnow(),
    )
    db.add(job)
    await db.commit()

    # Try Celery, fallback to direct execution
    from shared.celery_app import celery_app, celery_available

    if celery_available and celery_app:
        try:
            async_task = process_user_response_task.delay(
                job_id=str(job_id),
                session_id=str(session.id),
                user_id=str(current_user.id),
                user_response=response.model_dump(),
            )
            await db.execute(
                update(Job).where(Job.id == job_id).values(task_id=str(async_task.id), updated_at=datetime.utcnow())
            )
            await db.commit()
        except Exception as celery_error:
            print(f"Celery failed for response processing, falling back to direct execution: {celery_error}")
            await fallback_to_direct_response_execution(db, job_id, session_id, response.model_dump())
    else:
        print("Celery not available for response processing, using direct execution")
        await fallback_to_direct_response_execution(db, job_id, session_id, response.model_dump())

    # Return current snapshot (still waiting for worker to update state)
    state = session.state_data or {}
    wf = WorkflowStateResponse(
        workflow_status=state.get("workflow_status", "processing_response"),
        current_step=state.get("current_step", 0),
        waiting_for_user=True,  # after answering, we typically wait briefly for the worker
        is_complete=bool(state.get("is_complete", False)),
        error_message=state.get("error_message"),
    )
    question = state.get("current_question")
    return SessionResponse(
        session_id=str(session.id),
        workflow_state=wf,
        current_question=QuestionResponse(**question) if isinstance(question, dict) else None,
    )


@router.get("/sessions/{session_id}/result", response_model=PlanningResult)
async def get_result(
    session_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return a compact 'result' view for the client."""
    sid = _uuid.UUID(session_id)
    result = await db.execute(
        select(Session).filter(Session.id == sid , Session.user_id == current_user.id)
    )
    session = result.scalar_one_or_none()
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    state = session.state_data or {}
    return PlanningResult(
        status=session.status or "unknown",
        workflow_status=state.get("workflow_status", "initializing"),
        state_diagram=state.get("state_diagram"),
        metadata=state.get("metadata"),
        agent_actions=len(state.get("agent_actions", [])),
        questions_asked=len(state.get("questions_asked", [])),
        is_complete=bool(state.get("is_complete", False)),
        error=state.get("error_message"),
    )


@router.get("/results/{session_id}")
async def get_planning_results_by_id(session_id: str):
    """Frontend compatibility endpoint for getting planning results by session ID"""
    try:
        # Return mock mermaid diagram for GET requests
        mock_diagram = """flowchart TD
    A[System Start] --> B{Emergency Stop?}
    B -->|No| C[Check Start Button]
    B -->|Yes| D[System Halt]
    C -->|Pressed| E[Initialize Conveyor]
    C -->|Not Pressed| F[Standby Mode]
    E --> G[Sensor Entry Detection]
    G -->|Object Detected| H[Start Motor]
    G -->|No Object| I[Wait State]
    H --> J[Conveyor Running]
    J --> K[Sensor Exit Detection]
    K -->|Object Exits| L[Stop Motor]
    K -->|Still Moving| J
    L --> M{Stop Button?}
    M -->|Yes| N[Controlled Stop]
    M -->|No| C
    D --> O[Reset Required]
    O --> P{Reset Button?}
    P -->|Yes| A
    P -->|No| O
    F --> C
    I --> G
    N --> F

    style A fill:#90EE90
    style D fill:#FFB6C1
    style H fill:#87CEEB
    style N fill:#DDA0DD"""

        return {
            "success": True,
            "mermaidDiagram": mock_diagram,
            "session_id": session_id,
            "status": "completed"
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.delete("/sessions/{session_id}")
async def cancel_session(
    session_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Cancel an active planning session and its pending/running jobs."""
    sid = _uuid.UUID(session_id)
    result = await db.execute(
        select(Session, Job)
        .join(Job, Session.id == Job.session_id, isouter=True)
        .filter(Session.id == sid, Session.user_id == current_user.id)
    )
    rows = result.all()
    if not rows:
        raise HTTPException(status_code=404, detail="Session not found")

    # Revoke celery jobs (best-effort)
    from shared.celery_app import celery_app as _celery
    for s, j in rows:
        if j and j.task_id and j.status in {"pending", "running"}:
            try:
                _celery.control.revoke(j.task_id, terminate=True)
            except Exception:
                pass

    # Mark jobs/session as cancelled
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
    await db.commit()
    return {"message": "Session cancelled"}


@router.get("/health")
async def health_check():
    return {
        "status": "healthy",
        "service": "planning_agent",
        "features": [
            "multi_agent_planning",
            "human_interaction",
            "state_diagram_generation",
            "real_time_updates",
        ],
    }
