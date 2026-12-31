"""
calendar_mcp_client.py -- in-process MCP client that exposes AURA's Google
Calendar MCP server (mcp_servers.gcal_server) to the agent orchestrator.

Why MCP and not a direct import of timetable_sync: the calendar-sync capability
is delivered *agentically* through the Model Context Protocol. The same
gcal_server an external MCP host could launch over stdio is connected here
in-process through the MCP SDK's MCPServer surface, so the orchestrator drives
tool discovery + call_tool instead of calling the calendar internals itself.
This is the single, agentic path; the old native sync_timetable_to_google_calendar
tool has been removed.

Trust boundary (the one property the in-app JWT path gets for free): every
gcal_server tool takes `erp_id` and TRUSTS it. The model must never choose
whose calendar to write to. This adapter therefore
  1. strips `erp_id` from every tool schema shown to the model, and
  2. injects it from the verified identity at dispatch time,
discarding any erp_id the model tried to supply.

Bridging: MCPServer tool calls are async; the orchestrator is synchronous.
Calendar calls are infrequent (a student explicitly syncing), so each call runs
on a short-lived worker thread with its own event loop rather than sharing a
loop or a long-lived server session across threads.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
import time
from typing import Any, Awaitable, Callable

from mcp_servers import gcal_server

from . import service as timetable_service
from .tool_registry import Tool

logger = logging.getLogger(__name__)

_PHASE1_TOOLS: frozenset[str] = frozenset(
    {
        "calendar_status",
        "preview_timetable_sync",
        "sync_timetable_to_calendar",
        "unsync_timetable_from_calendar",
    }
)

_PHASE4_READ_TOOLS: frozenset[str] = frozenset(
    {
        "get_faculty_availability",
        "find_common_meeting_slots",
        "propose_appointment",
        "get_booking_status",
        "get_shared_events",
    }
)

_PHASE4_WRITE_TOOLS: frozenset[str] = frozenset(
    {
        "confirm_appointment",
        "reschedule_appointment",
        "cancel_appointment",
        "create_group_meeting",
    }
)

_PHASE4_TOOLS: frozenset[str] = _PHASE4_READ_TOOLS | _PHASE4_WRITE_TOOLS

_WRITE_TOOLS: frozenset[str] = frozenset(
    {
        "sync_timetable_to_calendar",
        "unsync_timetable_from_calendar",
        "calendar_create_event",
        "calendar_update_event",
        "calendar_delete_event",
        *_PHASE4_WRITE_TOOLS,
    }
)

_CONFIRM_GATED_TOOLS: frozenset[str] = frozenset(
    {
        "calendar_create_event",
        "calendar_update_event",
        "calendar_delete_event",
        *_PHASE4_WRITE_TOOLS,
    }
)

_READ_ALL_ROLES_TOOLS: frozenset[str] = frozenset(
    {
        "calendar_status",
        "calendar_list_events",
    }
)

_PHASE4_ALLOWED_ROLES: list[str] = ["student", "faculty", "admin"]

_STRIPPED_SCHEMA_FIELDS: frozenset[str] = frozenset({"erp_id", "confirm"})

# Fallback for legacy tests that pass single tool names.
_ALLOWED_ROLES: list[str] = ["student"]


def _allowed_roles_for_tool(tool_name: str) -> list[str]:
    if tool_name in _PHASE4_TOOLS:
        return list(_PHASE4_ALLOWED_ROLES)
    if tool_name in _READ_ALL_ROLES_TOOLS:
        return ["student", "faculty"]
    return list(_ALLOWED_ROLES)

_EMPTY_DISCOVERY_TTL_SECONDS = 60.0
_MCP_CALL_TIMEOUT_SECONDS = float(os.environ.get("AURA_MCP_TIMEOUT_SECONDS", "30.0"))

_discovered: list[Tool] | None = None
_last_discovered_at: float | None = None
_last_error: str | None = None
_lock = threading.Lock()


def _run(make_coro: Callable[[], Awaitable[Any]], *, timeout: float | None = None) -> Any:
    """Run an async coroutine to completion from synchronous code, whether or
    not the calling thread already has a running event loop. The coroutine is
    built inside the worker so it is bound to that thread's loop."""
    wait_seconds = _MCP_CALL_TIMEOUT_SECONDS if timeout is None else timeout
    box: dict[str, Any] = {}

    def _worker() -> None:
        try:
            box["result"] = asyncio.run(make_coro())
        except BaseException as exc:  # noqa: BLE001 -- re-raised on the caller thread
            box["error"] = exc

    t = threading.Thread(target=_worker, daemon=True)
    t.start()
    t.join(timeout=wait_seconds)
    if t.is_alive():
        raise TimeoutError(f"Google Calendar MCP call timed out after {wait_seconds:.1f}s")
    if "error" in box:
        raise box["error"]
    return box["result"]


