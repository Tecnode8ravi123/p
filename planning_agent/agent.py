"""
Multi-Agent PLC Planning System using LangGraph ReAct Architecture
Each agent is responsible for specific tasks and communicates with others
"""
import sys
import os
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import json
from dataclasses import dataclass, field, asdict, is_dataclass
import time
from typing import Dict, List, Any, Optional, TypedDict, Literal,Union
from dataclasses import dataclass, field
from enum import Enum
import asyncio
from langgraph.graph import StateGraph, END
from shared.json_utils import to_jsonable

from langchain_core.language_models import BaseLanguageModel
from langchain_core.messages import HumanMessage, SystemMessage
import logging
import google.generativeai as genai
import os

# Optional Tavily import
try:
    from langchain_tavily import TavilySearch
    TAVILY_AVAILABLE = True
except ImportError:
    TAVILY_AVAILABLE = False
    TavilySearch = None 



from dotenv import load_dotenv
load_dotenv()

print("Entered planning agent")

from planning_agent.industrial_search_plan import perform_deep_research  # NEW

# Configure logging
import os
from pathlib import Path

# Ensure logs directory exists
logs_dir = Path(__file__).parent.parent / "logs"
logs_dir.mkdir(exist_ok=True)

# Setup planning logger with dedicated file handler
logger = logging.getLogger('planning_agent')
logger.setLevel(logging.INFO)

# Only add handlers if they don't already exist
if not logger.handlers:
    formatter = logging.Formatter('%(asctime)s - %(name)s - %(levelname)s - %(message)s')

    # File handler for planning logs
    file_handler = logging.FileHandler(logs_dir / 'planning_agent.log')
    file_handler.setLevel(logging.INFO)
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    # Stream handler for console output
    stream_handler = logging.StreamHandler()
    stream_handler.setLevel(logging.INFO)
    stream_handler.setFormatter(formatter)
    logger.addHandler(stream_handler)

    # Prevent propagation to root logger to avoid conflicts
    logger.propagate = False


api_key = os.getenv("GOOGLE_API_KEY")

if not api_key:
    raise ValueError("GOOGLE_API_KEY not found in .env")

genai.configure(api_key=api_key)

try:
    gemini_model = genai.GenerativeModel("gemini-2.5-flash")
    logger.info("Gemini model initialized successfully")
except Exception as e:
    logger.error(f"Failed to initialize Gemini: {e}")
    gemini_model = None



class InformationGap(Enum):
    """Types of information gaps that need to be filled"""
    SAFETY_CRITICAL = "safety_critical"
    COMPLIANCE_REQUIRED = "compliance_required"
    LOGIC_UNCLEAR = "logic_unclear"
    TIMING_MISSING = "timing_missing"
    INTERFACE_UNDEFINED = "interface_undefined"
    STANDARDS_UNSPECIFIED = "standards_unspecified"
    COMMUNICATION_PROTOCOL_UNSPECIFIED = "communication_protocol_unspecified"
    


# class InformationGap(Enum):
#     """Exhaustive categories of information gaps for PLC/SCADA projects.
#     Grouped by domain to drive checklists, audits, and automated linting.
#     """

#     # --- Originals (kept for backward compatibility) ---
#     SAFETY_CRITICAL = "safety_critical"
#     COMPLIANCE_REQUIRED = "compliance_required"
#     LOGIC_UNCLEAR = "logic_unclear"
#     TIMING_MISSING = "timing_missing"
#     INTERFACE_UNDEFINED = "interface_undefined"
#     STANDARDS_UNSPECIFIED = "standards_unspecified"
#     COMMUNICATION_PROTOCOL_UNSPECIFIED = "communication_protocol_unspecified"

#     # --- Safety / Interlocks / E-Stops ---
#     E_STOP_ARCH_UNVERIFIED = "e_stop_arch_unverified"                   # Hardwired path, dual-channel, safety relay/PLC not proven
#     GUARDING_INTERLOCKS_UNVERIFIED = "guarding_interlocks_unverified"   # Doors/light curtains not validated
#     SAFETY_FUNCTION_SIL_UNRATED = "safety_function_sil_unrated"         # No SIL/PL claim, PFHd not assessed
#     FAILSAFE_STATE_UNDEFINED = "failsafe_state_undefined"               # Outputs on fault not defined (de-energize-to-safe?)
#     WATCHDOG_HEARTBEAT_UNSPECIFIED = "watchdog_heartbeat_unspecified"   # No CPU/comm watchdog and action
#     POWER_LOSS_BEHAVIOR_UNDEFINED = "power_loss_behavior_undefined"     # Brownout/blackout, retentive vars, safe restart not defined
#     EMERGENCY_BYPASS_PROCEDURE_UNDEFINED = "emergency_bypass_procedure_undefined"  # No controlled bypass policy

#     # --- Sequencing / Timing / Tasking ---
#     STATE_MACHINE_UNSPECIFIED = "state_machine_unspecified"             # No SFC/state diagram; steps/transitions unclear
#     STARTUP_SEQUENCE_UNDEFINED = "startup_sequence_undefined"
#     SHUTDOWN_SEQUENCE_UNDEFINED = "shutdown_sequence_undefined"
#     RACE_CONDITION_RISK = "race_condition_risk"                         # Competing inputs/edges without arbitration
#     SCAN_TIME_BUDGET_MISSING = "scan_time_budget_missing"               # Cycle budget vs. IO/logic not defined
#     TASK_PRIORITIES_UNDEFINED = "task_priorities_undefined"             # Periodic/continuous/interrupt priorities not set
#     EDGE_DEBOUNCE_FILTERING_UNSPECIFIED = "edge_debounce_filtering_unspecified"  # Input filtering not specified

#     # --- Alarms / Faults ---
#     ALARM_PRIORITIES_UNDEFINED = "alarm_priorities_undefined"           # Critical/major/minor not defined
#     ALARM_LATCH_RESET_POLICY_UNDEFINED = "alarm_latch_reset_policy_undefined"  # Manual vs auto reset rules missing
#     ALARM_TEXTS_MISSING = "alarm_texts_missing"                         # Human-readable messages/cause/corrective action absent
#     FAULT_HANDLING_UNDEFINED = "fault_handling_undefined"               # Trip, fallback, limp modes not specified
#     DIAGNOSTIC_COVERAGE_UNSPECIFIED = "diagnostic_coverage_unspecified" # No detection rate targets/KPIs

#     # --- HMI / Setpoints / Recipes / Security ---
#     HMI_TAG_MAPPING_MISSING = "hmi_tag_mapping_missing"                 # No tag binding spec or naming
#     SETPOINT_LIMITS_UNSPECIFIED = "setpoint_limits_unspecified"         # Min/max, rate-of-change, clamping not defined
#     RECIPE_VALIDATION_MISSING = "recipe_validation_missing"             # Type/range checks, apply/commit/rollback logic absent
#     USER_ROLES_PERMISSIONS_UNDEFINED = "user_roles_permissions_undefined"  # RBAC not defined
#     AUDIT_TRAIL_MISSING = "audit_trail_missing"                         # Who changed what/when not logged

#     # --- I/O (Analog, PWM, RTD, etc.) ---
#     IO_LIST_INCOMPLETE = "io_list_incomplete"                           # Address, module, channel, signal type missing
#     ANALOG_SCALING_UNSPECIFIED = "analog_scaling_unspecified"           # Raw→EU scaling, linearization not defined
#     SENSOR_CALIBRATION_UNSPECIFIED = "sensor_calibration_unspecified"   # Calibration intervals/procedures missing
#     SENSOR_FILTERING_UNSPECIFIED = "sensor_filtering_unspecified"       # Digital filtering (PT1/EMA), cutoff not set
#     TEMPERATURE_COMPENSATION_UNSPECIFIED = "temperature_compensation_unspecified" # TC CJC/RTD wiring not covered
#     PWM_TUNING_UNSPECIFIED = "pwm_tuning_unspecified"                   # Carrier freq, duty bounds, dither not defined

#     # --- Communications (Modbus, EtherNet/IP, Profibus/Profinet) ---
#     NETWORK_TOPOLOGY_UNDEFINED = "network_topology_undefined"           # Star/line/ring, VLANs, cells not documented
#     ADDRESS_MAPPING_UNDEFINED = "address_mapping_undefined"             # Modbus reg/CIP instances/slots not mapped
#     COMM_DIAGNOSTICS_UNSPECIFIED = "comm_diagnostics_unspecified"       # Heartbeats, retries, timeouts, QoS not set
#     REDUNDANCY_FAILOVER_UNSPECIFIED = "redundancy_failover_unspecified" # PRP/HSR, ring manager, primary/backup logic missing
#     TIME_SYNC_UNSPECIFIED = "time_sync_unspecified"                     # NTP/PTP/RTC policy not defined

