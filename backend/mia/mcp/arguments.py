# SPDX-License-Identifier: AGPL-3.0-only

"""One argument rule for every MCP tool (P24.86, docs/mcp/server.md "Arguments").

``MiaMCPServer.call_tool`` applies it to every ``tools/call``:

- ``refuse_unknown``: an argument the tool's ``inputSchema`` does not declare is refused by name before
  dispatch, never dropped. The text names the closest declared argument (``difflib``, as ``sql_query``'s
  ``closest:`` hint does), any required argument that is missing, and every argument the tool takes with
  ``(required)`` marked.
- ``explain``: a pydantic ``ValidationError`` raised by argument validation becomes one English sentence per
  error, naming the argument, its expected type or bound and what the caller sent. No raw validation text
  and no pydantic URL reach the agent.

The published ``inputSchema`` is unchanged (no ``additionalProperties: false``), so ``tools/list`` keeps its
bytes. A value is echoed only when it is a short scalar that holds no secret shape (U-08, S-01): a pasted
secret is refused earlier (``secret_guard``), and this module never repeats one either.
"""

import difflib
import json
import re
from collections.abc import Mapping, Sequence
from typing import Any, Final

from pydantic import ValidationError

from mia.mcp.secret_guard import find_secrets

__all__ = ["explain", "refuse_unknown"]

MAX_ECHO: Final = 40
"""The longest echoed value (characters of its JSON form); a longer one is cut with an ellipsis."""

_BRANCH_TAG: Final = re.compile(
    r"^(?:str|int|float|bool|bytes|list|dict|tuple|set|none|decimal|date|datetime|json-or-python|"
    r"lax-or-strict|function-[a-z-]+|literal\[.*\]|[a-z_]+\[.*\])$"
)
"""A step pydantic adds to an error location inside a union (``int``, ``list[str]``, ``function-after``)."""
_ERROR_TYPES: Final = {
    "string_type": "a string",
    "int_type": "an integer",
    "int_parsing": "an integer",
    "int_from_float": "a whole number",
    "float_type": "a number",
    "float_parsing": "a number",
    "decimal_type": "a number",
    "decimal_parsing": "a number",
    "bool_type": "a boolean",
    "bool_parsing": "a boolean",
    "list_type": "a list",
    "tuple_type": "a list",
    "set_type": "a list",
    "dict_type": "an object",
    "model_type": "an object",
    "model_attributes_type": "an object",
    "date_type": "a date (YYYY-MM-DD)",
    "date_parsing": "a date (YYYY-MM-DD)",
    "date_from_datetime_parsing": "a date (YYYY-MM-DD)",
    "datetime_type": "a date-time (ISO 8601)",
    "datetime_parsing": "a date-time (ISO 8601)",
    "datetime_from_date_parsing": "a date-time (ISO 8601)",
    "none_required": "null",
}


def _properties(schema: Mapping[str, Any]) -> dict[str, Any]:
    props = schema.get("properties")
    return dict(props) if isinstance(props, Mapping) else {}


def _required(schema: Mapping[str, Any]) -> set[str]:
    required = schema.get("required")
    return {str(r) for r in required} if isinstance(required, list) else set()


def _type_name(prop: Any) -> str:
    """The plain type of one property schema: ``string``, ``list of strings``, ``integer or null``…"""
    if not isinstance(prop, Mapping):
        return "value"
    if "enum" in prop and isinstance(prop["enum"], list):
        return "one of " + ", ".join(json.dumps(v) for v in prop["enum"])
    if "const" in prop:
        return json.dumps(prop["const"])
    kind = prop.get("type")
    if isinstance(kind, list):
        return " or ".join(str(k) for k in kind)
    if kind == "array":
        items = _type_name(prop.get("items")) if prop.get("items") else ""
        return f"list of {items}s" if items and " " not in items else "list"
    if isinstance(kind, str):
        return kind
    for key in ("anyOf", "oneOf"):
        options = prop.get(key)
        if isinstance(options, list) and options:
            names = [
                _type_name(o) for o in options if not (isinstance(o, Mapping) and o.get("type") == "null")
            ]
            nullable = len(names) < len(options)
            text = " or ".join(dict.fromkeys(names)) or "null"
            return f"{text} or null" if nullable and names else text
    return "value"


def _takes(schema: Mapping[str, Any]) -> str:
    required = _required(schema)
    names = sorted(_properties(schema))
    return ", ".join(f"{n} (required)" if n in required else n for n in names) or "no arguments"


def _missing(schema: Mapping[str, Any], arguments: Mapping[str, Any]) -> list[str]:
    props = _properties(schema)
    return [
        f"`{name}` is missing ({_type_name(props.get(name))}, required)"
        for name in sorted(_required(schema))
        if name not in arguments
    ]


def _ticks(names: Sequence[str]) -> str:
    return ", ".join(f"`{n}`" for n in names)