async def _list_mcp_tools() -> list[Any]:
    return await gcal_server.mcp.list_tools()


async def _call_mcp_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    result = await gcal_server.mcp.call_tool(name, arguments)
    return _parse_result(name, result)


def _parse_result(name: str, result: Any) -> dict[str, Any]:
    """gcal_server tools return a dict, serialized by the MCP layer to a single
    text block (structured_content stays None because the tools aren't declared
    with structured output). Prefer structured_content if a future version sets
    it, else parse the text block."""
    if isinstance(result, dict):
        return result

    structured = getattr(result, "structured_content", None)
    if isinstance(structured, dict):
        return structured

    content = getattr(result, "content", None)
    if content is None and isinstance(result, list):
        content = result

    text = getattr(content[0], "text", "") if content else ""
    if getattr(result, "is_error", False):
        # The orchestrator phrases {"error": ...} as a generic "try again"
        # message, so this log line is the only place the real cause surfaces.
        logger.error("Google Calendar MCP tool %s failed: %s", name, text)
        return {"error": text or f"MCP tool {name} failed."}
    try:
        return json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return {"result": text}


def _public_schema(input_schema: dict[str, Any] | None) -> dict[str, Any]:
    """Model-facing JSON schema: strip `erp_id` and `confirm` so the model can
    neither target another user's calendar nor self-approve mutations."""
    props = {
        key: {k: v for k, v in spec.items() if k != "title"}
        for key, spec in (input_schema or {}).get("properties", {}).items()
        if key not in _STRIPPED_SCHEMA_FIELDS
    }
    schema: dict[str, Any] = {"type": "object", "properties": props}
    required = [
        r for r in (input_schema or {}).get("required", [])
        if r not in _STRIPPED_SCHEMA_FIELDS
    ]
    if required:
        schema["required"] = required
    return schema


def _make_handler(tool_name: str) -> Callable[..., dict[str, Any]]:
    def handler(identity: Any, **kwargs: Any) -> dict[str, Any]:
        # Trust boundary: never let the model choose erp_id or bypass confirm,
        # and ignore the orchestrator's request_context.
        kwargs.pop("erp_id", None)
        kwargs.pop("confirm", None)
        kwargs.pop("request_context", None)
        role = timetable_service.field(identity, "role")
        allowed_roles = _allowed_roles_for_tool(tool_name)
        if role not in allowed_roles:
            return {
                "status": "forbidden",
                "error": f"Calendar tool {tool_name} is not permitted for role '{role}'.",
            }
        erp_id = timetable_service.field(identity, "erp_id")
        if not erp_id:
            return {"error": "No erp_id on the verified identity; cannot sync calendar."}
        try:
            return _run(lambda: _call_mcp_tool(tool_name, {"erp_id": erp_id, **kwargs}))
        except TimeoutError as exc:
            logger.warning("Google Calendar MCP tool %s timed out for %s: %s", tool_name, erp_id, exc)
            return {"error": "Google Calendar request timed out. Please try again shortly."}
        except Exception as exc:  # noqa: BLE001
            logger.exception("Google Calendar MCP tool %s raised unexpected error for %s", tool_name, erp_id)
            return {"error": f"Calendar tool {tool_name} failed temporarily ({type(exc).__name__})."}

    return handler


