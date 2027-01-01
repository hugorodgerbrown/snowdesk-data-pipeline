"""
tests/mcp_server/test_protocol.py — Tests for apps.mcp_server.protocol.

Covers the JSON-RPC 2.0 envelope (every reserved error code), the MCP
handshake methods (``initialize``, ``notifications/initialized``,
``ping``), the tool-invocation methods (``tools/list``, ``tools/call``),
and the MCP Apps resource methods (``resources/list``, ``resources/read``).

The ``tools/call`` section also exercises every ``_handle_*`` adapter in
``apps.mcp_server.tools`` end-to-end (the dispatcher entry point a real MCP
client actually calls), plus every argument-validation error branch in
``apps.mcp_server.tools``'s ``_require_str`` / ``_required_iso_date`` /
``_optional_iso_date`` helpers — the direct-call tests in
``tests/mcp_server/test_tools.py`` only cover the business functions, not
the adapters that unpack a JSON-RPC ``arguments`` dict into them.
"""

from __future__ import annotations

import datetime
from datetime import UTC
from typing import Any

import pytest
from django.core.cache import cache
from freezegun import freeze_time

from apps.bulletins.models import RegionDayRating
from apps.bulletins.services.render_model import RENDER_MODEL_VERSION
from apps.mcp_server import protocol
from apps.mcp_server.alps_week_tools import ALPS_WEEK_TOOLS
from apps.mcp_server.place_snow_tools import PLACE_SNOW_TOOLS
from apps.mcp_server.tools import TOOLS, ToolSpec
from apps.mcp_server.trip_tools import TRIP_TOOLS
from apps.mcp_server.ui_resources import (
    ALPS_WEEK_URI,
    DANGER_MAP_URI,
    PLACE_SNOW_URI,
    RESOURCE_MIME_TYPE,
    UI_RESOURCES,
)
from apps.mcp_server.weather_tools import WEATHER_TOOLS
from tests.factories import (
    BulletinFactory,
    MicroRegionFactory,
    RegionBulletinFactory,
    RegionDayRatingFactory,
    ResortFactory,
    UserFactory,
)


@pytest.fixture(autouse=True)
def clear_mcp_candidate_cache() -> None:
    """Ensure the resolvers candidate-pool cache is clear before every test."""
    cache.clear()


def _request(method: str, params: dict | None = None, request_id: object = 1) -> dict:
    """Build a well-formed JSON-RPC 2.0 request envelope."""
    envelope: dict = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        envelope["params"] = params
    if request_id is not None:
        envelope["id"] = request_id
    return envelope


# ---------------------------------------------------------------------------
# Envelope-level errors
# ---------------------------------------------------------------------------


def test_non_dict_payload_is_invalid_request() -> None:
    """A non-object payload (e.g. a bare list) is -32600 Invalid Request."""
    response = protocol.dispatch(["not", "an", "object"])
    assert response is not None
    assert response["error"]["code"] == protocol.INVALID_REQUEST


def test_wrong_jsonrpc_version_is_invalid_request() -> None:
    """A payload missing/mismatching 'jsonrpc': '2.0' is Invalid Request."""
    response = protocol.dispatch({"jsonrpc": "1.0", "method": "ping", "id": 1})
    assert response is not None
    assert response["error"]["code"] == protocol.INVALID_REQUEST


def test_missing_method_is_invalid_request() -> None:
    """A payload with no 'method' key is Invalid Request."""
    response = protocol.dispatch({"jsonrpc": "2.0", "id": 1})
    assert response is not None
    assert response["error"]["code"] == protocol.INVALID_REQUEST


def test_non_object_params_is_invalid_params() -> None:
    """A non-object 'params' value is -32602 Invalid Params."""
    response = protocol.dispatch(
        {"jsonrpc": "2.0", "method": "ping", "params": "bad", "id": 1}
    )
    assert response is not None
    assert response["error"]["code"] == protocol.INVALID_PARAMS


def test_unknown_method_is_method_not_found() -> None:
    """An unrecognised method is -32601 Method Not Found."""
    response = protocol.dispatch(_request("prompts/list"))
    assert response is not None
    assert response["error"]["code"] == protocol.METHOD_NOT_FOUND


