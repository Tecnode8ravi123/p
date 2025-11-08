from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
import logging
import uvicorn
import json

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(
    title="Multi-Agent System API",
    description="API for multiple AI agents",
    version="1.0.0"
)

# Add CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://localhost:3001", "http://localhost:3002", "*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Simple compatibility endpoints for frontend
@app.post("/api/planning/start")
async def start_planning(request: dict):
    """Frontend compatibility endpoint for starting planning process"""
    try:
        session_id = request.get("sessionId")
        action = request.get("action", "start_planning")
        
        if action == "start_planning":
            return {
                "success": True,
                "message": "Planning process started",
                "session_id": session_id,
                "status": "processing"
            }
        else:
            raise HTTPException(status_code=400, detail="Invalid action")
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/planning/results") 
async def get_planning_results(request: dict):
    """Frontend compatibility endpoint for getting planning results"""
    try:
        session_id = request.get("sessionId")
        action = request.get("action", "get_results")
        
        if action == "get_results":
            # Return mock mermaid diagram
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
        else:
            raise HTTPException(status_code=400, detail="Invalid action")
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/planning/results/{session_id}")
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
        
        if action == "get_results":
            # Return mock mermaid diagram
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
        else:
            raise HTTPException(status_code=400, detail="Invalid action")
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/coding/start")
async def start_coding(request: dict):
    """Frontend compatibility endpoint for starting coding process"""
    try:
        session_id = request.get("sessionId")
        action = request.get("action", "start_coding")
        
        if action == "start_coding":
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

@app.post("/api/coding/results")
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

@app.post("/api/validation/start")
async def start_validation(request: dict):
    """Frontend compatibility endpoint for starting validation process"""
    try:
        session_id = request.get("sessionId")
        action = request.get("action", "start_validation")
        
        if action == "start_validation":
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

@app.post("/api/validation/results")
async def get_validation_results(request: dict):
    """Frontend compatibility endpoint for getting validation results"""
    try:
        session_id = request.get("sessionId")
        action = request.get("action", "get_results")
        
        if action == "get_results":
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

@app.get("/")
async def root():
    return {
        "message": "Multi-Agent System API",
        "version": "1.0.0",
        "available_agents": ["planning", "coding", "validation"]
    }

# WebSocket endpoint for session-based connections
@app.websocket("/ws/{session_id}")
async def websocket_endpoint(websocket: WebSocket, session_id: str):
    """WebSocket endpoint for session-based real-time updates"""
    try:
        await websocket.accept()
        logger.info(f"WebSocket connected for session {session_id}")
        
        # Send initial connection confirmation
        await websocket.send_text(json.dumps({
            "type": "connection_established",
            "session_id": session_id,
            "message": "WebSocket connection established"
        }))
        
        while True:
            try:
                # Keep connection alive and handle incoming messages
                data = await websocket.receive_text()
                logger.info(f"Received message from session {session_id}: {data}")
                
                # Echo back for now
                await websocket.send_text(json.dumps({
                    "type": "echo",
                    "session_id": session_id,
                    "message": f"Received: {data}"
                }))
                
            except WebSocketDisconnect:
                break
            except Exception as e:
                logger.error(f"Error processing WebSocket message for session {session_id}: {e}")
                break
                
    except WebSocketDisconnect:
        logger.info(f"WebSocket disconnected for session {session_id}")
    except Exception as e:
        logger.error(f"WebSocket error for session {session_id}: {e}")
        try:
            await websocket.close()
        except:
            pass

@app.get("/health")
async def health_check():
    return {"status": "healthy", "agents_status": "operational"}

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000)