def _build_tools() -> list[Tool]:
    mcp_tools = _run(_list_mcp_tools)
    return [
        Tool(
            name=t.name,
            description=t.description or "",
            parameters=_public_schema(
                getattr(t, "input_schema", None) or getattr(t, "inputSchema", None)
            ),
            category="write" if t.name in _WRITE_TOOLS else "read",
            allowed_roles=_allowed_roles_for_tool(t.name),
            handler=_make_handler(t.name),
        )
        for t in mcp_tools
    ]


def reset_discovery_cache() -> None:
    """Clear cached MCP tool discovery state (useful for tests or hot reload)."""
    global _discovered, _last_discovered_at, _last_error
    with _lock:
        _discovered = None
        _last_discovered_at = None
        _last_error = None


def calendar_mcp_tools() -> list[Tool]:
    """The Google Calendar MCP tools as orchestrator Tools, cached after
    successful discovery. Discovery errors leave the cache unset so subsequent
    requests recover automatically instead of staying permanently blind."""
    from pipeline.google_calendar import calendar_sync_enabled
    if not calendar_sync_enabled():
        return []
    global _discovered, _last_discovered_at, _last_error
    with _lock:
        if _discovered is not None:
            if _discovered:
                return _discovered
            if (
                _last_discovered_at is not None
                and (time.monotonic() - _last_discovered_at) < _EMPTY_DISCOVERY_TTL_SECONDS
            ):
                return _discovered
        try:
            tools = _build_tools()
        except Exception as exc:  # noqa: BLE001 -- calendar tools are optional; never break the agent
            _discovered = None
            _last_discovered_at = None
            _last_error = type(exc).__name__
            logger.exception(
                "Google Calendar MCP tool discovery failed (%s); will retry on next request",
                _last_error,
            )
            return []
        _discovered = tools
        _last_discovered_at = time.monotonic()
        _last_error = None
        return _discovered


def calendar_mcp_tools_for_role(role: str, *, include_phase2: bool = False, include_phase4: bool = False) -> list[Tool]:
    if include_phase2:
        return [
            t for t in calendar_mcp_tools()
            if role in t.allowed_roles and (include_phase4 or t.name not in _PHASE4_TOOLS)
        ]
    if include_phase4:
        return [t for t in calendar_mcp_tools() if t.name in _PHASE4_TOOLS and role in t.allowed_roles]
    if role != "student":
        return []
    return [
        t for t in calendar_mcp_tools()
        if t.name in _PHASE1_TOOLS and role in t.allowed_roles
    ]


def phase2_calendar_mcp_tools_for_role(role: str) -> list[Tool]:
    return calendar_mcp_tools_for_role(role, include_phase2=True, include_phase4=False)


def phase4_calendar_mcp_tools_for_role(role: str) -> list[Tool]:
    """Return Phase 4 collaborative scheduling & booking MCP tools allowed for `role`."""
    return [t for t in calendar_mcp_tools() if t.name in _PHASE4_TOOLS and role in t.allowed_roles]


def calendar_mcp_registry() -> dict[str, Tool]:
    return {t.name: t for t in calendar_mcp_tools()}