def test_response_echoes_the_request_id() -> None:
    """The response envelope's 'id' matches the request's 'id'."""
    response = protocol.dispatch(_request("ping", request_id="abc-123"))
    assert response is not None
    assert response["id"] == "abc-123"


def test_parse_error_response_has_null_id() -> None:
    """parse_error_response() (used for unparsable bodies) has a null id."""
    response = protocol.parse_error_response()
    assert response["id"] is None
    assert response["error"]["code"] == protocol.PARSE_ERROR


# ---------------------------------------------------------------------------
# Notifications
# ---------------------------------------------------------------------------


def test_notification_gets_no_response() -> None:
    """A request with no 'id' key (a notification) gets no response body."""
    response = protocol.dispatch(
        {"jsonrpc": "2.0", "method": "notifications/initialized"}
    )
    assert response is None


def test_notification_for_unknown_method_still_gets_no_response() -> None:
    """An unknown-method notification is silently dropped, not an error."""
    response = protocol.dispatch({"jsonrpc": "2.0", "method": "notifications/bogus"})
    assert response is None


# ---------------------------------------------------------------------------
# initialize / ping
# ---------------------------------------------------------------------------


def test_initialize_echoes_supported_client_version() -> None:
    """initialize() echoes the client's protocolVersion when we support it."""
    response = protocol.dispatch(
        _request(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "smoke", "version": "0.0.1"},
            },
        )
    )
    assert response is not None
    result = response["result"]
    assert result["protocolVersion"] == "2024-11-05"
    assert result["serverInfo"]["name"] == "snowdesk"
    assert "tools" in result["capabilities"]


def test_initialize_falls_back_to_preferred_on_unsupported_client_version() -> None:
    """initialize() returns PROTOCOL_VERSION when the client asks for an unknown version."""
    response = protocol.dispatch(
        _request(
            "initialize",
            {
                "protocolVersion": "2099-01-01",
                "capabilities": {},
                "clientInfo": {"name": "smoke", "version": "0.0.1"},
            },
        )
    )
    assert response is not None
    assert response["result"]["protocolVersion"] == protocol.PROTOCOL_VERSION


def test_initialize_returns_preferred_version_when_client_omits_it() -> None:
    """initialize() returns PROTOCOL_VERSION when the client sends no protocolVersion."""
    response = protocol.dispatch(_request("initialize", {}))
    assert response is not None
    assert response["result"]["protocolVersion"] == protocol.PROTOCOL_VERSION


def test_ping_returns_empty_result() -> None:
    """ping() returns an empty result object."""
    response = protocol.dispatch(_request("ping"))
    assert response is not None
    assert response["result"] == {}


# ---------------------------------------------------------------------------
# tools/list
# ---------------------------------------------------------------------------


def test_tools_list_returns_all_registered_tools() -> None:
    """tools/list advertises every registered tool with name/description/inputSchema."""
    response = protocol.dispatch(_request("tools/list"))
    assert response is not None
    names = {t["name"] for t in response["result"]["tools"]}
    assert len(response["result"]["tools"]) == 33
    assert names == set(TOOLS) | set(WEATHER_TOOLS) | set(ALPS_WEEK_TOOLS) | set(
        PLACE_SNOW_TOOLS
    ) | set(TRIP_TOOLS) | {
        "search_docs",
        "read_doc",
        "list_docs",
    }
    assert set(TRIP_TOOLS) == {
        "find_trip_options",
        "create_trip",
        "update_trip",
        "my_trips",
    }
    assert set(WEATHER_TOOLS) == {
        "get_alps_week",
        "get_place_forecast",
        "get_measured_snow",
        "get_forecast_accuracy",
        "get_forecast_changes",
        "get_observations",
    }
    assert set(ALPS_WEEK_TOOLS) == {"show_alps_week", "get_alps_week_dots"}
    assert set(PLACE_SNOW_TOOLS) == {"show_place_snow"}
    assert names - {"search_docs", "read_doc", "list_docs"} - set(TRIP_TOOLS) - set(
        WEATHER_TOOLS
    ) - set(ALPS_WEEK_TOOLS) - set(PLACE_SNOW_TOOLS) == {
        "search_regions",
        "get_current_conditions",
        "get_avalanche_problems",
        "get_danger_history",
        "list_resorts_in_region",
        "get_bulletin_metadata",
        "get_bulletin_raw",
        "bulk_current_conditions",
        "find_regions_near",
        "get_danger_trend",
        "get_regional_snapshot",
        "list_regions",
        "region_info",
        "list_locations_in_region",
        "get_location_weather",
        "show_danger_map",
        "get_danger_map_geometry",
    }
    for tool in response["result"]["tools"]:
        assert tool["description"]
        assert tool["inputSchema"]["type"] == "object"