#     # --- Data Logging / Reporting ---
#     DATA_LOGGING_PLAN_UNDEFINED = "data_logging_plan_undefined"         # What signals, sample period, triggers
#     EVENT_TIMESTAMPING_UNSPECIFIED = "event_timestamping_unspecified"   # Time base, timezone, monotonicity
#     HISTORIAN_MAPPING_UNSPECIFIED = "historian_mapping_unspecified"     # Tag→PI/Influx/SQL schema missing
#     DATA_RETENTION_POLICY_UNSPECIFIED = "data_retention_policy_unspecified" # Keep duration, purge, privacy
#     REPORTS_SPEC_UNDEFINED = "reports_spec_undefined"                   # Daily/shift reports KPIs not defined

#     # --- Standards / Vendor Guidelines ---
#     IEC61131_LANGUAGE_POLICY_UNDEFINED = "iec61131_language_policy_undefined" # LD/FBD/ST/SFC usage rules
#     ISA88_MODEL_MISSING = "isa88_model_missing"                         # Equipment/phase/procedure not modeled
#     ISA95_INTEGRATION_UNSPECIFIED = "isa95_integration_unspecified"     # Level 2–4 interfaces not defined
#     IEC62443_SECURITY_CONTROLS_MISSING = "iec62443_security_controls_missing" # Hardening, zones/conduits, patching
#     VENDOR_GUIDELINES_IGNORED = "vendor_guidelines_ignored"             # e.g., PlantPAx/Siemens safety patterns not followed

#     # --- Documentation / CM / Testing ---
#     COMMENTING_INADEQUATE = "commenting_inadequate"                     # “What/why/failure mode” not explained
#     NAMING_CONVENTION_UNDEFINED = "naming_convention_undefined"         # Tag/routine/file naming not standardized
#     CHANGE_MANAGEMENT_UNDEFINED = "change_management_undefined"         # ECRs, approvals, traceability missing
#     VERSION_CONTROL_UNSPECIFIED = "version_control_unspecified"         # Git/archive policy, release tags absent
#     TEST_PLAN_MISSING = "test_plan_missing"                             # Unit/bench/integration criteria absent
#     SIMULATION_STRATEGY_MISSING = "simulation_strategy_missing"         # SIL/HIL plan, stubs, mocks not defined
#     FAT_SAT_CRITERIA_UNDEFINED = "fat_sat_criteria_undefined"           # Checklists, acceptance metrics missing
#     HAZARD_ANALYSIS_MISSING = "hazard_analysis_missing"                 # HAZOP/FTA not performed

#     # --- Operations / Maintenance ---
#     O_AND_M_PROCEDURES_MISSING = "o_and_m_procedures_missing"           # Start/stop, cleaning, calibration SOPs
#     SPARE_PARTS_STRATEGY_UNSPECIFIED = "spare_parts_strategy_unspecified" # MTBF, critical spares list, lead times


class WorkflowStatus(Enum):
    """Current status of the workflow"""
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

@dataclass
class BaseInput:
    """Base level inputs that are not questioned again"""
    industry_use_case: str
    process_description: str
    inputs: List[str]
    outputs: List[str]
    process_documentation: List[str]
    plc_manufacturer: str
    plc_model: str
    programming_language: str

@dataclass
class InformationSource:
    """Information from different sources with priority"""
    source_type: str  # "rag", "deep_search", "llm_knowledge"
    content: str
    priority: int  # 3=highest (RAG), 2=medium (Deep Search), 1=lowest (LLM)
    confidence: float
    reasoning: str

@dataclass
class EnrichedInformation:
    """Collection of information from all sources"""
    gap_type: InformationGap
    sources: List[InformationSource]
    highest_priority_answer: str
    industry_standard_answer: str
    question_context: str

@dataclass
class DynamicQuestion:
    """Dynamically generated question with prioritized options"""
    question_text: str
    context_reasoning: str
    gap_type: InformationGap
    options: List[str]  # 6 options: 4 from sources + industry standard + manual
    option_sources: List[str]  # Track which source each option came from
    highest_priority_option: str
    industry_standard_option: str

@dataclass
class UserResponse:
    """User response to a question"""
    question_text: str
    selected_option: str
    option_index: int
    response_type: str  # "priority_option", "industry_standard", "manual_input"
    manual_input: Optional[str] = None
    timestamp: str = field(default_factory=lambda: str(time.time()))

@dataclass
class AgentAction:
    """Action taken by an agent"""
    agent_name: str
    action_type: str
    input_data: Dict[str, Any]
    output_data: Dict[str, Any]
    timestamp: str = field(default_factory=lambda: str(time.time()))

class MultiAgentPlanningState(TypedDict):
    """State shared across all agents"""
    # Base information
    base_inputs: Optional[BaseInput]
    
    # Workflow management
    workflow_status: WorkflowStatus
    current_step: int
    
    # Gap analysis
    identified_gaps: List[InformationGap]
    current_gap: Optional[InformationGap]
    processed_gaps: List[InformationGap]
    
    # Information enrichment
    enriched_information: Dict[str, EnrichedInformation]
    
    # Question and response
    current_question: Optional[DynamicQuestion]
    questions_asked: List[DynamicQuestion]
    user_responses: List[UserResponse]
    
    # Context and completion
    planning_context: Dict[str, Any]
    completion_criteria: Dict[str, bool]
    
    # Final outputs
    state_diagram: Optional[str]
    metadata: Optional[Dict[str, Any]]
    
    # Agent tracking
    agent_actions: List[AgentAction]
    
    # Control flags
    waiting_for_user: bool
    is_complete: bool
    error_message: Optional[str]


    # additional info by deep search agent at top 
    deep_search_report:Dict[str,Any] # make changes in the option generation as well 
# --- helpers ---------------------------------------------------------------

def _to_information_gap(x: Union[str, InformationGap]) -> InformationGap:
    if isinstance(x, InformationGap):
        return x
    if not isinstance(x, str):
        raise TypeError(f"gap_type must be str or InformationGap, got {type(x)}")
    return InformationGap(x)

def _to_workflow_status(x: Union[str, WorkflowStatus]) -> WorkflowStatus:
    if isinstance(x, WorkflowStatus):
        return x
    if not isinstance(x, str):
        raise TypeError(f"workflow_status must be str or WorkflowStatus, got {type(x)}")
    return WorkflowStatus(x)

def _to_dynamic_question(d: Union[DynamicQuestion, Dict[str, Any]]) -> DynamicQuestion:
    if isinstance(d, DynamicQuestion):
        return d
    if not isinstance(d, dict):
        raise TypeError(f"current_question must be dict or DynamicQuestion, got {type(d)}")
    return DynamicQuestion(
        question_text=d.get("question_text", ""),
        context_reasoning=d.get("context_reasoning", ""),
        gap_type=_to_information_gap(d.get("gap_type")),
        options=list(d.get("options") or []),
        option_sources=list(d.get("option_sources") or []),
        highest_priority_option=d.get("highest_priority_option", ""),
        industry_standard_option=d.get("industry_standard_option", ""),
    )

def _coerce_user_response(r: Union[UserResponse, Dict[str, Any]]) -> UserResponse:
    if isinstance(r, UserResponse):
        return r
    if not isinstance(r, dict):
        raise TypeError(f"user_response must be dict or UserResponse, got {type(r)}")
    return UserResponse(
        question_text=str(r.get("question_text", "")),
        selected_option=str(r.get("selected_option", "")),
        option_index=int(r.get("option_index", -1)),
        response_type=str(r.get("response_type", "priority_option")),
        manual_input=r.get("manual_input"),
    )

def _coerce_base_input(b: Union[BaseInput, Dict[str, Any]]) -> BaseInput:
    """Convert dict to BaseInput dataclass"""
    if isinstance(b, BaseInput):
        return b
    if not isinstance(b, dict):
        raise TypeError(f"base_inputs must be dict or BaseInput, got {type(b)}")
    return BaseInput(
        industry_use_case=str(b.get("industry_use_case", "")),
        process_description=str(b.get("process_description", "")),
        inputs=list(b.get("inputs", [])),
        outputs=list(b.get("outputs", [])),
        process_documentation=list(b.get("process_documentation", [])),
        plc_manufacturer=str(b.get("plc_manufacturer", "")),
        plc_model=str(b.get("plc_model", "")),
        programming_language=str(b.get("programming_language", "")),
    )

