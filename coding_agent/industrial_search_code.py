"""
industrial_search.py
Self-contained industrial research pipeline for PLC-specific deep search.

- Uses Google Programmable Search (CSE) for web results.
- Uses an OpenAI-compatible chat-completions endpoint (Gemini via OpenAI shim or OpenAI).
- Produces STRICT JSON with the exact keys your coding agent expects:
    "manufacturer_requirements", "language_best_practices",
    "iec_61131_3_for_manufacturer", "common_patterns_and_snippets",
    "safety_and_operational_constraints", "references"

Environment:
    GOOGLE_CUSTOM_SEARCH_API_KEY  -> CSE API key
    GOOGLE_CSE_ID                 -> CSE Search Engine ID
    GOOGLE_API_KEY                -> LLM API key (Gemini or OpenAI)
    GEMINI_BASE_URL               -> (optional) defaults to Gemini OpenAI shim
    OPENAI_BASE_URL               -> (optional) if you prefer OpenAI-compatible alt
    LLM_MODEL_NAME                -> (optional) defaults to "gemini-2.5-flash"
"""

from __future__ import annotations

import os
import json
import time
import logging
from typing import Any, Dict, List, Optional, Tuple, Union

import requests

# Try to use the official OpenAI client (works with Gemini's OpenAI shim too)
print("Entered industrial_search_code")
try:
    from openai import OpenAI, AsyncOpenAI  # type: ignore
    _OPENAI_AVAILABLE = True
except Exception:  # pragma: no cover
    _OPENAI_AVAILABLE = False

# ----------------------------- Logging ---------------------------------

logger = logging.getLogger("industrial_search")
logger.setLevel(logging.INFO)

# Only add handlers if they don't already exist
if not logger.handlers:
    _h = logging.StreamHandler()
    _h.setFormatter(logging.Formatter("[%(levelname)s] %(name)s: %(message)s"))
    logger.addHandler(_h)

    # Prevent propagation to root logger to avoid conflicts
    logger.propagate = False

# ----------------------------- Helpers ---------------------------------

def _get_env(name: str, default: Optional[str] = None) -> Optional[str]:
    val = os.getenv(name, default)
    if val is None:
        logger.warning(f"ENV '{name}' is not set.")
    return val

def _extract_req_field(req: Any, name: str, default: Any = None) -> Any:
    """
    Safely extract attribute or dict key from PLCRequest-like object.
    """
    if req is None:
        return default
    # attribute
    if hasattr(req, name):
        return getattr(req, name)
    # enum .value fallback (e.g., plc_language.value)
    if name == "plc_language" and hasattr(req, "plc_language"):
        lang = getattr(req, "plc_language")
        return getattr(lang, "value", lang)
    # dict-like
    if isinstance(req, dict):
        v = req.get(name, default)
        if name == "plc_language" and hasattr(v, "value"):
            return v.value
        return v
    return default

def _coerce_metadata(md: Any) -> Dict[str, Any]:
    if isinstance(md, dict):
        return md
    try:
        return dict(md)  # type: ignore
    except Exception:
        return {"_raw": str(md)}

# ----------------------------- Google CSE -------------------------------

def google_web_search(query: str, num: int = 6, retries: int = 2, timeout: int = 15) -> List[Dict[str, str]]:
    """
    Minimal Google Programmable Search (CSE) wrapper.
    Returns list of {title, url, snippet}.
    """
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
                time.sleep(0.8 * (attempt + 1))
                continue
            data = r.json()
            items = data.get("items", []) or []
            out = []
            for it in items:
                out.append({
                    "title": it.get("title", "").strip(),
                    "url": it.get("link", "").strip(),
                    "snippet": it.get("snippet", "").strip(),
                })
            return out
        except requests.RequestException as e:
            logger.warning(f"CSE error: {e}")
            time.sleep(0.8 * (attempt + 1))
    return []

# ----------------------------- LLM Client -------------------------------

def _make_openai_client() -> Optional[OpenAI]:
    """
    Build an OpenAI-compatible client.
    Prefers GEMINI_BASE_URL if provided (Gemini OpenAI shim), otherwise OPENAI_BASE_URL.
    """
    if not _OPENAI_AVAILABLE:
        logger.error("openai client not installed. pip install openai")
        return None

    api_key = _get_env("GOOGLE_API_KEY") or _get_env("OPENAI_API_KEY")
    if not api_key:
        logger.error("No LLM API key found (GOOGLE_API_KEY or OPENAI_API_KEY).")
        return None

    base_url = (
        _get_env("GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai")
        or _get_env("OPENAI_BASE_URL")
    )

    try:
        client = OpenAI(api_key=api_key, base_url=base_url)
        return client
    except Exception as e:
        logger.error(f"Failed to init OpenAI client: {e}")
        return None

