"""
Pydantic models for Validation & Debugging Agent API.

This module defines all the request/response models used by the validation_debugging
module, following Pydantic v2 patterns and ensuring compatibility with the agent.py
workflow structure.
"""

from enum import Enum
from typing import Any, Dict, List, Optional, Union
from pydantic import BaseModel, Field, field_validator, model_validator


# ==========================================================
# Workflow Status Enum
# ==========================================================
class WorkflowStatusEnum(str, Enum):
    """Workflow status enumeration for validation sessions"""
    INITIALIZING = "initializing"
    PARSING_INPUT = "parsing_input"
    TRANSPILING = "transpiling"            # ST -> IR -> SMV
    BUILDING_MODEL = "building_model"      # composing final SMV
    RUNNING_CHECKS = "running_checks"      # NuSMV / formal verification
    ANALYZING_RESULTS = "analyzing_results"
    WAITING_FOR_INPUT = "waiting_for_input"
    APPLYING_FIXES = "applying_fixes"
    COMPLETE = "complete"
    ERROR = "error"


# ==========================================================
# Request Models
# ==========================================================
class ValidationRequestModel(BaseModel):
    """
    Input model for validation requests.
    Supports both legacy and new API formats.
    """
    
    # Core validation inputs
    st_code: Optional[str] = Field(None, description="Structured Text (IEC 61131-3) code to validate")
    mermaid_diagram: Optional[str] = Field(None, description="Optional Mermaid state diagram")
    user_requirements: Optional[str] = Field(None, description="User requirements for validation")
    
    # Alternative input formats
    smv_model: Optional[str] = Field(None, description="Raw NuSMV model (alternative to ST)")
    ir: Optional[Dict[str, Any]] = Field(None, description="Intermediate representation")
    
    # Properties to check
    properties: List[str] = Field(default_factory=list, description="Formal properties (CTL/LTL)")
    
    # Configuration
    logic: Optional[str] = Field(None, description="Default logic for properties (CTL/LTL)")
    nusmv_bin: Optional[str] = Field(None, description="Path to NuSMV binary")
    config: Dict[str, Any] = Field(default_factory=dict, description="Additional configuration")
    
    # Metadata
    plc_manufacturer: Optional[str] = None
    plc_model: Optional[str] = None
    programming_language: Optional[str] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)

    class Config:
        extra = "allow"  # Allow extra fields for backward compatibility

    @model_validator(mode='before')
    @classmethod
    def normalize_legacy_payloads(cls, values: Dict[str, Any]) -> Dict[str, Any]:
        """Normalize legacy payload formats"""
        if isinstance(values, dict):
            # Handle nested code structure
            code = values.get("code")
            if isinstance(code, dict):
                values.setdefault("st_code", code.get("st"))
                values.setdefault("smv_model", code.get("smv"))
                values.setdefault("ir", code.get("ir"))
            
            # Handle legacy props field
            props = values.get("props")
            if props and not values.get("properties"):
                values["properties"] = props if isinstance(props, list) else [props]
        
        return values

    @field_validator('logic')
    @classmethod
    def validate_logic(cls, v: Optional[str]) -> Optional[str]:
        """Validate logic field"""
        if v is not None:
            v = v.upper()
            if v not in ['CTL', 'LTL']:
                raise ValueError("Logic must be 'CTL' or 'LTL'")
        return v


class CreateSessionRequest(BaseModel):
    """Request model for creating a new validation session"""
    base_inputs: ValidationRequestModel


class FeedbackModel(BaseModel):
    """Model for user feedback and fix hints"""
    manual_input: Optional[str] = Field(None, description="Manual user input")
    changes: List[str] = Field(default_factory=list, description="Requested fixes or adjustments")
    property_overrides: List[str] = Field(default_factory=list, description="Replace/augment properties")
    regenerate: bool = Field(default=False, description="Force regeneration of model/properties")