def test_tools_list_carries_meta_only_for_app_tools() -> None:
    """Only the MCP Apps tools carry ``_meta.ui``; the rest have no ``_meta``."""
    response = protocol.dispatch(_request("tools/list"))
    assert response is not None
    by_name = {t["name"]: t for t in response["result"]["tools"]}
    assert by_name["show_danger_map"]["_meta"] == {
        "ui": {"resourceUri": DANGER_MAP_URI}
    }
    assert by_name["get_danger_map_geometry"]["_meta"]["ui"]["visibility"] == ["app"]
    assert by_name["show_alps_week"]["_meta"] == {"ui": {"resourceUri": ALPS_WEEK_URI}}
    assert by_name["get_alps_week_dots"]["_meta"] == {
        "ui": {"resourceUri": ALPS_WEEK_URI, "visibility": ["app"]}
    }
    assert by_name["show_place_snow"]["_meta"] == {
        "ui": {"resourceUri": PLACE_SNOW_URI}
    }
    assert "_meta" not in by_name["search_regions"]
    assert "_meta" not in by_name["get_alps_week"]
    # Three MCP Apps: the danger map, the Alps' week and the place's snow.
    assert {
        tool["_meta"]["ui"]["resourceUri"]
        for tool in by_name.values()
        if "_meta" in tool
    } == {DANGER_MAP_URI, ALPS_WEEK_URI, PLACE_SNOW_URI}


def test_tools_list_annotates_the_trip_writes_only() -> None:
    """create_trip and update_trip say they write; the trip reads do not."""
    response = protocol.dispatch(_request("tools/list"))
    assert response is not None
    by_name = {t["name"]: t for t in response["result"]["tools"]}
    for name in ("create_trip", "update_trip"):
        assert by_name[name]["annotations"]["readOnlyHint"] is False
        assert by_name[name]["inputSchema"]["required"][-1] == "commit"
    for name in ("find_trip_options", "my_trips"):
        assert "annotations" not in by_name[name]
    assert by_name["find_trip_options"]["inputSchema"]["required"] == ["date"]


def test_tools_list_says_create_trip_is_not_idempotent() -> None:
    """Repeating create_trip adds a trip; repeating update_trip changes nothing more."""
    response = protocol.dispatch(_request("tools/list"))
    assert response is not None
    by_name = {t["name"]: t for t in response["result"]["tools"]}
    assert by_name["create_trip"]["annotations"]["idempotentHint"] is False
    assert by_name["update_trip"]["annotations"]["idempotentHint"] is True


# ---------------------------------------------------------------------------
# resources/list, resources/read (MCP Apps)
# ---------------------------------------------------------------------------


def test_initialize_advertises_resources_capability() -> None:
    """``initialize`` advertises ``resources`` beside ``tools``."""
    response = protocol.dispatch(_request("initialize", {}))
    assert response is not None
    assert response["result"]["capabilities"] == {"tools": {}, "resources": {}}


