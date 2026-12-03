"""JSON-schema helpers for tool definitions: inline $refs, drop noise, hide server-only fields."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from app.models.common import SERVER_ONLY_LINK_FIELDS

_RECURSION_STUB: dict[str, Any] = {"type": "object"}


def _simplify_any_of(node: dict[str, Any]) -> dict[str, Any]:
    """Decimal fields produce anyOf[number, string(pattern)]; collapse to number."""
    options = node.get("anyOf")
    if not isinstance(options, list):
        return node
    types = [o.get("type") for o in options if isinstance(o, dict)]
    if "number" in types and "string" in types and len(options) == 2:
        rest = {k: v for k, v in node.items() if k != "anyOf"}
        return {"type": "number", **rest}
    return node


def _walk(node: Any, defs: dict[str, Any], stack: tuple[str, ...], in_properties: bool = False) -> Any:
    if isinstance(node, list):
        return [_walk(n, defs, stack) for n in node]
    if not isinstance(node, dict):
        return node
    if "$ref" in node:
        name = str(node["$ref"]).rsplit("/", 1)[-1]
        if name in stack or name not in defs:
            return dict(_RECURSION_STUB)
        resolved = _walk(defs[name], defs, stack + (name,))
        extras = {k: _walk(v, defs, stack) for k, v in node.items() if k != "$ref"}
        return {**resolved, **extras}
    out: dict[str, Any] = {}
    for key, value in node.items():
        if in_properties:
            # `node` is a "properties" mapping: keys are property names, values are schemas
            out[key] = _walk(value, defs, stack)
            continue
        if key in ("title", "$defs", "definitions"):
            continue
        if key == "properties" and isinstance(value, dict):
            out[key] = _walk(value, defs, stack, in_properties=True)
        else:
            out[key] = _walk(value, defs, stack)
    out = _simplify_any_of(out)
    if not in_properties:
        props_all = out.get("properties")
        if isinstance(props_all, dict):
            hidden = [k for k, v in props_all.items() if isinstance(v, dict) and v.get("server_only") is True]
            for k in hidden:
                props_all.pop(k, None)
            if hidden and isinstance(out.get("required"), list):
                out["required"] = [r for r in out["required"] if r not in hidden]
    if not in_properties:
        props = out.get("properties")
        if isinstance(props, dict) and "url" in props and ({"trust", "from_tool", "verified", "check_status"} & props.keys()
                                                            or "accessed_at" in props):
            for f in SERVER_ONLY_LINK_FIELDS:
                props.pop(f, None)
            if isinstance(out.get("required"), list):
                out["required"] = [r for r in out["required"] if r not in SERVER_ONLY_LINK_FIELDS]
    return out


def inline_schema(schema: dict[str, Any]) -> dict[str, Any]:
    defs = schema.get("$defs", {})
    result = _walk({k: v for k, v in schema.items() if k != "$defs"}, defs, ())
    return result  # type: ignore[no-any-return]


def tool_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Compact JSON schema for a Pydantic model, suitable for OpenAI-style `parameters`."""
    return inline_schema(model.model_json_schema(mode="validation", by_alias=True))