def _coerce_information_source(s: Union[InformationSource, Dict[str, Any]]) -> InformationSource:
    """Convert dict to InformationSource dataclass"""
    if isinstance(s, InformationSource):
        return s
    if not isinstance(s, dict):
        raise TypeError(f"information_source must be dict or InformationSource, got {type(s)}")
    return InformationSource(
        source_type=str(s.get("source_type", "")),
        content=str(s.get("content", "")),
        priority=int(s.get("priority", 1)),
        confidence=float(s.get("confidence", 0.5)),
        reasoning=str(s.get("reasoning", "")),
    )

def _coerce_enriched_information(e: Union[EnrichedInformation, Dict[str, Any]]) -> EnrichedInformation:
    """Convert dict to EnrichedInformation dataclass"""
    if isinstance(e, EnrichedInformation):
        return e
    if not isinstance(e, dict):
        raise TypeError(f"enriched_information must be dict or EnrichedInformation, got {type(e)}")
    
    # Convert sources list
    sources = []
    for s in e.get("sources", []):
        sources.append(_coerce_information_source(s))
    
    return EnrichedInformation(
        gap_type=_to_information_gap(e.get("gap_type")),
        sources=sources,
        highest_priority_answer=str(e.get("highest_priority_answer", "")),
        industry_standard_answer=str(e.get("industry_standard_answer", "")),
        question_context=str(e.get("question_context", "")),
    )

def _coerce_agent_action(a: Union[AgentAction, Dict[str, Any]]) -> AgentAction:
    """Convert dict to AgentAction dataclass"""
    if isinstance(a, AgentAction):
        return a
    if not isinstance(a, dict):
        raise TypeError(f"agent_action must be dict or AgentAction, got {type(a)}")
    return AgentAction(
        agent_name=str(a.get("agent_name", "")),
        action_type=str(a.get("action_type", "")),
        input_data=dict(a.get("input_data", {})),
        output_data=dict(a.get("output_data", {})),
        timestamp=str(a.get("timestamp", "")),
    )

def _normalize_state(state: Dict[str, Any]) -> MultiAgentPlanningState:
    """Convert a raw state dict to properly typed MultiAgentPlanningState"""
    logger.info("Normalizing state with proper data types")
    
    # Convert base_inputs
    if state.get("base_inputs"):
        state["base_inputs"] = _coerce_base_input(state["base_inputs"])
    
    # Convert workflow_status
    if state.get("workflow_status"):
        state["workflow_status"] = _to_workflow_status(state["workflow_status"])
    
    # Convert identified_gaps
    if state.get("identified_gaps"):
        state["identified_gaps"] = [_to_information_gap(gap) for gap in state["identified_gaps"]]
    
    # Convert current_gap
    if state.get("current_gap"):
        state["current_gap"] = _to_information_gap(state["current_gap"])
    
    # Convert processed_gaps
    if state.get("processed_gaps"):
        state["processed_gaps"] = [_to_information_gap(gap) for gap in state["processed_gaps"]]
    
    # Convert enriched_information
    if state.get("enriched_information"):
        enriched_info = {}
        for key, value in state["enriched_information"].items():
            enriched_info[key] = _coerce_enriched_information(value)
        state["enriched_information"] = enriched_info
    
    # Convert current_question
    if state.get("current_question"):
        state["current_question"] = _to_dynamic_question(state["current_question"])
    
    # Convert questions_asked
    if state.get("questions_asked"):
        state["questions_asked"] = [_to_dynamic_question(q) for q in state["questions_asked"]]
    
    # Convert user_responses
    if state.get("user_responses"):
        state["user_responses"] = [_coerce_user_response(r) for r in state["user_responses"]]
    
    # Convert agent_actions
    if state.get("agent_actions"):
        state["agent_actions"] = [_coerce_agent_action(a) for a in state["agent_actions"]]
    
    # Ensure deep_search_report exists
    if "deep_search_report" not in state:
        state["deep_search_report"] = {}
    
    logger.info("State normalization completed")
    return state

def _validate_state_types(state: MultiAgentPlanningState) -> bool:
    """Validate that all state fields have correct types"""
    logger.info("Validating state data types")
    
    try:
        # Check base_inputs
        if state.get("base_inputs") and not isinstance(state["base_inputs"], BaseInput):
            logger.error(f"base_inputs type mismatch: {type(state['base_inputs'])}")
            return False
        
        # Check workflow_status
        if state.get("workflow_status") and not isinstance(state["workflow_status"], WorkflowStatus):
            logger.error(f"workflow_status type mismatch: {type(state['workflow_status'])}")
            return False
        
        # Check identified_gaps
        if state.get("identified_gaps"):
            for gap in state["identified_gaps"]:
                if not isinstance(gap, InformationGap):
                    logger.error(f"identified_gaps contains non-InformationGap: {type(gap)}")
                    return False
        
        # Check current_gap
        if state.get("current_gap") and not isinstance(state["current_gap"], InformationGap):
            logger.error(f"current_gap type mismatch: {type(state['current_gap'])}")
            return False
        
        # Check processed_gaps
        if state.get("processed_gaps"):
            for gap in state["processed_gaps"]:
                if not isinstance(gap, InformationGap):
                    logger.error(f"processed_gaps contains non-InformationGap: {type(gap)}")
                    return False
        
        # Check enriched_information
        if state.get("enriched_information"):
            for key, value in state["enriched_information"].items():
                if not isinstance(value, EnrichedInformation):
                    logger.error(f"enriched_information[{key}] type mismatch: {type(value)}")
                    return False
        
        # Check current_question
        if state.get("current_question") and not isinstance(state["current_question"], DynamicQuestion):
            logger.error(f"current_question type mismatch: {type(state['current_question'])}")
            return False
        
        # Check questions_asked
        if state.get("questions_asked"):
            for q in state["questions_asked"]:
                if not isinstance(q, DynamicQuestion):
                    logger.error(f"questions_asked contains non-DynamicQuestion: {type(q)}")
                    return False
        
        # Check user_responses
        if state.get("user_responses"):
            for r in state["user_responses"]:
                if not isinstance(r, UserResponse):
                    logger.error(f"user_responses contains non-UserResponse: {type(r)}")
                    return False
        
        # Check agent_actions
        if state.get("agent_actions"):
            for a in state["agent_actions"]:
                if not isinstance(a, AgentAction):
                    logger.error(f"agent_actions contains non-AgentAction: {type(a)}")
                    return False
        
        logger.info("State validation passed - all types correct")
        return True
        
    except Exception as e:
        logger.error(f"State validation failed: {e}")
        return False