def test_resources_list_returns_the_danger_map_view() -> None:
    """``resources/list`` lists the ui:// views first, with the Apps MIME type.

    The rider-facing docs follow it as ``docs://`` resources (SNOW-1393).
    """
    response = protocol.dispatch(_request("resources/list"))
    assert response is not None
    resources = response["result"]["resources"]
    assert resources[0] == {
        "uri": DANGER_MAP_URI,
        "name": "Avalanche danger map",
        "description": UI_RESOURCES[DANGER_MAP_URI].description,
        "mimeType": RESOURCE_MIME_TYPE,
    }
    assert resources[1] == {
        "uri": ALPS_WEEK_URI,
        "name": "The Alps' week",
        "description": UI_RESOURCES[ALPS_WEEK_URI].description,
        "mimeType": RESOURCE_MIME_TYPE,
    }
    assert resources[2] == {
        "uri": PLACE_SNOW_URI,
        "name": "A place's snow",
        "description": UI_RESOURCES[PLACE_SNOW_URI].description,
        "mimeType": RESOURCE_MIME_TYPE,
    }
    assert all(r["uri"].startswith("docs://") for r in resources[3:])


def test_resources_read_returns_html_and_csp() -> None:
    """``resources/read`` returns the view's HTML with its CSP in ``_meta.ui``."""
    response = protocol.dispatch(_request("resources/read", {"uri": DANGER_MAP_URI}))
    assert response is not None
    [content] = response["result"]["contents"]
    assert content["uri"] == DANGER_MAP_URI
    assert content["mimeType"] == RESOURCE_MIME_TYPE
    assert content["text"].startswith("<!DOCTYPE html>")
    assert content["_meta"]["ui"]["csp"]["connectDomains"] == [
        "https://tiles.openfreemap.org"
    ]


def test_resources_read_returns_the_alps_week_view() -> None:
    """SNOW-1795: the Alps' week view reads with its own CSP."""
    response = protocol.dispatch(_request("resources/read", {"uri": ALPS_WEEK_URI}))
    assert response is not None
    [content] = response["result"]["contents"]
    assert content["uri"] == ALPS_WEEK_URI
    assert content["mimeType"] == RESOURCE_MIME_TYPE
    assert "<title>The Alps' week</title>" in content["text"]
    assert content["_meta"]["ui"]["csp"]["connectDomains"] == [
        "https://tiles.openfreemap.org"
    ]


def test_resources_read_returns_the_place_snow_view() -> None:
    """SNOW-1796: the place's snow view reads with an empty CSP."""
    response = protocol.dispatch(_request("resources/read", {"uri": PLACE_SNOW_URI}))
    assert response is not None
    [content] = response["result"]["contents"]
    assert content["uri"] == PLACE_SNOW_URI
    assert content["mimeType"] == RESOURCE_MIME_TYPE
    assert "<title>A place's snow</title>" in content["text"]
    assert content["_meta"]["ui"]["csp"] == {
        "connectDomains": [],
        "resourceDomains": [],
    }


def test_resources_read_unknown_uri_is_resource_not_found() -> None:
    """An unknown URI is MCP's -32002 resource-not-found error."""
    response = protocol.dispatch(_request("resources/read", {"uri": "ui://nope"}))
    assert response is not None
    assert response["error"]["code"] == protocol.RESOURCE_NOT_FOUND


def test_resources_read_missing_uri_is_invalid_params() -> None:
    """A missing ``uri`` is -32602 Invalid Params."""
    response = protocol.dispatch(_request("resources/read", {}))
    assert response is not None
    assert response["error"]["code"] == protocol.INVALID_PARAMS


# ---------------------------------------------------------------------------
# tools/call
# ---------------------------------------------------------------------------


def test_tools_call_unknown_tool_is_invalid_params() -> None:
    """tools/call with an unregistered tool name is -32602 Invalid Params."""
    response = protocol.dispatch(
        _request("tools/call", {"name": "not_a_real_tool", "arguments": {}})
    )
    assert response is not None
    assert response["error"]["code"] == protocol.INVALID_PARAMS


def test_tools_call_missing_name_is_invalid_params() -> None:
    """tools/call with no 'name' key is -32602 Invalid Params."""
    response = protocol.dispatch(_request("tools/call", {"arguments": {}}))
    assert response is not None
    assert response["error"]["code"] == protocol.INVALID_PARAMS


@pytest.mark.django_db
def test_tools_call_happy_path_returns_structured_content() -> None:
    """A successful tool call returns content, structuredContent, isError=False."""
    MicroRegionFactory.create(region_id="CH-4115", name="Bas-Valais")
    response = protocol.dispatch(
        _request(
            "tools/call", {"name": "search_regions", "arguments": {"query": "CH-4115"}}
        )
    )
    assert response is not None
    result = response["result"]
    assert result["isError"] is False
    assert result["content"][0]["type"] == "text"
    assert result["structuredContent"]["query"] == "CH-4115"


