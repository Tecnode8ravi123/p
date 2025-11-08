from __future__ import annotations

from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


# =========================
# Pipeline + Stage Statuses
# =========================
class PipelineStageName(str, Enum):
    PLANNING = "planning"
    CODING = "coding"
    VALIDATION = "validation_debugging"


class PipelineStatus(str, Enum):
    INITIALIZING = "initializing"
    RUNNING = "running"
    WAITING_FOR_INPUT = "waiting_for_input"
    PAUSED = "paused"
    COMPLETE = "complete"
    ERROR = "error"
    CANCELLED = "cancelled"


# =========================
# Stage Input/Output Models
# =========================
class PlanningInputs(BaseModel):
    """Standardized inputs for planning agent"""
    industry_use_case: str = Field(..., description="Industry and specific use case")
    process_description: str = Field(..., description="Natural language description of the process")
    inputs: List[str] = Field(default_factory=list, description="List of system inputs/signals")
    outputs: List[str] = Field(default_factory=list, description="List of system outputs/actuators")
    process_documentation: List[str] = Field(default_factory=list, description="Documentation references")
    plc_manufacturer: Optional[str] = Field(default=None, description="PLC manufacturer")
    plc_model: Optional[str] = Field(default=None, description="PLC model")
    programming_language: Optional[str] = Field(default=None, description="Programming language preference")


class PlanningOutputs(BaseModel):
    """Expected outputs from planning agent"""
    state_diagram: Optional[str] = Field(None, description="Generated state diagram (Mermaid format)")
    metadata: Optional[Dict[str, Any]] = Field(default_factory=dict, description="Planning metadata and requirements")
    is_complete: bool = Field(False, description="Whether planning is complete")
    error_message: Optional[str] = Field(None, description="Error if planning failed")


class CodingInputs(BaseModel):
    """Standardized inputs for coding agent"""
    manufacturer: str = Field(..., description="PLC manufacturer")
    state_diagram: str = Field(..., description="State diagram from planning")
    plc_language: str = Field(default="ST", description="Target PLC language")
    metadata: Dict[str, Any] = Field(default_factory=dict, description="Metadata from planning")


class CodingOutputs(BaseModel):
    """Expected outputs from coding agent"""
    st_code: Optional[str] = Field(None, description="Generated Structured Text code")
    artifacts: List[Dict[str, Any]] = Field(default_factory=list, description="Generated code artifacts")
    is_complete: bool = Field(False, description="Whether coding is complete")
    error_message: Optional[str] = Field(None, description="Error if coding failed")


class ValidationInputs(BaseModel):
    """Standardized inputs for validation agent"""
    st_code: str = Field(..., description="Structured Text code to validate")
    mermaid_diagram: Optional[str] = Field(None, description="State diagram for reference")
    user_requirements: Optional[str] = Field(None, description="User requirements for validation")


class ValidationOutputs(BaseModel):
    """Expected outputs from validation agent"""
    validation_status: str = Field("pending", description="Validation status")
    fixed_code: Optional[str] = Field(None, description="Fixed code if issues found")
    artifacts: List[Dict[str, Any]] = Field(default_factory=list, description="Validation artifacts")
    report: Dict[str, Any] = Field(default_factory=dict, description="Validation report")
    is_complete: bool = Field(False, description="Whether validation is complete")
    error_message: Optional[str] = Field(None, description="Error if validation failed")


# =========================
# Requests
# =========================
class PipelineCreateRequest(BaseModel):
    """
    Inputs to start the full pipeline.
    The per-stage inputs are flexible dicts; we pass them straight to each agent.
    """
    planning_inputs: Dict[str, Any]
    coding_inputs: Optional[Dict[str, Any]] = None
    validation_inputs: Optional[Dict[str, Any]] = None

    # Optional policy knobs (timeouts, etc.)
    options: Dict[str, Any] = Field(default_factory=dict)


class PipelineResumeRequest(BaseModel):
    """
    Request to continue the pipeline after user input on the blocked stage.
    Typically you call this AFTER you've answered the pending question
    on the respective stage service (planning/coding/validation).
    """
    # No payload needed now; present for forward-compat.
    noop: Optional[bool] = False


# =========================
# Responses
# =========================
class QuestionResponse(BaseModel):
    """
    We mirror the shape used across services so the UI can reuse components.
    Not always present; only when a stage needs user input.
    """
    question_text: str
    context_reasoning: str
    gap_type: str
    options: List[str]
    option_sources: List[str]
    highest_priority_option: Optional[str] = None
    industry_standard_option: Optional[str] = None


class StageState(BaseModel):
    stage: PipelineStageName
    session_id: Optional[str] = None
    job_id: Optional[str] = None
    status: str = "pending"          # pending | running | waiting_for_user | completed | failed | cancelled
    waiting_for_user: bool = False
    is_complete: bool = False
    error_message: Optional[str] = None
    current_question: Optional[QuestionResponse] = None

    # Lightweight preview fields (for UI quick lists)
    preview_artifacts: List[str] = Field(default_factory=list)

    # Stage outputs for pipeline flow
    outputs: Optional[Dict[str, Any]] = Field(default_factory=dict, description="Stage outputs for next stage")

    # Optional per-stage metadata
    meta: Dict[str, Any] = Field(default_factory=dict)


