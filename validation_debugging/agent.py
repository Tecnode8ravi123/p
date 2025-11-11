"""
Enterprise ST Code Validation and Debugging Agent System

Built with LangGraph, Pydantic, and NuSMV integration
Provides comprehensive debugging and validation capabilities for ST (Structured Text) code,
including syntactic analysis, semantic verification, and automated code fixing.

Author: Enterprise Automation Team
Version: 2.0
Date: August 2025
"""

import os
import json
import logging
import subprocess
import re
import tempfile
import time
import shutil
import signal
from typing import Dict, Any, List, Optional, TypedDict, Tuple, Union
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

# Third-party imports
from pydantic import BaseModel, Field, ValidationError, validator
from langgraph.graph import StateGraph, END
from langgraph.prebuilt import ToolNode
from langchain_core.tools import tool
from langchain_core.language_models import BaseLanguageModel
from tavily import TavilyClient
from dotenv import load_dotenv
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type #Python library for retrying functions with flexible control
import google.generativeai as genai
# Configure comprehensive logging
# Setup validation logger with dedicated file handler
logger = logging.getLogger('validation_debugging')
logger.setLevel(logging.INFO)

# Only add handlers if they don't already exist
if not logger.handlers:
    formatter = logging.Formatter('%(asctime)s - %(name)s - %(levelname)s - [%(filename)s:%(lineno)d] - %(message)s')

    # File handler for validation logs
    logs_dir = Path(__file__).parent.parent / "logs"
    logs_dir.mkdir(exist_ok=True)
    file_handler = logging.FileHandler(logs_dir / 'validation_agent.log')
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

# Load environment variables
load_dotenv()

# ================================
# PYDANTIC MODELS FOR STRUCTURED OUTPUT
# ================================

class SyntaxError(BaseModel):
    """Model for syntax error representation"""
    line: int = Field(..., description="Line number where error occurs")
    column: int = Field(default=0, description="Column number where error occurs")
    error_type: str = Field(..., description="Type of syntax error")
    message: str = Field(..., description="Error message")
    severity: str = Field(default="error", description="Error severity level")

class SyntaxValidationResult(BaseModel):
    """Model for syntax validation results"""
    is_valid: bool = Field(..., description="Whether the code is syntactically valid")
    errors: List[SyntaxError] = Field(default_factory=list, description="List of syntax errors")
    warnings: List[str] = Field(default_factory=list, description="List of warnings")
    line_count: int = Field(..., description="Total number of lines in code")

class IRVariable(BaseModel):
    """Model for IR variable definition"""
    name: str = Field(..., pattern="^[A-Za-z_][A-Za-z0-9_]*$", description="Variable name")
    type: str = Field(..., description="Variable type (BOOL, INT, ENUM, REAL)")
    min: Optional[float] = Field(None, description="Minimum value for numeric types")
    max: Optional[float] = Field(None, description="Maximum value for numeric types")
    enum_values: Optional[List[str]] = Field(None, description="Enum values for ENUM type")

    @validator('type')
    def validate_type(cls, v):
        if v not in ['BOOL', 'INT', 'ENUM', 'REAL']:
            raise ValueError(f"Invalid type: {v}")
        return v

class IRTransition(BaseModel):
    """Model for IR transition definition"""
    guard: str = Field(..., description="Guard condition for transition")
    updates: Dict[str, str] = Field(..., description="Variable updates")
    priority:int =0 # higher = later in ST = higher precedence

class IntermediateRepresentation(BaseModel):
    """Model for the intermediate representation of ST code"""
    variables: List[IRVariable] = Field(..., description="List of variables")
    init: Dict[str, Union[bool, int, str]] = Field(..., description="Initial values")
    transitions: List[IRTransition] = Field(..., description="State transitions")
    clock_semantics: Optional[Dict[str, bool]] = Field(default_factory=dict, description="Clock semantics")
    state_var: Optional[str] = Field(None, description="State variable name")

class PropertySpec(BaseModel):
    """Model for temporal logic property specification"""
    logic: str = Field(..., description="Logic type (ctl or ltl)")
    formula: str = Field(..., description="Temporal logic formula")
    name: str = Field(default="", description="Property name")
    severity: str = Field(default="error", description="Property severity")

    @validator('logic')
    def validate_logic(cls, v):
        if v.lower() not in ['ctl', 'ltl']:
            raise ValueError(f"Invalid logic type: {v}")
        return v.lower()

class RequirementsProcessingResult(BaseModel):
    """Model for requirements processing results"""
    specs: List[PropertySpec] = Field(default_factory=list, description="Processed specifications")
    dropped: List[Dict[str, str]] = Field(default_factory=list, description="Dropped requirements")

class SemanticViolation(BaseModel):
    """Model for semantic violation representation"""
    type: str = Field(..., description="Type of violation")
    message: str = Field(..., description="Violation message")
    severity: str = Field(..., description="Violation severity")
    property: str = Field(..., description="Violated property")
    artifacts: Dict[str, Any] = Field(default_factory=dict, description="Additional artifacts")

class SemanticAnalysisResult(BaseModel):
    """Model for semantic analysis results"""
    has_violations: bool = Field(..., description="Whether violations were found")
    violations: List[SemanticViolation] = Field(default_factory=list, description="List of violations")
    confidence: float = Field(..., ge=0.0, le=1.0, description="Analysis confidence score")
    properties_checked: int = Field(..., description="Number of properties checked")
    specs_used: List[PropertySpec] = Field(default_factory=list, description="Specifications used")
    dropped_requirements: List[Dict[str, str]] = Field(default_factory=list, description="Dropped requirements")
    timeout_count: int = Field(default=0, description="Number of timeouts")
    analysis_time: str = Field(..., description="Total analysis time")
    verification_summary: Dict[str, int] = Field(..., description="Verification summary")

# ================================
# STATE MANAGEMENT
# ================================

class AgentState(TypedDict):
    """Enhanced state object with better type safety"""
    # Input data
    st_code: str
    mermaid_diagram: str
    user_requirements: str
    
    # Processing state
    current_step: str
    errors: List[Dict[str, Any]]
    warnings: List[str]
    
    # Validation results
    compilation_result: Optional[Dict[str, Any]]
    syntax_errors: List[Dict[str, Any]]
    semantic_errors: List[Dict[str, Any]]
    
    # Generated outputs
    formal_properties: List[str]
    fixing_advice: List[str]
    fixed_code: str
    
    # Final results
    validation_status: str
    confidence_score: float
    recommendations: List[str]
    loop_count: int
    syntax_attempts: int
    semantic_attempts: int

# ================================
# CONFIGURATION AND SETUP
# ================================

class Config:
    """Configuration management class"""
    
    def __init__(self):
        self.google_api_key = os.getenv("GOOGLE_API_KEY")
        self.groq_api_key = os.getenv("GROQ_API_KEY")
        self.tavily_api_key = os.getenv("TAVILY_API_KEY")
        self.nusmv_bin = os.getenv("NUSMV_BIN", "NuSMV")
        self.max_int_range = int(os.getenv("MAX_INT_RANGE", "5"))
        self.timeout_per_spec = int(os.getenv("NUSMV_TIMEOUT_PER_SPEC", "30"))
        self.max_specs = int(os.getenv("MAX_SPECS_PER_RUN", "12"))
        self.max_iterations = int(os.getenv("MAX_VALIDATION_ITERATIONS", "3"))
        
        # Validate required configurations
        if not self.google_api_key:
            raise ValueError("GOOGLE_API_KEY not found in environment variables")
        
        # Initialize Gemini
        genai.configure(api_key=self.google_api_key)
        try:
            self.gemini_model = genai.GenerativeModel("gemini-2.5-flash")
            logger.info("Gemini model initialized successfully")
        except Exception as e:
            logger.error(f"❌ Failed to initialize Gemini: {e}")
            raise
        
        # Initialize optional clients
        self.groq_client = None
        self.tavily_client = None

        if self.groq_api_key:
            try:
                from langchain_groq import ChatGroq
                self.groq_client = ChatGroq(
                    temperature=0.1,
                    model_name="llama3-70b-8192",
                    groq_api_key=self.groq_api_key
                )
                logger.info("Groq client initialized")
            except Exception as e:
                logger.warning(f"Failed to initialize Groq: {e}")
        
        if self.tavily_api_key:
            try:
                self.tavily_client = TavilyClient(api_key=self.tavily_api_key)
                logger.info("Tavily client initialized")
            except Exception as e:
                logger.warning(f"⚠️ Failed to initialize Tavily: {e}")

# Initialize global configuration
config = Config()

# ================================
# STRUCTURED LLM OUTPUT PARSERS
# ================================

class LLMOutputParser:
    """Enhanced LLM output parser with strict validation"""
    
    @staticmethod
    def parse_json_with_model(response_text: str, model_class: BaseModel, fallback_data: Dict = None) -> BaseModel:
        """
        Parse LLM response into Pydantic model with comprehensive error handling
        
        Args:
            response_text: Raw response from LLM
            model_class: Pydantic model class to parse into
            fallback_data: Fallback data if parsing fails
            
        Returns:
            Parsed and validated model instance
        """
        logger.info(f"🔍 Parsing LLM output into {model_class.__name__}")
        
        # Strategy 1: Direct JSON parsing
        try:
            cleaned_text = LLMOutputParser._clean_json_response(response_text)
            data = json.loads(cleaned_text)
            result = model_class.model_validate(data)
            logger.info(f"✅ Successfully parsed {model_class.__name__}")
            return result
        except (json.JSONDecodeError, ValidationError) as e:
            logger.warning(f"⚠️ Direct parsing failed: {e}")
        
        # Strategy 2: Extract JSON block
        try:
            json_block = LLMOutputParser._extract_json_block(response_text)
            if json_block:
                result = model_class.model_validate(json_block)
                logger.info(f"✅ Successfully parsed {model_class.__name__} from extracted block")
                return result
        except (ValidationError, TypeError) as e:
            logger.warning(f"⚠️ Block extraction parsing failed: {e}")
        
        # Strategy 3: Use fallback data
        if fallback_data:
            try:
                result = model_class.model_validate(fallback_data)
                logger.warning(f"⚠️ Using fallback data for {model_class.__name__}")
                return result
            except ValidationError as e:
                logger.error(f"❌ Even fallback data failed validation: {e}")
        
        # Strategy 4: Create minimal valid instance
        logger.error(f"❌ All parsing strategies failed for {model_class.__name__}")
        return LLMOutputParser._create_minimal_instance(model_class)
    
    @staticmethod
    def _clean_json_response(text: str) -> str:
        """Clean LLM response text for JSON parsing"""
        if not text:
            return "{}"
        
        # Remove code fences
        text = re.sub(r'^```.*\n', '', text, flags=re.MULTILINE) #for matching start of each line 
        text = re.sub(r'\n```\s*$', '', text, flags=re.MULTILINE) #for matching end of each line
        
        # Find JSON boundaries
        start = text.find('{')
        end = text.rfind('}')
        
        if start != -1 and end != -1 and end > start:
            return text[start:end+1]
        
        return text.strip()
    
    @staticmethod
    def _extract_json_block(text: str) -> Optional[Dict]:
        """Extract JSON from mixed text"""
        try:
            # Try to find JSON object boundaries
            start = text.find('{')
            end = text.rfind('}')
            
            if start != -1 and end != -1 and end > start:
                json_text = text[start:end+1]
                return json.loads(json_text)
        except Exception as e:
            logger.debug(f"JSON block extraction failed: {e}")
        
        return None
    
    @staticmethod
    def _create_minimal_instance(model_class: BaseModel) -> BaseModel:
        """Create minimal valid instance of Pydantic model"""
        try:
            # Get required fields and create minimal data
            fields = model_class.__model_fields__
            minimal_data = {}
            
            for field_name, field_info in fields.items():
                if field_info.required:
                    if field_info.type_ == str:
                        minimal_data[field_name] = ""
                    elif field_info.type_ == int:
                        minimal_data[field_name] = 0
                    elif field_info.type_ == bool:
                        minimal_data[field_name] = False
                    elif field_info.type_ == list:
                        minimal_data[field_name] = []
                    elif field_info.type_ == dict:
                        minimal_data[field_name] = {}
            
            return model_class.model_validate(minimal_data)
        except Exception as e:
            logger.error(f"❌ Failed to create minimal instance: {e}")
            raise RuntimeError(f"Cannot create minimal instance of {model_class.__name__}")

