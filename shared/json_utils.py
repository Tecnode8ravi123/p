# shared/json_utils.py
from dataclasses import is_dataclass, asdict
from typing import Any
try:
    # FastAPI encoder handles many edge cases (UUID, datetime, pydantic, etc.)
    from fastapi.encoders import jsonable_encoder
except Exception:
    jsonable_encoder = None

def to_jsonable(obj: Any):
    # Dataclasses
    if is_dataclass(obj):
        return asdict(obj)

    # Pydantic v2 BaseModel
    try:
        from pydantic import BaseModel  # type: ignore
        if isinstance(obj, BaseModel):
            # .model_dump() is v2; for v1 use .dict()
            return obj.model_dump() if hasattr(obj, "model_dump") else obj.model_dump()
    except Exception:
        pass
    if hasattr(obj, "to_dict") and callable(getattr(obj, "to_dict")):
        return to_jsonable(obj.to_dict())
    # Fallback to FastAPI encoder if available
    if jsonable_encoder:
        return jsonable_encoder(obj, exclude_none=True)

    # Last resort: primitives / best-effort
    if isinstance(obj, (str, int, float, bool)) or obj is None:
        return obj
    if isinstance(obj, dict):
        return {k: to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [to_jsonable(v) for v in obj]
    # Unknown custom object -> string (better than crashing)
    return str(obj)