class MultiAgentPLCPlanner:
    """Multi-Agent PLC Planning System using LangGraph"""
    
    def __init__(self, openai_api_key: str, google_api_key: str, tavily_api_key: Optional[str] = None ):
        # Use Gemini only

        genai.configure(api_key=google_api_key)

        try:
            self.llm = genai.GenerativeModel("gemini-2.5-flash")
            logger.info("Gemini model initialized successfully")
        except Exception as e:
            logger.error(f"Failed to initialize Gemini: {e}")
            self.llm = None
        
        # Initialize Tavily for deep search (optional)
        self.tavily = None
        if tavily_api_key and TAVILY_AVAILABLE:
            try:
                self.tavily = TavilySearch(api_key=tavily_api_key, max_results=3)
                logger.info("Tavily search initialized successfully")
            except Exception as e:
                logger.warning(f"Failed to initialize Tavily: {e}")
                self.tavily = None
        elif tavily_api_key and not TAVILY_AVAILABLE:
            logger.warning("Tavily API key provided but langchain_tavily not available")
        
        # Create the multi-agent workflow
        self.workflow = self._create_multi_agent_workflow()
        
        # Agent system prompts
        self.agent_prompts = {
            "coordinator": """You are the Coordinator Agent for PLC planning. Your job is to orchestrate the entire workflow, manage agent communication, and ensure all steps are completed properly.""",
            
            "gap_analysis": """You are the Gap Analysis Agent. You analyze base inputs and identify missing information needed for PLC code generation. Focus on safety, compliance, timing, logic,communication_protocol and technical specifications.""",
            
            "rag": """You are the RAG Agent. You retrieve relevant information from knowledge bases and documentation. You have the highest priority (3) for information accuracy.""",
            
            "deep_search": """You are the Deep Search Agent. You perform web searches to find current industry standards, best practices, and technical specifications. You have medium priority (2).""",
            
            "llm_knowledge": """You are the LLM Knowledge Agent. You use internal knowledge to provide information when other sources aren't available. You have the lowest priority (1).""",
            
            "priority_assignment": """You are the Priority Assignment Agent. You evaluate information from different sources and assign priority scores based on reliability and relevance.""",
            
            "question_generation": """You are the Question Generation Agent. You create contextual questions with 6 options: 4 from information sources, 1 industry standard, and 1 manual input.""",
            
            "response_processing": """You are the Response Processing Agent. You handle user responses and update the planning context accordingly.""",
            
            "final_generation": """You are the Final Generation Agent. You create state diagrams for PLC code generation based on all collected information."""
        }

    def _create_multi_agent_workflow(self) -> StateGraph:
        """Create the multi-agent workflow using LangGraph"""
        workflow = StateGraph(MultiAgentPlanningState)
        
        # Add agent nodes
        workflow.add_node("coordinator", self._coordinator_agent)
        workflow.add_node("gap_analysis", self._gap_analysis_agent)
        workflow.add_node("information_enrichment", self._information_enrichment_hub)
        workflow.add_node("priority_assignment", self._priority_assignment_agent)
        workflow.add_node("question_generation", self._question_generation_agent)
        workflow.add_node("user_interaction", self._user_interaction_handler)
        workflow.add_node("response_processing", self._response_processing_agent)
        workflow.add_node("completion_check", self._completion_check_agent)
        workflow.add_node("final_generation", self._final_generation_agent)
        
        # Define workflow edges
        workflow.set_entry_point("coordinator")
        
        # Coordinator routes to gap analysis
        workflow.add_edge("coordinator", "gap_analysis")
        
        # Gap analysis routes to information enrichment
        workflow.add_edge("gap_analysis", "information_enrichment")
        
        # Information enrichment routes to priority assignment
        workflow.add_edge("information_enrichment", "priority_assignment")
        
        # Priority assignment routes to question generation
        workflow.add_edge("priority_assignment", "question_generation")
        
        # Question generation routes to user interaction
        workflow.add_edge("question_generation", "user_interaction")
        
        # User interaction routes to response processing
        workflow.add_edge("user_interaction", "response_processing")
        
        # Response processing routes to completion check
        workflow.add_edge("response_processing", "completion_check")
        
        # Completion check has conditional routing
        workflow.add_conditional_edges(
            "completion_check",
            self._completion_check_routing,
            {
                "continue": "gap_analysis",
                "complete": "final_generation",
                "error": END
            }
        )
        
        # Final generation routes to end
        workflow.add_edge("final_generation", END)
        
        return workflow.compile()
    
    def initialize_state(self, base_inputs: Dict[str, Any]) -> MultiAgentPlanningState:
        """Initialize the multi-agent planning state"""
        state = MultiAgentPlanningState(
            base_inputs=BaseInput(**base_inputs),
            workflow_status=WorkflowStatus.INITIALIZING,
            current_step=0,
            identified_gaps=[],
            current_gap=None,
            processed_gaps=[],
            enriched_information={},
            current_question=None,
            questions_asked=[],
            user_responses=[],
            planning_context=self._build_initial_context(BaseInput(**base_inputs)),
            completion_criteria={},
            state_diagram=None,
            metadata=None,
            agent_actions=[],
            waiting_for_user=False,
            is_complete=False,
            error_message=None,
            deep_search_report={}
        )
        
        # Validate the initialized state
        if not _validate_state_types(state):
            logger.warning("Initial state validation failed, this should not happen")
        
        return state
    
    def _build_initial_context(self, base_inputs: BaseInput) -> Dict[str, Any]:
        """Build initial planning context"""
        return {
            "industry_type": base_inputs.industry_use_case,
            "process_complexity": "medium",
            "safety_requirements": {},
            "compliance_standards": [],
            "timing_constraints": {},
            "interface_requirements": {},
            "communication_protocols": {},
            "gathered_information": {}
        }
    
    # ===================
    # AGENT IMPLEMENTATIONS
    # ===================
    
    def _coordinator_agent(self, state: MultiAgentPlanningState) -> MultiAgentPlanningState:
        """Coordinator Agent - Main orchestrator"""
        logger.info("Coordinator Agent: Starting workflow orchestration")
        
        action = AgentAction(
            agent_name="coordinator",
            action_type="orchestrate_workflow",
            input_data={"workflow_status": state["workflow_status"].value},
            output_data={"next_step": "gap_analysis"}
        )
        
        state["agent_actions"].append(action)
        state["workflow_status"] = WorkflowStatus.ANALYZING_GAPS
        state["current_step"] += 1
        
        return state
    
    def _gap_analysis_agent(self, state: MultiAgentPlanningState) -> MultiAgentPlanningState:
        """Gap Analysis Agent - Identifies missing information"""
        logger.info("Gap Analysis Agent: Analyzing information gaps")
        
        # If we have unprocessed gaps, work on next one
        if state["identified_gaps"] and not state["current_gap"]:
            next_gap = state["identified_gaps"][0]
            state["current_gap"] = next_gap
            state["workflow_status"] = WorkflowStatus.ENRICHING_INFO
            logger.info(f"Gap Analysis Agent: Processing next gap - {next_gap.value}")
            
            action = AgentAction(
                agent_name="gap_analysis",
                action_type="process_next_gap",
                input_data={"gap": next_gap.value},
                output_data={"status": "enriching_info"}
            )
            state["agent_actions"].append(action)
            return state
        
        # If no gaps identified yet, analyze base inputs
        if not state["identified_gaps"] and not state["processed_gaps"]:
            logger.info("Gap Analysis Agent: Identifying new gaps from base inputs")
            gap_analysis_prompt = self._build_gap_analysis_prompt(state)
            state["deep_search_report"] = self._perform_deep_research(state)
            
            try:
                prompt = f"{self.agent_prompts['gap_analysis']}\n\n{gap_analysis_prompt}"
                response = self.llm.generate_content(prompt)
                
                gaps = self._parse_gap_analysis_response(response.text)
                state["identified_gaps"] = gaps
                logger.info(f"Gap Analysis Agent: Identified {len(gaps)} gaps: {[g.value for g in gaps]}")
                
                if gaps:
                    state["current_gap"] = gaps[0]
                    state["workflow_status"] = WorkflowStatus.ENRICHING_INFO
                else:
                    state["workflow_status"] = WorkflowStatus.CHECKING_COMPLETION
                    
            except Exception as e:
                logger.error(f"Gap Analysis Agent: Error analyzing gaps - {str(e)}")
                state["error_message"] = f"Gap analysis failed: {str(e)}"
                state["workflow_status"] = WorkflowStatus.ERROR
                return state
        
        # If we have a current gap but no identified gaps, something's wrong
        elif state["current_gap"] and not state["identified_gaps"]:
            logger.warning("Gap Analysis Agent: Have current gap but no identified gaps - checking completion")
            state["workflow_status"] = WorkflowStatus.CHECKING_COMPLETION
        
        action = AgentAction(
            agent_name="gap_analysis",
            action_type="analyze_gaps",
            input_data={"base_inputs": state["base_inputs"].__dict__ if state["base_inputs"] else {}},
            output_data={"gaps_found": len(state["identified_gaps"]), "current_gap": state["current_gap"].value if state["current_gap"] else None}
        )
        
        state["agent_actions"].append(action)
        return state
    
    def _information_enrichment_hub(self, state: MultiAgentPlanningState) -> MultiAgentPlanningState:
        """Information Enrichment Hub - Coordinates RAG, Deep Search, and LLM agents"""
        logger.info("Information Enrichment Hub: Gathering information from multiple sources")
        
        if not state["current_gap"]:
            return state

        # Keep enum internally
        gap_enum: InformationGap = state["current_gap"]
        gap_key: str = gap_enum.value 
        
        # Call RAG Agent
        rag_info = self._rag_agent(state, gap_enum)
        
        # Call Deep Search Agent
        #change it to normal web search info 
        deep_search_info = self._deep_search_agent(state, gap_enum)
        
        # Call LLM Knowledge Agent
        llm_info = self._llm_knowledge_agent(state, gap_enum)
        
        # Create enriched information
        enriched = EnrichedInformation(
            gap_type=gap_enum,
            sources=[rag_info, deep_search_info, llm_info],
            highest_priority_answer=rag_info.content,  # RAG has highest priority
            industry_standard_answer=self._get_industry_standard(state, gap_enum),
            question_context=f"Information needed for {gap_key}"
        )
        
        state["enriched_information"][gap_key] = enriched
        state["workflow_status"] = WorkflowStatus.GENERATING_QUESTION
        
        action = AgentAction(
            agent_name="information_enrichment_hub",
            action_type="gather_information",
            input_data={"gap": gap_key},
            output_data={"sources_gathered": len(enriched.sources)}
        )
        
        state["agent_actions"].append(action)
        return state
    
    def _rag_agent(self, state: MultiAgentPlanningState, gap: InformationGap) -> InformationSource:
        """RAG Agent - Retrieves information from knowledge base"""
        logger.info(f"RAG Agent: Retrieving information for {gap}")
        
        # For now, simulate RAG with LLM call
        rag_prompt = f"""
As a RAG system, provide specific information about {gap.value} for PLC programming in the context of:
Industry: {state["base_inputs"].industry_use_case if state["base_inputs"] else "Industrial"}
Process: {state["base_inputs"].process_description if state["base_inputs"] else "Control system"}
Focus on documented standards, best practices, and technical specifications.
"""
        response = self.llm.generate_content(f"{self.agent_prompts['rag']}\n\n{rag_prompt}")
        
        return InformationSource(
            source_type="rag",
            content=response.text,
            priority=3,  # Highest priority
            confidence=0.9,
            reasoning="Retrieved from knowledge base documentation"
        )
    
    def _perform_deep_research(self, state) -> Dict[str, Any]:
        """
        Runs gap analysis + deep search on those gaps.
        Returns a Dict[str, Any] with:
        - "gap_identified": [gap1, gap2, ...]   # first key
        - "<gap_value>": { "info": "...", "references": [...] }  # one per gap
        - "references": [...]  # last key, global deduped list
        """
        try:
            logger.info("PlanningAgent: starting gap+deep research pipeline")
            return perform_deep_research(state)
        except Exception as e:
            logger.exception("PlanningAgent _perform_deep_research failed")
            # Keep the schema stable even on error
            return {
                "gap_identified": [],
                "references": [],
                "error": str(e),
            }
    
    def _deep_search_agent(self, state: MultiAgentPlanningState, gap: InformationGap) -> InformationSource:
        """Deep Search Agent - Performs web searches"""
        logger.info(f"Deep Search Agent: Searching web for {gap.value}")
        
        # For now, simulate with LLM call
        search_prompt = f"""
As a web search system, find current industry information about {gap.value} for PLC programming.
Search for recent standards, best practices, and technical specifications related to:
Industry: {state["base_inputs"].industry_use_case if state["base_inputs"] else "Industrial"}
Process: {state["base_inputs"].process_description if state["base_inputs"] else "Control system"}
Focus on current industry practices and standards.
"""
        response = self.llm.generate_content(f"{self.agent_prompts['deep_search']}\n\n{search_prompt}")
        
        return InformationSource(
            source_type="deep_search",
            content=response.text,
            priority=2,  # Medium priority
            confidence=0.7,
            reasoning="Retrieved from current web search results"
        )
    
    def _llm_knowledge_agent(self, state: MultiAgentPlanningState, gap: InformationGap) -> InformationSource:
        """LLM Knowledge Agent - Uses internal LLM knowledge"""
        logger.info(f"LLM Knowledge Agent: Using internal knowledge for {gap.value}")
        
        knowledge_prompt = f"""
Using your internal knowledge, provide information about {gap.value} for PLC programming.
Context:
Industry: {state["base_inputs"].industry_use_case if state["base_inputs"] else "Industrial"}
Process: {state["base_inputs"].process_description if state["base_inputs"] else "Control system"}
Focus on general best practices and common approaches.
"""
        response = self.llm.generate_content(f"{self.agent_prompts['llm_knowledge']}\n\n{knowledge_prompt}")

        return InformationSource(
            source_type="llm_knowledge",
            content=response.text,
            priority=1,  # Lowest priority
            confidence=0.6,
            reasoning="Based on internal LLM knowledge"
        )
    
    def _priority_assignment_agent(self, state: MultiAgentPlanningState) -> MultiAgentPlanningState:
        """Priority Assignment Agent - Assigns priority scores"""
        logger.info("Priority Assignment Agent: Assigning priority scores")
        
        action = AgentAction(
            agent_name="priority_assignment",
            action_type="assign_priorities",
            input_data={"gap": state["current_gap"].value if state["current_gap"] else None},
            output_data={"priority_assigned": True}
        )
        
        state["agent_actions"].append(action)
        return state
    #Make changes here 
    def _question_generation_agent(self, state: MultiAgentPlanningState) -> MultiAgentPlanningState:
        """Question Generation Agent - Creates questions with 6 options"""
        logger.info("Question Generation Agent: Generating contextual question")
        
        if not state["current_gap"]:
            logger.warning("Question Generation Agent: No current gap to process")
            state["workflow_status"] = WorkflowStatus.CHECKING_COMPLETION
            return state
        
        gap_enum: InformationGap = state["current_gap"]
        gap_key = gap_enum.value

        if gap_key not in state["enriched_information"]:
            logger.warning(f"Question Generation Agent: No enriched information for gap {gap_key}")
            state["workflow_status"] = WorkflowStatus.CHECKING_COMPLETION
            return state
        
        enriched = state["enriched_information"][gap_key]
        
        try:
            # Generate question
            question_prompt = self._build_question_generation_prompt(state, gap_enum, enriched)
            response = self.llm.generate_content(f"{self.agent_prompts['question_generation']}\n\n{question_prompt}")
            question_data = self._parse_question_response(response.text)
            
            # Create 6 options: 4 from sources + industry standard + manual input
            options = []
            option_sources = []
            
            logger.info(f"Question Generation Agent: Creating options for {gap_key}")
            
            # Add options from information sources (sorted by priority)
            sorted_sources = sorted(enriched.sources, key=lambda x: x.priority, reverse=True)
            for i, source in enumerate(sorted_sources[:4]):
                try:
                    option = self._extract_option_from_source(source , state)
                    #make changes here 
                    options.append(option)
                    option_sources.append(source.source_type)
                    logger.info(f"Option {i+1}: {option} (from {source.source_type})")
                except Exception as e:
                    logger.warning(f"Failed to extract option from {source.source_type}: {e}")
                    options.append(f"Option {i+1}")
                    option_sources.append(source.source_type)
            
            # Ensure we have at least 4 options
            while len(options) < 4:
                options.append(f"Standard approach {len(options) + 1}")
                option_sources.append("default")
            
            # Add industry standard option
            industry_standard = self._get_industry_standard(state, gap_enum)
            options.append(industry_standard)
            option_sources.append("industry_standard")
            
            # Add manual input option
            options.append("Manual Input")
            option_sources.append("manual_input")
            
            question = DynamicQuestion(
                question_text=question_data["question_text"],
                context_reasoning=question_data["context_reasoning"],
                gap_type=gap_enum,
                options=options,
                option_sources=option_sources,
                highest_priority_option=options[0],  # First option is highest priority
                industry_standard_option=options[4]  # Fifth option is industry standard
            )
            
            state["current_question"] = to_jsonable(question)
            state["questions_asked"].append(question)
            state["workflow_status"] = WorkflowStatus.WAITING_FOR_INPUT
            state["waiting_for_user"] = True
            
            logger.info(f"Question Generation Agent: Generated question with {len(options)} options")
            
        except Exception as e:
            logger.error(f"Question Generation Agent: Error generating question - {str(e)}")
            state["error_message"] = f"Question generation failed: {str(e)}"
            state["workflow_status"] = WorkflowStatus.ERROR
            return state
        
        action = AgentAction(
            agent_name="question_generation",
            action_type="generate_question",
            input_data={"gap": gap_key},
            output_data={"question_generated": True, "options_count": len(options)}
        )
        
        state["agent_actions"].append(action)
        return state
    
    def _user_interaction_handler(self, state: MultiAgentPlanningState) -> MultiAgentPlanningState:
        """User Interaction Handler - Manages user input waiting"""
        logger.info("User Interaction Handler: Waiting for user response")
        
        # Handle current_question safely (could be dict or DynamicQuestion)
        question_text = None
        current_question = state.get("current_question")
        if current_question:
            if isinstance(current_question, dict):
                question_text = current_question.get("question_text")
            else:
                question_text = getattr(current_question, "question_text", None)
        
        action = AgentAction(
            agent_name="user_interaction",
            action_type="wait_for_user",
            input_data={"question": question_text},
            output_data={"waiting": True}
        )
        
        state["agent_actions"].append(action)
        return state
    
    def _response_processing_agent(self, state: MultiAgentPlanningState) -> MultiAgentPlanningState:
        """Response Processing Agent - Handles user responses"""
        logger.info("Response Processing Agent: Processing user response")
        
        if not state["user_responses"]:
            return state
        
        latest_response = state["user_responses"][-1]
        
        # Process response based on type
        if latest_response.response_type == "industry_standard":
            # Use the highest priority answer
            answer = state["current_question"].highest_priority_option
        elif latest_response.response_type == "manual_input":
            # Use the manual input
            answer = latest_response.manual_input
        else:
            # Use the selected option
            answer = latest_response.selected_option
        
        # Update context with the answer
        cg = state.get("current_gap")
        
        if cg is None:
            logger.warning("Response Processing Agent: current_gap is None, cannot process response")
            state["workflow_status"] = WorkflowStatus.ERROR
            state["error_message"] = "Cannot process response: current_gap is None"
            return state

        if isinstance(cg, InformationGap):
            gap_key = cg.value          # enum -> its value
        elif isinstance(cg, str):
            gap_key = cg                # already a string
        else:
            raise TypeError(f"current_gap must be InformationGap or str, got {type(cg)}")
        
        state["planning_context"]["gathered_information"][gap_key] = answer
                
        # Mark current gap as processed
        state["processed_gaps"].append(state["current_gap"])
        if state["current_gap"] in state["identified_gaps"]:
            state["identified_gaps"].remove(state["current_gap"])
        state["current_gap"] = None
        state["current_question"] = None
        state["waiting_for_user"] = False
        
        state["workflow_status"] = WorkflowStatus.UPDATING_CONTEXT
        
        action = AgentAction(
            agent_name="response_processing",
            action_type="process_response",
            input_data={"response": latest_response.selected_option},
            output_data={"context_updated": True}
        )
        
        state["agent_actions"].append(action)
        return state
    
    def _completion_check_agent(self, state: MultiAgentPlanningState) -> MultiAgentPlanningState:
        """Completion Check Agent - Determines if more information is needed"""
        logger.info("Completion Check Agent: Checking if planning is complete")
        
        # Check if there are more gaps to process
        if state["identified_gaps"]:
            state["workflow_status"] = WorkflowStatus.ANALYZING_GAPS
            return state
        
        #Check if we have minimum required information
        required_gaps = [
            InformationGap.SAFETY_CRITICAL,
            InformationGap.LOGIC_UNCLEAR,
            InformationGap.TIMING_MISSING
        ]
        
        processed_required = [gap for gap in state["processed_gaps"] if gap in required_gaps]
        
        if len(processed_required) >= 2:  # At least 2 critical gaps addressed
            state["workflow_status"] = WorkflowStatus.GENERATING_FINAL
        else:
            # Need more information - identify additional gaps
            additional_gaps = [gap for gap in required_gaps if gap not in state["processed_gaps"]]
            if additional_gaps:
                # Avoid duplicating gaps already identified
                to_add = [g for g in additional_gaps if g not in state["identified_gaps"]]
                state["identified_gaps"].extend(to_add[:2])  # Add up to 2 more gaps
                state["workflow_status"] = WorkflowStatus.ANALYZING_GAPS
        
        action = AgentAction(
            agent_name="completion_check",
            action_type="check_completion",
            input_data={"processed_gaps": len(state["processed_gaps"])},
            output_data={"is_complete": state["is_complete"]}
        )
        
        state["agent_actions"].append(action)
        return state
    
    def _final_generation_agent(self, state: MultiAgentPlanningState) -> MultiAgentPlanningState:
        """Final Generation Agent - Creates state diagram and metadata"""
        logger.info("Final Generation Agent: Generating final outputs")
        
        # Generate state diagram
        diagram_prompt = self._build_final_diagram_prompt(state)
        response = self.llm.generate_content(f"{self.agent_prompts['final_generation']}\n\n{diagram_prompt}")
        state["state_diagram"] = response.text
        
        # Generate metadata
        metadata = self._generate_final_metadata(state)
        state["metadata"] = metadata
        
        state["workflow_status"] = WorkflowStatus.COMPLETE
        state["is_complete"] = True   
        
        action = AgentAction(
            agent_name="final_generation",
            action_type="generate_final_outputs",
            input_data={"gaps_processed": len(state["processed_gaps"])},
            output_data={"outputs_generated": True}
        )
        
        state["agent_actions"].append(action)
        return state
    
    # ===================
    # ROUTING FUNCTIONS
    # ===================
    
    def _completion_check_routing(self, state: MultiAgentPlanningState) -> str:
        """Route based on completion check results"""
        if state["error_message"]:
            return "error"
        elif state["is_complete"]:
            return "complete"
        else:
            return "continue"
    
    # ===================
    # HELPER FUNCTIONS
    # ===================
    
    def _build_gap_analysis_prompt(self, state: MultiAgentPlanningState) -> str:
        """Build prompt for gap analysis"""
        base_inputs = state["base_inputs"]
        
        return f"""
Analyze the following PLC project information and identify missing information gaps:

Industry: {base_inputs.industry_use_case if base_inputs else "Not specified"}
Process: {base_inputs.process_description if base_inputs else "Not specified"}
PLC: {base_inputs.plc_manufacturer if base_inputs else "Not specified"} {base_inputs.plc_model if base_inputs else "Not specified"}

Current context: {json.dumps(state["planning_context"], indent=2)}

Identify the top 5 most critical information gaps from these categories:
- safety_critical
- compliance_required
- logic_unclear
- timing_missing
- interface_undefined
- standards_unspecified
- communication_protocol_unspecified

Return as JSON array: ["gap1", "gap2", "gap3","gap4","gap5"]
"""
    
    def _parse_gap_analysis_response(self, response: str) -> List[InformationGap]:
        """Parse gap analysis response"""
        try:
            gap_strings = json.loads(response)
            return [InformationGap(gap) for gap in gap_strings if gap in [g.value for g in InformationGap]]
        except:
            # Fallback to default critical gaps
            return [InformationGap.SAFETY_CRITICAL, InformationGap.LOGIC_UNCLEAR, InformationGap.TIMING_MISSING]
    
    def _get_industry_standard(self, state: MultiAgentPlanningState, gap: InformationGap) -> str:
        """Get concise industry standard answer for a gap"""
        industry_standards = {
            InformationGap.SAFETY_CRITICAL: "IEC 61508 SIL 2 standard",
            InformationGap.COMPLIANCE_REQUIRED: "Industry regulatory compliance",
            InformationGap.LOGIC_UNCLEAR: "Structured state machine logic",
            InformationGap.TIMING_MISSING: "Standard timing delays",
            InformationGap.INTERFACE_UNDEFINED: "Standard HMI interface",
            InformationGap.STANDARDS_UNSPECIFIED: "IEC 61131-3 programming",
            InformationGap.COMMUNICATION_PROTOCOL_UNSPECIFIED: "Ethernet/IP protocol"
        }
        
        return industry_standards.get(gap, "Industry best practices")
    
    def _build_question_generation_prompt(self, state: MultiAgentPlanningState, gap: InformationGap, enriched: EnrichedInformation) -> str:
        """Build prompt for question generation"""
        return f"""
Generate a contextual question for the information gap: {gap.value}

Context: {enriched.question_context}

Available information from sources:
{json.dumps([{"source": s.source_type, "content": s.content[:200]} for s in enriched.sources], indent=2)}

Return JSON with:
{{
  "question_text": "Specific question about this gap",
  "context_reasoning": "Why this question is important for PLC programming"
}}
"""
    
    def _parse_question_response(self, response: str) -> Dict[str, str]:
        """Parse question generation response"""
        try:
            return json.loads(response)
        except:
            return {
                "question_text": "What specific requirements do you have for this aspect?",
                "context_reasoning": "This information is needed for proper PLC programming"
            }
    #change it as now deep research is called once at the start 
    def _extract_option_from_source(self, source: InformationSource ,state:MultiAgentPlanningState) -> str:
        """Extract a concise answer option from information source"""
        # Safely get deep_search_report
        deep_search_report = state.get('deep_search_report', {})
        
        extraction_prompt = f"""
Extract a concise, actionable answer option from this information:

Source: {source.source_type}
Content: {source.content}
Deep_research_report: {deep_search_report}

Return only a brief answer option (2-8 words) that can be selected as a response.
Focus on the specific action, standard, or approach mentioned.

Examples:
- "SIL 2 safety functions"
- "21 CFR Part 11 compliance"
- "Modbus TCP communication"
- "2-second delay timers"

Return only the option text, no explanations.
"""
        try:
            response = self.llm.generate_content("Extract concise answer options from technical content.\n\n" + extraction_prompt)
            option = response.text.strip().strip('"').strip("'")
            if len(option) > 50:
                option = option[:47] + "..."
            return option
        except Exception as e:
            logger.error(f"Error extracting option: {e}")
            # Fallback to first few words
            words = source.content.split()[:4]
            return " ".join(words) + "..."
    
    def _build_final_diagram_prompt(self, state: MultiAgentPlanningState) -> str:
        """Build prompt for final diagram generation"""
        return f"""
Generate a comprehensive Mermaid state diagram for this PLC system:

Base Information:
{json.dumps(state["base_inputs"].__dict__ if state["base_inputs"] else {}, indent=2)}

Gathered Information:
{json.dumps(state["planning_context"]["gathered_information"], indent=2)}

Generate a detailed Mermaid state diagram that includes:
- All process states
- Safety interlocks
- Input/output relationships
- Error handling
- Timing sequences

Note: Return only the state diagram, no explanations.
"""

