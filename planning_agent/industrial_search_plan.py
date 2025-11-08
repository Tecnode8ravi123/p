"""
industrial_search.py

Unified industrial research utilities for both:
  1) Coding Agent deep search (search_plc_documents)
  2) Planning Agent combined gap-analysis + deep search (perform_deep_research)

Environment (set via .env or shell):
  GOOGLE_CUSTOM_SEARCH_API_KEY  -> CSE API key
  GOOGLE_CSE_ID                 -> CSE Search Engine ID
  GOOGLE_API_KEY                -> LLM key (Gemini OpenAI shim) or OPENAI_API_KEY
  GEMINI_BASE_URL               -> default: https://generativelanguage.googleapis.com/v1beta/openai
  OPENAI_BASE_URL               -> optional alternative OpenAI-compatible endpoint
  LLM_MODEL_NAME                -> default: "gemini-2.5-flash"
"""

from __future__ import annotations
import os
import json
import time
import logging
from typing import Any, Dict, List, Optional, Tuple
from collections import OrderedDict

import requests

# OpenAI client (works with Gemini OpenAI-compatible shim too)
try:
    from openai import OpenAI
    _OPENAI_AVAILABLE = True
except Exception:  # pragma: no cover
    _OPENAI_AVAILABLE = False


print("Entered industrial_search_plan")
# -----------------------------------------------------------------------------
# Logging
# -----------------------------------------------------------------------------
logger = logging.getLogger("industrial_search")
if not logger.handlers:
    _h = logging.StreamHandler()
    _h.setFormatter(logging.Formatter("[%(levelname)s] %(name)s: %(message)s"))
    logger.addHandler(_h)
logger.setLevel(logging.INFO)

# -----------------------------------------------------------------------------
# Helpers
# -----------------------------------------------------------------------------
_ALLOWED_GAPS = [
    "safety_critical",
    "compliance_required",
    "logic_unclear",
    "timing_missing",
    "interface_undefined",
    "standards_unspecified",
    "communication_protocol_unspecified",
]

def _get_env(name: str, default: Optional[str] = None) -> Optional[str]:
    v = os.getenv(name, default)
    if v is None:
        logger.warning(f"ENV '{name}' missing")
    return v

def _make_openai_client() -> Optional[OpenAI]:
    if not _OPENAI_AVAILABLE:
        logger.error("openai package not installed. `pip install openai`")
        return None
    api_key = _get_env("GOOGLE_API_KEY") or _get_env("OPENAI_API_KEY")
    if not api_key:
        logger.error("No LLM API key found (GOOGLE_API_KEY/OPENAI_API_KEY).")
        return None
    base_url = (
        _get_env("GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai")
        or _get_env("OPENAI_BASE_URL")
    )
    try:
        return OpenAI(api_key=api_key, base_url=base_url)
    except Exception as e:
        logger.error(f"OpenAI client init failed: {e}")
        return None

def _chat_json(client: OpenAI, model: str, system_prompt: str, user_prompt: str) -> Any:
    """
    Calls chat-completions and extracts the outermost JSON object/array from text.
    """
    try:
        resp = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": system_prompt.strip()},
                {"role": "user", "content": user_prompt.strip()},
            ],
            temperature=0.2,
        )
        text = resp.choices[0].message.content or ""
    except Exception as e:
        logger.error(f"LLM call failed: {e}")
        return {"_raw": f"error: {e}"}

    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end != -1:
        raw = text[start:end+1]
        try:
            return json.loads(raw)
        except Exception:
            pass
    start, end = text.find("["), text.rfind("]")
    if start != -1 and end != -1:
        raw = text[start:end+1]
        try:
            return json.loads(raw)
        except Exception:
            pass
    return {"_raw": text}

def _extract(obj: Any, name: str, default: Any = None) -> Any:
    """
    Generic extractor for dataclass/pydantic/dict.
    """
    if obj is None:
        return default
    if isinstance(obj, dict):
        val = obj.get(name, default)
        # Enum .value fallback for plc_language/others
        if hasattr(val, "value"):
            return val.value
        return val
    if hasattr(obj, name):
        val = getattr(obj, name)
        if hasattr(val, "value"):
            return val.value
        return val
    return default

def _coerce_dict(v: Any) -> Dict[str, Any]:
    if isinstance(v, dict):
        return v
    try:
        return dict(v)  # type: ignore
    except Exception:
        return {"_raw": str(v)}

