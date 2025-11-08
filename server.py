from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
import logging
import uvicorn

# Import routes from different agent folders
from planning_agent.routes import router as planning_router
from coding_agent.routes import router as coding_router
from validation_debugging.routes import router as validation_router 
from full_pipeline.routes import router as pipeline_router
from shared.auth_routes import router as auth_router
# from other_agent_folder.routes import router as other_agent_router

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
    allow_origins=["http://localhost:3000", "http://localhost:3001", "http://localhost:3002", "*"],  # Allow frontend ports
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# WebSocket endpoint for session-based connections
@app.websocket("/ws/{session_id}")
async def websocket_endpoint(websocket: WebSocket, session_id: str):
    """WebSocket endpoint for session-based real-time updates"""
    try:
        await websocket.accept()
        logger.info(f"WebSocket connected for session {session_id}")
        
        # Send initial connection confirmation
        await websocket.send_json({
            "type": "connection_established",
            "session_id": session_id,
            "message": "WebSocket connection established"
        })
        
        while True:
            try:
                # Keep connection alive and handle incoming messages
                data = await websocket.receive_text()
                logger.info(f"Received message from session {session_id}: {data}")
                
                # Echo back for now (can be enhanced for specific message handling)
                await websocket.send_json({
                    "type": "echo",
                    "session_id": session_id,
                    "message": f"Received: {data}"
                })
                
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

# Alternative WebSocket path for frontend compatibility 
@app.websocket("/ws/session_{session_id}")
async def websocket_endpoint_alt(websocket: WebSocket, session_id: str):
    """Alternative WebSocket endpoint for frontend compatibility"""
    # Delegate to main websocket handler
    await websocket_endpoint(websocket, session_id)

# Include routers from different agents
app.include_router(planning_router, prefix="/api/v1/planning", tags=["planning"])
app.include_router(coding_router, prefix="/api/v1/coding", tags=["coding"])
app.include_router(validation_router, prefix="/api/v1/validation", tags=["validation"])
app.include_router(pipeline_router, prefix="/api/v1/pipeline", tags=["pipeline"])
app.include_router(auth_router, prefix="/auth", tags=["auth"])

# Frontend compatibility routes (without v1 prefix)
app.include_router(planning_router, prefix="/api/planning", tags=["planning-compat"])
app.include_router(coding_router, prefix="/api/coding", tags=["coding-compat"])
app.include_router(validation_router, prefix="/api/validation", tags=["validation-compat"])

@app.get("/")
async def root():
    return {
        "message": "Multi-Agent System API",
        "version": "1.0.0",
        "available_agents": [
            "planning",
            "coding",
            "validation"
            # "other_agent"
        ]
    }

@app.get("/api/health")
async def api_health_check():
    return {"status": "healthy", "agents_status": "operational"}

@app.get("/health")
async def health_check():
    return {"status": "healthy", "agents_status": "operational"}

@app.get("/agents")
async def list_agents():
    return {
        "agents": {
            "planning": {
                "description": "Multi-Agent PLC Planning System",
                "endpoints": ["/api/v1/planning/start", "/api/v1/planning/{session_id}/respond"]
            },
            "coding": {
                "description": "PLC Code Generation Agent",
                "endpoints": ["/api/v1/coding/generate"]
            },
            "validation": {  # Add this section
                "description": "ST Code Validation and Debugging Agent",
                "endpoints": ["/api/v1/validation/validate", "/api/v1/validation/health", "/api/v1/validation/info"]
            }
        }
            # Add other agents here
        }
    

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8001)