#     def _generate_final_metadata(self, state) -> Dict[str, Any]:
#         """LLM generates metadata JSON: project_summary + extra info from user_responses not in state diagram"""

#         project_summary = {
#             "industry": state["base_inputs"].industry_use_case if state.get("base_inputs") else None,
#             "process": state["base_inputs"].process_description if state.get("base_inputs") else None,
#             "plc_platform": f"{state['base_inputs'].plc_manufacturer} {state['base_inputs'].plc_model}"
#                             if state.get("base_inputs") else None
#         }

#         user_responses = state.get("user_responses", {})

#         prompt = f"""
# From the USER_RESPONSES JSON, extract additional information that:
# - Is NOT used for state diagram generation (states, transitions, guards, timers, debounce_ms, entry_actions, exit_actions, safe_outputs, io_tags).
# - IS important for code generation or formal verification.

# Return STRICT JSON only, with this structure:

# {{
#   "project_summary": {json.dumps(project_summary, ensure_ascii=False)},
#   "metadata": {{
#       // key-value pairs extracted from user_responses
#   }}
# }}

# USER_RESPONSES:
# {json.dumps(user_responses, ensure_ascii=False)}
# """
#         resp = self.llm.generate_content(prompt)
#         try:
#             return json.loads(resp.text)
#         except Exception:
#             # Safe fallback if model returns non-JSON
#             return {
#                 "project_summary": project_summary,
#                 "metadata": {}
#             }

    def _generate_final_metadata(self, state: MultiAgentPlanningState) -> Dict[str, Any]:
        """Generate final metadata"""
        return {
            "project_summary": {
                "industry": state["base_inputs"].industry_use_case if state["base_inputs"] else None,
                "process": state["base_inputs"].process_description if state["base_inputs"] else None,
                "plc_platform": f"{state['base_inputs'].plc_manufacturer} {state['base_inputs'].plc_model}" if state["base_inputs"] else None
            },
            "planning_results": {
                "gaps_identified": len(state["processed_gaps"]),
                "questions_asked": len(state["questions_asked"]),
                "responses_collected": len(state["user_responses"]),
                "agent_actions": len(state["agent_actions"])
            },
            "gathered_information": state["planning_context"]["gathered_information"],
            "agent_workflow": [
                {"agent": action.agent_name, "action": action.action_type, "timestamp": action.timestamp}
                for action in state["agent_actions"]
            ],
            "multi_agent_stats": {
                "total_agents_used": len(set(action.agent_name for action in state["agent_actions"])),
                "information_sources": len(state["enriched_information"]),
                "priority_assignments": sum(1 for info in state["enriched_information"].values() for source in info.sources)
            }
        }