# -----------------------------------------------------------------------------
# Google CSE
# -----------------------------------------------------------------------------
def google_web_search(query: str, num: int = 6, retries: int = 2, timeout: int = 15) -> List[Dict[str, str]]:
    api_key = _get_env("GOOGLE_CUSTOM_SEARCH_API_KEY")
    cse_id  = _get_env("GOOGLE_CSE_ID")
    if not api_key or not cse_id:
        logger.error("Google CSE env vars missing.")
        return []
    url = "https://www.googleapis.com/customsearch/v1"
    params = {
        "key": api_key,
        "cx": cse_id,
        "q": query,
        "num": max(1, min(10, num)),
        "safe": "off",
        "hl": "en",
    }
    for attempt in range(retries + 1):
        try:
            r = requests.get(url, params=params, timeout=timeout)
            if r.status_code != 200:
                logger.warning(f"CSE HTTP {r.status_code}: {r.text[:200]}")
                time.sleep(0.7 * (attempt + 1))
                continue
            data = r.json()
            items = data.get("items", []) or []
            out: List[Dict[str, str]] = []
            for it in items:
                out.append({
                    "title": it.get("title", "").strip(),
                    "url": it.get("link", "").strip(),
                    "snippet": it.get("snippet", "").strip(),
                })
            return out
        except requests.RequestException as e:
            logger.warning(f"CSE error: {e}")
            time.sleep(0.7 * (attempt + 1))
    return []

# -----------------------------------------------------------------------------
# 1) Coding Agent: Deep search for manufacturer/language (kept for backward-compat)
# -----------------------------------------------------------------------------
def search_plc_documents(req: Any) -> Dict[str, Any]:
    """
    Public API for coding agent deep search.
    Returns:
      {
        "request": {"manufacturer": ..., "plc_language": ...},
        "search_quality": "high"/"medium"/"low",
        "deep_guidance": {
           "manufacturer_requirements": [],
           "language_best_practices": [],
           "iec_61131_3_for_manufacturer": [],
           "common_patterns_and_snippets": { "patterns": [], "snippets": [] },
           "safety_and_operational_constraints": [],
           "references": []
        },
        "source": "industrial_search_v1",
        "debug": { "queries": [...], "results_count": [...] }
      }
    """
    manufacturer = _extract(req, "manufacturer", "") or ""
    plc_language = _extract(req, "plc_language", "") or ""
    state_diagram = _extract(req, "state_diagram", "") or ""
    metadata = _coerce_dict(_extract(req, "metadata", {}))

    base_queries = [
        f"{manufacturer} PLC {plc_language} programming best practices IEC 61131-3",
        f"{manufacturer} {plc_language} function blocks timers tasks configuration",
        f"{manufacturer} PLC safety interlocks watchdog reset policies alarms",
        f"{manufacturer} PLC naming conventions data types state machine patterns",
        f"{manufacturer} PLC diagnostics testing CI/CD versioning guidelines",
    ]

    sr: List[Tuple[str, List[Dict[str, str]]]] = []
    for q in base_queries:
        sr.append((q, google_web_search(q, num=6)))

    client = _make_openai_client()
    model = _get_env("LLM_MODEL_NAME", "gemini-2.5-flash") or "gemini-2.5-flash"
    if not client:
        return {
            "request": {"manufacturer": manufacturer, "plc_language": plc_language},
            "search_quality": "low",
            "deep_guidance": {
                "manufacturer_requirements": [],
                "language_best_practices": [],
                "iec_61131_3_for_manufacturer": [],
                "common_patterns_and_snippets": {"patterns": [], "snippets": []},
                "safety_and_operational_constraints": [],
                "references": [],
            },
            "source": "industrial_search_v1",
            "debug": {"note": "LLM client missing"},
        }

    sys_prompt = """
You are an industrial automation expert (PLC/IEC 61131-3).
Return STRICT JSON only with the specified keys. Be concise and cite sources.
"""
    refs_txt: List[str] = []
    for q, items in sr:
        refs_txt.append(f"QUERY: {q}")
        if not items:
            refs_txt.append("  (no results)")
        for i, it in enumerate(items, 1):
            refs_txt.append(f"  {i}. {it.get('title','')}\n     {it.get('url','')}\n     {it.get('snippet','')}")

    user_prompt = f"""
MANUFACTURER: {manufacturer}
PLC LANGUAGE: {plc_language}

STATE DIAGRAM (Mermaid)
-----------------------
{state_diagram}

ADDITIONAL METADATA (JSON)
-------------------------
{json.dumps(metadata, indent=2)}

WEB FINDINGS
------------
{chr(10).join(refs_txt)}

REQUIRED OUTPUT (STRICT JSON)
-----------------------------
- "manufacturer_requirements": string[]
- "language_best_practices": string[]
- "iec_61131_3_for_manufacturer": string[]
- "common_patterns_and_snippets": {{ "patterns": string[], "snippets": string[] }}
- "safety_and_operational_constraints": string[]
- "references": string[]
"""
    parsed = _chat_json(client, model, sys_prompt, user_prompt)
    allowed = {
        "manufacturer_requirements",
        "language_best_practices",
        "iec_61131_3_for_manufacturer",
        "common_patterns_and_snippets",
        "safety_and_operational_constraints",
        "references",
    }
    deep_guidance: Dict[str, Any] = {}
    if isinstance(parsed, dict):
        deep_guidance = {k: v for k, v in parsed.items() if k in allowed}
    deep_guidance.setdefault("manufacturer_requirements", [])
    deep_guidance.setdefault("language_best_practices", [])
    deep_guidance.setdefault("iec_61131_3_for_manufacturer", [])
    deep_guidance.setdefault("common_patterns_and_snippets", {"patterns": [], "snippets": []})
    deep_guidance.setdefault("safety_and_operational_constraints", [])
    deep_guidance.setdefault("references", [])
    uniq_refs = list({r for r in deep_guidance.get("references", []) if isinstance(r, str)})
    deep_guidance["references"] = uniq_refs

    return {
        "request": {"manufacturer": manufacturer, "plc_language": plc_language},
        "search_quality": "high" if uniq_refs else ("medium" if any(len(x[1]) for x in sr) else "low"),
        "deep_guidance": deep_guidance,
        "source": "industrial_search_v1",
        "debug": {
            "queries": [q for q, _ in sr],
            "results_count": [len(items) for _, items in sr],
        },
    }