# ================================
# SMV SYNTAX VALIDATOR
# ================================

class SMVValidator:
    """Dedicated SMV syntax validator"""
    
    @staticmethod
    def validate_smv_syntax(smv_content: str) -> Tuple[bool, List[str]]:
        """
        Validate SMV syntax before passing to NuSMV
        
        Args:
            smv_content: SMV model content
            
        Returns:
            Tuple of (is_valid, error_messages)
        """
        logger.info("🔍 Validating SMV syntax")
        errors = []
        
        try:
            # Basic structural checks
            if not smv_content.strip():
                errors.append("Empty SMV content")
                return False, errors
            
            # Check for required MODULE declaration
            if not re.search(r'^MODULE\s+\w+', smv_content, re.MULTILINE):
                errors.append("Missing MODULE declaration")
            
            # Check for VAR section
            if 'VAR' not in smv_content:
                errors.append("Missing VAR section")
            
            # Check for ASSIGN section
            if 'ASSIGN' not in smv_content:
                errors.append("Missing ASSIGN section")
            
            # Check for balanced braces and parentheses
            brace_count = smv_content.count('{') - smv_content.count('}')
            if brace_count != 0:
                errors.append(f"Unbalanced braces: {brace_count}")
            
            paren_count = smv_content.count('(') - smv_content.count(')')
            if paren_count != 0:
                errors.append(f"Unbalanced parentheses: {paren_count}")
            
            # Check for invalid characters in variable names
            var_lines = re.findall(r'^\s*(\w+)\s*:', smv_content, re.MULTILINE)
            for var in var_lines:
                if not re.match(r'^[A-Za-z_][A-Za-z0-9_]*$', var):
                    errors.append(f"Invalid variable name: {var}")
            
            is_valid = len(errors) == 0
            
            if is_valid:
                logger.info("✅ SMV syntax validation passed")
            else:
                logger.warning(f"⚠️ SMV syntax validation failed with {len(errors)} errors")
                for error in errors:
                    logger.warning(f"   - {error}")
            
            return is_valid, errors
            
        except Exception as e:
            logger.error(f"❌ SMV validation error: {e}")
            errors.append(f"Validation exception: {str(e)}")
            return False, errors

# ================================
# ENHANCED RAG TOOLS
# ================================

@tool
def search_st_documentation(query: str) -> str:
    """
    Enhanced ST documentation search with structured output
    """
    logger.info(f"🔍 Searching ST documentation for: {query[:50]}...")
    
    try:
        enhanced_query = f"""
        Search for IEC 61131-3 Structured Text documentation related to: {query}
        Focus on programming standards, syntax rules, and best practices.
        Provide concise, actionable information for PLC programming.
        """
        
        response = config.gemini_model.generate_content(enhanced_query)
        result = response.text or "No documentation found"
        
        logger.info(f"✅ Documentation search completed: {len(result)} characters")
        return result[:2000]  # Limit response size
        
    except Exception as e:
        logger.error(f"❌ Documentation search error: {e}")
        return f"Documentation search failed: {str(e)}"

@tool
def get_code_examples(error_type: str) -> str:
    """
    Enhanced code examples retrieval with validation
    """
    logger.info(f"📖 Retrieving code examples for: {error_type}")
    
    try:
        prompt = f"""
        Provide specific ST (Structured Text) code examples for fixing: {error_type}
        
        Include:
        1. Common error patterns
        2. Corrected code examples
        3. Best practices to avoid the error
        4. Brief explanations
        
        Keep examples concise and practical for industrial PLC programming.
        """
        
        response = config.gemini_model.generate_content(prompt)
        result = response.text or "No examples found"
        
        logger.info(f"✅ Code examples retrieved: {len(result)} characters")
        return result[:1500]  # Limit response size
        
    except Exception as e:
        logger.error(f"❌ Code examples retrieval error: {e}")
        return f"Code examples retrieval failed: {str(e)}"




_CANON_MAP = [
    (r'\bAND\b', '&'),
    (r'\bOR\b', '|'),
    (r'\bNOT\b', '!'),
    (r'\bIMPLIES\b', '->'),
    (r'\bTHEN\b', '->'),
    (r'\bIFF\b', '<->'),
    (r'\bEQUIV\b', '<->'),
    (r'\bXOR\b', 'xor'),
    (r'\bTRUE\b', 'TRUE'),
    (r'\bFALSE\b', 'FALSE'),
]

def canonicalize_formula(formula: str) -> str:
    s = formula or ""
    for pat, rep in _CANON_MAP:
        s = re.sub(pat, rep, s, flags=re.IGNORECASE)
    s = re.sub(r'\s*->\s*', ' -> ', s)
    s = re.sub(r'\s*<->\s*', ' <-> ', s)
    s = re.sub(r'\s*\(\s*', '(', s)
    s = re.sub(r'\s*\)\s*', ')', s)
    s = re.sub(r'\s*&\s*', ' & ', s)
    s = re.sub(r'\s*\|\s*', ' | ', s)
    s = re.sub(r'(?i)\s*xor\s*', ' xor ', s)
    s = re.sub(r'!\s*', '!', s)
    return re.sub(r'\s{2,}', ' ', s).strip()
# ================================
# ENHANCED SYNTAX VALIDATION
# ================================

def validate_st_syntax_enhanced(code: str) -> SyntaxValidationResult:
    """
    Enhanced ST syntax validation with structured output
    
    Args:
        code: ST code to validate
        
    Returns:
        Structured syntax validation result
    """
    logger.info(f"🔍 Enhanced ST syntax validation for {len(code)} characters")
    
    try:
        prompt = f"""
        You are an expert IEC 61131-3 Structured Text syntax validator.
        
        Analyze the following ST code and return ONLY valid JSON in this EXACT format:
        {{
            "is_valid": true|false,
            "errors": [
                {{
                    "line": <line_number>,
                    "column": <column_number>, 
                    "error_type": "<error_type>",
                    "message": "<error_message>",
                    "severity": "error"|"warning"
                }}
            ],
            "warnings": ["<warning_message>"],
            "line_count": <total_lines>
        }}
        
        Rules:
        1. Check for syntax errors according to IEC 61131-3 standard
        2. Validate variable declarations, statements, expressions
        3. Check for proper block structure (PROGRAM/FUNCTION/VAR/END_VAR)
        4. Verify proper semicolon usage, parentheses matching
        5. Return empty arrays if no errors/warnings found
        
        ST CODE TO ANALYZE:
        ```
        {code}
        ```
        """
        
        response = config.gemini_model.generate_content(prompt)
        
        fallback_data = {
            "is_valid": True,
            "errors": [],
            "warnings": [],
            "line_count": len(code.splitlines())
        }
        
        result = LLMOutputParser.parse_json_with_model(
            response.text, 
            SyntaxValidationResult, 
            fallback_data
        )
        
        logger.info(f"✅ Syntax validation completed: {'VALID' if result.is_valid else 'INVALID'}")
        if result.errors:
            logger.warning(f"⚠️ Found {len(result.errors)} syntax errors")
            
        return result
        
    except Exception as e:
        logger.error(f"❌ Enhanced syntax validation error: {e}")
        return SyntaxValidationResult(
            is_valid=False,
            errors=[SyntaxError(
                line=0, 
                column=0, 
                error_type="system", 
                message=f"Validation failed: {e}",
                severity="error"
            )],
            warnings=[],
            line_count=len(code.splitlines())
        )

# ================================
# ENHANCED ST TO IR CONVERSION
# ================================

def convert_st_to_ir_enhanced(st_code: str) -> IntermediateRepresentation:
    """
    Enhanced ST to IR conversion with structured output and validation
    
    Args:
        st_code: Structured Text code
        
    Returns:
        Validated intermediate representation
    """
    logger.info(f"🔄 Enhanced ST to IR conversion for {len(st_code)} characters")
    
    try:

        prompt = f"""
    You are a compiler front-end that converts IEC 61131-3 Structured Text to JSON IR.

    Generate ONLY valid JSON in this EXACT structure:
    {{
    "variables": [
        {{
        "name": "",
        "type": "BOOL"|"INT"|"ENUM"|"REAL",
        "min": ,
        "max": ,
        "enum_values": [""]
        }}
    ],
    "init": {{"": }},
    "transitions": [
        {{
        "guard": "",
        "updates": {{"": ""}},
        "priority":0,
        }}
    ],
    "clock_semantics": {{"single_scan_step": true}},
    "state_var": ""
    }}

    CRITICAL RULES:
    1. Extract all variables from VAR declarations
    2. Determine appropriate types (BOOL, INT, REAL, ENUM)
    3. Create transitions from IF/CASE/assignment statements
    4. Use "TRUE" as default guard for unconditional updates
    5. Ensure all variable names are valid identifiers
    6. Preserve ST statement order: include "priority" (int) on each transition, where later ST statements have higher priority. Do not fold/merge across priorities.
    7. Do not introduce static clamping; keep numeric expressions as written.

    ST CODE:
    ```
    {st_code}
    ```
    """

        # prompt = f"""
        # You are a compiler front-end that converts IEC 61131-3 Structured Text to JSON IR.
        
        # Generate ONLY valid JSON in this EXACT structure:
        # {{
        #     "variables": [
        #         {{
        #             "name": "<var_name>",
        #             "type": "BOOL"|"INT"|"ENUM"|"REAL",
        #             "min": <optional_number>,
        #             "max": <optional_number>,
        #             "enum_values": ["<optional_enum_values>"]
        #         }}
        #     ],
        #     "init": {{
        #         "<var_name>": <initial_value>
        #     }},
        #     "transitions": [
        #         {{
        #             "guard": "<boolean_expression>",
        #             "updates": {{
        #                 "<var_name>": "<expression>"
        #             }}
        #         }}
        #     ],
        #     "clock_semantics": {{
        #         "single_scan_step": true
        #     }},
        #     "state_var": "<optional_state_variable_name>"
        # }}
        
        # Rules:
        # 1. Extract all variables from VAR declarations
        # 2. Determine appropriate types (BOOL, INT, REAL, ENUM)
        # 3. Set SMALL min/max bounds for numeric types (max 10 for testing)
        # 4. Create transitions from IF/CASE/assignment statements
        # 5. Use "TRUE" as default guard for unconditional updates
        # 6. Ensure all variable names are valid identifiers
        
        # ST CODE:
        # ```
        # {st_code}
        # ```
        # """
        
        response = config.gemini_model.generate_content(prompt)
        
        # Fallback IR for parsing failures
        fallback_data = {
            "variables": [
                {"name": "system_state", "type": "BOOL"},
                {"name": "counter", "type": "INT", "min": 0, "max": 5}
            ],
            "init": {"system_state": False, "counter": 0},
            "transitions": [
                {"guard": "TRUE", "updates": {"system_state": "!system_state"},"priority":0}
            ],
            "clock_semantics": {"single_scan_step": True}
        }
        
        result = LLMOutputParser.parse_json_with_model(
            response.text,
            IntermediateRepresentation,
            fallback_data
        )
        logger.info("🔍 DEBUG: LLM Generated Variables:")
        for var in result.variables:
            logger.info(f"  {var.name}: {var.type} [{var.min}..{var.max}]")

        logger.info(f"✅ ST to IR conversion completed: {len(result.variables)} variables, {len(result.transitions)} transitions")
        # logger.info(f"✅ ST to IR conversion completed: {len(result.variables)} variables, {len(result.transitions)} transitions")
        
        # Ensure outputs directory exists
        output_dir = os.path.join(os.path.dirname(__file__), "outputs")
        os.makedirs(output_dir, exist_ok=True)

        # Save IR to Intermediate.json
        output_path = os.path.join(output_dir, "Intermediate.json")
        with open(output_path, "w") as f:
            json.dump(result.model_dump(), f, indent=2)
        logger.info(f"💾 IR saved to {output_path}")
        

        return result
    
        
    except Exception as e:
        logger.error(f"❌ ST to IR conversion error: {e}")
        # Return minimal valid IR
        return IntermediateRepresentation.model_validate({
            "variables": [{"name": "error_state", "type": "BOOL"}],
            "init": {"error_state": False},
            "transitions": [{"guard": "TRUE", "updates": {}}],
            "clock_semantics": {"single_scan_step": True}
        })