@pytest.mark.django_db
def test_tools_call_domain_error_is_reported_as_tool_error_not_protocol_error() -> None:
    """A domain-level failure (unknown region_id) is isError=True, not a JSON-RPC error."""
    response = protocol.dispatch(
        _request(
            "tools/call",
            {
                "name": "get_current_conditions",
                "arguments": {"region_id": "XX-0000"},
            },
        )
    )
    assert response is not None
    assert "error" not in response
    result = response["result"]
    assert result["isError"] is True
    assert "XX-0000" in result["content"][0]["text"]


@pytest.mark.django_db
def test_tools_call_get_avalanche_problems_returns_structured_content() -> None:
    """get_avalanche_problems round-trips through tools/call and returns problem data."""
    region = MicroRegionFactory.create(region_id="CH-4115", name="Bas-Valais")
    target_date = datetime.date(2026, 3, 10)
    bulletin = BulletinFactory.create(
        issued_at=datetime.datetime.combine(
            target_date, datetime.time(17, 0), tzinfo=UTC
        ),
        valid_from=datetime.datetime.combine(
            target_date, datetime.time(8, 0), tzinfo=UTC
        ),
        valid_to=datetime.datetime.combine(
            target_date, datetime.time(17, 0), tzinfo=UTC
        ),
        # The tool reads the render model's traits, never the CAAML
        # (SNOW-1342).
        render_model_version=RENDER_MODEL_VERSION,
        render_model={
            "version": RENDER_MODEL_VERSION,
            "traits": [
                {
                    "category": "dry",
                    "time_period": "all_day",
                    "problems": [
                        {
                            "problem_type": "wind_slab",
                            "danger_rating_value": "considerable",
                            "aspects": ["N"],
                            "elevation": None,
                            "comment_html": "",
                        }
                    ],
                }
            ],
        },
    )
    RegionBulletinFactory.create(bulletin=bulletin, region=region)

    response = protocol.dispatch(
        _request(
            "tools/call",
            {
                "name": "get_avalanche_problems",
                "arguments": {"region_id": "CH-4115", "date": "2026-03-10"},
            },
        )
    )
    assert response is not None
    result = response["result"]
    assert result["isError"] is False
    assert result["structuredContent"]["region_id"] == "CH-4115"
    assert result["structuredContent"]["count"] == 1
    assert result["structuredContent"]["problems"][0]["problem_type"] == "wind_slab"


@pytest.mark.django_db
@freeze_time("2026-03-10")
def test_tools_call_get_danger_history_returns_structured_content() -> None:
    """get_danger_history round-trips through tools/call and returns day data."""
    region = MicroRegionFactory.create(region_id="CH-4115", name="Bas-Valais")
    RegionDayRatingFactory.create(
        region=region,
        date=datetime.date(2026, 1, 10),
        max_rating=RegionDayRating.Rating.HIGH,
    )
    response = protocol.dispatch(
        _request(
            "tools/call",
            {
                "name": "get_danger_history",
                "arguments": {
                    "region_id": "CH-4115",
                    "from_date": "2026-01-01",
                    "to_date": "2026-01-31",
                },
            },
        )
    )
    assert response is not None
    result = response["result"]
    assert result["isError"] is False
    assert result["structuredContent"]["region_id"] == "CH-4115"
    assert result["structuredContent"]["count"] == 1
    assert result["structuredContent"]["days"][0]["max_rating"] == "high"


@pytest.mark.django_db
def test_tools_call_list_resorts_in_region_returns_structured_content() -> None:
    """list_resorts_in_region round-trips through tools/call and returns resorts."""
    region = MicroRegionFactory.create(region_id="CH-4115", name="Bas-Valais")
    ResortFactory.create(
        name="Verbier", region=region, latitude=46.0961, longitude=7.2286
    )
    response = protocol.dispatch(
        _request(
            "tools/call",
            {
                "name": "list_resorts_in_region",
                "arguments": {"region_id": "CH-4115"},
            },
        )
    )
    assert response is not None
    result = response["result"]
    assert result["isError"] is False
    assert result["structuredContent"]["count"] == 1
    assert result["structuredContent"]["resorts"][0]["name"] == "Verbier"