# -----------------------------------------------------------------------------
# 2) Planning Agent: Gap analysis + deep search
# -----------------------------------------------------------------------------
def _extract_planning_fields(state: Any) -> Dict[str, Any]:
    bi = state.get("base_inputs") if isinstance(state, dict) else _extract(state, "base_inputs", None)
    ctx = state.get("planning_context") if isinstance(state, dict) else _coerce_dict(_extract(state, "planning_context", {}))

    return {
        "industry": _extract(bi, "industry_use_case", "Not specified"),
        "process": _extract(bi, "process_description", "Not specified"),
        "plc_manufacturer": _extract(bi, "plc_manufacturer", "Not specified"),
        "plc_model": _extract(bi, "plc_model", "Not specified"),
        "context": _coerce_dict(ctx),
    }

def _gap_analysis(client: OpenAI, model: str, fields: Dict[str, Any], state: Any) -> List[str]:
    sys_prompt = "You are a PLC planning expert. Output ONLY a JSON array of gap keys."
    user_prompt = f"""
Analyze PLC project info and pick the TOP 5 gaps (by importance) strictly from this set:
{json.dumps(_ALLOWED_GAPS)}

Industry: {fields['industry']}
Process: {fields['process']}
PLC: {fields['plc_manufacturer']} {fields['plc_model']}

Current context:
{json.dumps(fields['context'], indent=2)}

Return as JSON array of strings (exact values from the set above).
"""
    out = _chat_json(client, model, sys_prompt, user_prompt)
    if isinstance(out, list):
        gaps = [x for x in out if isinstance(x, str)]
    elif isinstance(out, dict) and isinstance(out.get("gaps"), list):
        gaps = [x for x in out["gaps"] if isinstance(x, str)]
    else:
        gaps = []

    # Filter to allowed and keep order, no dupes
    seen = set()
    clean = []
    for g in gaps:
        g = g.strip().lower()
        if g in _ALLOWED_GAPS and g not in seen:
            clean.append(g)
            seen.add(g)
        if len(clean) == 5:
            break
    if not clean:
        # sensible fallback
        clean = ["safety_critical", "standards_unspecified", "timing_missing", "interface_undefined", "compliance_required"]
    return clean

def _queries_for_gap(gap: str, fields: Dict[str, Any]) -> List[str]:
    mf = fields["plc_manufacturer"]
    mdl = fields["plc_model"]
    industry = fields["industry"]
    process = fields["process"]

    base = f"{mf} {mdl}".strip()
    if gap == "safety_critical":
        return [
            f"{base} PLC safety interlocks e-stop watchdog reset policy",
            f"{base} safety instrumented functions alarms SIL IEC 61508 {industry}",
            f"{base} machine safety standards ISO 13849-1 {process}",
        ]
    if gap == "compliance_required":
        return [
            f"{base} IEC 61131-3 compliance coding guidelines",
            f"{base} IEC 61511 process safety compliance {industry}",
            f"{base} validation verification FAT SAT compliance checklist",
        ]
    if gap == "logic_unclear":
        return [
            f"{base} state machine design patterns PLC sequencing best practices",
            f"{base} function block vs ladder vs ST patterns example",
            f"{base} diagnostic design structured text examples",
        ]
    if gap == "timing_missing":
        return [
            f"{base} scan cycle timing deterministic tasks timers jitter",
            f"{base} motion timing conveyor cycle time PLC scheduling",
            f"{base} debounce filtering sampling time best practices",
        ]
    if gap == "interface_undefined":
        return [
            f"{base} I/O mapping conventions naming electrical drawings P&ID",
            f"{base} HMI interface design tag naming ISA-101",
            f"{base} fieldbus I/O card configuration best practices",
        ]
    if gap == "standards_unspecified":
        return [
            f"{base} IEC 61131-3 best practices naming data types",
            f"{base} ISA-88 batch control models {industry}",
            f"{base} ISA-95 integration {process}",
        ]
    if gap == "communication_protocol_unspecified":
        return [
            f"{base} industrial ethernet protocols comparison Profinet EtherNet/IP Modbus TCP",
            f"{base} OPC UA security profiles PLC integration",
            f"{base} fieldbus selection guidelines determinism redundancy",
        ]
    # fallback
    return [f"{base} PLC best practices {gap}", f"{base} standards {gap}", f"{base} examples {gap}"]