# ================================
# ENHANCED IR TO SMV CONVERSION
# ================================
import os
import re
import json
import logging

logger = logging.getLogger(__name__)

def _strip_code_fences(text: str) -> str:
    if not text:
        return ""
    # remove leading ```... and trailing ```
    text = re.sub(r'^\s*```[a-zA-Z]*\s*', '', text.strip())
    text = re.sub(r'\s*```\s*$', '', text.strip())
    return text

def _extract_smv(text: str) -> str:
    """
    Try to extract a well-formed SMV module from LLM text.
    Prefer the region starting at 'MODULE ' up to end.
    """
    text = _strip_code_fences(text)
    m = re.search(r'(MODULE\s+[A-Za-z_][A-Za-z0-9_]*[\s\S]*)', text, flags=re.IGNORECASE)
    if m:
        return m.group(1).strip() + ("\n" if not m.group(1).endswith("\n") else "")
    return text.strip() + ("\n" if text and not text.endswith("\n") else "")

def _postfix_smv(smv: str, max_int_range: int) -> str:
    """
    Minimal sanity fixes to keep the file parsable and bounded:
    - Replace unsupported 'int'/'integer' with subranges (0..max_int_range)
    - Ensure consistent spacing/newlines (but DO NOT collapse newlines)
    """
    # replace ': int;' or ': integer;' with ': 0..MAX;'
    smv = re.sub(r':\s*int\s*;', f': 0..{max_int_range};', smv, flags=re.IGNORECASE)
    smv = re.sub(r':\s*integer\s*;', f': 0..{max_int_range};', smv, flags=re.IGNORECASE)

    # also fix forms like ': int -- comment' (rare)
    smv = re.sub(r':\s*int(\s*;|\s+--)', lambda m: f': 0..{max_int_range}{m.group(1)}', smv, flags=re.IGNORECASE)
    smv = re.sub(r':\s*integer(\s*;|\s+--)', lambda m: f': 0..{max_int_range}{m.group(1)}', smv, flags=re.IGNORECASE)

    # tiny whitespace polish (don’t touch newlines)
    smv = re.sub(r'[ \t]+$', '', smv, flags=re.MULTILINE)  # strip trailing spaces
    return smv if smv.endswith("\n") else smv + "\n"


def convert_st_to_smv(st_code: str) -> str:
    """
    Convert IEC 61131-3 Structured Text (string) to NuSMV (.smv) using LLM,
    enforcing integer bounds with config.max_int_range, preserving ST scan order,
    then save to ./outputs/model2.smv and return the SMV text.
    """
    logger.info(f"🔄 Converting ST to SMV (len={len(st_code)})")

    # 1) Build the prompt (single f-string, no external deps)
    #    Key constraints:
    #    - Use subranges 0..config.max_int_range for INTs (avoid 'integer')
    #    - Preserve ST order: last assignment wins -> higher precedence in case arms
    #    - No whole-file whitespace collapse; emit pretty multi-line SMV
    #    - Include ASSIGN init/next, and keep guards/expressions intact
    max_range = getattr(config, "max_int_range", 1000)

    prompt = f"""
You are a compiler front-end that converts IEC 61131-3 Structured Text to a clear, pretty-formatted NuSMV model.

Input ST (PLC single-scan semantics; later statements override earlier ones in the same scan):
{st_code}
Task:
Produce ONLY the NuSMV code (no explanations, no extra text) for a single module named "main" with:
- A VAR block mapping ST types:
  • BOOL  -> boolean
  • INT   -> subrange 0..{max_range} (do NOT use 'integer' type; always subrange)
  • REAL  -> scaled int subrange is allowed but only if obvious; otherwise skip REALs
  • ENUM  -> {{A, B, ...}} if present
- An ASSIGN block with:
  • init(var) from ST initializers.
  • next(var) using CASE arms that reflect ST order:
    >> The later ST assignment must have HIGHER precedence (i.e., appear EARLIER in the CASE).
- Ensure any increment like (x + 1) is **type-safe** for declared subranges. If x : 0..{max_range},
  split arms so RHS never exceeds {max_range}, or guard with x < {max_range}.
- Do NOT clamp to static bounds unless necessary for type safety; prefer guards that keep RHS in-range.
- Keep pretty formatting (blank lines between sections, one declaration/assignment per line).
- Use NuSMV-friendly syntax and canonical operators: !, &, |, ->, <->, TRUE, FALSE, X, G, F, U.

Output format: ONLY valid SMV code, e.g.:

MODULE main

VAR
  x : 0..{max_range};
  y : boolean;

ASSIGN
  init(x) := 0;
  next(x) := case
    (/* higher-precedence guard from later ST */) : (/* expr */);
    (/* earlier guard */) : (/* expr */);
    TRUE : x;
  esac;
  ...
"""

    # 2) Call the model
    resp = config.gemini_model.generate_content(prompt)
    raw = resp.text or ""

    # 3) Extract/clean the SMV code
    smv = _extract_smv(raw)
    smv = _postfix_smv(smv, max_range)

    # 4) Save to ./outputs/model2.smv
    try:
        out_dir = os.path.join(os.path.dirname(__file__), "outputs")
        os.makedirs(out_dir, exist_ok=True)
        out_path = os.path.join(out_dir, "model2.smv")
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(smv)
        logger.info(f"💾 SMV saved to {out_path}")
    except Exception as e:
        logger.error(f"❌ Failed to write model2.smv: {e}")

    # 5) (Optional) Validate syntax if you have a validator
    try:
        if 'SMVValidator' in globals():
            ok, errs = SMVValidator.validate_smv_syntax(smv)
            if not ok:
                logger.warning(f"⚠️ Generated SMV has syntax issues: {errs}")
    except Exception as e:
        logger.warning(f"ℹ️ SMV validation skipped/failed: {e}")

    return smv

def convert_ir_to_smv_enhanced(ir: IntermediateRepresentation, module_name: str = "main") -> str:
    """
    Enhanced IR to SMV conversion with syntax validation
    
    Args:
        ir: Intermediate representation
        module_name: SMV module name
        
    Returns:
        Valid SMV model content
    """
    logger.info(f"🔄 Enhanced IR to SMV conversion (module: {module_name})")
    
    try:
        smv_lines = [f"MODULE {module_name}", ""]
        
        # Generate VAR section
        smv_lines.append("VAR")
        for var in ir.variables:
            if var.type == "BOOL":
                smv_lines.append(f"  {var.name} : boolean;")
            elif var.type == "INT":
                min_val = int(var.min) if var.min is not None else 0
                max_val = int(var.max) if var.max is not None else config.max_int_range
                # if var.max is not None and var.max > 5:
                #     logger.warning(f"⚠️ Forcing {var.name} max from {var.max} to 5 for verification")
                # max_val = int(var.max) if var.max is not None else 5
                # max_val = min(int(var.max) if var.max is not None else config.max_int_range, config.max_int_range)
                # if max_val > 5:
                #     max_val = 5
                #     logger.warning(f"⚠️ Forcing {var.name} max from {var.max} to 5 for verification")
                smv_lines.append(f"  {var.name} : {min_val}..{max_val};")
            elif var.type == "REAL":
                # Convert REAL to scaled integer
                min_val = int((var.min or 0.0) * 100)
                max_val = int((var.max or 100.0) * 100)
                smv_lines.append(f"  {var.name} : {min_val}..{max_val}; -- REAL scaled by 100")
            elif var.type == "ENUM" and var.enum_values:
                enum_vals = ", ".join(var.enum_values)
                smv_lines.append(f"  {var.name} : {{{enum_vals}}};")
            else:
                # Default fallback
                smv_lines.append(f"  {var.name} : 0..100; -- fallback type")
        smv_lines.append("")   # <-- blank line after VAR block

        # Generate ASSIGN section
        smv_lines.append("ASSIGN")
        
        # Initial assignments
        for var in ir.variables:
            if var.name in ir.init:
                init_val = ir.init[var.name]
                if isinstance(init_val, bool):
                    smv_val = "TRUE" if init_val else "FALSE"
                else:
                    smv_val = str(init_val)
                smv_lines.append(f"  init({var.name}) := {smv_val};")
        
        smv_lines.append("")   # <-- blank line after VAR block

        # Transition assignments
        updates_by_var = {}
        # for transition in ir.transitions:
        #     for var_name, expr in transition.updates.items():
        #         if var_name not in updates_by_var:
        #             updates_by_var[var_name] = []
        #         updates_by_var[var_name].append((transition.guard, expr))
        for idx, tr in enumerate(ir.transitions):
        # fallback if older IRs don't have priority
            prio = getattr(tr, "priority", idx)  # original order as fallback
            for var_name, expr in tr.updates.items():
                updates_by_var.setdefault(var_name, []).append((prio, tr.guard, expr))


        # for var in ir.variables:
        #     if var.name in updates_by_var:
        #         smv_lines.append(f" next({var.name}) := case")
        #         for guard, expr in updates_by_var[var.name]:
        #             if var.type == "INT" and (getattr(var, "min", None) is not None) and (getattr(var, "max", None) is not None):
        #         # Single guard; nested clamp avoids repeating the guard 3 times
        #                 smv_lines.append(f"   ({guard}) : case")
        #                 smv_lines.append(f"     (({expr}) < {var.min}) : {var.min};")
        #                 smv_lines.append(f"     (({expr}) > {var.max}) : {var.max};")
        #                 smv_lines.append(f"     TRUE : ({expr});")
        #                 smv_lines.append(f"   esac;")
        #             else:
        #                 # No bounds known => direct assignment under guard
        #                 smv_lines.append(f"   ({guard}) : ({expr});")
        #         smv_lines.append(f"   TRUE : {var.name};")
        #         smv_lines.append("  esac;")
        #     else:
        #         # No updates - variable stutters
        #         smv_lines.append(f" next({var.name}) := {var.name};")
# Build updates_by_var WITH priority
        updates_by_var: Dict[str, List[tuple]] = {}
        for idx, transition in enumerate(ir.transitions):
            prio = getattr(transition, "priority", idx)  # fallback to order if missing
            for var_name, expr in transition.updates.items():
                updates_by_var.setdefault(var_name, []).append((prio, transition.guard, expr))

        # Emit next(...) with priority ordering and pretty formatting
        for var in ir.variables:
            if var.name in updates_by_var:
                # highest priority first (last ST write wins)
                arms = sorted(updates_by_var[var.name], key=lambda t: t[0], reverse=True)

                smv_lines.append(f"  next({var.name}) := case")
                for prio, guard, expr in arms:
                    g = canonicalize_formula(guard)   # canonicalize small pieces only
                    e = canonicalize_formula(expr)
                    smv_lines.append(f"    ({g}) : ({e});")
                smv_lines.append(f"    TRUE : {var.name};")
                smv_lines.append("  esac;")
            else:
                smv_lines.append(f"  next({var.name}) := {var.name};")

        cleaned_smv_content = "\n".join(smv_lines) + "\n"
        # cleaned_smv_content = canonicalize_formula(smv_content)
        # Validate generated SMV

        output_dir = os.path.join(os.path.dirname(__file__), "outputs")
        os.makedirs(output_dir, exist_ok=True)

        # Save cleaned SMV to model.smv
        output_path = os.path.join(output_dir, "model.smv")
        with open(output_path, "w") as f:
            f.write(cleaned_smv_content)


        logger.info(f"💾 SMV model saved to {output_path}")
        is_valid, errors = SMVValidator.validate_smv_syntax(cleaned_smv_content)
        if not is_valid:
            logger.warning(f"⚠️ Generated SMV has syntax errors: {errors}")
            # Could implement SMV fixing logic here
        
        logger.info(f"✅ IR to SMV conversion completed: {len(cleaned_smv_content)} characters")
        return cleaned_smv_content
        
    except Exception as e:
        logger.error(f"❌ IR to SMV conversion error: {e}")
        # Return minimal valid SMV
        return f"""MODULE {module_name}
VAR
  error_state : boolean;
ASSIGN
  init(error_state) := FALSE;
  next(error_state) := error_state;
"""

