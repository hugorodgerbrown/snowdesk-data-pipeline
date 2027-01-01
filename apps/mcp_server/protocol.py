"""
apps/mcp_server/protocol.py — JSON-RPC 2.0 envelope + MCP method router.

Implements just enough of JSON-RPC 2.0 (https://www.jsonrpc.org/specification)
and the MCP method set (https://modelcontextprotocol.io) for a stateless,
POST-only tool server: ``initialize``, ``notifications/initialized``,
``ping``, ``tools/list``, ``tools/call``, and — for the MCP Apps views in
``apps.mcp_server.ui_resources`` — ``resources/list`` and
``resources/read``. No session state, no
server-initiated messages, no batching — every call is a single request in,
a single response (or, for a notification, no response at all) out.

``dispatch()`` is the only entry point ``apps/mcp_server/views.py`` calls.
It serves one :class:`ToolServer` per call: the public avalanche catalogue
by default, or the staff ops catalogue (``apps.mcp_server.ops_tools``,
SNOW-1191) at ``/api/mcp/ops/``. The envelope and method set are shared;
only the name, the tools and the views differ.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from typing import Any, NamedTuple

from django.conf import settings

from apps.mcp_server.alps_week_tools import ALPS_WEEK_TOOLS
from apps.mcp_server.docs_corpus import public_corpus, public_listing
from apps.mcp_server.docs_tools import ResourceCatalogue, docs_tools
from apps.mcp_server.place_snow_tools import PLACE_SNOW_TOOLS
from apps.mcp_server.tools import TOOLS, ToolError
from apps.mcp_server.trip_tools import TRIP_TOOLS
from apps.mcp_server.ui_resources import UI_RESOURCES
from apps.mcp_server.weather_tools import WEATHER_TOOLS

logger = logging.getLogger(__name__)

#: Server's preferred MCP protocol version — advertised in ``initialize``
#: whenever the client requests a version we don't recognise. Must be a
#: real MCP spec revision date; ``2025-06-18`` is the widely-supported
#: stable version that Claude Desktop, Claude Code, and MCP Inspector all
#: recognise as of writing. See docs/mcp-server.md.
PROTOCOL_VERSION = "2025-06-18"

#: MCP spec revisions this server is willing to speak. Per the MCP
#: ``initialize`` contract, if the client asks for one of these we echo it
#: back; otherwise we fall back to :data:`PROTOCOL_VERSION` and let the
#: client decide whether to disconnect. Keep in ascending date order.
SUPPORTED_PROTOCOL_VERSIONS = frozenset(
    {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"}
)

#: JSON-RPC 2.0 reserved error codes.
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
#: MCP's code for a ``resources/read`` of a URI the server does not hold.
RESOURCE_NOT_FOUND = -32002


class ProtocolError(Exception):
    """A method handler's request to fail the call with a specific JSON-RPC code.

    Raised by handlers (in this module or in ``apps.mcp_server.tools``) for
    conditions that are the *caller's* fault — an unknown tool name, a
    malformed argument — as opposed to an unexpected server bug, which
    propagates as a plain exception and is reported as ``INTERNAL_ERROR``.
    """

    def __init__(self, code: int, message: str) -> None:
        """Store the JSON-RPC error code and message to report.

        Args:
            code: One of the module-level JSON-RPC error code constants.
            message: Short, client-safe description of the failure.

        """
        super().__init__(message)
        self.code = code
        self.message = message


def parse_error_response() -> dict[str, Any]:
    """Return the JSON-RPC envelope for a request body that isn't valid JSON.

    Used directly by ``apps.mcp_server.views.mcp_endpoint`` — a body that fails
    ``json.loads`` never reaches :func:`dispatch`, since there is nothing
    for ``dispatch`` to inspect.

    Returns:
        A JSON-RPC 2.0 error envelope with code ``-32700`` and a null id
        (the request could not be parsed far enough to recover one).

    """
    return _error_envelope(None, PARSE_ERROR, "Parse error")


def _error_envelope(request_id: Any, code: int, message: str) -> dict[str, Any]:
    """Build a JSON-RPC 2.0 error response envelope.

    Args:
        request_id: The originating request's ``id`` (may be ``None``).
        code: A JSON-RPC error code.
        message: Short, client-safe description of the failure.

    Returns:
        A dict ready to serialise as the HTTP response body.

    """
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "error": {"code": code, "message": message},
    }


def _result_envelope(request_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    """Build a JSON-RPC 2.0 success response envelope.

    Args:
        request_id: The originating request's ``id``.
        result: The method's return value.

    Returns:
        A dict ready to serialise as the HTTP response body.

    """
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


class ToolServer(NamedTuple):
    """One MCP server this endpoint can speak as: its name and its catalogue.

    ``actor`` is the signed-in user a view binds per request (with
    ``_replace``) so a tool that ``writes`` can attribute its change, and a
    tool that ``reads_actor`` can read the user's own data. ``scopes`` are
    the OAuth scopes the request's token holds, bound the same way, which a
    tool's ``required_scope`` is checked against (SNOW-1512). ``flags`` are
    the waffle flags on for the connected account, bound the same way,
    which a tool's ``required_flag`` is checked against (SNOW-1794). The
    module-level servers carry none of them, and such a tool refuses
    without them.
    """

    name: str
    tools: Mapping[str, Any]
    resources: Mapping[str, Any]
    actor: Any = None
    scopes: frozenset[str] = frozenset()
    flags: frozenset[str] = frozenset()


#: The public avalanche-data server at ``/api/mcp/``, with the weather tools
#: (SNOW-1794), the Alps' week view's (SNOW-1795) and the place's snow
#: view's (SNOW-1796), the trip-planning
#: tools (SNOW-1512) and the docs tools over the rider-facing corpus
#: (SNOW-1393): the help topics, the bulletin guide and the explainers, each
#: also a ``docs://`` resource.
PUBLIC_SERVER = ToolServer(
    name="snowdesk",
    tools={
        **TOOLS,
        **WEATHER_TOOLS,
        **ALPS_WEEK_TOOLS,
        **PLACE_SNOW_TOOLS,
        **TRIP_TOOLS,
        **docs_tools(
            public_corpus, "the help pages, the bulletin guide and the explainers"
        ),
    },
    resources=ResourceCatalogue(UI_RESOURCES, public_listing),
)


class _ParsedRequest(NamedTuple):
    """A validated JSON-RPC request, ready to route to a method handler."""

    method: str
    params: dict[str, Any]
    request_id: Any
    is_notification: bool


def _parse_request(payload: Any) -> _ParsedRequest | dict[str, Any]:
    """Validate one JSON-RPC request envelope.

    Args:
        payload: The parsed JSON request body (whatever ``json.loads``
            returned — not necessarily a dict).

    Returns:
        A :class:`_ParsedRequest` on success, or an error envelope dict
        (``-32600``/``-32602``) the caller should return as-is.

    """
    if not isinstance(payload, dict):
        return _error_envelope(None, INVALID_REQUEST, "Request must be a JSON object")
    if payload.get("jsonrpc") != "2.0":
        return _error_envelope(
            payload.get("id"), INVALID_REQUEST, "'jsonrpc' must be \"2.0\""
        )
    method = payload.get("method")
    if not isinstance(method, str) or not method:
        return _error_envelope(
            payload.get("id"), INVALID_REQUEST, "Missing or invalid 'method'"
        )
    params = payload.get("params", {})
    if not isinstance(params, dict):
        return _error_envelope(
            payload.get("id"), INVALID_PARAMS, "'params' must be an object"
        )
    return _ParsedRequest(
        method=method,
        params=params,
        request_id=payload.get("id"),
        is_notification="id" not in payload,
    )


def _invoke_handler(
    handler: Any, parsed: _ParsedRequest, server: ToolServer
) -> dict[str, Any]:
    """Call a method handler and turn any failure into an error envelope.

    Split out of :func:`dispatch` purely to keep that function's cyclomatic
    complexity within the project's lint threshold — no behavioural change
    from the inline version (mirrors ``apps.analytics.views._parse_events``).

    Args:
        handler: The resolved method handler.
        parsed: The validated request being dispatched.
        server: The server the request was sent to.

    Returns:
        Either ``{"result": ...}`` or ``{"error": {"code": ..., "message":
        ...}}`` — never both.

    """
    try:
        return {"result": handler(parsed.params, server)}
    except ProtocolError as exc:
        return {"error": {"code": exc.code, "message": exc.message}}
    except Exception:
        # Any bug in a handler is ours, not the caller's — never leak the
        # exception's text to the client (docs/mcp-server.md error codes).
        logger.exception("mcp_server: unhandled error in method %s", parsed.method)
        return {"error": {"code": INTERNAL_ERROR, "message": "Internal error"}}


def dispatch(payload: Any, server: ToolServer = PUBLIC_SERVER) -> dict[str, Any] | None:
    """Route one parsed JSON-RPC request to its MCP method handler.

    Args:
        payload: The parsed JSON request body.
        server: The server answering — the public one unless the caller
            names another.

    Returns:
        A JSON-RPC response envelope, or ``None`` for a notification (a
        request with no ``id`` key) or a malformed envelope missing an
        ``id`` — either way, JSON-RPC forbids a response body.

    """
    parsed = _parse_request(payload)
    if isinstance(parsed, dict):
        return parsed

    handler = _METHOD_HANDLERS.get(parsed.method)
    if handler is None:
        if parsed.is_notification:
            return None
        return _error_envelope(
            parsed.request_id, METHOD_NOT_FOUND, f"Unknown method: {parsed.method}"
        )

    outcome = _invoke_handler(handler, parsed, server)
    if parsed.is_notification:
        return None
    if "error" in outcome:
        return _error_envelope(
            parsed.request_id, outcome["error"]["code"], outcome["error"]["message"]
        )
    return _result_envelope(parsed.request_id, outcome["result"] or {})


def _handle_initialize(params: dict[str, Any], server: ToolServer) -> dict[str, Any]:
    """Handle the ``initialize`` method — the MCP handshake.

    Negotiates the protocol version per the MCP spec: if the client
    requests a version this server supports, echo it back; otherwise
    return :data:`PROTOCOL_VERSION` and let the client decide whether to
    disconnect. Capabilities and ``clientInfo`` are ignored — the tool
    set is fixed.

    Args:
        params: The client's ``initialize`` params (``protocolVersion``,
            ``capabilities``, ``clientInfo``).
        server: The server answering; its name is the ``serverInfo`` name.

    Returns:
        The ``InitializeResult`` dict: ``protocolVersion``,
        ``capabilities``, and ``serverInfo``.

    """
    requested = params.get("protocolVersion")
    negotiated = (
        requested
        if isinstance(requested, str) and requested in SUPPORTED_PROTOCOL_VERSIONS
        else PROTOCOL_VERSION
    )
    return {
        "protocolVersion": negotiated,
        "capabilities": {"tools": {}, "resources": {}},
        "serverInfo": {"name": server.name, "version": settings.APP_VERSION},
    }


def _handle_ping(params: dict[str, Any], server: ToolServer) -> dict[str, Any]:  # noqa: ARG001 — ping carries no params and is the same on every server
    """Handle the ``ping`` method — a liveness check with an empty result."""
    return {}


def _handle_notifications_initialized(
    params: dict[str, Any],  # noqa: ARG001 — notification carries no params we use
    server: ToolServer,  # noqa: ARG001 — the acknowledgement is the same on every server
) -> dict[str, Any]:
    """Acknowledge the client's ``notifications/initialized`` notification.

    A notification never receives a response body — :func:`dispatch`
    discards this return value — so the function exists purely to occupy
    a slot in ``_METHOD_HANDLERS`` and complete the handshake without
    falling through to "unknown method".
    """
    return {}


def _handle_tools_list(params: dict[str, Any], server: ToolServer) -> dict[str, Any]:  # noqa: ARG001 — tools/list carries no params
    """Handle ``tools/list`` — advertise the server's fixed tool set.

    Args:
        params: Unused.
        server: The server whose tools to list.

    Returns:
        ``{"tools": [...]}`` — one entry per registered tool, each with
        ``name``, ``description``, and ``inputSchema``.

    """
    return {"tools": [_tool_listing(spec) for spec in server.tools.values()]}


def _tool_listing(spec: Any) -> dict[str, Any]:
    """Return one ``tools/list`` entry, with ``_meta`` only when the tool has any.

    Args:
        spec: A :class:`apps.mcp_server.tools.ToolSpec`.

    Returns:
        ``name``, ``description``, ``inputSchema`` and, for a tool that
        opens an MCP Apps view, ``_meta.ui``.

    """
    entry = {
        "name": spec.name,
        "description": spec.description,
        "inputSchema": spec.input_schema,
    }
    if spec.meta:
        entry["_meta"] = spec.meta
    if spec.writes:
        # MCP tool annotations: a client treats an unannotated tool as
        # possibly writing anyway, but saying so plainly is what makes it
        # ask before calling one.
        entry["annotations"] = {
            "readOnlyHint": False,
            "destructiveHint": True,
            "idempotentHint": spec.idempotent,
            "openWorldHint": False,
        }
    return entry


def _handle_resources_list(
    params: dict[str, Any], server: ToolServer
) -> dict[str, Any]:  # noqa: ARG001 — no pagination, so no params
    """Handle ``resources/list`` — the MCP Apps ``ui://`` views and the docs.

    Args:
        params: Unused.
        server: The server whose resources to list.

    Returns:
        ``{"resources": [...]}`` — one entry per view or ``docs://`` doc.

    """
    return {"resources": [resource.listing() for resource in server.resources.values()]}


def _handle_resources_read(
    params: dict[str, Any], server: ToolServer
) -> dict[str, Any]:
    """Handle ``resources/read`` — one view's HTML, or one doc's Markdown.

    Args:
        params: ``{"uri": <ui:// or docs:// uri>}``.
        server: The server whose views to read from.

    Returns:
        ``{"contents": [...]}`` with the single matching content item.

    Raises:
        ProtocolError: ``INVALID_PARAMS`` when ``uri`` is missing, or
            ``RESOURCE_NOT_FOUND`` when no resource has that URI.

    """
    uri = params.get("uri")
    if not isinstance(uri, str) or not uri:
        raise ProtocolError(INVALID_PARAMS, "Missing or invalid 'uri'")
    resource = server.resources.get(uri)
    if resource is None:
        raise ProtocolError(RESOURCE_NOT_FOUND, f"Resource not found: {uri}")
    return {"contents": [resource.contents()]}


def _handle_tools_call(params: dict[str, Any], server: ToolServer) -> dict[str, Any]:
    """Handle ``tools/call`` — invoke one registered tool by name.

    Args:
        params: ``{"name": <tool name>, "arguments": {...}}``.
        server: The server whose tool to call.

    Returns:
        An MCP ``CallToolResult`` dict: ``content`` (always present),
        ``structuredContent`` (the tool's raw return value, on success),
        and ``isError``.

    Raises:
        ProtocolError: ``INVALID_PARAMS`` when ``name`` is missing, not a
            string, unregistered, or when ``arguments`` isn't an object —
            these are faults in the ``tools/call`` request itself, not in
            the tool's own domain logic.

    """
    name = params.get("name")
    if not isinstance(name, str) or not name:
        raise ProtocolError(INVALID_PARAMS, "Missing or invalid 'name'")
    spec = server.tools.get(name)
    if spec is None:
        raise ProtocolError(INVALID_PARAMS, f"Unknown tool: {name}")
    arguments = params.get("arguments", {})
    if not isinstance(arguments, dict):
        raise ProtocolError(INVALID_PARAMS, "'arguments' must be an object")

    try:
        result = _call_tool(spec, arguments, server)
    except ToolError as exc:
        return {"content": [{"type": "text", "text": str(exc)}], "isError": True}

    text = result.get("summary")
    if not isinstance(text, str):
        text = json.dumps(result, default=str)
    return {
        "content": [{"type": "text", "text": text}],
        "structuredContent": result,
        "isError": False,
    }


def missing_scope_message(scope: str) -> str:
    """Return the refusal for a call whose token lacks ``scope``.

    Named by the scope's own description on the consent page
    (``OAUTH2_PROVIDER["SCOPES"]``), so the sentence and the permission the
    skier was asked for read the same.

    Args:
        scope: The OAuth scope the tool needs, e.g. ``"trips"``.

    Returns:
        A sentence telling the skier how to grant it.

    """
    description = settings.OAUTH2_PROVIDER.get("SCOPES", {}).get(scope, scope)
    return (
        f"This needs the '{description}' permission, which this connection "
        "was not given. Reconnect Snowdesk to grant it."
    )


def _call_tool(spec: Any, arguments: dict[str, Any], server: ToolServer) -> Any:
    """Call one tool's handler, passing the actor to a tool that needs one.

    Args:
        spec: The :class:`apps.mcp_server.tools.ToolSpec` being called.
        arguments: The call's ``arguments``.
        server: The server answering, carrying the request's actor and the
            scopes its token holds.

    Returns:
        The handler's result.

    Raises:
        ToolError: A tool whose ``required_scope`` the token does not hold,
            or whose ``required_flag`` is off for the account; or a tool
            that writes or reads the actor's own data, called
            with no actor bound — nothing unattributed is ever changed, and
            nobody's data is read on nobody's behalf.

    """
    if spec.required_scope is not None and spec.required_scope not in server.scopes:
        raise ToolError(missing_scope_message(spec.required_scope))
    if spec.required_flag is not None and spec.required_flag not in server.flags:
        raise ToolError(f"{spec.name} is not available on this account.")
    if not (spec.writes or spec.reads_actor):
        return spec.handler(arguments)
    if server.actor is None or not server.actor.is_authenticated:
        verb = "changes the environment" if spec.writes else "reads your own data"
        raise ToolError(f"{spec.name} {verb} and needs a signed-in account.")
    return spec.handler(arguments, server.actor)


_METHOD_HANDLERS: dict[str, Any] = {
    "initialize": _handle_initialize,
    "notifications/initialized": _handle_notifications_initialized,
    "ping": _handle_ping,
    "tools/list": _handle_tools_list,
    "tools/call": _handle_tools_call,
    "resources/list": _handle_resources_list,
    "resources/read": _handle_resources_read,
}