def execute_phase2_mcp_tool(
    name: str,
    identity: Any,
    arguments: dict[str, Any] | None = None,
    *,
    confirmed: bool = False,
) -> dict[str, Any]:
    """Explicit internal dispatch helper for Phase 2 plan_executor.

    Enforces identity role, injects verified `erp_id`, blocks write tools unless
    `confirmed=True`, and routes through the MCP server under timeout.
    """
    from pipeline.google_calendar import CALENDAR_UNAVAILABLE, calendar_sync_enabled

    if not calendar_sync_enabled():
        return {"status": "unavailable", "message": CALENDAR_UNAVAILABLE}

    tool = calendar_mcp_registry().get(name)
    if tool is None:
        return {
            "status": "error",
            "error": "unknown_tool",
            "message": f"Unknown calendar MCP tool: {name}",
        }

    role = timetable_service.field(identity, "role")
    if role not in tool.allowed_roles:
        return {
            "status": "forbidden",
            "error": "forbidden_role",
            "message": f"Calendar tool {name} is not permitted for role '{role}'.",
        }

    erp_id = timetable_service.field(identity, "erp_id")
    if not erp_id or not str(erp_id).strip():
        return {
            "status": "error",
            "error": "missing_erp_id",
            "message": "No erp_id on the verified identity; cannot access calendar.",
        }

    clean_args = dict(arguments or {})
    clean_args.pop("erp_id", None)
    clean_args.pop("confirm", None)
    clean_args.pop("request_context", None)

    if name in _WRITE_TOOLS:
        if not confirmed:
            return {
                "status": "confirmation_required",
                "message": "Confirmed plan approval is required before executing calendar mutations.",
            }
        if name in _CONFIRM_GATED_TOOLS:
            clean_args["confirm"] = True

    try:
        return _run(lambda: _call_mcp_tool(name, {"erp_id": erp_id, **clean_args}))
    except TimeoutError as exc:
        logger.warning("Phase 2 MCP tool %s timed out for %s: %s", name, erp_id, exc)
        return {
            "status": "error",
            "error": "timeout",
            "message": "Google Calendar request timed out. Please try again shortly.",
        }
    except Exception as exc:  # noqa: BLE001
        logger.exception("Phase 2 MCP tool %s raised unexpected error for %s", name, erp_id)
        return {
            "status": "error",
            "error": "mcp_error",
            "message": f"Calendar tool {name} failed temporarily ({type(exc).__name__}).",
        }


def execute_phase4_mcp_tool(
    tool_name: str,
    args: dict[str, Any] | None = None,
    identity: Any = None,
    confirm: bool = False,
    *,
    confirmed: bool | None = None,
) -> dict[str, Any]:
    """Role- and confirmation-enforcing dispatcher for Phase 4 MCPServer booking tools."""
    effective_confirm = confirm if confirmed is None else confirmed
    tool = calendar_mcp_registry().get(tool_name)
    if tool is None or tool_name not in _PHASE4_TOOLS:
        return {
            "status": "error",
            "error": "unknown_tool",
            "message": f"Unknown Phase 4 calendar MCP tool: {tool_name}",
        }

    role = timetable_service.field(identity, "role")
    if role not in tool.allowed_roles:
        return {
            "status": "forbidden",
            "error": "forbidden_role",
            "message": f"Tool {tool_name} is not permitted for role '{role}'.",
        }

    erp_id = timetable_service.field(identity, "erp_id")
    if not erp_id or not str(erp_id).strip():
        return {
            "status": "error",
            "error": "missing_erp_id",
            "message": "No erp_id on the verified identity; cannot access scheduling tools.",
        }

    clean_args = dict(args or {})
    clean_args.pop("erp_id", None)
    clean_args.pop("confirm", None)
    clean_args.pop("request_context", None)

    if tool_name in _PHASE4_WRITE_TOOLS:
        if not effective_confirm:
            return {
                "status": "confirmation_required",
                "message": "Explicit user confirmation is required before modifying bookings.",
            }
        clean_args["confirm"] = True

    try:
        return _run(lambda: _call_mcp_tool(tool_name, {"erp_id": erp_id, **clean_args}))
    except TimeoutError as exc:
        logger.warning("Phase 4 MCP tool %s timed out for %s: %s", tool_name, erp_id, exc)
        return {
            "status": "error",
            "error": "timeout",
            "message": "Scheduling request timed out. Please try again shortly.",
        }
    except Exception as exc:  # noqa: BLE001
        logger.exception("Phase 4 MCP tool %s raised unexpected error for %s", tool_name, erp_id)
        return {
            "status": "error",
            "error": "mcp_error",
            "message": f"Scheduling tool {tool_name} failed temporarily ({type(exc).__name__}).",
        }