class PipelineStateResponse(BaseModel):
    pipeline_session_id: str
    pipeline_status: PipelineStatus
    current_stage: PipelineStageName
    stages: Dict[PipelineStageName, StageState]
    error_message: Optional[str] = None
    is_complete: bool = False

    # Overall pipeline progress (0-100)
    overall_progress: int = Field(default=0, description="Overall pipeline progress percentage")


class PipelineResult(BaseModel):
    """
    Compact final result view with references to the underlying
    stage sessions so the UI can drill down if needed.
    """
    pipeline_session_id: str
    pipeline_status: PipelineStatus
    planning_session_id: Optional[str]
    coding_session_id: Optional[str]
    validation_session_id: Optional[str]
    
    # Final outputs from each stage
    planning_outputs: Optional[PlanningOutputs] = None
    coding_outputs: Optional[CodingOutputs] = None
    validation_outputs: Optional[ValidationOutputs] = None
    
    summary: Dict[str, Any] = Field(default_factory=dict)
    error_message: Optional[str] = None
    is_complete: bool = False


# =========================
# WebSocket Message Models
# =========================
class PipelineProgressUpdate(BaseModel):
    """WebSocket message for pipeline progress updates"""
    type: str = "pipeline_progress"
    pipeline_session_id: str
    current_stage: PipelineStageName
    stage_progress: int = Field(..., description="Progress within current stage (0-100)")
    overall_progress: int = Field(..., description="Overall pipeline progress (0-100)")
    message: Optional[str] = None
    status: str = "running"
    timestamp: str


class StageProgressUpdate(BaseModel):
    """WebSocket message for individual stage progress"""
    type: str = "stage_progress"
    pipeline_session_id: str
    stage: PipelineStageName
    stage_session_id: str
    progress: int
    message: Optional[str] = None
    status: str = "running"
    timestamp: str


# =========================
# Input Derivation Helpers
# =========================
class InputDerivationHelper:
    """Helper class for deriving inputs between stages"""
    
    @staticmethod
    def derive_coding_inputs(planning_outputs: Dict[str, Any], existing_inputs: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Derive coding inputs from planning outputs"""
        if existing_inputs:
            return existing_inputs
            
        derived = {}
        
        # Extract state diagram (handle different naming conventions)
        state_diagram = (
            planning_outputs.get("state_diagram") or 
            planning_outputs.get("mermaid_diagram") or 
            planning_outputs.get("diagram") or ""
        )
        if state_diagram:
            derived["state_diagram"] = state_diagram
            
        # Extract metadata/requirements
        metadata = (
            planning_outputs.get("metadata") or 
            planning_outputs.get("user_requirements") or 
            planning_outputs.get("requirements") or {}
        )
        if metadata:
            derived["metadata"] = metadata
            
        # Extract manufacturer info if available
        if isinstance(metadata, dict):
            if metadata.get("plc_manufacturer"):
                derived["manufacturer"] = metadata["plc_manufacturer"]
            if metadata.get("programming_language"):
                derived["plc_language"] = metadata["programming_language"]
                
        # Default manufacturer if not specified
        if "manufacturer" not in derived:
            derived["manufacturer"] = "Siemens"  # Default
            
        return derived
    
    @staticmethod
    def derive_validation_inputs(coding_outputs: Dict[str, Any], planning_outputs: Dict[str, Any], existing_inputs: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        Derive validation inputs from coding and planning outputs.
        
        IMPORTANT: The user_requirements for validation_debugging agent should be the same as 
        the planning agent's metadata, specifically the process_description and planning context.
        """
        if existing_inputs:
            return existing_inputs
            
        derived = {}
        
        # Extract ST code from coding outputs
        st_code = None
        artifacts = coding_outputs.get("artifacts", []) or []
        
        # Look for ST code in artifacts
        for artifact in artifacts:
            if isinstance(artifact, dict):
                filename = artifact.get("filename", "").lower()
                if filename.endswith(".st") or "structured_text" in filename:
                    st_code = artifact.get("content")
                    break
                    
        # Fallback to direct st_code field
        if not st_code:
            st_code = coding_outputs.get("st_code") or coding_outputs.get("code")
            
        if st_code:
            derived["st_code"] = st_code
            
        # Extract state diagram from planning outputs (handle naming variations)
        state_diagram = (
            planning_outputs.get("state_diagram") or 
            planning_outputs.get("mermaid_diagram") or 
            planning_outputs.get("diagram") or ""
        )
        if state_diagram:
            derived["mermaid_diagram"] = state_diagram
            
        # Extract user requirements from planning metadata
        # The validation agent expects user_requirements to be exactly the same as planning metadata
        # Just pass it through directly - no need to derive or transform
        metadata = planning_outputs.get("metadata", {}) or {}
        
        if metadata:
            # Convert metadata to JSON string format for validation agent
            import json
            try:
                derived["user_requirements"] = json.dumps(metadata, indent=2)
            except:
                # Fallback to string representation if JSON serialization fails
                derived["user_requirements"] = str(metadata)
        else:
            # Fallback to empty string if no metadata available
            derived["user_requirements"] = ""
                
        return derived