# ==========================================================
# Response Models
# ==========================================================
class ArtifactFile(BaseModel):
    """Model for artifact files (SMV models, reports, etc.)"""
    filename: str = Field(..., description="Filename")
    language: Optional[str] = Field(None, description="File language/type")
    content: str = Field(..., description="File content")


class QuestionResponse(BaseModel):
    """Model for user questions during validation"""
    question_text: str = Field(..., description="Question text")
    context_reasoning: str = Field(..., description="Context and reasoning")
    gap_type: str = Field(..., description="Type of gap in requirements")
    options: List[str] = Field(..., description="Available options")
    option_sources: List[str] = Field(..., description="Sources for options")
    highest_priority_option: Optional[str] = Field(None, description="Highest priority option")
    industry_standard_option: Optional[str] = Field(None, description="Industry standard option")


class WorkflowStateResponse(BaseModel):
    """Model for workflow state information"""
    workflow_status: WorkflowStatusEnum = Field(..., description="Current workflow status")
    current_step: int = Field(..., description="Current step number")
    waiting_for_user: bool = Field(..., description="Whether waiting for user input")
    is_complete: bool = Field(..., description="Whether workflow is complete")
    error_message: Optional[str] = Field(None, description="Error message if any")


class ValidationResult(BaseModel):
    """Model for validation results"""
    status: str = Field(..., description="Overall status")
    workflow_status: WorkflowStatusEnum = Field(..., description="Workflow status")
    artifacts: List[ArtifactFile] = Field(default_factory=list, description="Generated artifacts")
    logs: List[str] = Field(default_factory=list, description="Process logs")
    warnings: List[str] = Field(default_factory=list, description="Warnings")
    errors: List[str] = Field(default_factory=list, description="Errors")
    report: Dict[str, Any] = Field(default_factory=dict, description="Structured verification report")
    is_complete: bool = Field(default=False, description="Whether validation is complete")
    error: Optional[str] = Field(None, description="Error message if validation failed")


class SessionResponse(BaseModel):
    """Model for session responses"""
    session_id: str = Field(..., description="Session ID")
    workflow_state: WorkflowStateResponse = Field(..., description="Current workflow state")
    current_question: Optional[QuestionResponse] = Field(None, description="Current question for user")
    preview_artifacts: List[str] = Field(default_factory=list, description="Preview of generated artifacts")


# ==========================================================
# Legacy Models (for backward compatibility)
# ==========================================================
class ValidationResponseModel(BaseModel):
    """Legacy response model for backward compatibility"""
    success: bool = Field(..., description="Whether validation succeeded")
    validation_status: str = Field(..., description="Validation status")
    confidence_score: float = Field(..., ge=0.0, le=1.0, description="Confidence score")
    execution_time_seconds: float = Field(..., description="Execution time")
    
    # Code results
    original_code: str = Field(..., description="Original code")
    fixed_code: str = Field(..., description="Fixed code")
    code_changed: bool = Field(..., description="Whether code was changed")
    
    # Error analysis
    syntax_errors: List[Dict[str, Any]] = Field(default_factory=list, description="Syntax errors")
    semantic_errors: List[Dict[str, Any]] = Field(default_factory=list, description="Semantic errors")
    total_errors: int = Field(..., description="Total errors found")
    
    # Process information
    fixing_advice: List[str] = Field(default_factory=list, description="Fixing advice")
    formal_properties: List[str] = Field(default_factory=list, description="Formal properties")
    recommendations: List[str] = Field(default_factory=list, description="Recommendations")
    warnings: List[str] = Field(default_factory=list, description="Warnings")
    
    # Iteration tracking
    loop_count: int = Field(..., description="Number of iterations")
    syntax_attempts: int = Field(..., description="Syntax fix attempts")
    semantic_attempts: int = Field(..., description="Semantic fix attempts")
    
    # Metadata
    timestamp: str = Field(..., description="Timestamp")
    version: str = Field(..., description="Agent version")
    
    # Error field
    error: Optional[str] = Field(None, description="Error message if failed")