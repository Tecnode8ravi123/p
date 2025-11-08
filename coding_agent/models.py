# from pydantic import BaseModel, Field
# from typing import List, Optional, Dict, Any
# from enum import Enum

# class PLCLanguage(str, Enum):
#     STRUCTURED_TEXT = "Structured Text"
#     LADDER_LOGIC = "Ladder Logic"
#     FUNCTION_BLOCK = "Function Block Diagram"
#     INSTRUCTION_LIST = "Instruction List"
#     SEQUENTIAL_FUNCTION_CHART = "Sequential Function Chart"

# class PLCRequestModel(BaseModel):
#     manufacturer: str = Field(..., description="PLC manufacturer (e.g., Siemens, Allen-Bradley)")
#     state_diagram: str = Field(..., description="Mermaid state diagram syntax")
#     plc_language: PLCLanguage = Field(default=PLCLanguage.STRUCTURED_TEXT, description="Target PLC language")
#     metadata: Dict[str, Any] = Field(default_factory=dict, description="Additional metadata")

# class CodeBlockModel(BaseModel):
#     code: str = Field(..., description="Generated PLC code")
#     confidence: float = Field(..., description="Confidence score (0.0-1.0)")
#     explanation: str = Field(..., description="Explanation of the code block")
#     source_reference: str = Field(..., description="Source reference for the code")

# class PLCCodeOutputModel(BaseModel):
#     code_blocks: List[CodeBlockModel] = Field(..., description="Generated code blocks")
#     overall_confidence: float = Field(..., description="Overall confidence score")
#     metadata: Dict[str, Any] = Field(default_factory=dict, description="Generation metadata")
#     original_language: PLCLanguage = Field(..., description="Original language used")


from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, root_validator


# ==========================================================
# Workflow / Status
# ==========================================================
class WorkflowStatusEnum(str, Enum):
    INITIALIZING = "initializing"
    ANALYZING_GAPS = "analyzing_gaps"
    PLANNING_IMPLEMENTATION = "planning_implementation"
    GENERATING_CODE = "generating_code"
    BUILDING = "building"
    TESTING = "testing"
    WAITING_FOR_INPUT = "waiting_for_input"
    PROCESSING_FEEDBACK = "processing_feedback"
    COMPLETE = "complete"
    ERROR = "error"


# ==========================================================
# Request Models
# ==========================================================
class PLCLanguage(str, Enum):
    """PLC Programming Languages - matches agent.py PLCLanguage enum"""
    STRUCTURED_TEXT = "ST"
    LADDER_LOGIC = "LD"
    FUNCTION_BLOCK = "FBD"
    INSTRUCTION_LIST = "IL"
    SEQUENTIAL_FUNCTION_CHART = "SFC"


class PLCRequestModel(BaseModel):
    """
    Simplified PLC Request Model that matches agent.py PLCRequest exactly
    Only the 4 fields that the agent actually uses
    """
    manufacturer: str = Field(..., description="PLC manufacturer (e.g., Siemens, Allen-Bradley)")
    state_diagram: str = Field(..., description="Mermaid state diagram syntax")
    plc_language: PLCLanguage = Field(default=PLCLanguage.STRUCTURED_TEXT, description="Target PLC language")
    metadata: Dict[str, Any] = Field(default_factory=dict, description="Additional metadata as JSON")


class CreateSessionRequest(BaseModel):
    """Create a new coding session with PLC request"""
    request: PLCRequestModel


class CodeBlockModel(BaseModel):
    """Generated code block - matches agent.py CodeBlock"""
    code: str = Field(..., description="Generated PLC code")
    confidence: float = Field(..., description="Confidence score (0.0-1.0)")
    explanation: str = Field(..., description="Explanation of the code block")
    source_reference: str = Field(..., description="Source reference for the code")


class PLCCodeOutputModel(BaseModel):
    """Final PLC code output - matches agent.py PLCCodeOutput"""
    code_blocks: List[CodeBlockModel] = Field(..., description="Generated code blocks")
    overall_confidence: float = Field(..., description="Overall confidence score")
    metadata: Dict[str, Any] = Field(default_factory=dict, description="Generation metadata")
    original_language: PLCLanguage = Field(..., description="Original language used")


# ==========================================================
# Response Models
# ==========================================================
class JobStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running" 
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class SessionResponse(BaseModel):
    """Response when creating or getting a session"""
    session_id: str
    status: JobStatus
    created_at: str
    result: Optional[PLCCodeOutputModel] = None
    error_message: Optional[str] = None


class GenerateCodeRequest(BaseModel):
    """Direct code generation request - simpler workflow"""
    manufacturer: str = Field(..., description="PLC manufacturer")
    state_diagram: str = Field(..., description="Mermaid state diagram")
    plc_language: PLCLanguage = Field(default=PLCLanguage.STRUCTURED_TEXT)
    metadata: Dict[str, Any] = Field(default_factory=dict)