# def _generate_final_metadata(self, state:MultiAgentPlanningState) -> Dict[str, Any]:
#     """LLM generates metadata JSON: project_summary + extra info from user_responses not in state diagram"""

#     project_summary = {
#         "industry": state["base_inputs"].industry_use_case if state.get("base_inputs") else None,
#         "process": state["base_inputs"].process_description if state.get("base_inputs") else None,
#         "plc_platform": f"{state['base_inputs'].plc_manufacturer} {state['base_inputs'].plc_model}"
#                         if state.get("base_inputs") else None
#     }

#     # ✅ Always a list; convert dataclasses to dicts for JSON
#     raw_responses = state.get("user_responses", [])
#     user_responses = []
#     for r in raw_responses:
#         if is_dataclass(r):
#             user_responses.append(asdict(r))
#         elif isinstance(r, dict):
#             user_responses.append(r)
#         else:
#             # fallback (shouldn't happen, but safe)
#             user_responses.append(str(r))

#     prompt = f"""
# From the USER_RESPONSES JSON, extract additional information that:
# - Is NOT used for state diagram generation (states, transitions, guards, timers, debounce_ms, entry_actions, exit_actions, safe_outputs, io_tags).
# - IS important for code generation or formal verification.

# Return STRICT JSON only, with this structure:

