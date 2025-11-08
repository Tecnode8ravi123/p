# from pydantic import BaseModel, Field
# from typing import List, Optional, Dict, Any
# from enum import Enum

# class WorkflowStatusEnum(str, Enum):
#     INITIALIZING = "initializing"
#     ANALYZING_GAPS = "analyzing_gaps"
#     ENRICHING_INFO = "enriching_info"
#     GENERATING_QUESTION = "generating_question"
#     WAITING_FOR_INPUT = "waiting_for_input"
#     PROCESSING_RESPONSE = "processing_response"
#     UPDATING_CONTEXT = "updating_context"
#     CHECKING_COMPLETION = "checking_completion"
#     GENERATING_FINAL = "generating_final"
#     COMPLETE = "complete"
#     ERROR = "error"

# class BaseInputModel(BaseModel):
#     industry_use_case: str = Field(..., description="Industry and use case description")
#     process_description: str = Field(..., description="Detailed process description")
#     inputs: List[str] = Field(..., description="List of system inputs")
#     outputs: List[str] = Field(..., description="List of system outputs")
#     process_documentation: List[str] = Field(default=[], description="List of documentation files")
#     plc_manufacturer: str = Field(..., description="PLC manufacturer name")
#     plc_model: str = Field(..., description="PLC model")
#     programming_language: str = Field(..., description="Programming language preference")

# class PlanningRequest(BaseModel):
#     base_inputs: BaseInputModel
    
# class UserResponseModel(BaseModel):
#     selected_option: str = Field(..., description="Selected option text")
#     option_index: int = Field(..., description="Index of selected option")
#     manual_input: Optional[str] = Field(None, description="Manual input if option 5 selected")

# class WorkflowStateResponse(BaseModel):
#     workflow_status: WorkflowStatusEnum
#     current_step: int
#     waiting_for_user: bool
#     is_complete: bool
#     error_message: Optional[str] = None
    
# class QuestionResponse(BaseModel):
#     question_text: str
#     context_reasoning: str
#     options: List[str]
#     gap_type: str
    
# class PlanningResult(BaseModel):
#     status: str
#     workflow_status: str
#     state_diagram: Optional[str] = None
#     metadata: Optional[Dict[str, Any]] = None
#     agent_actions: int
#     questions_asked: int
#     is_complete: bool
#     error: Optional[str] = None

# class SessionResponse(BaseModel):
#     session_id: str
#     workflow_state: WorkflowStateResponse
#     current_question: Optional[QuestionResponse] = None


from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


# -----------------------------
# Enums
# -----------------------------
class WorkflowStatusEnum(str, Enum):
    INITIALIZING = "initializing"
    ANALYZING_GAPS = "analyzing_gaps"
    ENRICHING_INFO = "enriching_info"
    GENERATING_QUESTION = "generating_question"
    WAITING_FOR_INPUT = "waiting_for_input"
    PROCESSING_RESPONSE = "processing_response"
    UPDATING_CONTEXT = "updating_context"
    CHECKING_COMPLETION = "checking_completion"
    GENERATING_FINAL = "generating_final"
    COMPLETE = "complete"
    ERROR = "error"


# -----------------------------
# Request Models
# -----------------------------
class BaseInputModel(BaseModel):
    """Input schema the planning agent expects.

    Map this 1:1 to the dataclass BaseInput used inside agent.py so serialization works cleanly.
    """
    industry_use_case: str = Field(..., description="Industry and specific use case, e.g., 'Automotive – engine test bench control'")
    process_description: str = Field(..., description="Natural language description of the process to automate")
    inputs: List[str] = Field(default_factory=list, description="List of system inputs/signals (sensors, buttons, etc.)")
    outputs: List[str] = Field(default_factory=list, description="List of system outputs/actuators")
    process_documentation: List[str] = Field(default_factory=list, description="Pointers/URLs to SOPs, PDFs, specs")
    plc_manufacturer: Optional[str] = Field(default=None, description="e.g., Siemens, Allen-Bradley")
    plc_model: Optional[str] = Field(default=None, description="e.g., S7-1500, ControlLogix 5580")
    programming_language: Optional[str] = Field(default=None, description="IEC 61131-3 language, e.g., ST, Ladder, SFC")

class CreateSessionRequest(BaseModel):
    base_inputs: BaseInputModel

# Backward-compat alias if any old client still calls /start with PlanningRequest
class PlanningRequest(CreateSessionRequest):
    pass


class UserResponseModel(BaseModel):
    """User's answer to the current dynamic question."""
    selected_option: str = Field(..., description="The text/value of the chosen option or manual input")
    option_index: Optional[int] = Field(None, description="Index of the chosen option if it came from a list")
    manual_input: Optional[str] = Field(None, description="Free-form input when 'manual' option is chosen")


# -----------------------------
# Response Models
# -----------------------------
class QuestionResponse(BaseModel):
    """Mirror of DynamicQuestion in agent.py so we can send it over the wire."""
    question_text: str
    context_reasoning: str
    gap_type: str
    options: List[str]
    option_sources: List[str]
    highest_priority_option: Optional[str] = None
    industry_standard_option: Optional[str] = None

class WorkflowStateResponse(BaseModel):
    workflow_status: WorkflowStatusEnum
    current_step: int
    waiting_for_user: bool
    is_complete: bool
    error_message: Optional[str] = None

class PlanningResult(BaseModel):
    status: str
    workflow_status: WorkflowStatusEnum
    state_diagram: Optional[str] = None
    metadata: Optional[Dict[str, Any]] = None
    agent_actions: int
    questions_asked: int
    is_complete: bool
    error: Optional[str] = None

class SessionResponse(BaseModel):
    session_id: str
    workflow_state: WorkflowStateResponse
    current_question: Optional[QuestionResponse] = None
