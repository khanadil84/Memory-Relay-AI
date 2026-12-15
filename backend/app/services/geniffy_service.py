import asyncio
import json
import logging
import os
from typing import Any

import httpx
from dotenv import load_dotenv

from backend.app.services.tool_registry import scrub_secrets

load_dotenv()

logger = logging.getLogger("memory_relay.geniffy")

# Bounded retries for transient transport failures only (timeouts,
# connection resets, HTTP 429 and 5xx). Tool-level errors are permanent
# and are never retried, so a real failure is surfaced instead of
# silently repeated.
MAX_TRANSIENT_RETRIES = 2
RETRY_BACKOFF_SECONDS = 0.5
ERROR_DETAIL_MAX_CHARS = 300


class GeniffyToolError(RuntimeError):
    """The MCP server executed the tool and reported an error result."""


class GeniffyTransientError(RuntimeError):
    """A Geniffy transport failure that may succeed on a bounded retry."""


def _sanitize_error(text: Any) -> str:
    """One-line, credential-scrubbed error detail safe to log or store."""
    cleaned = " ".join(str(text or "").split())
    cleaned = scrub_secrets(cleaned)
    if len(cleaned) > ERROR_DETAIL_MAX_CHARS:
        cleaned = cleaned[:ERROR_DETAIL_MAX_CHARS] + "..."
    return cleaned


def _rpc_error_detail(error: Any) -> str:
    """Extract the human-readable part of a JSON-RPC error object."""
    if not isinstance(error, dict):
        return str(error or "")
    parts = [str(error.get("message") or "")]
    code = error.get("code")
    if code is not None:
        parts.append(f"(code {code})")
    data = error.get("data")
    if data:
        if not isinstance(data, str):
            try:
                data = json.dumps(data, ensure_ascii=False, default=str)
            except (TypeError, ValueError):
                data = str(data)
        parts.append(str(data))
    return " ".join(part for part in parts if part)


def _tool_error_detail(tool_result: dict[str, Any]) -> str:
    """Extract the human-readable part of an ``isError`` tool result."""
    content = tool_result.get("content")
    texts: list[str] = []
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                text = str(item.get("text") or "").strip()
                if text:
                    texts.append(text)
    if texts:
        return " ".join(texts)
    structured = tool_result.get("structuredContent")
    if structured:
        try:
            return json.dumps(structured, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            return str(structured)
    return ""


class GeniffyService:
    def __init__(
        self,
        *,
        max_retries: int = MAX_TRANSIENT_RETRIES,
        retry_backoff: float = RETRY_BACKOFF_SECONDS,
    ) -> None:
        self.mcp_url = os.getenv(
            "GENIFFY_MCP_URL",
            "https://api.geniffy.com/mcp",
        )
        self.space = os.getenv("GENIFFY_SPACE", "team_memory_relay_ai")
        self.api_key = os.getenv("GENIFFY_API_KEY")
        self.timeout = httpx.Timeout(20.0)
        self.max_retries = max(0, int(max_retries))
        self.retry_backoff = max(0.0, float(retry_backoff))

    def get_config(self) -> dict[str, Any]:
        return {
            "provider": "Geniffy",
            "mcp_url": self.mcp_url,
            "space": self.space,
            "configured": bool(self.mcp_url and self.space),
            "authenticated": bool(self.api_key),
        }

    def _headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    async def _request(
        self,
        payload: dict[str, Any],
        session_id: str | None = None,
    ) -> tuple[dict[str, Any], str | None]:
        headers = self._headers()
        if session_id:
            headers["Mcp-Session-Id"] = session_id

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            try:
                response = await client.post(
                    self.mcp_url,
                    headers=headers,
                    json=payload,
                )
            except httpx.TimeoutException as exc:
                raise GeniffyTransientError(
                    "Geniffy request timed out."
                ) from exc
            except httpx.TransportError as exc:
                raise GeniffyTransientError(
                    "Geniffy connection failed."
                ) from exc

        if response.status_code == 401:
            raise PermissionError("Geniffy authentication required.")
        if response.status_code == 429:
            raise GeniffyTransientError("Geniffy usage limit reached.")
        if response.status_code >= 500:
            raise GeniffyTransientError("Geniffy server error.")
        if response.status_code >= 400:
            raise ValueError(
                f"Geniffy request rejected (HTTP {response.status_code})."
            )

        new_session = response.headers.get("Mcp-Session-Id") or session_id

        if not response.content:
            return {}, new_session

        content_type = response.headers.get("content-type", "")
        if "text/event-stream" in content_type:
            data_lines = [
                line[5:].strip()
                for line in response.text.splitlines()
                if line.startswith("data:")
            ]
            for line in reversed(data_lines):
                if line and line != "[DONE]":
                    try:
                        return json.loads(line), new_session
                    except json.JSONDecodeError:
                        continue
            raise RuntimeError("Invalid Geniffy SSE response.")

        try:
            return response.json(), new_session
        except ValueError as exc:
            raise RuntimeError("Invalid Geniffy JSON response.") from exc

    async def call_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        if not self.api_key:
            raise PermissionError("GENIFFY_API_KEY is not configured.")

        attempts = 0
        while True:
            try:
                return await self._call_tool_once(tool_name, arguments)
            except GeniffyTransientError as exc:
                attempts += 1
                if attempts > self.max_retries:
                    raise GeniffyTransientError(
                        f"Geniffy {tool_name} failed after "
                        f"{self.max_retries} retries: {exc}"
                    ) from exc
                delay = self.retry_backoff * attempts
                logger.warning(
                    "Transient Geniffy error on %s (attempt %d/%d, retrying "
                    "in %.1fs): %s",
                    tool_name,
                    attempts,
                    self.max_retries,
                    delay,
                    exc,
                )
                if delay:
                    await asyncio.sleep(delay)

    async def _call_tool_once(
        self,
        tool_name: str,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        initialize_payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {
                    "name": "memory-relay-ai",
                    "version": "1.0.0",
                },
            },
        }

        initialized, session_id = await self._request(initialize_payload)

        if initialized.get("error"):
            detail = _sanitize_error(_rpc_error_detail(initialized["error"]))
            raise GeniffyToolError(
                f"Geniffy MCP initialization failed: {detail}"
                if detail
                else "Geniffy MCP initialization failed."
            )

        await self._request(
            {
                "jsonrpc": "2.0",
                "method": "notifications/initialized",
                "params": {},
            },
            session_id,
        )

        arguments["space"] = self.space

        result, _ = await self._request(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": tool_name,
                    "arguments": arguments,
                },
            },
            session_id,
        )

        if result.get("error"):
            detail = _sanitize_error(_rpc_error_detail(result["error"]))
            raise GeniffyToolError(
                f"Geniffy tool execution failed: {detail}"
                if detail
                else "Geniffy tool execution failed."
            )

        tool_result = result.get("result", {})
        if tool_result.get("isError"):
            detail = _sanitize_error(_tool_error_detail(tool_result))
            raise GeniffyToolError(
                f"Geniffy tool returned an error: {detail}"
                if detail
                else "Geniffy tool returned an error."
            )

        return tool_result.get("structuredContent", tool_result)