# {{
#   "project_summary": {json.dumps(project_summary, ensure_ascii=False)},
#   "metadata": {{}}
# }}

# USER_RESPONSES:
# {json.dumps(user_responses, ensure_ascii=False)}
# """
#     resp = self.llm.generate_content(prompt)
#     try:
#         return json.loads(resp.text)
#     except Exception:
#         return {
#             "project_summary": project_summary,
#             "metadata": {}
#         }
    
    from typing import Any, Dict, List, Optional, Union
    from dataclasses import asdict
    from enum import Enum

    

    # ===================
    # PUBLIC INTERFACE
    # ===================
    
    # def provide_user_response(self, state: MultiAgentPlanningState, selected_option: str, option_index: int, manual_input: str = None) -> MultiAgentPlanningState:
    #     """Provide user response and auto-continue workflow"""
    #     if not state["waiting_for_user"] or not state["current_question"]:
    #         return state
    #     d = state["current_question"]
    #     dq = DynamicQuestion(**{**d, "gap_type": d["gap_type"] if isinstance(d["gap_type"], InformationGap) else InformationGap(d["gap_type"])})

    #     # Determine response type
    #     if option_index == 4:  # Industry standard
    #         response_type = "industry_standard"
    #     elif option_index == 5:  # Manual input
    #         response_type = "manual_input"
    #     else:
    #         response_type = "priority_option"
        
    #     response = UserResponse(
    #         question_text=dq,
    #         selected_option=selected_option,
    #         option_index=option_index,
    #         response_type=response_type,
    #         manual_input=manual_input
    #     )
        
    #     state["user_responses"].append(response)
    #     state["workflow_status"] = WorkflowStatus.PROCESSING_RESPONSE
        
    #     # Auto-continue the workflow until next user input needed or completion
    #     state = self._auto_continue_workflow(state)
        
    #     return state
    def provide_user_response(
    self,
    state: MultiAgentPlanningState,
    selected_option: str,
    option_index: int,
    manual_input: Optional[str] = None
) -> MultiAgentPlanningState:
        """Provide user response and auto-continue workflow with sanity checks."""

        # 0) basic guards
        if not state.get("waiting_for_user"):
            logger.warning("provide_user_response: Not waiting for user input")
            return state
        if not state.get("current_question"):
            logger.warning("provide_user_response: No current question available")
            return state
        if not state.get("current_gap"):
            logger.warning("provide_user_response: No current gap available")
            return state

        # 1) Normalize the entire state to proper types
        logger.info("Normalizing state before processing user response")
        state = _normalize_state(state)
        
        # 2) Validate state types
        if not _validate_state_types(state):
            logger.warning("State validation failed, attempting to fix...")
            state = _normalize_state(state)  # Try again
            if not _validate_state_types(state):
                raise ValueError("Failed to normalize state to proper types")

        # 3) Extract current question (now guaranteed to be DynamicQuestion)
        dq = state["current_question"]

        # 4) list shape checks
        if not isinstance(dq.options, list) or len(dq.options) == 0:
            raise ValueError("current_question.options must be a non-empty list")

        if not isinstance(option_index, int):
            try:
                option_index = int(option_index)
            except Exception:
                raise ValueError("option_index must be an int")

        if option_index < 0 or option_index >= len(dq.options):
            raise ValueError(f"option_index {option_index} out of range 0..{len(dq.options)-1}")

        # 5) classify response robustly (avoid magic indices if possible)
        # Prefer value-based detection; fall back to index rules.
        chosen_value = dq.options[option_index]
        if chosen_value == dq.industry_standard_option or option_index == len(dq.options) - 2:
            response_type = "industry_standard"
        elif chosen_value.lower() in {"manual", "manual input", "__manual__"} or option_index == len(dq.options) - 1:
            if not manual_input or not manual_input.strip():
                raise ValueError("manual_input is required when selecting the manual option")
            response_type = "manual_input"
        else:
            response_type = "priority_option"

        # 6) user_responses is already properly typed from normalization
        existing_responses = state.get("user_responses", [])

        # 7) append new response
        state["user_responses"].append(
            UserResponse(
                question_text=dq.question_text,
                selected_option=selected_option,
                option_index=option_index,
                response_type=response_type,
                manual_input=manual_input,
            )
        )

        # 8) update flags
        state["workflow_status"] = WorkflowStatus.PROCESSING_RESPONSE
        state["waiting_for_user"] = False

        # 9) continue the workflow
        state = self._auto_continue_workflow(state)

        return state
    

    def _auto_continue_workflow(self, state: MultiAgentPlanningState) -> MultiAgentPlanningState:
        """Automatically continue workflow until user input needed or completion"""
        max_auto_steps = 10  # Prevent infinite loops
        step_count = 0
        
        # Normalize state before starting auto-continue
        logger.info("Normalizing state before auto-continue workflow")
        state = _normalize_state(state)
        
        logger.info(f"Starting auto-continue workflow from status: {state['workflow_status'].value}")
        
        while (step_count < max_auto_steps and 
               not state["is_complete"] and
               state["workflow_status"] not in [WorkflowStatus.ERROR, WorkflowStatus.WAITING_FOR_INPUT, WorkflowStatus.COMPLETE]):
            
            logger.info(f"Auto-continue step {step_count + 1}: {state['workflow_status'].value}")
            
            # Run next step
            prev_status = state["workflow_status"]
            state = self.run_single_step(state)
            step_count += 1
            
            # Log state change
            if state["workflow_status"] != prev_status:
                logger.info(f"Status changed from {prev_status.value} to {state['workflow_status'].value}")
            
            # If we're waiting for user input, break
            if state["workflow_status"] == WorkflowStatus.WAITING_FOR_INPUT:
                logger.info("Breaking auto-continue: waiting for user input")
                break
                
            # If we're complete, break
            if state["workflow_status"] == WorkflowStatus.COMPLETE:
                logger.info("Breaking auto-continue: workflow complete")
                break
            
            # If we're in error state, break
            if state["workflow_status"] == WorkflowStatus.ERROR:
                logger.error(f"Breaking auto-continue: error - {state.get('error_message', 'Unknown error')}")
                break
        
        logger.info(f"Auto-continue finished after {step_count} steps. Final status: {state['workflow_status'].value}")
        return state

    def dry_run_state_handling(self, test_state: Dict[str, Any]) -> Dict[str, Any]:
        """Dry run to test state normalization and validation"""
        logger.info("Starting dry run of state handling")
        
        try:
            # Test normalization
            logger.info("Testing state normalization...")
            normalized_state = _normalize_state(test_state.copy())
            logger.info("State normalization completed successfully")
            
            # Test validation
            logger.info("Testing state validation...")
            is_valid = _validate_state_types(normalized_state)
            logger.info(f"State validation result: {is_valid}")
            
            # Test provide_user_response with normalized state
            if normalized_state.get("waiting_for_user") and normalized_state.get("current_question"):
                logger.info("Testing provide_user_response with normalized state...")
                try:
                    # Create a test response
                    test_response = self.provide_user_response(
                        state=normalized_state,
                        selected_option="Test option",
                        option_index=0,
                        manual_input=None
                    )
                    logger.info("provide_user_response test completed successfully")
                    return {
                        "status": "success",
                        "normalization": "passed",
                        "validation": is_valid,
                        "user_response_test": "passed",
                        "final_state_types": {
                            "workflow_status": type(test_response.get("workflow_status")).__name__,
                            "current_question": type(test_response.get("current_question")).__name__,
                            "user_responses": [type(r).__name__ for r in test_response.get("user_responses", [])],
                            "agent_actions": [type(a).__name__ for a in test_response.get("agent_actions", [])]
                        }
                    }
                except Exception as e:
                    logger.error(f"provide_user_response test failed: {e}")
                    return {
                        "status": "partial_success",
                        "normalization": "passed",
                        "validation": is_valid,
                        "user_response_test": f"failed: {e}",
                        "error": str(e)
                    }
            else:
                logger.info("State not ready for user response test (not waiting for user or no current question)")
                return {
                    "status": "success",
                    "normalization": "passed",
                    "validation": is_valid,
                    "user_response_test": "skipped (not waiting for user)"
                }
                
        except Exception as e:
            logger.error(f"Dry run failed: {e}")
            return {
                "status": "failed",
                "error": str(e),
                "normalization": "failed",
                "validation": "not_tested"
            }
    
    async def run_workflow(self, base_inputs: Dict[str, Any]) -> Dict[str, Any]:
        """Run the complete multi-agent workflow"""
        initial_state = self.initialize_state(base_inputs)
        
        try:
            result = await self.workflow.ainvoke(initial_state)
            
            return {
                "status": "success",
                "workflow_status": result["workflow_status"].value,
                "state_diagram": result["state_diagram"],
                "metadata": result["metadata"],
                "agent_actions": len(result["agent_actions"]),
                "questions_asked": len(result["questions_asked"]),
                "is_complete": result["is_complete"]
            }
        except Exception as e:
            return {
                "status": "error",
                "error": str(e),
                "workflow_status": "error"
            }
    
    def run_single_step(self, state: MultiAgentPlanningState) -> MultiAgentPlanningState:
        """Run a single step of the workflow"""
        try:
            # Normalize state before running step
            logger.info("Normalizing state before running single step")
            state = _normalize_state(state)
            
            logger.info(f"Running single step: {state['workflow_status'].value}")
            
            # Determine next node based on current status
            if state["workflow_status"] == WorkflowStatus.INITIALIZING:
                return self._coordinator_agent(state)
            elif state["workflow_status"] == WorkflowStatus.ANALYZING_GAPS:
                return self._gap_analysis_agent(state)
            elif state["workflow_status"] == WorkflowStatus.ENRICHING_INFO:
                return self._information_enrichment_hub(state)
            elif state["workflow_status"] == WorkflowStatus.GENERATING_QUESTION:
                return self._question_generation_agent(state)
            elif state["workflow_status"] == WorkflowStatus.WAITING_FOR_INPUT:
                return self._user_interaction_handler(state)
            elif state["workflow_status"] == WorkflowStatus.PROCESSING_RESPONSE:
                return self._response_processing_agent(state)
            elif state["workflow_status"] == WorkflowStatus.UPDATING_CONTEXT:
                return self._completion_check_agent(state)
            elif state["workflow_status"] == WorkflowStatus.CHECKING_COMPLETION:
                return self._completion_check_agent(state)
            elif state["workflow_status"] == WorkflowStatus.GENERATING_FINAL:
                return self._final_generation_agent(state)
            elif state["workflow_status"] == WorkflowStatus.COMPLETE:
                logger.info("Workflow is already complete")
                return state
            elif state["workflow_status"] == WorkflowStatus.ERROR:
                logger.error(f"Workflow is in error state: {state.get('error_message', 'Unknown error')}")
                return state
            else:
                logger.warning(f"Unknown workflow status: {state['workflow_status'].value}")
                return state
                
        except Exception as e:
            logger.error(f"Error in workflow step: {str(e)}")
            state["error_message"] = str(e)
            state["workflow_status"] = WorkflowStatus.ERROR
            return state

