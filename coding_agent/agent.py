"""
PLC Coding Multi-Agent System using LangGraph
Description: A multi-agent system for generating PLC code with confidence scoring
Based on IEC 61131-3 standards and best practices
Modified to generate ST first, then offer conversion to other languages
"""
import sys
import os
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import json
import asyncio
import time
from pathlib import Path
from typing import Dict, List, Any, Optional, Literal, TypedDict, Annotated
from dataclasses import dataclass
from enum import Enum
from datetime import datetime
from time import asctime

# --- Logging setup (added) ---
import logging
from logging.handlers import RotatingFileHandler
from functools import wraps


# make changes for the human messages and AI messages

def _setup_logger() -> logging.Logger:
    logger = logging.getLogger("coding_agent")
    if logger.handlers:
        return logger  # prevent duplicate handlers on reruns

    logger.setLevel(logging.INFO)

    # Create logs directory if it doesn't exist
    logs_dir = Path(__file__).parent.parent / "logs"
    logs_dir.mkdir(exist_ok=True)

    # File handler (rotating)
    log_file = logs_dir / "coding_agent.log"
    fh = RotatingFileHandler(log_file, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    fh.setLevel(logging.INFO)

    # Console handler
    ch = logging.StreamHandler()
    ch.setLevel(logging.INFO)

    fmt = logging.Formatter(
        "%(asctime)s | %(levelname)s | %(name)s | %(funcName)s:%(lineno)d | %(message)s"
    )
    fh.setFormatter(fmt)
    ch.setFormatter(fmt)

    logger.addHandler(fh)
    logger.addHandler(ch)

    # Prevent propagation to root logger to avoid conflicts
    logger.propagate = False
    return logger

logger = _setup_logger()

def log_call(name: Optional[str] = None):
    """Decorator to log function entry, exit, duration, and exceptions."""
    def deco(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            call_name = name or func.__name__
            logger.info(f"[ENTER] {call_name}")
            start = time.time()
            try:
                result = func(*args, **kwargs)
                duration = (time.time() - start) * 1000.0
                logger.info(f"[EXIT]  {call_name} | {duration:.1f} ms")
                return result
            except Exception:
                logger.exception(f"[ERROR] {call_name} failed")
                raise
        return wrapper
    return deco
# --- End logging setup ---

# LangGraph and LangChain imports
from langgraph.graph import StateGraph, MessagesState, START, END


# To one of these alternatives:
# Option 1: Try this first
try:
    from langgraph.types import Command
except ImportError:
    try:
        # Option 2: Alternative location
        from langgraph.graph import Command
    except ImportError:
        # Option 3: Direct from langgraph
        from langgraph import Command

# External API clients
from groq import Groq
from tavily import TavilyClient

# Streamlit for frontend
# import streamlit as st

# Environment setup
from dotenv import load_dotenv
load_dotenv()
logger.info("Environment variables loaded (keys not logged).")

import google.generativeai as genai
print("Entered coding agent")

from coding_agent.industrial_search_code import search_plc_documents  # <-- new

class PLCLanguage(Enum):
    """Supported PLC Programming Languages based on IEC 61131-3"""
    STRUCTURED_TEXT = "ST"
    LADDER_LOGIC = "LD"
    FUNCTION_BLOCK = "FBD" 
    INSTRUCTION_LIST = "IL"
    SEQUENTIAL_FUNCTION_CHART = "SFC"

@dataclass
class PLCRequest:
    """Input structure for PLC coding request"""
    manufacturer: str
    state_diagram: str  # Mermaid state diagram code
    plc_language: PLCLanguage
    metadata: Dict[str, Any]  # JSON metadata

@dataclass
class CodeBlock:
    """Generated code block with confidence score"""
    code: str
    confidence: float
    explanation: str
    source_reference: str

@dataclass
class PLCCodeOutput:
    """Final output with code blocks and overall confidence"""
    code_blocks: List[CodeBlock]
    overall_confidence: float
    metadata: Dict[str, Any]
    original_language: PLCLanguage

class AgentState(TypedDict):
    """State management for the multi-agent system"""
    request: PLCRequest
    deep_search_results: Dict[str, Any]
    rag_results: Dict[str, Any]
    generated_code: List[CodeBlock]
    confidence_scores: Dict[str, float]
    messages: List[Any]
    current_agent: str
    final_output: Optional[PLCCodeOutput]
    conversion_target: Optional[PLCLanguage]
    converted_code: Optional[List[CodeBlock]]
    complete_code:str

# class DeepSearchAgent:
#     """Agent for deep internet research using Gemini"""
#     ...
# (intentionally kept commented as in original)

# class DeepSearchAgent:
class DeepSearchAgent:
    """Context-aware deep PLC search using Gemini (single model, single shot)."""

    @log_call()
    def __init__(self):
        genai.configure(api_key=os.getenv("GOOGLE_API_KEY"))
        self.gemini_model = genai.GenerativeModel("gemini-2.5-flash")
        logger.info("DeepSearchAgent initialized with Gemini 2.5 Flash.")

#    @log_call()
#     def search_plc_resources(self, req: PLCRequest) -> Dict[str, Any]:
#         #Change the docstring 
#         """
#         Returns ONLY these five sections, tailored to the given context:
#           1) manufacturer_requirements
#           2) language_best_practices
#           3) iec_61131_3_for_manufacturer
#           4) common_patterns_and_snippets
#           5) safety_and_operational_constraints
#         """
#         try:
#             logger.info(f"Deep search for manufacturer='{req.manufacturer}', lang='{req.plc_language.value}'")
#             prompt = f"""
# You are an expert PLC programmer with deep IEC 61131-3 knowledge.
# Use the provided context (state diagram + metadata) to tailor guidance.
# Be specific to the manufacturer and the selected PLC language.
# No filler. No generic advice that ignores context.

# CONTEXT
# -------
# MANUFACTURER: {req.manufacturer}
# PLC LANGUAGE: {req.plc_language}

# STATE DIAGRAM (Mermaid):
# {req.state_diagram}
# ADDITIONAL METADATA (JSON):
# {json.dumps(req.metadata, indent=2)}
# OUTPUT FORMAT (STRICT JSON)
# ---------------------------
# Return STRICT JSON with EXACTLY these keys:

# - "manufacturer_requirements": string[] 
#   // {req.manufacturer} PLC systems and their specific programming requirements (config, tasks/scan, timers, function blocks, libraries, vendor quirks).

# - "language_best_practices": string[]
#   // Best practices and standards for {req.plc_language} relevant to THIS problem (naming, types, state encoding, timers, error handling).

# - "iec_61131_3_for_manufacturer": string[]
#   // IEC 61131-3 compliance requirements as they apply to {req.manufacturer} in THIS context.

# - "common_patterns_and_snippets": object
#   // Include compact examples AND code for {req.plc_language} ONLY as needed for THIS problem.
#   // Keys inside this object MUST be:
#   //   "patterns": string[]
#   //   "snippets": string[]   // each item is a short code block as a single string

# - "safety_and_operational_constraints": string[]
#   // Safety considerations, interlocks, failure modes, watchdogs, reset policies, timeouts, startup/shutdown sequencing tied to the provided context.

# Ensure every bullet references or is justified by the provided state diagram and metadata.
# Do NOT add any extra top-level keys.
# """
#             resp = self.gemini_model.generate_content(prompt)
#             text = resp.text or "{}"
#             start, end = text.find("{"), text.rfind("}")
#             parsed = json.loads(text[start:end+1]) if start != -1 and end != -1 else {"_raw": text}

#             allowed = {
#                 "manufacturer_requirements",
#                 "language_best_practices",
#                 "iec_61131_3_for_manufacturer",
#                 "common_patterns_and_snippets",
#                 "safety_and_operational_constraints",
#             }
#             if isinstance(parsed, dict):
#                 pruned = {k: v for k, v in parsed.items() if k in allowed}
#             else:
#                 pruned = {"_raw": text}

#             logger.debug(f"Deep guidance keys: {list(pruned.keys())}")
#             return {
#                 "request": {
#                     "manufacturer": req.manufacturer,
#                     "plc_language": req.plc_language,
#                 },
#                 "search_quality":"high",
#                 "deep_guidance": pruned,
#                 "source": "gemini_deep_search",
#             }

#         except Exception as e:
#             logger.exception("DeepSearchAgent.search_plc_resources failed")
#             return {
#                 "error": str(e),
#                 "source": "gemini_deep_search",
#             }
    @log_call()
    def search_plc_resources(self, req: PLCRequest) -> Dict[str, Any]:
        """
        Delegates to industrial_search.search_plc_documents(req)
        and normalizes the output to your existing deep_search schema.
        """
        try:
            logger.info(f"Deep search for manufacturer='{req.manufacturer}', lang='{req.plc_language.value}'")

            # Force ST if your node wants it; your deep_search_node already does that upstream
            # req.plc_language = PLCLanguage.STRUCTURED_TEXT

            out = search_plc_documents(req)  # <-- call the external module

            # Expecting:
            # out = {
            #   "request": {"manufacturer": ..., "plc_language": ...},
            #   "search_quality": "high"/"medium"/"low",
            #   "deep_guidance": {STRICT JSON keys},
            #   "source": "industrial_search_v1",
            #   "debug": {...}
            # }

            deep_guidance = out.get("deep_guidance", {}) if isinstance(out, dict) else {}

            allowed = {
                "manufacturer_requirements",
                "language_best_practices",
                "iec_61131_3_for_manufacturer",
                "common_patterns_and_snippets",
                "safety_and_operational_constraints",
                "references",
            }
            if isinstance(deep_guidance, dict):
                pruned = {k: v for k, v in deep_guidance.items() if k in allowed}
            else:
                pruned = {"_raw": str(deep_guidance)}

            logger.debug(f"Deep guidance keys: {list(pruned.keys())}")

            return {
                "request": {
                    "manufacturer": getattr(req, "manufacturer", None),
                    "plc_language": getattr(req.plc_language, "value", getattr(req, "plc_language", None)),
                },
                "search_quality": out.get("search_quality", "medium"),
                "deep_guidance": pruned,
                "source": out.get("source", "gemini_deep_search"),
            }

        except Exception as e:
            logger.exception("DeepSearchAgent.search_plc_resources failed")
            return {
                "error": str(e),
                "source": "gemini_deep_search",
            }


class RAGAgent:
    """Agent for RAG-based knowledge retrieval using Tavily"""
    
    @log_call()
    def __init__(self):
        self.tavily_client = TavilyClient(api_key=os.getenv("TAVILY_API_KEY"))
        logger.info("RAGAgent initialized with Tavily client.")

    @log_call()
    def retrieve_plc_documentation(self, manufacturer: str, plc_language: str, metadata: Dict) -> Dict[str, Any]:
        """
        Retrieve relevant PLC documentation and code examples using Tavily Search
        """
        try:
            logger.info(f"RAG retrieval: manufacturer='{manufacturer}', lang='{plc_language}'")
            queries = [
                f"{manufacturer} PLC {plc_language} programming guide",
                f"IEC 61131-3 {plc_language} examples {manufacturer}",
                f"{plc_language} best practices industrial automation"
            ]
            
            all_results = []
            for query in queries:
                logger.debug(f"Tavily query: {query}")
                response = self.tavily_client.search(
                    query=query,
                    search_depth="advanced",
                    max_results=3
                )
                all_results.extend(response.get("results", []))
            
            context = self.tavily_client.get_search_context(
                query=f"{manufacturer} {plc_language} programming documentation"
            )
            logger.debug(f"RAG results count: {len(all_results)} | Context length: {len(context or '')}")
            return {
                "documentation": context,
                "search_results": all_results,
                "retrieval_quality": "high",
                "source": "tavily_rag"
            }
            
        except Exception as e:
            logger.exception("RAGAgent.retrieve_plc_documentation failed")
            return {
                "error": str(e),
                "retrieval_quality": "low",
                "source": "tavily_rag"
            }

class CodingAgent:
    """
    Main coding agent responsible for generating PLC code
    Follows IEC 61131-3 standards and manufacturer-specific requirements
    """
    
    @log_call()
    def __init__(self):
        # self.groq_client = Groq(api_key=os.getenv("GROQ_API_KEY"))
        genai.configure(api_key=os.getenv("GOOGLE_API_KEY"))
        self.gemini_model = genai.GenerativeModel("gemini-2.5-flash")
        logger.info("CodingAgent initialized with Gemini 2.5 Flash.")

    @log_call()
    def generate_plc_code(self, state: AgentState) -> List[CodeBlock]:
        """
        Generate PLC code based on state diagram and available knowledge
        Always starts with Structured Text (ST)
        """
        request = state["request"]
        deep_search = state.get("deep_search_results", {})
        rag_results = state.get("rag_results", {})
        
        target_language = PLCLanguage.STRUCTURED_TEXT
        system_prompt = self._create_system_prompt(target_language)
        user_prompt = self._create_user_prompt(request, deep_search, rag_results, target_language)
        
        try:
            logger.info(f"Generating code for manufacturer='{request.manufacturer}' in ST")
            combined_prompt = f"""SYSTEM INSTRUCTIONS:
        {system_prompt}

        USER REQUEST:
        {user_prompt}"""
            
            response = self.gemini_model.generate_content(combined_prompt)
            generated_text = response.text if hasattr(response, "text") else ""
            state["complete_code"] = generated_text
            
            code_blocks = self._parse_generated_code(generated_text, target_language)
            logger.info(f"Generated {len(code_blocks)} code blocks.")
            return code_blocks
            
        except Exception as e:
            logger.exception("CodingAgent.generate_plc_code failed")
            return [CodeBlock(
                code=f"// Error generating code: {str(e)}",
                confidence=0.1,
                explanation="Code generation failed",
                source_reference="error"
            )]
    
    @log_call()
    def convert_code_to_language(self, original_code: List[CodeBlock], target_language: PLCLanguage, 
                                manufacturer: str, metadata: Dict) -> List[CodeBlock]:
        """
        Convert existing Structured Text code to another PLC language
        """
        if target_language == PLCLanguage.STRUCTURED_TEXT:
            logger.info("Conversion target is ST; skipping conversion.")
            return original_code  # No conversion needed
        
        combined_code = "\n\n".join([block.code for block in original_code])
        
        system_prompt = f"""
        You are an expert PLC programmer specializing in code conversion between IEC 61131-3 languages.
        
        Your task is to convert Structured Text (ST) code to {target_language.value} while maintaining:
        1. Exact functional equivalence
        2. IEC 61131-3 compliance for {target_language.value}
        3. {manufacturer}-specific programming conventions
        4. Clear structure and documentation
        5. Proper variable declarations and data types
        
        Ensure the converted code is production-ready and follows best practices for {target_language.value}.
        """
        
        user_prompt = f"""
        Convert the following Structured Text (ST) code to {target_language.value}:
        
        ORIGINAL ST CODE:
        {combined_code}
        
        MANUFACTURER: {manufacturer}
        METADATA: {json.dumps(metadata, indent=2)}
        
        Requirements for {target_language.value} conversion:
        {self._get_language_specific_requirements(target_language)}
        
        Provide the converted code maintaining all functionality and adding appropriate comments.
        """
        
        try:
            logger.info(f"Converting ST -> {target_language.value}")
            combined_prompt = f"""SYSTEM INSTRUCTIONS:
                {system_prompt}

                USER REQUEST:
                {user_prompt}"""

            response = self.gemini_model.generate_content(
                combined_prompt
            )

            generated_text = response.text if hasattr(response, "text") else ""
            converted_blocks = self._parse_generated_code(generated_text, target_language)
            
            for block in converted_blocks:
                block.explanation = f"Converted from ST to {target_language.value}: {block.explanation}"
                block.source_reference = f"converted_from_st"
            
            logger.info(f"Conversion produced {len(converted_blocks)} blocks.")
            return converted_blocks
            
        except Exception as e:
            logger.exception("CodingAgent.convert_code_to_language failed")
            return [CodeBlock(
                code=f"// Error converting code to {target_language.value}: {str(e)}",
                confidence=0.1,
                explanation=f"Conversion to {target_language.value} failed",
                source_reference="conversion_error"
            )]
    
    def _get_language_specific_requirements(self, language: PLCLanguage) -> str:
        """Get specific requirements for each PLC language"""
        requirements = {
            PLCLanguage.LADDER_LOGIC: """
            - Use proper rung structure with XIC (examine if closed), XIO (examine if open)
            - Implement OTE (output energize), OTL (output latch), OTU (output unlatch)
            - Use appropriate timer and counter instructions (TON, TOF, CTU, CTD)
            - Maintain logical flow from left to right
            - Include proper rung comments and addressing
            """,
            PLCLanguage.FUNCTION_BLOCK: """
            - Create appropriate function blocks with defined inputs and outputs
            - Use VAR_INPUT, VAR_OUTPUT, and VAR declarations
            - Implement proper data flow between function blocks
            - Include initialization and execution logic
            - Maintain modular structure with clear interfaces
            """,
            PLCLanguage.INSTRUCTION_LIST: """
            - Use proper IL instruction syntax (LD, ST, AND, OR, etc.)
            - Maintain stack-based operation order
            - Include proper labels and jump instructions
            - Use appropriate data manipulation instructions
            - Follow IL programming conventions and formatting
            """,
            PLCLanguage.SEQUENTIAL_FUNCTION_CHART: """
            - Define clear steps and transitions
            - Use proper SFC structure with initial step
            - Implement transition conditions and step actions
            - Include parallel branches where appropriate
            - Maintain proper SFC syntax and formatting
            """
        }
        return requirements.get(language, "Follow IEC 61131-3 standards")
    
    def _create_system_prompt(self, plc_language: PLCLanguage) -> str:
        """Create system prompt based on IEC 61131-3 standards"""
        return f"""
        You are an expert PLC programmer specializing in {plc_language.value} programming language.
        
        Follow these critical guidelines:
        1. Adhere strictly to IEC 61131-3 standards for {plc_language.value}
        2. Implement proper variable declarations with appropriate data types
        3. Use structured programming practices with clear modularity
        4. Include comprehensive comments explaining functionality
        5. Implement proper error handling and safety considerations
        6. Follow manufacturer-specific programming conventions
        7. Ensure code is production-ready and maintainable
        
        Generate code in distinct, logical blocks with clear separation of concerns.
        Each block should have a specific purpose (initialization, main logic, error handling, etc.).
        
        IMPORTANT: Use markdown code fences (```) to separate each distinct code block.
        Format your response with multiple code blocks like this:
        ```st
        // Block 1: Variable Declarations
        VAR
        ...
        END_VAR
        ```
        
        ```st  
        // Block 2: Main Program Logic
        PROGRAM Main
        ...
        END_PROGRAM
        ```
        """
    
    def _create_user_prompt(self, request: PLCRequest, deep_search: Dict, rag_results: Dict, target_language: PLCLanguage) -> str:
        """Create detailed user prompt with all available context"""
        return f"""
        Generate {target_language.value} code for a {request.manufacturer} PLC system based on:
        
        STATE DIAGRAM:
        {request.state_diagram}
        
        METADATA:
        {json.dumps(request.metadata, indent=2)}
        
        MANUFACTURER INFORMATION:
        {deep_search.get('request', 'No specific manufacturer info available')}
        
        DOCUMENTATION CONTEXT:
        {rag_results.get('documentation', 'No documentation context available')}

        EXTRA INFORMATION FOR CONTEXT:
        {deep_search.get('deep_guidance',"Follow standard protocol")}
        
        Requirements:
        1. Convert the state diagram into functional {target_language.value} code
        2. Implement proper state transitions and logic
        3. Include variable declarations following IEC 61131-3 standards
        4. Add appropriate comments and documentation
        5. Structure code into logical blocks (variables, initialization, main program, functions)
        6. Consider safety and operational constraints
        
        CRITICAL: Provide the code organized in separate markdown code blocks using ``` fences.
        Each code block should contain a distinct logical section (e.g., variables, main logic, functions).
        This will allow proper parsing and organization of the generated code.
        """
    
    @log_call()
    def _parse_generated_code(self, response_content: str, plc_language: PLCLanguage) -> List[CodeBlock]:
        """Parse generated code into structured blocks"""
        blocks = []
        if response_content is None:
            logger.warning("Empty response content received for parsing.")
            return blocks
        
        sections = response_content.split("```")
        current_block = ""
        for i, section in enumerate(sections):
            if i % 2 == 1:  # Code sections (odd indices)
                current_block = section.strip()
                lines = current_block.split('\n')
                if lines:
                    first_line = lines[0].strip().lower()
                    if first_line in ['st', 'ld', 'fbd', 'il', 'sfc', 'structured text', 'pascal', 'text']:
                        current_block = '\n'.join(lines[1:]).strip()
                
                if current_block:
                    blocks.append(CodeBlock(
                        code=current_block,
                        confidence=0.8,  # Will be updated by confidence agent
                        explanation=f"{plc_language.value} code block {len(blocks) + 1}",
                        source_reference="generated"
                    ))
        
        if not blocks and response_content:
            blocks.append(CodeBlock(
                code=response_content,
                confidence=0.7,
                explanation=f"Generated {plc_language.value} code",
                source_reference="generated"
            ))
        logger.debug(f"_parse_generated_code produced {len(blocks)} blocks.")
        return blocks

    # def _llm_segment_code_blocks(self, raw: str, plc_language: PLCLanguage) -> Optional[List[dict]]:
    #     """
    #     Ask the LLM to extract code blocks from messy prose+comments and return STRICT JSON.
    #     Schema:
    #     {"blocks":[{"name": str, "language": str, "purpose": str, "code": str}]}
    #     Returns list of dicts or None if parsing fails.
    #     """
    #     prompt = f"""
    # You will be given mixed natural language and PLC code. Extract code blocks that belong to {plc_language.value}.
    # Only include true code (no commentary). Merge contiguous lines for the same logical block.

    # Return STRICT JSON with this schema, no prose:
    # {{
    # "blocks": [
    #     {{"name": "Init", "language": "{plc_language.value}", "purpose": "variable declarations", "code": "<CODE HERE>"}},
    #     {{"name": "Main", "language": "{plc_language.value}", "purpose": "main logic", "code": "<CODE HERE>"}}
    # ]
    # }}

    # TEXT:
    # <BEGIN>
    # {raw}
    # <END>
    #     """.strip()

    #     try:
    #         resp = self.gemini_model.generate_content(prompt)
    #         text = resp.text or ""
    #         # salvage pure JSON from any wrapper
    #         s, e = text.find("{"), text.rfind("}")
    #         parsed = json.loads(text[s:e+1]) if (s != -1 and e != -1) else None
    #         if not isinstance(parsed, dict) or "blocks" not in parsed or not isinstance(parsed["blocks"], list):
    #             return None
    #         # sanitize blocks
    #         out = []
    #         for b in parsed["blocks"]:
    #             code = (b.get("code") or "").strip()
    #             if not code:
    #                 continue
    #             out.append({
    #                 "name": b.get("name") or f"{plc_language.value}_block_{len(out)+1}",
    #                 "language": b.get("language") or plc_language.value,
    #                 "purpose": b.get("purpose") or "",
    #                 "code": code
    #             })
    #         return out or None
    #     except Exception:
    #         logger.exception("_llm_segment_code_blocks failed")
    #         return None
    

    # @log_call() 
    # def _parse_generated_code(self, response_content: str, plc_language: PLCLanguage) -> List[CodeBlock]:
    #     blocks: List[CodeBlock] = []
    #     if not response_content:
    #         logger.warning("Empty response content received for parsing.")
    #         return blocks

    #     # A) try LLM-based segmentation
    #     llm_blocks = self._llm_segment_code_blocks(response_content, plc_language)
    #     if llm_blocks:
    #         for b in llm_blocks:
    #             blocks.append(CodeBlock(
    #                 code=b["code"],
    #                 confidence=0.8,
    #                 explanation=b.get("purpose") or f"{plc_language.value} code block {len(blocks)+1}",
    #                 source_reference=f"llm_segment:{b.get('name','')}".strip(":")
    #             ))
    #         logger.info(f"_parse_generated_code: LLM segmentation produced {len(blocks)} blocks.")
    #         return blocks

    #     # B) fallback: markdown fences (what you already do)
    #     sections = response_content.split("```")
    #     for i, section in enumerate(sections):
    #         if i % 2 == 1:
    #             cur = section.strip()
    #             lines = cur.splitlines()
    #             if lines:
    #                 first = lines[0].strip().lower()
    #                 if first in ['st','ld','fbd','il','sfc','structured text','pascal','text']:
    #                     cur = "\n".join(lines[1:]).strip()
    #             if cur:
    #                 blocks.append(CodeBlock(
    #                     code=cur,
    #                     confidence=0.8,
    #                     explanation=f"{plc_language.value} code block {len(blocks)+1}",
    #                     source_reference="fence"
    #                 ))

    #     if blocks:
    #         logger.info(f"_parse_generated_code: fence parsing produced {len(blocks)} blocks.")
    #         return blocks

    #     # C) last-ditch heuristic: look for section headers common in prose outputs
    #     # e.g., lines starting with '///', '-- Block:', '###', or 'BLOCK:' etc.
    #     import re
    #     pattern = re.compile(r'^(?:\s*(?:[-/]{2,}\s*)?(?:#+\s*)?(?:block|section|part)\s*[:#-]\s*(.+))$', re.IGNORECASE)
    #     current: List[str] = []
    #     for line in response_content.splitlines():
    #         if pattern.match(line):
    #             if current:
    #                 code = "\n".join(current).strip()
    #                 if code:
    #                     blocks.append(CodeBlock(code=code, confidence=0.7,
    #                                             explanation=f"{plc_language.value} code block {len(blocks)+1}",
    #                                             source_reference="heuristic"))
    #                 current = []
    #             continue
    #         # treat lines that look like code (contain :=, IF, VAR, END_*, etc.) as code
    #         if any(tok in line.upper() for tok in ["VAR", ":=", "IF", "END_", "PROGRAM", "FUNCTION_BLOCK", "CASE", "WHILE", "FOR"]):
    #             current.append(line)
    #     if current:
    #         code = "\n".join(current).strip()
    #         if code:
    #             blocks.append(CodeBlock(code=code, confidence=0.65,
    #                                     explanation=f"{plc_language.value} code block {len(blocks)+1}",
    #                                     source_reference="heuristic"))

    #     if not blocks and response_content:
    #         # total fallback: one big block
    #         blocks.append(CodeBlock(
    #             code=response_content,
    #             confidence=0.6,
    #             explanation=f"Generated {plc_language.value} code (unsegmented)",
    #             source_reference="raw"
    #         ))
    #     logger.debug(f"_parse_generated_code produced {len(blocks)} blocks (final).")
    #     return blocks

class ConfidenceAssignmentAgent:
    """
    Agent responsible for assigning confidence scores to generated code blocks
    Based on multiple factors including source quality, code complexity, and standards compliance
    """
    
    @log_call()
    def __init__(self):
        self.groq_client = Groq(api_key=os.getenv("GROQ_API_KEY"))
        genai.configure(api_key=os.getenv("GOOGLE_API_KEY"))
        self.gemini_model = genai.GenerativeModel("gemini-2.5-flash")
        logger.info("ConfidenceAssignmentAgent initialized (Groq + Gemini).")
    
    @log_call()
    def assign_confidence_scores(self, state: AgentState) -> Dict[str, float]:
        """
        Analyze generated code and assign confidence scores based on multiple factors
        """
        code_blocks = state.get("generated_code", [])
        deep_search = state.get("deep_search_results", {})
        rag_results = state.get("rag_results", {})
        
        logger.info(f"Scoring {len(code_blocks)} code blocks.")
        confidence_scores = {}
        
        for i, block in enumerate(code_blocks):
            score = self._calculate_block_confidence(
                block, 
                deep_search, 
                rag_results, 
                state["request"]
            )
            confidence_scores[f"block_{i}"] = score
            block.confidence = score
        
        overall_confidence = (sum(block.confidence for block in code_blocks) / len(code_blocks)) if code_blocks else 0.0
        confidence_scores["overall"] = overall_confidence
        logger.info(f"Overall confidence: {overall_confidence:.3f}")
        return confidence_scores
    
    @log_call()
    def _calculate_block_confidence(self, block: CodeBlock, deep_search: Dict, 
                                  rag_results: Dict, request: PLCRequest) -> float:
        """
        Calculate confidence score for a single code block
        """
        factors = []
        
        # Factor 1: Source data quality (30%)
        search_quality = deep_search.get("search_quality", "low")
        retrieval_quality = rag_results.get("retrieval_quality", "low")
        
        if search_quality == "high" and retrieval_quality == "high":
            factors.append(0.9)
        elif search_quality == "low" or retrieval_quality == "high":
            factors.append(0.7)
        else:
            factors.append(0.5)
        
        # Factor 2: Code complexity and structure (25%)
        code_lines = len(block.code.split('\n'))
        if 10 <= code_lines <= 100:  # Optimal range
            factors.append(0.9)
        elif code_lines < 5:  # Too simple
            factors.append(0.6)
        else:  # Too complex
            factors.append(0.7)
        
        # Factor 3: Standards compliance check (25%)
        compliance_score = self._check_standards_compliance(block.code, PLCLanguage.STRUCTURED_TEXT)
        factors.append(compliance_score)
        
        # Factor 4: Manufacturer-specific considerations (20%)
        manufacturer_score = self._check_manufacturer_compliance(block.code, request.manufacturer)
        factors.append(manufacturer_score)
        
        weights = [0.30, 0.25, 0.25, 0.20]
        weighted_score = sum(f * w for f, w in zip(factors, weights))
        
        score = min(max(weighted_score, 0.1), 0.95)
        logger.debug(f"Block score: {score:.3f} | lines={code_lines} | srcQ={search_quality} | retQ={retrieval_quality}")
        return score
    
    def _check_standards_compliance(self, code: str, plc_language: PLCLanguage) -> float:
        """Check IEC 61131-3 standards compliance"""
        compliance_indicators = {
            PLCLanguage.STRUCTURED_TEXT: [
                "VAR", "END_VAR", "PROGRAM", "END_PROGRAM",
                "IF", "THEN", "END_IF", "WHILE", "END_WHILE"
            ],
            PLCLanguage.LADDER_LOGIC: [
                "RUNG", "XIC", "XIO", "OTE", "TON", "TOF"
            ],
            PLCLanguage.FUNCTION_BLOCK: [
                "FUNCTION_BLOCK", "END_FUNCTION_BLOCK", "VAR_INPUT", "VAR_OUTPUT"
            ]
        }
        
        indicators = compliance_indicators.get(plc_language, [])
        found_indicators = sum(1 for indicator in indicators if indicator in code.upper())
        
        if not indicators:
            return 0.7  # Default score for unsupported languages
        
        compliance_ratio = found_indicators / len(indicators)
        return min(0.5 + compliance_ratio * 0.4, 0.9)  # Scale to 0.5-0.9 range
    
    def _check_manufacturer_compliance(self, code: str, manufacturer: str) -> float:
        """Check manufacturer-specific compliance (simplified)"""
        manufacturer_keywords = {
            "Siemens": ["DB", "FC", "FB", "OB"],
            "Allen-Bradley": ["AOI", "JSR", "RET"],
            "Schneider": ["DFB", "EFB"],
            "Mitsubishi": ["K", "D", "M", "X", "Y"]
        }
        
        keywords = manufacturer_keywords.get(manufacturer, [])
        if not keywords:
            return 0.7  # Default score for unknown manufacturers
        
        found_keywords = sum(1 for keyword in keywords if keyword in code)
        return min(0.6 + (found_keywords / len(keywords)) * 0.3, 0.9)

class SupervisorAgent:
    """
    Supervisor agent that orchestrates the multi-agent workflow
    Manages task routing and coordination between specialized agents
    """
    
    @log_call()
    def __init__(self):
        self.deep_search_agent = DeepSearchAgent()
        self.rag_agent = RAGAgent()
        self.coding_agent = CodingAgent()
        self.confidence_agent = ConfidenceAssignmentAgent()
        logger.info("SupervisorAgent initialized with all sub-agents.")
    
    @log_call()
    def route_task(self, state: AgentState) -> Command[Literal["deep_search", "rag", "coding", "confidence", "__end__"]]:
        """
        Determine the next agent to execute based on current state
        """
        current_agent = state.get("current_agent", "start")
        logger.info(f"Routing from state: current_agent='{current_agent}'")
        
        if current_agent == "start":
            return Command(
                goto="deep_search",
                update={"current_agent": "deep_search"}
            )
        elif current_agent == "deep_search":
            return Command(
                goto="rag",
                update={"current_agent": "rag"}
            )
        elif current_agent == "rag":
            return Command(
                goto="coding",
                update={"current_agent": "coding"}
            )
        elif current_agent == "coding":
            return Command(
                goto="confidence",
                update={"current_agent": "confidence"}
            )
        else:
            return Command(goto="__end__")

# Agent node functions for LangGraph
@log_call()
def deep_search_node(state: AgentState) -> Command[Literal["supervisor"]]:
    """Execute deep search agent"""
    agent = DeepSearchAgent()
    request = state["request"]
    request.plc_language= PLCLanguage.STRUCTURED_TEXT
    logger.info(f"Deep search node: forcing language to ST for '{request.manufacturer}'")
    results = agent.search_plc_resources(
        request
          # Always search for ST initially               
    )
    
    return Command(
        goto="supervisor",
        update={
            "deep_search_results": results,
            "messages": state["messages"] + [
               {
                "role": "assistant", 
                "content": f"Deep search completed for {request.manufacturer} ST programming",
                "name": "deep_search",
                "timestamp": datetime.now().isoformat()
            }
            ]
        }
    )

@log_call()
def rag_node(state: AgentState) -> Command[Literal["supervisor"]]:
    """Execute RAG agent"""
    agent = RAGAgent()
    request = state["request"]
    logger.info(f"RAG node for manufacturer='{request.manufacturer}' (ST docs)")
    results = agent.retrieve_plc_documentation(
        request.manufacturer,
        "Structured Text",  # Always retrieve ST documentation initially
        request.metadata
    )
    
    return Command(
        goto="supervisor",
        update={
            "rag_results": results,
            "messages": state["messages"] + [
                {
                "role": "assistant", 
                "content":"RAG retrieval completed for ST programming",
                "name": "rag",
                "timestamp": datetime.now().isoformat()
            }
            ]
        }
    )

@log_call()
def coding_node(state: AgentState) -> Command[Literal["supervisor"]]:
    """Execute coding agent"""
    agent = CodingAgent()
    logger.info("Coding node executing.")
    code_blocks = agent.generate_plc_code(state)
    
    return Command(
        goto="supervisor",
        update={
            "generated_code": code_blocks,
            "messages": state["messages"] + [
                {
                "role": "assistant", 
                "content":f"Generated {len(code_blocks)} Structured Text code blocks",
                "name": "coding",
                "timestamp": datetime.now().isoformat()
            }
            ]
        }
    )

@log_call()
def confidence_node(state: AgentState) -> Command[Literal["supervisor"]]:
    """Execute confidence assignment agent"""
    agent = ConfidenceAssignmentAgent()
    logger.info("Confidence node executing.")
    confidence_scores = agent.assign_confidence_scores(state)
    
    # Convert request to JSON-serializable format
    request_dict = state["request"].__dict__.copy()
    if "plc_language" in request_dict and hasattr(request_dict["plc_language"], "value"):
        request_dict["plc_language"] = request_dict["plc_language"].value
    
    final_output = PLCCodeOutput(
        code_blocks=state["generated_code"],
        overall_confidence=confidence_scores["overall"],
        metadata={
            "request": request_dict,
            "confidence_breakdown": confidence_scores
        },
        original_language=PLCLanguage.STRUCTURED_TEXT
    )
    
    return Command(
        goto="supervisor",
        update={
            "confidence_scores": confidence_scores,
            "final_output": final_output,
            "messages": state["messages"] + [
                {
                "role": "assistant", 
                "content":f"Confidence analysis completed. Overall score: {confidence_scores['overall']:.2f}",
                "name": "confidence",
                "timestamp": datetime.now().isoformat()
            }
            ]
        }
    )

@log_call()
def supervisor_node(state: AgentState) -> Command[Literal["deep_search", "rag", "coding", "confidence", "__end__"]]:
    """Supervisor decision making"""
    supervisor = SupervisorAgent()
    return supervisor.route_task(state)

# Build the LangGraph
@log_call()
def create_plc_coding_graph():
    """Create and compile the multi-agent LangGraph"""
    builder = StateGraph(AgentState)
    
    # Add nodes
    builder.add_node("supervisor", supervisor_node)
    builder.add_node("deep_search", deep_search_node)
    builder.add_node("rag", rag_node)
    builder.add_node("coding", coding_node)
    builder.add_node("confidence", confidence_node)
    
    # Add edges
    builder.add_edge(START, "supervisor")
    
    logger.info("LangGraph built and compiled.")
    return builder.compile()

# Code conversion function
@log_call()
def convert_st_to_language(st_output: PLCCodeOutput, target_language: PLCLanguage, 
                          manufacturer: str, metadata: Dict) -> PLCCodeOutput:
    """
    Convert existing Structured Text output to another PLC language
    """
    if target_language == PLCLanguage.STRUCTURED_TEXT:
        logger.info("convert_st_to_language called with ST target; returning input unchanged.")
        return st_output  # No conversion needed
    
    coding_agent = CodingAgent()
    converted_blocks = coding_agent.convert_code_to_language(
        st_output.code_blocks, 
        target_language, 
        manufacturer, 
        metadata
    )
    
    converted_output = PLCCodeOutput(
        code_blocks=converted_blocks,
        overall_confidence=st_output.overall_confidence * 0.9,  # Slight reduction for conversion
        metadata={
            **st_output.metadata,
            "converted_from": "ST",
            "target_language": target_language.value
        },
        original_language=target_language
    )
    logger.info(f"convert_st_to_language completed for {target_language.value}.")
    return converted_output

# Main execution function
@log_call()
def execute_plc_coding(request: PLCRequest) -> PLCCodeOutput:
    """
    Main function to execute the PLC coding multi-agent workflow
    Always generates Structured Text first
    """
    logger.info(f"execute_plc_coding start: manufacturer='{request.manufacturer}'")
    request.plc_language = PLCLanguage.STRUCTURED_TEXT
    
    graph = create_plc_coding_graph()
    
    initial_state = AgentState(
        request=request,
        deep_search_results={},
        rag_results={},
        generated_code=[],
        confidence_scores={},
        messages=[{
                "role": "user", 
                "content":"Starting PLC coding workflow with Structured Text",
                "timestamp": datetime.now().isoformat()
            }],
        current_agent="start",
        final_output=None,
        conversion_target=None,
        converted_code=None
    )
    
    final_state = graph.invoke(initial_state)
    logger.info("Graph execution complete.")
    return final_state["final_output"]

# Enhanced display function with conversion options
@log_call()
def display_plc_code_with_conversion_options(st_output: PLCCodeOutput, request: PLCRequest):
    """
#     Display Structured Text code and provide conversion options using Streamlit
#     """
    
#     st.title("PLC Code Generator")
    
#     # Display original Structured Text code
#     st.header("Generated Structured Text (ST) Code")
#     st.write(f"**Overall Confidence:** {st_output.overall_confidence:.2%}")
    
#     for i, block in enumerate(st_output.code_blocks):
#         st.subheader(f"Code Block {i+1}")
#         st.write(f"**Confidence:** {block.confidence:.2%}")
#         st.write(f"**Explanation:** {block.explanation}")
#         st.code(block.code, language="text")
    
#     # Conversion options
#     st.header("Convert to Other PLC Languages")
#     st.write("Select a language to convert the Structured Text code:")
    
#     conversion_options = {
#     "Ladder Logic (LD)": PLCLanguage.LADDER_LOGIC,
#     "Function Block Diagram (FBD)": PLCLanguage.FUNCTION_BLOCK,
#     "Instruction List (IL)": PLCLanguage.INSTRUCTION_LIST,
#     "Sequential Function Chart (SFC)": PLCLanguage.SEQUENTIAL_FUNCTION_CHART
# }
#     logger.debug(f"Conversion options available: {list(conversion_options.keys())}")

#     selected_conversion = st.selectbox(
#         "Choose target language:",
#         ["Select a language..."] + list(conversion_options.keys())
#     )

#     if selected_conversion != "Select a language...":
#         target_language = conversion_options[selected_conversion]  # Direct lookup
#         logger.info(f"User selected conversion: {selected_conversion}")
        
#         if st.button(f"Convert to {selected_conversion}"):
#             with st.spinner(f"Converting to {selected_conversion}..."):
#                 try:
#                     converted_output = convert_st_to_language(
#                         st_output,
#                         target_language,
#                         request.manufacturer,
#                         request.metadata
#                     )
                    
#                     st.success(f"Successfully converted to {selected_conversion}!")
                    
#                     # Display converted code
#                     st.header(f"Converted {selected_conversion} Code")
#                     st.write(f"**Overall Confidence:** {converted_output.overall_confidence:.2%}")
                    
#                     for i, block in enumerate(converted_output.code_blocks):
#                         st.subheader(f"Converted Code Block {i+1}")
#                         st.write(f"**Confidence:** {block.confidence:.2%}")
#                         st.write(f"**Explanation:** {block.explanation}")
#                         st.code(block.code, language="text")
                
#                 except Exception as e:
#                     logger.exception("display_plc_code_with_conversion_options: conversion failed")
#                     st.error(f"Error converting code: {str(e)}")

# Streamlit App
@log_call()
def main():
    pass
    # """Main Streamlit application"""
    # st.set_page_config(
    #     page_title="PLC Code Generator",
    #     page_icon="🤖",
    #     layout="wide",
    #     initial_sidebar_state="expanded",
    # )
    # logger.info("Streamlit page configured.")

    # st.title("Multi-Agent PLC Code Generator")
    # st.write("Generate PLC code from state diagrams using AI agents")
    
    # # Input form
    # with st.form("plc_request_form"):
    #     st.header("Input Parameters")
        
    #     manufacturer = st.selectbox(
    #         "PLC Manufacturer:",
    #         ["Siemens", "Allen-Bradley", "Schneider Electric", "Mitsubishi", "Omron", "ABB"]
    #     )
        
    #     state_diagram = st.text_area(
    #         "State Diagram (Mermaid syntax):",
    #         value="""stateDiagram-v2
    # [*] --> Idle
    # Idle --> Running : Start
    # Running --> Stopped : Stop
    # Stopped --> Idle : Reset""",
    #         height=150
    #     )

    #     metadata_input = st.text_input("Give the metadata")

    #     # Convert string to JSON object
    #     try:
    #         if metadata_input:
    #             metadata = json.loads(metadata_input)
    #             logger.info("Metadata parsed as JSON.")
    #         else:
    #             metadata = {}
    #             logger.info("No metadata provided; using empty dict.")
    #     except json.JSONDecodeError:
    #         st.error("Invalid JSON format. Please enter valid JSON.")
    #         logger.warning("Invalid JSON provided in metadata_input; falling back to empty dict.")
    #         metadata = {}
        
    #     submitted = st.form_submit_button("Generate PLC Code")
    
    # if submitted:
    #     # Create request
    #     request = PLCRequest(
    #         manufacturer=manufacturer,
    #         state_diagram=state_diagram,
    #         plc_language=PLCLanguage.STRUCTURED_TEXT,  # Will be forced anyway
    #         metadata=metadata_input
    #     )
    #     if not isinstance(request.metadata, dict):
    #         logger.warning("request.metadata is not a dict (as per original code). Proceeding as-is to preserve behavior.")
        
    #     with st.spinner("Generating Structured Text code..."):
    #         try:
    #             logger.info(f"Starting generation for manufacturer='{manufacturer}'")
    #             result = execute_plc_coding(request)
                
    #             st.session_state['plc_result'] = result
    #             st.session_state['plc_request'] = request
                
    #             display_plc_code_with_conversion_options(result, request)
                
    #         except Exception as e:
    #             logger.exception("main: execute_plc_coding failed")
    #             st.error(f"Error generating code: {str(e)}")
    
    # elif 'plc_result' in st.session_state:
    #     logger.info("Displaying prior session result.")
    #     display_plc_code_with_conversion_options(
    #         st.session_state['plc_result'], 
    #         st.session_state['plc_request']
    #     )

if __name__ == "__main__":
    main()
    # (kept original commented fallback example intact)