def refuse_unknown(tool: str, schema: Mapping[str, Any], arguments: Mapping[str, Any]) -> str | None:
    """The refusal text when ``arguments`` holds a name ``schema`` does not declare, else ``None``."""
    allowed = set(_properties(schema))
    unknown = sorted(str(k) for k in arguments if k not in allowed)
    if not unknown:
        return None
    noun = "argument" if len(unknown) == 1 else "arguments"
    parts = [f"unknown {noun} {_ticks(unknown)}"]
    closest = [m for name in unknown for m in difflib.get_close_matches(name, sorted(allowed), 1)]
    if closest:
        parts[0] += f" (closest: {_ticks(list(dict.fromkeys(closest)))})"
    parts.extend(_missing(schema, arguments))
    parts.append(f"this tool takes: {_takes(schema)}")
    return f"{tool}: " + "; ".join(parts)


def _echo(value: Any) -> str | None:
    """A short, safe form of a sent value, or ``None`` when it must not or cannot be shown."""
    if isinstance(value, Mapping):
        return "an object"
    if isinstance(value, list | tuple):
        return "a list"
    if value is not None and not isinstance(value, str | int | float | bool):
        return None
    if find_secrets(value):
        return "a value that looks like a secret"
    try:
        text = json.dumps(value, ensure_ascii=True)
    except (TypeError, ValueError):
        return None
    return text if len(text) <= MAX_ECHO else text[: MAX_ECHO - 1] + "…"


def _where(loc: Sequence[Any]) -> str:
    name = ""
    for part in loc:
        if isinstance(part, int):
            name += f"[{part}]"
        elif not name:
            name = str(part)
        elif _BRANCH_TAG.match(str(part)):
            continue  # a union branch tag, not a path step
        else:
            name += f".{part}"
    return name or "arguments"


def _sentence(error: Mapping[str, Any], props: Mapping[str, Any]) -> str:
    loc = tuple(error.get("loc") or ())
    where = _where(loc)
    kind = str(error.get("type", ""))
    raw_ctx = error.get("ctx")
    ctx: Mapping[str, Any] = raw_ctx if isinstance(raw_ctx, Mapping) else {}
    if kind == "missing":
        top = str(loc[0]) if loc else where
        expected = _type_name(props.get(top)) if where == top else "value"
        return f"`{where}` is missing ({expected}, required)"
    sent = _echo(error.get("input"))
    tail = f" (you sent {sent})" if sent else ""
    if kind in ("less_than_equal", "less_than", "greater_than_equal", "greater_than"):
        word = {"less_than_equal": "at most", "less_than": "less than"}.get(kind) or (
            "at least" if kind == "greater_than_equal" else "more than"
        )
        bound = next((ctx[k] for k in ("le", "lt", "ge", "gt") if k in ctx), None)
        return f"`{where}` must be {word} {bound}{tail}"
    if kind in ("too_short", "too_long", "string_too_short", "string_too_long"):
        if kind.startswith("string"):
            limit = ctx.get("min_length") if "short" in kind else ctx.get("max_length")
            word = "at least" if "short" in kind else "at most"
            return f"`{where}` must be {word} {limit} characters long{tail}"
        limit = ctx.get("min_length") if kind == "too_short" else ctx.get("max_length")
        word = "at least" if kind == "too_short" else "at most"
        return f"`{where}` must hold {word} {limit} items{tail}"
    if kind in ("literal_error", "enum"):
        choices = ctx.get("expected")
        return (
            f"`{where}` must be {choices}{tail}"
            if choices
            else f"`{where}` has a value it does not take{tail}"
        )
    if kind == "string_pattern_mismatch":
        return f"`{where}` must match the pattern {ctx.get('pattern')}{tail}"
    if kind in _ERROR_TYPES:
        return f"`{where}` must be {_ERROR_TYPES[kind]}{tail}"
    if kind == "extra_forbidden":
        return f"`{where}` is not taken here"
    # anything else: pydantic's own short message, without its URL or the raw input
    message = str(error.get("msg", "is not valid")).split("[", 1)[0].strip().rstrip(".")
    if message.startswith(("Value error, ", "Assertion failed, ")):
        message = message.split(", ", 1)[1]
    return f"`{where}`: {message[:1].lower() + message[1:]}{tail}"


def explain(tool: str, exc: ValidationError, schema: Mapping[str, Any], sent: Mapping[str, Any]) -> str:
    """One sentence per validation error of ``tool``'s arguments, joined with ``; ``."""
    props = _properties(schema)
    unknown = sorted(str(k) for k in sent if k not in props)
    sentences: list[str] = []
    for error in exc.errors(include_url=False):
        text = _sentence(error, props)
        if error.get("type") == "missing" and unknown:
            text += f"; you sent {_ticks(unknown)}, which this tool does not take"
            unknown = []
        if text not in sentences:
            sentences.append(text)
    return f"{tool}: " + "; ".join(sentences or ["the arguments are not valid"])
