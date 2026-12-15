"""Controlled tool registry for autonomous mission execution.

Only tools listed here may be executed against a real integration. Anything
else is rejected before any network call is made, so a plan produced by the
local model can never reach an unsupported system.
"""

from __future__ import annotations

import re
from typing import Any

__all__ = [
    "SUPPORTED_TOOLS",
    "TOOL_REGISTRY",
    "UnknownToolError",
    "UnsupportedToolError",
    "describe_shape",
    "is_supported",
    "require_supported",
    "summarize_input",
    "supported_tools",
]


class UnsupportedToolError(Exception):
    """The planned action needs a capability this backend does not integrate."""


class UnknownToolError(UnsupportedToolError):
    """The plan named a tool that is not in the controlled registry."""


# Keys whose values must never appear in a recorded input summary.
SECRET_KEYS = {
    "api_key",
    "apikey",
    "authorization",
    "password",
    "secret",
    "secret_key",
    "access_token",
    "refresh_token",
    "bearer",
    "token",
    "credentials",
}

SECRET_PLACEHOLDER = "[redacted]"

MAX_INPUT_SUMMARY = 160
MAX_OUTPUT_SUMMARY = 600


TOOL_REGISTRY: dict[str, dict[str, Any]] = {
    "ai_reason": {
        "integration": "ollama",
        "description": "Reason, draft, analyse or summarise text with Ollama.",
        "arguments": ["action"],
    },
    "memory_search": {
        "integration": "geniffy",
        "description": "Search persistent shared memory through Geniffy.",
        "arguments": ["query"],
    },
    "memory_remember": {
        "integration": "geniffy",
        "description": "Persist a new memory through Geniffy.",
        "arguments": ["text", "title"],
    },
    "memory_round_trip": {
        "integration": "geniffy",
        "description": (
            "Search existing memory, save a uniquely identifiable memory, "
            "read it back and compare the retrieved content with what was "
            "saved. Produces verifiable persistence evidence."
        ),
        "arguments": ["query"],
    },
}

SUPPORTED_TOOLS: tuple[str, ...] = tuple(TOOL_REGISTRY)


def supported_tools() -> tuple[str, ...]:
    return SUPPORTED_TOOLS


def is_supported(name: Any) -> bool:
    return isinstance(name, str) and name in TOOL_REGISTRY


def require_supported(name: Any) -> str:
    """Return the tool name or raise ``UnknownToolError``."""
    if not isinstance(name, str) or not name:
        raise UnknownToolError(
            "Tool name is missing. Supported tools: "
            + ", ".join(SUPPORTED_TOOLS)
            + "."
        )
    if name not in TOOL_REGISTRY:
        if name.lower() == "unsupported":
            raise UnsupportedToolError(
                "Tool 'unsupported' is not integrated in this backend: the "
                "planned action needs files, git, servers, network, browser "
                "or mail access that is not integrated."
            )
        raise UnknownToolError(
            f"Tool '{name}' is not registered in this backend. "
            f"Supported tools: {', '.join(SUPPORTED_TOOLS)}."
        )
    return name


def _redact(value: Any, key: str = "") -> Any:
    if key and key.lower() in SECRET_KEYS:
        return SECRET_PLACEHOLDER
    if isinstance(value, dict):
        return {str(k): _redact(v, str(k)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_redact(item, key) for item in value]
    if isinstance(value, str) and value.lower().startswith("bearer "):
        return SECRET_PLACEHOLDER
    return value


def _clip(value: str, limit: int) -> str:
    value = " ".join(str(value).split())
    if len(value) <= limit:
        return value
    return value[: limit - 1] + "..."


def summarize_input(tool: str, arguments: Any) -> str:
    """Build a redacted, bounded summary of a tool call's input."""
    redacted = _redact(arguments)
    try:
        import json

        text = json.dumps(redacted, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        text = str(redacted)
    return _clip(f"{tool}({text})", MAX_INPUT_SUMMARY)


def summarize_output(output: Any) -> str:
    if output is None:
        return ""
    try:
        import json

        text = (
            output
            if isinstance(output, str)
            else json.dumps(output, ensure_ascii=False, default=str)
        )
    except (TypeError, ValueError):
        text = str(output)
    return _clip(text, MAX_OUTPUT_SUMMARY)


# key=value / key: value shapes that look like credentials inside free text.
_SECRET_INLINE = re.compile(
    r"\b(" + "|".join(sorted(SECRET_KEYS)) + r")\s*[=:]\s*\S+",
    re.IGNORECASE,
)


def scrub_secrets(text: str) -> str:
    """Replace credential-looking assignments inside free text."""
    return _SECRET_INLINE.sub(lambda m: f"{m.group(1)}={SECRET_PLACEHOLDER}", text)


def describe_shape(payload: Any, max_depth: int = 4, max_items: int = 8) -> str:
    """Compact, secret-redacted outline of an integration response.

    Used for diagnostics: it shows where a value actually lives (top-level
    key, nested list, MCP content array) without logging the value itself.
    """

    def walk(value: Any, depth: int) -> str:
        if depth > max_depth:
            return "..."
        if isinstance(value, dict):
            if not value:
                return "{}"
            entries: list[str] = []
            for key in list(value)[:max_items]:
                name = str(key)
                if name.lower() in SECRET_KEYS:
                    entries.append(f"{name}={SECRET_PLACEHOLDER}")
                else:
                    entries.append(f"{name}:{walk(value[key], depth + 1)}")
            if len(value) > max_items:
                entries.append(f"...+{len(value) - max_items}")
            return "{" + ", ".join(entries) + "}"
        if isinstance(value, list):
            if not value:
                return "[]"
            return f"[{len(value)}x {walk(value[0], depth + 1)}]"
        if isinstance(value, str):
            preview = scrub_secrets(" ".join(value.split()))
            if len(preview) > 48:
                preview = preview[:47] + "..."
            return f"str({len(value)}) {preview!r}"
        if value is None:
            return "null"
        return type(value).__name__

    return walk(payload, 0)