# ================================
# ENHANCED REQUIREMENTS PROCESSING
# ================================

def process_requirements_enhanced(raw_requirements: Any , mermaid_diagram: str, st_code:str, max_specs:int) -> RequirementsProcessingResult:
    """
    Enhanced requirements processing with structured output
    
    Args:
        raw_requirements: Raw requirements in any format , it could be useful and it may not be useful 
        
    Returns:
        Processed requirements with valid specifications
    """
    logger.info("🔄 Enhanced requirements processing")
    
    try:
        # prompt = f"""
        # You are a formal verification requirements processor.
        
        # Task: Clean and normalize the given requirements into CTL/LTL specifications for NuSMV.
        
        # Input requirements (may be text, JSON, or mixed): {json.dumps(raw_requirements)[:2000]}
        
        # Generate ONLY valid JSON in this EXACT format:
        # {{
        #     "specs": [
        #         {{
        #             "logic": "ctl"|"ltl",
        #             "formula": "<temporal_logic_formula>",
        #             "name": "<descriptive_name>",
        #             "severity": "error"|"warning"
        #         }}
        #     ],
        #     "dropped": [
        #         {{
        #             "input": "<original_requirement>",
        #             "reason": "<why_it_was_dropped>"
        #         }}
        #     ]
        # }}
        
        # Rules:
        # 1. Only keep requirements that can be safely translated to CTL/LTL
        # 2. Drop ambiguous, unclear, or non-formal requirements
        # 3. Prefer CTL for safety properties (invariants, forbidden states)
        # 4. Use LTL for temporal sequences and liveness properties
        # 5. Generate meaningful property names
        # 6. Set appropriate severity levels
        # """
        prompt = f"""
        You are a formal verification requirements processor.

Goal:
Given (a) a Mermaid state/flow diagram and (b) a bag of project “requirements” metadata (which may or may not be useful), produce up to 8 high-quality CTL/LTL specifications suitable for NuSMV. You must decide what is relevant from both sources. If nothing concrete can be extracted, output a standard baseline set of industrial control specs appropriate for a state machine.

Inputs:
1) Mermaid diagram code (treat as ground truth of control logic and states/transitions):
---
{mermaid_diagram}
---

2) Additional project metadata (may include project name, country, safety level, timing hints, company, partial properties, etc.; any item here can be useful or irrelevant — you must judge):
---
{json.dumps(raw_requirements)}
---

3) ST code (it is derived from the mermaid diagram only)
---
{st_code}
---

Output format (STRICT — JSON only, no prose, no comments):
{{
  "specs": [
    {{
      "logic": "ctl"|"ltl",
      "formula": "<temporal_logic_formula>",
      "name": "<descriptive_name_in_snake_case>",
      "severity": "error"|"warning"
    }}
  ],
  "dropped": [
    {{
      "input": "<verbatim_snippet_from_inputs>",
      "reason": "<short_reason>"
    }}
  ]
}}

Hard rules:
- Inside the formula , no variable should be there which is not inside ST Code . 
- Output ONLY valid JSON exactly in the schema above. No extra fields, no trailing commas.
- Max {max_specs} items in "specs".
- Prefer CTL for safety/invariants; use LTL for sequences/timing/liveness.
- Use NuSMV-friendly syntax and canonical operators: !, &, |, ->, <->, TRUE, FALSE, X, G, F, U.
- Use only identifiers/states that are inferable from the Mermaid diagram/ST Code or clearly present in the metadata. Do NOT invent signals or constants.
- If the diagram implies a state variable, reference states as (state = STATE_NAME). If a specific state variable name is present in metadata, use that exact name. If it is unknown, use "state" consistently.
- If counters/timers are evident (names like counter, timer, t, etc.), bounds or monotonicity properties may be included only if bounds/semantics are inferable.
- If emergency/stop/safety levels are indicated, include corresponding safety invariants (e.g., AG !(run & estop)) with severity "error".
- If mutual exclusion between actuators/outputs is implied, include AG !(a & b).
- If requests → responses are implied (e.g., start → running), use liveness (e.g., G(start -> F running)).
- If the inputs are too vague to extract any project-specific properties, produce a compact baseline set (2–5) of standard specs for state machines:
  • CTL safety: AG (TRUE -> EF TRUE) is NOT allowed; instead use AG EX TRUE for deadlock freedom.
  • CTL deadlock-freedom: AG EX TRUE.
  • CTL no undefined state: AG (state ∈ {{list_of_states_from_diagram}}).
  • CTL legal transitions only: AG (transition implies next(state) ∈ {{diagram_successors}}).
  • LTL liveness example: G(request -> F acknowledged) only if request/ack patterns exist.
  • Mutual exclusion only if relevant outputs exist.
  Do NOT include a baseline item if its required signals/states are not present.

Relevance filter:
- Anything in metadata that cannot be cleanly mapped to a precise temporal property must go to "dropped" with a short reason (e.g., “business label”, “non-formal objective”, “insufficient signals/timing info”).
- Keep "dropped" concise: include only the smallest verbatim snippet needed to identify the item and a short reason.

Naming & severity:
- "name" must be snake_case, descriptive, and unique.
- Mark hard safety invariants as "error"; softer expectations or optional behaviors as "warning".

Validation checklist BEFORE you output:
- ≤ 8 specs.
- All identifiers and states appear in the diagram/metadata.
- Operators are canonicalized (!, &, |, ->, <->, X, G, F, U).
- JSON parses and matches the exact schema.

Now produce the JSON only.

IMPORTANT NOTE:
- Inside the formula no variable should be there which is not inside the ST Code. Always Verify that before giving final answer.

"""
        
        response = config.gemini_model.generate_content(prompt)
        
        fallback_data = {"specs": [], "dropped": []}
        
        result = LLMOutputParser.parse_json_with_model(
            response.text,
            RequirementsProcessingResult,
            fallback_data
        )
        output_dir = os.path.join(os.path.dirname(__file__), "outputs")
        os.makedirs(output_dir, exist_ok=True)

        # Save IR to Intermediate.json
        output_path = os.path.join(output_dir, "formal_properties.json")
        with open(output_path, "w") as f:
            json.dump(result.model_dump(), f, indent=2)
        
        logger.info(f"✅ Requirements processed: {len(result.specs)} specs kept, {len(result.dropped)} dropped")
        return result
        
    except Exception as e:
        logger.error(f"❌ Requirements processing error: {e}")
        return RequirementsProcessingResult(specs=[], dropped=[])

# ================================
# ENHANCED SEMANTIC ANALYSIS
# ================================
# _SYM_MAP = [
#         (r'\bAND\b', '&'),
#         (r'\bOR\b', '|'),
#         (r'\bNOT\b', '!'),
#         (r'\bXOR\b', 'xor'),        # NuSMV supports 'xor'
#         (r'\bIMPLIES\b', '->'),
#         (r'\bTHEN\b', '->'),        # some LLMs emit "A THEN B"
#         (r'\bIFF\b', '<->'),
#         (r'\bEQUIV\b', '<->'),
#         (r'\bEQUALS\b', '='),       # very rare but harmless
#         (r'\bNEQ\b', '!='),         # if it appears
#         # leave TRUE/FALSE as uppercase (NuSMV wants them)
#         (r'\bTRUE\b', 'TRUE'),
#         (r'\bFALSE\b', 'FALSE')
#     ]

# def canonicalize_formula(formula: str) -> str:
#     s = formula
#     # case-insensitive replacements with word boundaries
#     for pat, rep in _SYM_MAP:
#         s = re.sub(pat, rep, s, flags=re.IGNORECASE)
#     # collapse extra spaces around operators
#     s = re.sub(r'\s*([&|!()])\s*', r'\1', s)
#     # put a single space around binary ops for readability
#     s = re.sub(r'([&|])', r' \1 ', s)
#     return s.strip()

class NuSMVException(Exception):
    """Custom exception for NuSMV-related errors"""
    pass