def _research_gap(client: OpenAI, model: str, gap: str, fields: Dict[str, Any]) -> Dict[str, Any]:
    queries = _queries_for_gap(gap, fields)
    results: List[Dict[str, str]] = []
    for q in queries:
        results.extend(google_web_search(q, num=5))
    # Dedup by URL
    seen = set()
    uniq_results = []
    for r in results:
        u = (r.get("url") or "").strip()
        if u and u not in seen:
            uniq_results.append(r)
            seen.add(u)

    # Compose a concise evidence block
    lines = [f"QUERY: {q}" for q in queries]
    for i, it in enumerate(uniq_results, 1):
        lines.append(f"{i}. {it.get('title','')}\n   {it.get('url','')}\n   {it.get('snippet','')}")

    sys_prompt = "You are a PLC/industrial controls expert. Output STRICT JSON only."
    user_prompt = f"""
GAP: {gap}
Industry: {fields['industry']}
Process: {fields['process']}
PLC: {fields['plc_manufacturer']} {fields['plc_model']}

WEB EVIDENCE
------------
{chr(10).join(lines)}

OUTPUT (STRICT JSON)
--------------------
Return JSON with EXACTLY these keys:
- "info": string  // concise, actionable guidance for THIS project, 300-600 words, markdown allowed
- "references": string[]  // list of URLs used, deduped
"""
    parsed = _chat_json(client, model, sys_prompt, user_prompt)
    out: Dict[str, Any] = {"info": "", "references": []}
    if isinstance(parsed, dict):
        out["info"] = parsed.get("info", "") if isinstance(parsed.get("info", ""), str) else ""
        refs = parsed.get("references", [])
        if isinstance(refs, list):
            out["references"] = [r for r in refs if isinstance(r, str)]
    # if model failed, still include whatever URLs we gathered
    if not out["references"]:
        out["references"] = [r.get("url","") for r in uniq_results if r.get("url")]
    # final dedup
    out["references"] = list({u for u in out["references"] if u})
    return out

def perform_deep_research(state: Any) -> Dict[str, Any]:
    """
    PUBLIC API for planning agent. Runs:
      1) Gap analysis to pick top 5 gaps
      2) Deep search per gap
    Returns an OrderedDict-like dict preserving key order:
      {
        "gap_identified": [...],              # first key
        "<gap>": { "info": "...", "references": [...] },  # one per gap
        "references": [...]                   # last key (global dedup)
      }
    """
    fields = _extract_planning_fields(state)
    client = _make_openai_client()
    model = _get_env("LLM_MODEL_NAME", "gemini-2.5-flash") or "gemini-2.5-flash"

    if not client:
        # Minimal offline fallback
        od = OrderedDict()
        od["gap_identified"] = ["safety_critical", "standards_unspecified"]
        for g in od["gap_identified"]:
            od[g] = {"info": "LLM unavailable. Provide manual guidance.", "references": []}
        od["references"] = []
        return dict(od)

    # 1) Gap analysis
    gaps = _gap_analysis(client, model, fields, state)

    # 2) Deep research per gap
    od = OrderedDict()
    od["gap_identified"] = gaps
    global_refs: List[str] = []
    for g in gaps:
        try:
            gdata = _research_gap(client, model, g, fields)
        except Exception as e:
            logger.warning(f"Gap '{g}' research failed: {e}")
            gdata = {"info": f"Error during research: {e}", "references": []}
        od[g] = gdata
        global_refs.extend(gdata.get("references", []))

    # last key: references (global)
    od["references"] = list({u for u in global_refs if isinstance(u, str) and u.strip()})

    # Convert OrderedDict to plain dict (preserves insertion order in Python 3.7+)
    return dict(od)