# ---------------------------------------------------------------------------
# tools/call — argument-validation error branches
# ---------------------------------------------------------------------------
#
# These exercise the _require_str / _required_iso_date / _optional_iso_date
# helpers in apps.mcp_server.tools via the same tools/call round-trip a real MCP
# client uses. A validation failure is a ToolError, so it surfaces as
# isError=True with the message in content[0]["text"] — not a JSON-RPC
# protocol-level error.


def _call_tool(name: str, arguments: dict[str, object]) -> dict[str, Any]:
    """Dispatch a tools/call request and return the unwrapped CallToolResult."""
    response = protocol.dispatch(
        _request("tools/call", {"name": name, "arguments": arguments})
    )
    assert response is not None
    result: dict[str, Any] = response["result"]
    return result


def test_require_str_missing_key_is_a_tool_error() -> None:
    """A missing required string argument (e.g. 'query') is a tool error."""
    result = _call_tool("search_regions", {})
    assert result["isError"] is True
    assert "query" in result["content"][0]["text"]


def test_require_str_blank_value_is_a_tool_error() -> None:
    """A blank (whitespace-only) required string argument is a tool error."""
    result = _call_tool("search_regions", {"query": "   "})
    assert result["isError"] is True
    assert "query" in result["content"][0]["text"]


def test_require_str_non_string_value_is_a_tool_error() -> None:
    """A non-string value for a required string argument is a tool error."""
    result = _call_tool("search_regions", {"query": 42})
    assert result["isError"] is True
    assert "query" in result["content"][0]["text"]


def test_required_iso_date_missing_key_is_a_tool_error() -> None:
    """A missing required date argument (e.g. 'from_date') is a tool error."""
    result = _call_tool(
        "get_danger_history",
        {"region_id": "CH-4115", "to_date": "2026-01-31"},
    )
    assert result["isError"] is True
    assert "from_date" in result["content"][0]["text"]


def test_required_iso_date_non_string_value_is_a_tool_error() -> None:
    """A non-string value for a required date argument is a tool error."""
    result = _call_tool(
        "get_danger_history",
        {"region_id": "CH-4115", "from_date": 20260101, "to_date": "2026-01-31"},
    )
    assert result["isError"] is True
    assert "from_date" in result["content"][0]["text"]


def test_required_iso_date_malformed_string_is_a_tool_error() -> None:
    """A malformed (unparsable) ISO date string is a tool error."""
    result = _call_tool(
        "get_danger_history",
        {
            "region_id": "CH-4115",
            "from_date": "not-a-date",
            "to_date": "2026-01-31",
        },
    )
    assert result["isError"] is True
    assert "from_date" in result["content"][0]["text"]


def test_optional_iso_date_non_string_value_is_a_tool_error() -> None:
    """A non-string value for an optional date argument is a tool error."""
    result = _call_tool(
        "get_current_conditions",
        {"region_id": "CH-4115", "date": 20260101},
    )
    assert result["isError"] is True
    assert "date" in result["content"][0]["text"]


@pytest.mark.django_db
def test_optional_iso_date_valid_string_is_parsed() -> None:
    """A well-formed 'date' string is parsed and used, not just left to default."""
    MicroRegionFactory.create(region_id="CH-4115", name="Bas-Valais")
    result = _call_tool(
        "get_current_conditions",
        {"region_id": "CH-4115", "date": "2026-04-08"},
    )
    assert result["isError"] is False
    assert result["structuredContent"]["date"] == "2026-04-08"


def test_min_rating_non_string_value_is_a_tool_error() -> None:
    """A non-string 'min_rating' value is a tool error."""
    result = _call_tool(
        "get_danger_history",
        {
            "region_id": "CH-4115",
            "from_date": "2026-01-01",
            "to_date": "2026-01-31",
            "min_rating": 3,
        },
    )
    assert result["isError"] is True
    assert "min_rating" in result["content"][0]["text"]