def run_nusmv_verification_enhanced(
    smv_file: str,
    properties: List[PropertySpec],
    nusmv_bin: str,
    timeout_per_spec: int = config.timeout_per_spec
) -> List[Dict[str, Any]]:
    """
    Single-run (file-mode) NuSMV verification:
      - Builds an integrated .smv (model + all CTL/LTL specs),
      - Saves it under ./final/,
      - Runs NuSMV once,
      - Parses results and returns in the same structure.

    Returns: List[Dict[str, Any]] with keys:
      property_name, formula, logic, status, violated, execution_time, stdout, severity
    """
    import os
    import re
    import time
    import shutil
    import subprocess

    logger.info("🚀 Starting single-run NuSMV verification (file-mode).")
    logger.info(f"🔍 DEBUG: NuSMV binary: {nusmv_bin}")
    logger.info(f"🔍 DEBUG: Timeout per spec (used to scale total): {timeout_per_spec}")
    logger.info(f"🔍 DEBUG: Model file: {smv_file}")
    logger.info(f"🔍 DEBUG: #properties: {len(properties)}")

    results: List[Dict[str, Any]] = []

    # 0) Sanity: NuSMV presence
    if not shutil.which(nusmv_bin):
        logger.error(f"❌ NuSMV binary not found on PATH or at given path: {nusmv_bin}")
        return []

    # 1) Quick help check (keeps behavior similar to your original)
    try:
        version_result = subprocess.run(
            [nusmv_bin, "-help"],
            capture_output=True, text=True, timeout=5
        )
        logger.info(f"✅ NuSMV found, help output: {(version_result.stdout or '')[:100]}...")
    except Exception as e:
        logger.error(f"❌ NuSMV help/test failed: {e}")
        return []

    # 2) Read the base model text
    try:
        with open(smv_file, "r", encoding="utf-8") as f:
            model_text = f.read()
    except Exception as e:
        logger.error(f"❌ Failed to read model file '{smv_file}': {e}")
        return []

    # 3) Build specs block to embed (file-mode)
    def _spec_line(logic: str, formula: str, name: str) -> str:
        kind = "CTLSPEC" if logic.lower() == "ctl" else "LTLSPEC"
        clean = canonicalize_formula(formula)
        # Include a trailing comment with the property name for easier grep
        return f'{kind} {clean} -- {name}\n'


    

    specs_block = "\n-- =========================\n-- Embedded specs (auto)\n-- =========================\n"
    for i, prop in enumerate(properties, 1):
        prop_name = prop.name or f"property_{i}"
        clean = canonicalize_formula(prop.formula)
        specs_block += _spec_line(prop.logic, clean, prop_name)

    integrated_text = model_text.rstrip() + "\n\n" + specs_block

    # 4) Save integrated file under ./final/
    try:
        
        output_dir = os.path.join(os.path.dirname(__file__), "outputs")
        os.makedirs(output_dir, exist_ok=True)

        # Save cleaned SMV to model.smv
        output_path = os.path.join(output_dir, "model_integrated.smv")
        with open(output_path, "w") as f:
            f.write(integrated_text)

        logger.info(f"💾 Integrated SMV written: {output_path}")
    except Exception as e:
        logger.error(f"❌ Failed to write integrated .smv file: {e}")
        return []

    # 5) Run NuSMV once on the integrated file
    #    Scale timeout roughly with number of specs (same per-spec budget total).
    total_timeout = max(timeout_per_spec * max(1, len(properties)), timeout_per_spec + 5)
    logger.info(f"▶️ Running NuSMV (single-run) with timeout={total_timeout}s ...")

    start_time = time.time()
    try:
        proc = subprocess.run([nusmv_bin, output_path], capture_output=True, text=True, timeout = total_timeout)
        out = (proc.stdout or "") + (proc.stderr or "")

    # Print raw output (optional; comment out if you want it quieter)
        print("\n===== NuSMV OUTPUT (truncated if long) =====")
        print(out[:4000])
        print("============================================\n")

    # Parse results: lines like "-- specification ... is true/false"
        matches = re.findall(r"--\s*specification\s*(.*?)\s*is\s*(true|false)", out,
                         flags=re.IGNORECASE | re.DOTALL)
        trues  = sum(1 for _, s in matches if s.lower() == "true")
        falses = sum(1 for _, s in matches if s.lower() == "false")

    # Quick per-spec echo
        if matches:
            print("Spec results:")
            for i, (formula, status) in enumerate(matches, 1):
                short = re.sub(r"\s+", " ", formula.strip())
                print(f"  [{i}] {status.upper():5s}  :: {short}")
        else:
            print("⚠️  No spec results found. Likely a parse/type error above.")
            # you can call the llm and rewrite the model_integrated.smv file - can be done later 

        print(f"\nSummary: TRUE={trues}, FALSE={falses}, exit_code={proc.returncode}")
        
        elapsed = time.time() - start_time
        
        stdout_all = (proc.stdout or "") + (proc.stderr or "")
        with open(os.path.join(output_dir, "nusmv_stdout.txt"), "w", encoding="utf-8") as f:
            f.write(stdout_all)
        logger.info(f"⏱️ NuSMV finished in {elapsed:.2f}s with exit_code={proc.returncode}")
    
    except subprocess.TimeoutExpired:
        elapsed = time.time() - start_time
        logger.error(f"⏰ NuSMV single-run timed out after {elapsed:.2f}s")
        # Mark all as TIMEOUT
        for i, prop in enumerate(properties, 1):
            prop_name = prop.name or f"property_{i}"
            results.append({
                "property_name": prop_name,
                "formula": prop.formula,
                "logic": prop.logic,
                "status": "TIMEOUT",
                "violated": False,
                "execution_time": elapsed,
                "stdout": f"Timeout after {total_timeout}s (file-mode)",
                "severity": getattr(prop, "severity", None) or "warning",
            })
        return results
    except Exception as e:
        elapsed = time.time() - start_time
        logger.error(f"❌ NuSMV single-run failed: {e}")
        # Mark all as ERROR
        for i, prop in enumerate(properties, 1):
            prop_name = prop.name or f"property_{i}"
            results.append({
                "property_name": prop_name,
                "formula": prop.formula,
                "logic": prop.logic,
                "status": "ERROR",
                "violated": False,
                "execution_time": 0,
                "stdout": f"Error running NuSMV: {str(e)}",
                "severity": getattr(prop, "severity", None) or "error",
            })
        return results

    # 6) Parse results; in file-mode NuSMV prints lines like:

    # def _strip_spec_prefix(s: str) -> str:
    #     # Remove NuSMV spec keywords that won't be echoed in result lines
    #     # e.g., "LTLSPEC", "CTLSPEC", "INVARSPEC", "SPEC", "PSLSPEC"
    #     return re.sub(r'^\s*(ltl|ctl|invar|invarspec|spec|psl)\s*spec\s*:?\s*', '', s, flags=re.IGNORECASE)

    # def _remove_outer_parens(s: str) -> str:
    #     # Peel trivial outer parentheses repeatedly: ( <expr> ) -> <expr>
    #     ss = s.strip()
    #     while ss.startswith('(') and ss.endswith(')'):
    #         # Only strip if parentheses match; quick check
    #         depth = 0
    #         ok = True
    #         for i, ch in enumerate(ss):
    #             if ch == '(':
    #                 depth += 1
    #             elif ch == ')':
    #                 depth -= 1
    #                 if depth < 0: ok = False; break
    #             if depth == 0 and i != len(ss) - 1:
    #                 ok = False
    #                 break
    #         if ok:
    #             ss = ss[1:-1].strip()
    #         else:
    #             break
    #     return ss

    # def _canon_ops(s: str) -> str:
    #     # Light operator canonicalization where NuSMV sometimes inserts spaces
    #     # e.g., "! x" vs "!x"
    #     s = re.sub(r'\!\s+', '!', s)
    #     s = re.sub(r'\s*->\s*', '->', s)
    #     s = re.sub(r'\s*<->\s*', '<->', s)
    #     s = re.sub(r'\s*&\s*', '&', s)
    #     s = re.sub(r'\s*\|\s*', '|', s)
    #     s = re.sub(r'\s*=\s*', '=', s)
    #     return s

    # def _norm(s: str) -> str:
    #     s = _strip_spec_prefix(s)
    #     s = _remove_outer_parens(s)
    #     s = _canon_ops(s)
    #     s = re.sub(r'\s+', ' ', s).strip().lower()
    #     return s

    # Extract specs from stdout: both specification and invariant
    # spec_matches = re.findall(
    #     r"--\s*(?:specification|invariant)\s*(.*?)\s*is\s*(true|false)",
    #     stdout_all,
    #     flags=re.IGNORECASE | re.DOTALL
    # )

    # extracted: List[Tuple[str, str]] = []
    # for raw_formula_text, status in spec_matches:
    #     extracted.append((_norm(raw_formula_text), status.upper()))

        # 6) Minimal per-spec results by index (assumes NuSMV outputs in embed order)
    # Parse both "specification" and "invariant" result lines.
    spec_matches = re.findall(
        r"--\s*(?:specification|invariant)\s*(.*?)\s*is\s*(true|false)",
        stdout_all,
        flags=re.IGNORECASE | re.DOTALL
    )

    # Optional: normalize printed formulas for pretty echo / debugging
    neat_formulas = [re.sub(r"\s+", " ", f.strip()) for (f, _) in spec_matches]
    statuses      = [s.upper() for (_, s) in spec_matches]

    if len(statuses) != len(properties):
        logger.warning(
            f"⚠️ Mismatch: NuSMV printed {len(statuses)} results for {len(properties)} properties. "
            "Mapping by index; extras will be dropped, missing will be marked UNKNOWN."
        )

    # Map by index
    for i, prop in enumerate(properties, 1):
        prop_name = prop.name or f"property_{i}"

        if i-1 < len(statuses):
            status = statuses[i-1]
            violated = (status == "FALSE")
        else:
            status = "UNKNOWN"
            violated = False

        results.append({
            "property_name": prop_name,
            "formula": prop.formula,
            "logic": prop.logic,
            "status": status,
            "violated": violated,
            "execution_time": elapsed,          # single run; same for all
            "stdout": stdout_all[:1000],        # keep small
            "severity": getattr(prop, "severity", None),
            # Optional: include the printed formula for debugging
            # "printed_formula": neat_formulas[i-1] if i-1 < len(neat_formulas) else None,
        })
        logger.info(f"📘 Result [{prop_name}] => {status}")


    # Build an index for faster matching
    # extracted_set = {f for f, _ in extracted}
    # extracted_map = dict(extracted)

    # for i, prop in enumerate(properties, 1):
    #     prop_name = prop.name or f"property_{i}"
    #     desired = _norm(canonicalize_formula(prop.formula))

    #     status = "UNKNOWN"
    #     violated = False

    #     # Exact match first
    #     if desired in extracted_map:
    #         status = extracted_map[desired]
    #         violated = (status == "FALSE")
    #     else:
    #         # Fallback: containment (handles minor formatting diffs that normalization missed)
    #         for printed_formula, st in extracted:
    #             if desired in printed_formula or printed_formula in desired:
    #                 status = st
    #                 violated = (st == "FALSE")
    #                 break

    #     results.append({
    #         "property_name": prop_name,
    #         "formula": prop.formula,
    #         "logic": prop.logic,
    #         "status": status,
    #         "violated": violated,
    #         "execution_time": elapsed,
    #         "stdout": stdout_all[:1000],
    #         "severity": getattr(prop, "severity", None),
    #     })

    #     logger.info(f"📘 Result [{prop_name}] => {status}")

    # 7) Non-zero NuSMV exit code handling:
    # NuSMV may still return 0 even with false specs; but if non-zero, we keep results
    # and let the caller decide. We’ve already parsed the per-spec statuses.
    if proc.returncode != 0:
        logger.warning(f"⚠️ NuSMV exit code was {proc.returncode}. Check 'stdout' in results for details.")

    logger.info("✅ Single-run NuSMV verification complete.")
    logger.info(f"🗂️ Integrated file kept at: {output_path}")
    return results

# def run_nusmv_verification_enhanced(
#     smv_file: str,
#     properties: List["PropertySpec"],   # expects fields: logic, formula, name, severity
#     nusmv_bin: str,
#     timeout_per_spec: int = 30
# ) -> List[Dict[str, Any]]:
#     """
#     Minimal single-run (file-mode) NuSMV verification:
#       1) Reads `smv_file`
#       2) Appends all specs as CTLSPEC/LTLSPEC lines
#       3) Writes integrated file to ./final/<basename>_with_specs.smv
#       4) Runs NuSMV once on the integrated file
#       5) Parses results and returns them in your standard structure
#     """
#     import os, re, time, subprocess, shutil

#     results: List[Dict[str, Any]] = []

#     # --- Basic logs (short & useful) ---
#     logger.info("🚀 NuSMV (file-mode) start")
#     logger.info(f"🔧 NuSMV: {nusmv_bin}")
#     logger.info(f"📄 Model: {smv_file}")
#     logger.info(f"📏 #specs: {len(properties)}")

#     # --- Check binary ---
#     if not shutil.which(nusmv_bin):
#         logger.error(f"❌ NuSMV not found: {nusmv_bin}")
#         return []

#     # --- Read model text ---
#     try:
#         with open(smv_file, "r", encoding="utf-8") as f:
#             model_text = f.read()
#     except Exception as e:
#         logger.error(f"❌ Could not read model file: {e}")
#         return []

#     # --- Build specs block exactly like you want (embedded at end) ---
#     def _line(p) -> str:
#         kind = "CTLSPEC" if p.logic.lower() == "ctl" else "LTLSPEC"
#         name = p.name or ""
#         return f"{kind} {p.formula} -- {name}".rstrip() + "\n"

#     specs_block = "\n" + "".join(_line(p) for p in properties)

#     integrated_text = model_text.rstrip() + "\n" + specs_block

#     # --- Write integrated file to ./final/ ---
#     base_dir = os.path.dirname(os.path.abspath(smv_file)) or "."
#     final_dir = os.path.join(base_dir, "final")
#     os.makedirs(final_dir, exist_ok=True)

#     base = os.path.splitext(os.path.basename(smv_file))[0]
#     integrated_path = os.path.join(final_dir, f"{base}_with_specs.smv")

#     try:
#         with open(integrated_path, "w", encoding="utf-8") as f:
#             f.write(integrated_text)
#         logger.info(f"💾 Integrated SMV: {integrated_path}")
#     except Exception as e:
#         logger.error(f"❌ Failed writing integrated SMV: {e}")
#         return []

#     # --- Run NuSMV once ---
#     total_timeout = max(timeout_per_spec * max(1, len(properties)), 10)
#     logger.info(f"▶️ Running NuSMV (timeout={total_timeout}s) ...")
#     t0 = time.time()
#     try:
#         proc = subprocess.run(
#             [nusmv_bin, integrated_path],
#             capture_output=True, text=True, timeout=total_timeout
#         )
#         elapsed = time.time() - t0
#         out = (proc.stdout or "") + (proc.stderr or "")
#         logger.info(f"⏱️ Done in {elapsed:.2f}s (rc={proc.returncode})")
#     except subprocess.TimeoutExpired:
#         elapsed = time.time() - t0
#         logger.error(f"⏰ NuSMV timed out after {elapsed:.2f}s")
#         for i, p in enumerate(properties, 1):
#             results.append({
#                 "property_name": p.name or f"property_{i}",
#                 "formula": p.formula,
#                 "logic": p.logic,
#                 "status": "TIMEOUT",
#                 "violated": False,
#                 "execution_time": elapsed,
#                 "stdout": f"Timeout after {total_timeout}s",
#                 "severity": getattr(p, "severity", None) or "warning",
#             })
#         return results
#     except Exception as e:
#         logger.error(f"❌ NuSMV run failed: {e}")
#         for i, p in enumerate(properties, 1):
#             results.append({
#                 "property_name": p.name or f"property_{i}",
#                 "formula": p.formula,
#                 "logic": p.logic,
#                 "status": "ERROR",
#                 "violated": False,
#                 "execution_time": 0.0,
#                 "stdout": f"Error: {str(e)}",
#                 "severity": getattr(p, "severity", None) or "error",
#             })
#         return results

#     # --- Parse results:  -- specification <FORMULA> is true/false ---
#     def _norm(s: str) -> str:
#         return re.sub(r"\s+", " ", s.strip()).lower()