def _chat_json_block(client: OpenAI, model: str, system_prompt: str, user_prompt: str) -> Dict[str, Any]:
    """
    Call the chat-completions API and parse a top-level JSON object from the response text.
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
        text = resp.choices[0].message.content or "{}"
    except Exception as e:
        logger.error(f"LLM call failed: {e}")
        return {"_raw": f"error: {e}"}

    # Extract outermost JSON object
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        return {"_raw": text}
    try:
        return json.loads(text[start : end + 1])
    except Exception:
        return {"_raw": text}

# ----------------------------- Core Pipeline ----------------------------

def search_plc_documents(req: Any) -> Dict[str, Any]:
    """
    PUBLIC ENTRY POINT.
    Performs:
      - Query construction
      - Google CSE searches
      - LLM consolidation into STRICT JSON with the exact keys your agent expects
    Returns:
      {
        "request": {"manufacturer": ..., "plc_language": ...},
        "search_quality": "high" | "medium" | "low",
        "deep_guidance": {STRICT JSON w/ required keys},
        "source": "industrial_search_v1",
        "debug": {...}  # optional, can be removed if you don't want it
      }
    """

    manufacturer = _extract_req_field(req, "manufacturer", "") or ""
    plc_language = _extract_req_field(req, "plc_language", "") or ""
    state_diagram = _extract_req_field(req, "state_diagram", "") or ""
    metadata = _coerce_metadata(_extract_req_field(req, "metadata", {}))

    # ---------- Build search queries ----------
    base_queries = [
        f"{manufacturer} PLC {plc_language} programming best practices IEC 61131-3",
        f"{manufacturer} {plc_language} function blocks timers tasks configuration",
        f"{manufacturer} PLC safety interlocks watchdog reset policies alarms",
        f"{manufacturer} PLC naming conventions data types state machine patterns",
        f"{manufacturer} PLC diagnostics testing CI/CD versioning guidelines",
    ]

    # ---------- Execute searches ----------
    search_results: List[Tuple[str, List[Dict[str, str]]]] = []
    for q in base_queries:
        results = google_web_search(q, num=6)
        search_results.append((q, results))

    # ---------- Prepare LLM ----------
    client = _make_openai_client()
    model = _get_env("LLM_MODEL_NAME", "gemini-2.5-flash") or "gemini-2.5-flash"

    # If no client or no results, still return a structured fallback
    if not client:
        logger.warning("LLM client missing; returning minimal fallback.")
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
            "debug": {"note": "LLM client missing; empty guidance."},
        }

    # ---------- Compose prompts ----------
    system_prompt = f"""
You are an industrial automation expert (PLC/IEC 61131-3). 
Return STRICT JSON (no commentary) that maps supplied web findings to this specific manufacturer and language.
Be concise, specific, and cite sources in "references".
"""

    # Flatten search results for the user prompt
    flat_refs: List[str] = []
    for q, items in search_results:
        flat_refs.append(f"QUERY: {q}")
        if not items:
            flat_refs.append("  (no results)")
            continue
        for i, it in enumerate(items, 1):
            title = it.get("title", "")
            url = it.get("url", "")
            snippet = it.get("snippet", "")
            flat_refs.append(f"  {i}. {title}\n     {url}\n     {snippet}")

    user_prompt = f"""
CONTEXT
-------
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
{chr(10).join(flat_refs)}


REQUIRED OUTPUT (STRICT JSON)
-----------------------------
Return STRICT JSON with EXACTLY these top-level keys:

- "manufacturer_requirements": string[] 
  // {manufacturer} PLC systems and their specific programming requirements (config, tasks/scan, timers, function blocks, libraries, vendor quirks).

- "language_best_practices": string[]
  // Best practices and standards for {plc_language} relevant to THIS problem (naming, types, state encoding, timers, error handling).

- "iec_61131_3_for_manufacturer": string[]
  // IEC 61131-3 compliance requirements as they apply to {manufacturer} in THIS context.

- "common_patterns_and_snippets": object
  // Keys MUST be exactly:
  //   "patterns": string[]
  //   "snippets": string[]  // each item is a short code block as a single string (use {plc_language} only)

- "safety_and_operational_constraints": string[]
  // Safety considerations, interlocks, failure modes, watchdogs, reset policies, timeouts, startup/shutdown sequencing tied to the provided context.

- "references": string[]
  // Put every useful link you relied on here (unique URLs, deduped).
"""

    parsed = _chat_json_block(client, model, system_prompt, user_prompt)

    # ---------- Prune & shape ----------
    allowed = {
        "manufacturer_requirements",
        "language_best_practices",
        "iec_61131_3_for_manufacturer",
        "common_patterns_and_snippets",
        "safety_and_operational_constraints",
        "references",
    }

    if isinstance(parsed, dict):
        deep_guidance = {k: v for k, v in parsed.items() if k in allowed}
    else:
        deep_guidance = {"_raw": parsed}

    # Fallbacks for strict shape
    deep_guidance.setdefault("manufacturer_requirements", [])
    deep_guidance.setdefault("language_best_practices", [])
    deep_guidance.setdefault("iec_61131_3_for_manufacturer", [])
    deep_guidance.setdefault("common_patterns_and_snippets", {"patterns": [], "snippets": []})
    deep_guidance.setdefault("safety_and_operational_constraints", [])
    deep_guidance.setdefault("references", [])

    # Quality heuristic
    unique_refs = list({r for r in deep_guidance.get("references", []) if isinstance(r, str) and r.strip()})
    deep_guidance["references"] = unique_refs
    search_quality = "high" if unique_refs else ("medium" if any(len(x[1]) for x in search_results) else "low")

    return {
        "request": {"manufacturer": manufacturer, "plc_language": plc_language},
        "search_quality": search_quality,
        "deep_guidance": deep_guidance,
        "source": "industrial_search_v1",
        "debug": {
            "queries": [q for q, _ in search_results],
            "results_count": [len(items) for _, items in search_results],
        },
    }