# ---------------------------------------------------------------------------
# tools/call — the actor and the token's scopes (SNOW-1512)
# ---------------------------------------------------------------------------


def _echo_actor(arguments: dict[str, Any], actor: Any) -> dict[str, Any]:
    """A handler that answers with the actor it was given."""
    return {"summary": "ok", "actor": actor.pk}


def _server_with(spec: ToolSpec, **bound: Any) -> protocol.ToolServer:
    """Return a one-tool server, with ``bound`` (actor, scopes) bound."""
    return protocol.ToolServer(
        name="test", tools={spec.name: spec}, resources={}, **bound
    )


def _dispatch_to(server: protocol.ToolServer, name: str) -> dict[str, Any]:
    """Call ``name`` on ``server`` and return the CallToolResult."""
    response = protocol.dispatch(
        _request("tools/call", {"name": name, "arguments": {}}), server
    )
    assert response is not None
    result: dict[str, Any] = response["result"]
    return result


_READS_ACTOR = ToolSpec(
    name="whoami",
    description="Reads the actor.",
    input_schema={"type": "object"},
    handler=_echo_actor,
    reads_actor=True,
)
_NEEDS_TRIPS = ToolSpec(
    name="book",
    description="Writes for the actor.",
    input_schema={"type": "object"},
    handler=_echo_actor,
    writes=True,
    required_scope="trips",
)


@pytest.mark.django_db
def test_call_tool_passes_the_actor_to_a_tool_that_reads_it() -> None:
    """A ``reads_actor`` tool is called with the bound user."""
    user = UserFactory.create()
    result = _dispatch_to(_server_with(_READS_ACTOR, actor=user), "whoami")
    assert result["isError"] is False
    assert result["structuredContent"]["actor"] == user.pk


def test_call_tool_refuses_a_tool_that_reads_the_actor_without_one() -> None:
    """No actor bound: refused, and the handler never runs."""
    result = _dispatch_to(_server_with(_READS_ACTOR), "whoami")
    assert result["isError"] is True
    assert "whoami reads your own data" in result["content"][0]["text"]


@pytest.mark.django_db
def test_call_tool_refuses_a_required_scope_the_token_lacks() -> None:
    """A tool needing ``trips`` on an ``mcp``-only token names the permission."""
    server = _server_with(
        _NEEDS_TRIPS, actor=UserFactory.create(), scopes=frozenset({"mcp"})
    )
    result = _dispatch_to(server, "book")
    assert result["isError"] is True
    text = result["content"][0]["text"]
    assert "'Create and change trips' permission" in text
    assert "Reconnect Snowdesk" in text


@pytest.mark.django_db
def test_call_tool_runs_a_required_scope_the_token_holds() -> None:
    """The same tool on a token holding ``trips`` runs."""
    user = UserFactory.create()
    server = _server_with(_NEEDS_TRIPS, actor=user, scopes=frozenset({"mcp", "trips"}))
    assert _dispatch_to(server, "book")["structuredContent"]["actor"] == user.pk


def test_missing_scope_message_falls_back_to_the_scope_name() -> None:
    """An unconfigured scope is named as itself."""
    assert "'nonesuch' permission" in protocol.missing_scope_message("nonesuch")


_NEEDS_FLAG = ToolSpec(
    name="week",
    description="Follows a flag-gated page.",
    input_schema={"type": "object"},
    handler=lambda arguments: {"ran": True},
    required_flag="weather_page",
)


def test_call_tool_refuses_a_required_flag_that_is_off() -> None:
    """SNOW-1794: without the flag the tool refuses; the handler never runs."""
    result = _dispatch_to(_server_with(_NEEDS_FLAG), "week")
    assert result["isError"] is True
    assert result["content"][0]["text"] == "week is not available on this account."


def test_call_tool_runs_a_required_flag_that_is_on() -> None:
    """With the flag bound on, the tool runs."""
    server = _server_with(_NEEDS_FLAG, flags=frozenset({"weather_page"}))
    assert _dispatch_to(server, "week")["structuredContent"] == {"ran": True}