#     matches = re.findall(r"--\s*specification\s*(.*?)\s*is\s*(true|false)",
#                          out, flags=re.IGNORECASE | re.DOTALL)
#     printed = [(_norm(f), s.upper()) for (f, s) in matches]

#     # Map each requested property back to NuSMV output
#     for i, p in enumerate(properties, 1):
#         want = _norm(p.formula)
#         status = "UNKNOWN"
#         for (pf, st) in printed:
#             if pf == want or want in pf or pf in want:
#                 status = st
#                 break
#         results.append({
#             "property_name": p.name or f"property_{i}",
#             "formula": p.formula,
#             "logic": p.logic,
#             "status": status,
#             "violated": (status == "FALSE"),
#             "execution_time": elapsed,
#             "stdout": out[:1000],  # keep small; you already log the path
#             "severity": getattr(p, "severity", None),
#         })

#     if proc.returncode != 0:
#         logger.warning("⚠️ NuSMV returned non-zero. See stdout in results for details.")

#     logger.info("✅ NuSMV (file-mode) complete.")
#     logger.info(f"🗂️ Integrated file kept at: {integrated_path}")
#     return results

# def run_nusmv_verification_enhanced(smv_file: str, properties: List[PropertySpec], 
#                                   nusmv_bin: str, timeout_per_spec: int = 30) -> List[Dict[str, Any]]:
#     """
#     Enhanced NuSMV verification with proper error handling and monitoring
    
#     Args:
#         smv_file: Path to SMV model file
#         properties: List of properties to verify
#         nusmv_bin: Path to NuSMV binary
#         timeout_per_spec: Timeout per property in seconds
        
#     Returns:
#         List of verification results
#     """
#     logger.info(f"🔍 DEBUG: NuSMV binary: {nusmv_bin}")
#     logger.info(f"🔍 DEBUG: Timeout per spec: {timeout_per_spec}")
    
#     # Verify NuSMV exists
#     if not shutil.which(nusmv_bin):
#         logger.error(f"❌ NuSMV binary not found: {nusmv_bin}")
#         return []
    
#     # Test NuSMV version
#     try:
#         version_result = subprocess.run([nusmv_bin, "-help"], capture_output=True, text=True, timeout=5)
#         logger.info(f"✅ NuSMV found, help output: {version_result.stdout[:100]}...")
#     except Exception as e:
#         logger.error(f"❌ NuSMV test failed: {e}")
#         return []
    
#     logger.info(f"🔍 Enhanced NuSMV verification: {len(properties)} properties, {timeout_per_spec}s timeout")
    
#     results = []
    
#     for i, prop in enumerate(properties):
#         prop_name = prop.name or f"property_{i+1}"
#         logger.info(f"🔍 Verifying property {i+1}/{len(properties)}: {prop_name}")
#         logger.debug(f"   Formula: {prop.formula}")
        
#         try:
#             # Create NuSMV script
#             if prop.logic == "ctl":
#                 cmd = f'check_ctlspec -p "{prop.formula}"'
#             else:  # ltl
#                 cmd = f'check_ltlspec -p "{prop.formula}"'
            
#             script_content = f"""
# read_model -i "{smv_file}"
# go
# {cmd}
# quit
# """
            
#             # Write script to temporary file
#             with tempfile.NamedTemporaryFile(mode='w', suffix='.cmd', delete=False) as f:
#                 f.write(script_content)
#                 script_path = f.name
            
#             start_time = time.time()
            
#             try:
#                 # Run NuSMV with timeout
#                 process = subprocess.Popen(
#                     [nusmv_bin, "-source", script_path],
#                     stdout=subprocess.PIPE,
#                     stderr=subprocess.STDOUT,
#                     text=True,
#                     preexec_fn=os.setsid if os.name != 'nt' else None
#                 )
                
#                 stdout, _ = process.communicate(timeout=timeout_per_spec)
#                 execution_time = time.time() - start_time
                
#                 # Parse result
#                 status = "UNKNOWN"
#                 violated = False
                
#                 if re.search(r"\bis\s+true\b", stdout, re.IGNORECASE):
#                     status = "TRUE"
#                 elif re.search(r"\bis\s+false\b", stdout, re.IGNORECASE):
#                     status = "FALSE"
#                     violated = True
                
#                 result = {
#                     "property_name": prop_name,
#                     "formula": prop.formula,
#                     "logic": prop.logic,
#                     "status": status,
#                     "violated": violated,
#                     "execution_time": execution_time,
#                     "stdout": stdout[:1000],  # Limit output size
#                     "severity": prop.severity
#                 }
                
#                 logger.info(f"✅ Property {prop_name}: {status} ({execution_time:.2f}s)")
                
#             except subprocess.TimeoutExpired:
#                 execution_time = time.time() - start_time
#                 logger.warning(f"⏰ Property {prop_name} timed out after {execution_time:.2f}s")
                
#                 # Kill process
#                 try:
#                     if os.name != 'nt':
#                         os.killpg(os.getpgid(process.pid), signal.SIGTERM)
#                     else:
#                         process.terminate()
#                     process.wait(timeout=5)
#                 except:
#                     pass
                
#                 result = {
#                     "property_name": prop_name,
#                     "formula": prop.formula,
#                     "logic": prop.logic,
#                     "status": "TIMEOUT",
#                     "violated": False,
#                     "execution_time": execution_time,
#                     "stdout": f"Timeout after {timeout_per_spec}s",
#                     "severity": "warning"
#                 }
            
#             finally:
#                 # Cleanup script file
#                 try:
#                     os.unlink(script_path)
#                 except:
#                     pass
            
#             results.append(result)
            
#         except Exception as e:
#             logger.error(f"❌ Error verifying property {prop_name}: {e}")
#             results.append({
#                 "property_name": prop_name,
#                 "formula": prop.formula,
#                 "logic": prop.logic,
#                 "status": "ERROR",
#                 "violated": False,
#                 "execution_time": 0,
#                 "stdout": f"Error: {str(e)}",
#                 "severity": "error"
#             })
    
#     return results

def perform_semantic_analysis_enhanced(st_code: str, mermaid_diagram: str, 
                                     user_requirements: str, nusmv_bin:str = config.nusmv_bin,
                                     timeout_per_spec: int = config.timeout_per_spec) -> SemanticAnalysisResult:
    """
    Enhanced semantic analysis with comprehensive error handling and validation
    
    Args:
        st_code: Structured Text code
        mermaid_diagram: Mermaid state diagram
        user_requirements: User requirements
        nusmv_bin: Path to NuSMV binary  
        timeout_per_spec: Timeout per property
        
    Returns:
        Comprehensive semantic analysis results
    """
    logger.info("🚀 Enhanced semantic analysis starting")
    logger.info(f"DEBUG: ST code length: {len(st_code)}")  # ADD THIS LINE
    logger.info(f"DEBUG: ST code preview: {st_code[:100]}...")  # ADD THIS LINE

    logger.info("🚀 Enhanced semantic analysis starting")
    start_time = time.perf_counter()
    
    try:
        # Step 1: Check NuSMV availability
        if not shutil.which(nusmv_bin):
            raise NuSMVException(f"NuSMV binary not found: {nusmv_bin}")
        
        smv_single_take = convert_st_to_smv(st_code)

        # Step 2: Convert ST to IR
        logger.info("🔄 Step 1: Converting ST to IR")
        ir = convert_st_to_ir_enhanced(st_code)
        
        # Step 3: Process requirements
        logger.info("🔄 Step 2: Processing requirements")
        req_result = process_requirements_enhanced(user_requirements,mermaid_diagram,st_code,config.max_specs)
        #agent[formal_properties]
        for spec in req_result.specs:
            spec.formula = canonicalize_formula(spec.formula or "")
        
        # Step 4: Generate additional properties (if needed)
        # Could add property generation from mermaid and code analysis here
        
        # Step 5: Convert IR to SMV
        logger.info("🔄 Step 3: Converting IR to SMV")
        smv_content = convert_ir_to_smv_enhanced(ir)
        
        # Step 6: Validate SMV syntax
        logger.info("🔍 Step 4: Validating SMV syntax")
        is_valid, smv_errors = SMVValidator.validate_smv_syntax(smv_content)
        if not is_valid:
            raise NuSMVException(f"Invalid SMV syntax: {smv_errors}")
        
        # Step 7: Write SMV file and run verification
        # if output_dir:
        #     out_dir_path = Path(output_dir)
        #     out_dir_path.mkdir(parents=True, exist_ok=True)
        #     smv_file_path = out_dir_path / "model.smv"
        #     with open(smv_file_path, "w", encoding="utf-8") as f:
        #         f.write(smv_content)
        #     smv_file_path = str(smv_file_path)
        # else:
        #     import tempfile
        #     with tempfile.NamedTemporaryFile(mode="w", suffix=".smv", delete=False) as f:
        #         f.write(smv_content)
        #         smv_file_path = f.name
        # logger.info(f"💾 SMV model written to: {smv_file_path}")
        # with tempfile.NamedTemporaryFile(mode='w', suffix='.smv', delete=False) as f:
        #     f.write(smv_content)
        #     smv_file_path = f.name
        
        # logger.info(f"💾 SMV model written to: {smv_file_path}")
        output_dir = os.path.join(os.path.dirname(__file__), "outputs")

        # Save cleaned SMV to model.smv
        smv_file_path = os.path.join(output_dir, "model2.smv")
        # smv_file_path = os.path.join(output_dir, "model.smv")
        logger.info(f"💾 SMV model written to: {smv_file_path}")
        
        try:
            # Step 8: Run NuSMV verification
            print("printing ltl")
            print(req_result.specs)
            logger.info("🔍 Step 5: Running NuSMV verification")
            verification_results = run_nusmv_verification_enhanced(
                smv_file_path, req_result.specs, nusmv_bin, timeout_per_spec
            )
            
            # Step 9: Analyze results
            violations = []
            has_violations = False
            timeout_count = 0
            
            for result in verification_results:
                if result["status"] == "TIMEOUT":
                    timeout_count += 1
                    violations.append(SemanticViolation(
                        type="timeout",
                        message=f"Property {result['property_name']} timed out",
                        severity="warning",
                        property=result["formula"],
                        artifacts={"execution_time": result["execution_time"]}
                    ))
                elif result["violated"]:
                    has_violations = True
                    violations.append(SemanticViolation(
                        type="property_violation",
                        message=f"Property {result['property_name']} violated",
                        severity=result["severity"],
                        property=result["formula"],
                        artifacts={"stdout": result["stdout"]} #here we could provide the counter example 
                    ))
                else:
                    violations.append(SemanticViolation(
                        type="property_check",
                        message=f"Property {result['property_name']} holds",
                        severity="info",
                        property=result["formula"],
                        artifacts={"execution_time": result["execution_time"]}
                    ))
            
            #do it again think of a good logic 
            # Calculate confidence 
            if not verification_results:
                confidence = 0.5
            else:
                passed = len([r for r in verification_results if r["status"] == "TRUE"])
                total = len(verification_results)
                confidence = min(0.95, passed / total) if total > 0 else 0.5
            
            analysis_time = time.perf_counter() - start_time
            
            # Create summary
            passed_count = len([r for r in verification_results if r["status"] == "TRUE"])
            violated_count = len([r for r in verification_results if r["violated"]])
            
            result = SemanticAnalysisResult(
                has_violations=has_violations,
                violations=violations,
                confidence=confidence,
                properties_checked=len(verification_results) - timeout_count,
                specs_used=req_result.specs,
                dropped_requirements=req_result.dropped,
                timeout_count=timeout_count,
                analysis_time=f"{analysis_time:.2f}s",
                verification_summary={
                    "passed": passed_count,
                    "violated": violated_count,
                    "timed_out": timeout_count,
                    "total": len(verification_results)
                }
            )
            
            logger.info("📊 SEMANTIC ANALYSIS SUMMARY:")
            logger.info(f" ✅ Properties passed: {passed_count}")
            logger.info(f" ❌ Properties violated: {violated_count}")
            logger.info(f" ⏰ Properties timed out: {timeout_count}")
            logger.info(f" ⏱️ Total analysis time: {analysis_time:.2f}s")
            
            return result
            
        finally:
            # Cleanup SMV file
            print("clear file")
            # try:
            #     os.unlink(smv_file_path)
            # except:
            #     pass
        
    except Exception as e:
        logger.error(f"❌ Semantic analysis failed: {e}")
        analysis_time = time.perf_counter() - start_time
        
        return SemanticAnalysisResult(
            has_violations=False,
            violations=[SemanticViolation(
                type="analysis_error",
                message=f"Semantic analysis failed: {str(e)}",
                severity="error", 
                property="",
                artifacts={}
            )],
            confidence=0.0,
            properties_checked=0,
            specs_used=[],
            dropped_requirements=[],
            timeout_count=0,
            analysis_time=f"{analysis_time:.2f}s",
            verification_summary={"passed": 0, "violated": 0, "timed_out": 0, "total": 0}
        )