# Example usage
async def main():
    """Example usage of the Multi-Agent PLC Planning System"""
    
    # Initialize the multi-agent system
    planner = MultiAgentPLCPlanner(
        openai_api_key="your-openai-api-key",
        google_api_key="your_google-api-key",
        tavily_api_key="your-tavily-api-key" # Optional
        
    )
    
    # Example inputs
    base_inputs = {
        "industry_use_case": "Pharmaceutical Manufacturing - Tablet Press Control",
        "process_description": "Automated tablet press with weight monitoring, reject handling, and batch tracking",
        "inputs": ["start_button", "stop_button", "weight_sensor", "pressure_sensor", "position_feedback"],
        "outputs": ["press_motor", "feeder_motor", "reject_valve", "batch_counter", "alarm_light"],
        "process_documentation": ["tablet_press_pfd.pdf", "fda_validation_requirements.pdf"],
        "plc_manufacturer": "Allen Bradley",
        "plc_model": "CompactLogix L32E",
        "programming_language": "Ladder Logic"
    }
    
    # Run the workflow
    result = await planner.run_workflow(base_inputs)
    
    print("Multi-Agent Planning Results:")
    print(f"Status: {result['status']}")
    print(f"Agent Actions: {result['agent_actions']}")
    print(f"Questions Asked: {result['questions_asked']}")
    print(f"Complete: {result['is_complete']}")

if __name__ == "__main__":
    asyncio.run(main())