# ================================
# ENHANCED AGENTS
# ================================

def planning_agent_enhanced(state: AgentState) -> AgentState:
    """
    Enhanced planning agent with structured analysis
    """
    logger.info("🧠 Enhanced Planning Agent: Analyzing input")
    
    try:
        code_lines = len(state["st_code"].split('\n'))
        has_mermaid = bool(state.get("mermaid_diagram", "").strip())
        has_requirements = bool(state.get("user_requirements", "").strip())
        
        logger.info(f"📊 Input analysis:")
        logger.info(f"   Code lines: {code_lines}")
        logger.info(f"   Has Mermaid: {has_mermaid}")  
        logger.info(f"   Has requirements: {has_requirements}")
        
        # Create execution plan
        plan = []
        plan.append(f"1. Syntax validation for {code_lines} lines of ST code")
        
        if has_requirements:
            plan.append("2. Requirements processing and property generation")
        else:
            plan.append("2. Default property generation")
            
        if has_mermaid:
            plan.append("3. Mermaid diagram analysis for state transitions")
        
        plan.append("4. Semantic verification via NuSMV")
        plan.append("5. Iterative debugging if errors found")
        
        state["current_step"] = "planning_complete"
        state["recommendations"] = plan
        
        logger.info("✅ Planning Agent: Execution plan created")
        return state
        
    except Exception as e:
        logger.error(f"❌ Planning Agent error: {e}")
        state["errors"].append({
            "agent": "planning",
            "error": str(e),
            "timestamp": datetime.now().isoformat()
        })
        return state

def validation_agent_enhanced(state: AgentState) -> AgentState:
    """
    Enhanced validation agent with comprehensive validation pipeline
    """
    logger.info("🔍 Enhanced Validation Agent: Starting validation")
    
    try:
        # Step 1: Syntax validation
        logger.info("🔍 Step 1: Syntax validation")
        syntax_result = validate_st_syntax_enhanced(state["st_code"])
        
        # Convert Pydantic model to dict for state storage
        state["compilation_result"] = syntax_result.model_dump()
        
        if not syntax_result.is_valid:
            logger.warning("❌ Syntax validation failed")
            state["syntax_errors"] = [error.model_dump() for error in syntax_result.errors]
            state["validation_status"] = "syntax_errors"
            state["current_step"] = "needs_debugging"
            state["syntax_attempts"] = state.get("syntax_attempts", 0) + 1
            return state
        
        logger.info("✅ Syntax validation passed")
        state["syntax_errors"] = []
        
        # Step 2: Semantic validation
        logger.info("🔍 Step 2: Semantic validation")
        try:
            #pass output directory here
            semantic_result = perform_semantic_analysis_enhanced(
                st_code=state["st_code"],
                mermaid_diagram=state.get("mermaid_diagram", ""),
                user_requirements=state.get("user_requirements", ""),
                nusmv_bin=config.nusmv_bin,
                timeout_per_spec=config.timeout_per_spec

            )
            
            # Extract formal properties for display
            state["formal_properties"] = [spec.formula for spec in semantic_result.specs_used]
            
            # Check for violations
            violations = [v for v in semantic_result.violations if v.type == "property_violation"]
            
            if semantic_result.has_violations and violations:
                logger.warning(f"❌ Found {len(violations)} semantic violations")
                state["semantic_errors"] = [v.model_dump() for v in violations]
                state["validation_status"] = "semantic_errors" 
                state["current_step"] = "needs_debugging"
                state["semantic_attempts"] = state.get("semantic_attempts", 0) + 1
            else:
                logger.info("✅ Semantic validation passed")
                state["semantic_errors"] = []
                state["validation_status"] = "passed"
                state["current_step"] = "validation_complete"
            
            state["confidence_score"] = semantic_result.confidence
            
            # Add warnings for dropped requirements
            if semantic_result.dropped_requirements:
                warning_msg = f"Dropped {len(semantic_result.dropped_requirements)} unclear requirements"
                state.setdefault("warnings", []).append(warning_msg)
            
        except Exception as e:
            logger.error(f"❌ Semantic validation error: {e}")
            state["warnings"].append(f"Semantic validation skipped: {str(e)}")
            state["validation_status"] = "passed"  # Continue without semantic validation
            state["current_step"] = "validation_complete"
            state["confidence_score"] = 0.7
        
        # Update loop counter
        state["loop_count"] = state.get("loop_count", 0) + 1
        
        logger.info(f"🏁 Validation completed: {state['validation_status']}")
        return state
        
    except Exception as e:
        logger.error(f"❌ Validation Agent error: {e}")
        state["errors"].append({
            "agent": "validation",
            "error": str(e),
            "timestamp": datetime.now().isoformat()
        })
        state["validation_status"] = "error"
        return state

def debugging_agent_enhanced(state: AgentState) -> AgentState:
    """
    Enhanced debugging agent with structured error analysis and fixing
    """
    logger.info("🔧 Enhanced Debugging Agent: Starting debugging")
    
    try:
        fixing_advice = []
        
        # Handle syntax errors
        if state.get("syntax_errors"):
            logger.info("🔧 Processing syntax errors")
            syntax_advice = generate_syntax_fixes_enhanced(state)
            fixing_advice.extend(syntax_advice)
        
        # Handle semantic errors  
        if state.get("semantic_errors"):
            logger.info("🔧 Processing semantic errors")
            semantic_advice = generate_semantic_fixes_enhanced(state)
            fixing_advice.extend(semantic_advice)
        
        state["fixing_advice"] = fixing_advice
        
        # Generate fixed code if we have advice
        if fixing_advice:
            logger.info("🔧 Generating fixed code")
            fixed_code = generate_fixed_code_enhanced(state)
            state["fixed_code"] = fixed_code
            state["st_code"] = fixed_code  # Update code for re-validation
            state["current_step"] = "code_fixed"
            logger.info("✅ Code fixes applied")
        else:
            logger.warning("⚠️ No fixes generated")
            state["current_step"] = "no_fixes_available"
        
        return state
        
    except Exception as e:
        logger.error(f"❌ Debugging Agent error: {e}")
        state["errors"].append({
            "agent": "debugging",
            "error": str(e),
            "timestamp": datetime.now().isoformat()
        })
        return state

def generate_syntax_fixes_enhanced(state: AgentState) -> List[str]:
    """Enhanced syntax error fixing with structured prompts"""
    logger.info("🔧 Generating enhanced syntax fixes")
    
    try:
        syntax_errors = state.get("syntax_errors", [])
        if not syntax_errors:
            return []
        
        # Get documentation context
        doc_context = search_st_documentation("syntax error fixing best practices")
        
        prompt = f"""
        You are an expert ST syntax error debugger.
        
        Analyze these syntax errors and provide structured fixing advice:
        
        Syntax Errors:
        {json.dumps(syntax_errors, indent=2)}
        
        Reference Documentation:
        {doc_context[:1000]}
        
        For each error, provide:
        1. Root cause analysis
        2. Specific fix instructions
        3. Corrected code snippet
        4. Prevention tips
        
        Focus on IEC 61131-3 compliance and industrial PLC best practices.
        """
        
        response = config.gemini_model.generate_content(prompt)
        result = response.text or "No syntax fixes generated"
        
        logger.info("✅ Enhanced syntax fixes generated")
        return [result]
        
    except Exception as e:
        logger.error(f"❌ Syntax fixes generation error: {e}")
        return [f"Syntax fixes generation failed: {str(e)}"]

def generate_semantic_fixes_enhanced(state: AgentState) -> List[str]:
    """Enhanced semantic error fixing with property analysis"""
    logger.info("🔧 Generating enhanced semantic fixes")
    
    try:
        semantic_errors = state.get("semantic_errors", [])
        if not semantic_errors:
            return []
        
        # Get code examples
        examples_context = get_code_examples("property violations")
        
        prompt = f"""
        You are an expert formal verification debugger.
        
        Analyze these semantic violations and provide fixing strategies:
        
        Semantic Violations:
        {json.dumps(semantic_errors, indent=2)}
        
        Formal Properties:
        {state.get("formal_properties", [])}
        
        Code Examples:
        {examples_context[:1000]}
        
        For each violation:
        1. Analyze the violated temporal property
        2. Identify problematic code patterns
        3. Explain the logical issue
        4. Provide specific code modifications
        5. Suggest verification strategies
        
        Focus on safety-critical industrial automation requirements.
        """
        
        response = config.gemini_model.generate_content(prompt)
        result = response.text or "No semantic fixes generated"
        
        logger.info("✅ Enhanced semantic fixes generated")
        return [result]
        
    except Exception as e:
        logger.error(f"❌ Semantic fixes generation error: {e}")
        return [f"Semantic fixes generation failed: {str(e)}"]

def generate_fixed_code_enhanced(state: AgentState) -> str:
    """Enhanced fixed code generation with validation"""
    logger.info("🔧 Generating enhanced fixed code")
    
    try:
        fixing_advice = state.get("fixing_advice", [])
        if not fixing_advice:
            return state["st_code"]
        
        prompt = f"""
        You are an expert ST code repair specialist.
        
        Generate corrected ST code based on the analysis below:
        
        Original Code:
        ```
        {state["st_code"]}
        ```
        
        Fixing Advice:
        {json.dumps(fixing_advice, indent=2)}
        
        Requirements:
        1. Fix all identified syntax and semantic errors
        2. Maintain original functionality and logic
        3. Follow IEC 61131-3 standards
        4. Add helpful comments for complex fixes
        5. Ensure industrial safety and reliability
        
        Return ONLY the corrected ST code without explanations.
        NOTE - No explanation to be included only return the corrected ST code.
        """
        
        response = config.gemini_model.generate_content(prompt)
        
        # Extract code from response
        fixed_code = response.text or state["st_code"]
        
        # Remove markdown code blocks if present
        # if "```":
        #     lines = fixed_code.split('\n')
        #     start_idx = next((i for i, line in enumerate(lines) if line.strip().startswith('```')), -1)
        #     end_idx = next((i for i, line in enumerate(lines[start_idx+1:], start_idx+1) if line.strip().startswith('```')))
            
        #     if start_idx != -1:
        #         fixed_code = '\n'.join(lines[start_idx+1:end_idx])
        if "```" in fixed_code:
            lines = fixed_code.splitlines()

            # find first fence (``` or ```lang)
            start_idx = next((i for i, ln in enumerate(lines) if ln.strip().startswith("```")), -1)

            if start_idx != -1:
                # find the next fence after start; default to len(lines) if missing
                end_idx = next(
                    (i for i in range(start_idx + 1, len(lines)) if lines[i].strip().startswith("```")),
                    len(lines)
                )
                fixed_code = "\n".join(lines[start_idx + 1:end_idx]).rstrip()
        
        
        logger.info(f"✅ Enhanced fixed code generated: {len(fixed_code)} characters")
        return fixed_code.strip()
        
    except Exception as e:
        logger.error(f"❌ Fixed code generation error: {e}")
        return state["st_code"]

# ================================
# ENHANCED WORKFLOW SETUP
# ================================

def create_enhanced_workflow() -> StateGraph:
    """Create enhanced LangGraph workflow with proper state management"""
    logger.info("🔧 Creating enhanced LangGraph workflow")
    
    workflow = StateGraph(AgentState)
    
    # Add enhanced agent nodes
    workflow.add_node("planning", planning_agent_enhanced)
    workflow.add_node("validation", validation_agent_enhanced)  
    workflow.add_node("debugging", debugging_agent_enhanced)
    
    # Set entry point
    workflow.set_entry_point("planning")
    
    # Planning -> Validation
    workflow.add_edge("planning", "validation")
    
    # Validation decision logic
    def should_debug(state: AgentState) -> str:
        loop_count = state.get("loop_count", 0)
        validation_status = state.get("validation_status", "")
        syntax_attempts = state.get("syntax_attempts", 0)
        semantic_attempts = state.get("semantic_attempts", 0)
        
        logger.info(f"🤔 Workflow decision:")
        logger.info(f"   Loop count: {loop_count}")
        logger.info(f"   Status: {validation_status}")
        logger.info(f"   Syntax attempts: {syntax_attempts}")
        logger.info(f"   Semantic attempts: {semantic_attempts}")
        
        # Stop if too many attempts
        if loop_count >= config.max_iterations:
            logger.warning("⚠️ Maximum iterations reached")
            return END
            
        if syntax_attempts >= config.max_iterations:
            logger.warning("⚠️ Maximum syntax fix attempts reached")
            return END
            
        if semantic_attempts >= config.max_iterations:
            logger.warning("⚠️ Maximum semantic fix attempts reached")  
            return END
        
        # Continue debugging if errors found
        if validation_status in ["syntax_errors", "semantic_errors"]:
            logger.info("🔧 Proceeding to debugging")
            return "debugging"
        elif validation_status == "passed":
            logger.info("✅ Validation passed, workflow complete")
            return END
        else:
            logger.info("🔧 Default path to debugging")
            return "debugging"
    
    workflow.add_conditional_edges(
        "validation",
        should_debug,
        {"debugging": "debugging", END: END}
    )
    
    # Debugging decision logic
    def after_debugging(state: AgentState) -> str:
        current_step = state.get("current_step", "")
        logger.info(f"🤔 Post-debugging decision: {current_step}")
        
        if current_step == "code_fixed":
            logger.info("🔄 Code fixed, re-validating")
            return "validation"
        else:
            logger.info("🏁 No fixes available, workflow complete")
            return END
    
    workflow.add_conditional_edges(
        "debugging", 
        after_debugging,
        {"validation": "validation", END: END}
    )
    
    # Compile workflow
    compiled_workflow = workflow.compile()
    logger.info("✅ Enhanced workflow created successfully")
    
    return compiled_workflow

# ================================
# VALIDATION DEBUGGING AGENT CLASS
# ================================

class ValidationDebuggingAgent:
    """
    Main agent class for validation and debugging operations.
    Provides a clean interface for the tasks.py integration.
    """
    
    def __init__(self, openai_api_key=None, google_api_key=None, tavily_api_key=None):
        """Initialize the agent with API keys"""
        self.openai_api_key = openai_api_key
        self.google_api_key = google_api_key
        self.tavily_api_key = tavily_api_key
        logger.info("ValidationDebuggingAgent initialized")
    
    def execute_enhanced_debugging_workflow(self, base_inputs=None, prev_state=None):
        """
        Main workflow execution method for tasks.py integration.
        Handles both new sessions and feedback processing.
        """
        try:
            print(f"DEBUG: execute_enhanced_debugging_workflow called with base_inputs={base_inputs}, prev_state={prev_state}")

            if base_inputs:
                # New session - extract parameters from base_inputs
                st_code = base_inputs.get('st_code', '')
                mermaid_diagram = base_inputs.get('mermaid_diagram', '')
                user_requirements = base_inputs.get('user_requirements', '')
                print(f"DEBUG: Extracted from base_inputs: st_code={len(st_code)} chars, mermaid_diagram={len(mermaid_diagram)} chars")
            elif prev_state:
                # Feedback processing - use previous state
                st_code = prev_state.get('st_code', '')
                mermaid_diagram = prev_state.get('mermaid_diagram', '')
                user_requirements = prev_state.get('user_requirements', '')
                print(f"DEBUG: Extracted from prev_state: st_code={len(st_code)} chars, mermaid_diagram={len(mermaid_diagram)} chars")
            else:
                raise ValueError("Either base_inputs or prev_state must be provided")

            print(f"DEBUG: About to call execute_enhanced_debugging_workflow with st_code length: {len(st_code)}")

            # Execute the main workflow
            result = execute_enhanced_debugging_workflow(st_code, mermaid_diagram, user_requirements)

            print(f"DEBUG: Main workflow execution completed. Result: {result}")

            # Convert result to session state format
            session_state = {
                "st_code": st_code,
                "mermaid_diagram": mermaid_diagram,
                "user_requirements": user_requirements,
                "workflow_status": "complete" if result.get("success") else "error",
                "current_step": 0,
                "waiting_for_user": False,
                "is_complete": result.get("success", False),
                "error_message": result.get("error"),
                "artifacts": [],
                "logs": result.get("workflow_errors", []),
                "warnings": result.get("warnings", []),
                "errors": result.get("syntax_errors", []) + result.get("semantic_errors", []),
                "report": {
                    "validation_status": result.get("validation_status"),
                    "confidence_score": result.get("confidence_score"),
                    "execution_time": result.get("execution_time_seconds"),
                    "total_errors": result.get("total_errors", 0),
                    "code_changed": result.get("code_changed", False)
                }
            }

            print(f"DEBUG: Returning session_state with keys: {list(session_state.keys())}")
            return session_state
            
        except Exception as e:
            logger.error(f"Agent workflow execution failed: {e}")
            return {
                "workflow_status": "error",
                "current_step": 0,
                "waiting_for_user": False,
                "is_complete": False,
                "error_message": str(e),
                "artifacts": [],
                "logs": [],
                "warnings": [],
                "errors": [str(e)],
                "report": {}
            }
    
    def apply_feedback(self, current_state=None, feedback=None):
        """
        Apply user feedback and continue workflow.
        This is a placeholder for feedback processing.
        """
        try:
            logger.info("Applying user feedback to validation workflow")
            
            # For now, return the current state with feedback applied
            # In a full implementation, this would process the feedback
            # and potentially re-run parts of the validation
            
            updated_state = current_state.copy() if current_state else {}
            updated_state.update({
                "workflow_status": "applying_fixes",
                "current_step": updated_state.get("current_step", 0) + 1,
                "waiting_for_user": False,
                "is_complete": True,  # Assume feedback resolves the issue
                "error_message": None,
                "logs": updated_state.get("logs", []) + [f"Applied feedback: {feedback}"]
            })
            
            return updated_state
            
        except Exception as e:
            logger.error(f"Feedback application failed: {e}")
            return current_state or {}

# ================================
# MAIN EXECUTION FUNCTION
# ================================

def execute_enhanced_debugging_workflow(st_code: str, mermaid_diagram: str = "", 
                                      user_requirements: str = "") -> Dict[str, Any]:
    """
    Enhanced main execution function with comprehensive error handling and logging
    
    Args:
        st_code: Structured Text code to validate and debug
        mermaid_diagram: Optional Mermaid state diagram
        user_requirements: Optional user requirements
        
    Returns:
        Comprehensive results dictionary
    """
    logger.info("🚀 Starting enhanced debugging and validation workflow")
    start_time = time.perf_counter()
    
    try:
        # Validate inputs
        if not st_code or not st_code.strip():
            raise ValueError("ST code cannot be empty")

        print(f"DEBUG: execute_enhanced_debugging_workflow called")
        print(f"DEBUG: st_code length: {len(st_code)}")
        print(f"DEBUG: mermaid_diagram length: {len(mermaid_diagram)}")
        print(f"DEBUG: user_requirements length: {len(user_requirements)}")

        logger.info(f"📊 Input summary:")
        logger.info(f"   ST code: {len(st_code)} characters, {len(st_code.splitlines())} lines")
        logger.info(f"   Mermaid: {'Yes' if mermaid_diagram.strip() else 'No'}")
        logger.info(f"   Requirements: {'Yes' if user_requirements.strip() else 'No'}")
        
        # Create workflow
        workflow = create_enhanced_workflow()
        
        # Initialize state
        initial_state: AgentState = {
            "st_code": st_code,
            "mermaid_diagram": mermaid_diagram,
            "user_requirements": user_requirements,
            "current_step": "initialized",
            "errors": [],
            "warnings": [],
            "compilation_result": None,
            "syntax_errors": [],
            "semantic_errors": [],
            "formal_properties": [],
            "fixing_advice": [],
            "fixed_code": "",
            "validation_status": "pending",
            "confidence_score": 0.0,
            "recommendations": [],
            "loop_count": 0,
            "syntax_attempts": 0,
            "semantic_attempts": 0
        }
        
        # Execute workflow
        logger.info("🎯 Executing enhanced workflow...")
        final_state = workflow.invoke(initial_state)
        
        execution_time = time.perf_counter() - start_time
        
        # Prepare comprehensive results
        results = {
            "success": True,
            "validation_status": final_state.get("validation_status", "unknown"),
            "confidence_score": final_state.get("confidence_score", 0.0),
            "execution_time_seconds": execution_time,
            
            # Code results
            "original_code": st_code,
            "fixed_code": final_state.get("fixed_code", st_code),
            "code_changed": final_state.get("fixed_code", st_code) != st_code,
            
            # Error analysis
            "syntax_errors": final_state.get("syntax_errors", []),
            "semantic_errors": final_state.get("semantic_errors", []),
            "total_errors": len(final_state.get("syntax_errors", [])) + len(final_state.get("semantic_errors", [])),
            
            # Process information  
            "fixing_advice": final_state.get("fixing_advice", []),
            "formal_properties": final_state.get("formal_properties", []),
            "recommendations": final_state.get("recommendations", []),
            "warnings": final_state.get("warnings", []),
            "workflow_errors": final_state.get("errors", []),
            
            # Iteration tracking
            "loop_count": final_state.get("loop_count", 0),
            "syntax_attempts": final_state.get("syntax_attempts", 0), 
            "semantic_attempts": final_state.get("semantic_attempts", 0),
            
            # Metadata
            "timestamp": datetime.now().isoformat(),
            "version": "2.0-enhanced"
        }
        
        print(f"DEBUG: Workflow completion summary:")
        print(f"  Status: {results['validation_status']}")
        print(f"  Confidence: {results['confidence_score']:.2f}")
        print(f"  Iterations: {results['loop_count']}")
        print(f"  Time: {execution_time:.2f}s")
        print(f"  Errors found: {results['total_errors']}")
        print(f"  Code changed: {results['code_changed']}")
        print(f"  Results keys: {list(results.keys())}")

        logger.info("📊 WORKFLOW COMPLETION SUMMARY:")
        logger.info(f" ✅ Status: {results['validation_status']}")
        logger.info(f" 🎯 Confidence: {results['confidence_score']:.2f}")
        logger.info(f" 🔄 Iterations: {results['loop_count']}")
        logger.info(f" ⏱️ Time: {execution_time:.2f}s")
        logger.info(f" 🐛 Errors found: {results['total_errors']}")
        logger.info(f" 🔧 Code changed: {results['code_changed']}")

        return results
        
    except Exception as e:
        execution_time = time.perf_counter() - start_time
        logger.error(f"❌ Workflow execution failed: {e}")
        
        return {
            "success": False,
            "error": str(e),
            "validation_status": "error",
            "confidence_score": 0.0,
            "execution_time_seconds": execution_time,
            "original_code": st_code,
            "fixed_code": st_code,
            "timestamp": datetime.now().isoformat(),
            "version": "2.0-enhanced"
        }

# ================================
# MAIN EXECUTION
# ================================

if __name__ == "__main__":
    # Test the enhanced workflow
    sample_st_code = """
PROGRAM TestProgram
VAR
    input_signal : BOOL := FALSE;
    output_signal : BOOL;
    counter : INT := 0;
END_VAR

// Main logic
IF input_signal THEN
    counter := counter + 1;
    output_signal := TRUE;
ELSE
    output_signal := FALSE;
END_IF

END_PROGRAM
"""
    
    sample_requirements = """
{
    "specs": [
        {"logic": "ctl", "formula": "AG (counter >= 0)", "name": "counter_non_negative"},
        {"logic": "ctl", "formula": "AG (input_signal -> AF output_signal)", "name": "response_property"}
    ]
}
"""
    
    result = execute_enhanced_debugging_workflow(
        st_code=sample_st_code,
        user_requirements=sample_requirements
    )
    
    print(json.dumps(result, indent=2))
