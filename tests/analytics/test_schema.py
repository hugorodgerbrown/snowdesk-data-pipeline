"""
tests/analytics/test_schema.py — Tests for apps.analytics.schema.ALLOWED_EVENTS.

Covers the SNOW-414 map-favourites allowlist addition: the four
``map.favourite.*`` events must be members of ``ALLOWED_EVENTS`` (so the
receiver forwards them rather than 400-ing), and a well-formed envelope
carrying one of them passes ``parse_payload`` end-to-end. Also covers the
SNOW-419 ``map.community_reports.*`` allowlist addition, and the SNOW-462
``pwa.mutation.discarded`` addition (mutation-queue account-change /
principal-mismatch discards), and the SNOW-1582 ``pwa.download.failed``
event with its property checks, the SNOW-1729 ``map.intro.*`` events, and the
SNOW-1758 ``map.tab.tapped`` event, and the SNOW-1756 ``map.phone_guide.*``
events with what the SNOW-1771 walkthrough of the menus sends.
"""

from __future__ import annotations

import pytest

from apps.analytics.schema import ALLOWED_EVENTS, TelemetrySchemaError, parse_payload


class TestFavouriteEventsAllowlisted:
    """SNOW-414: map.favourite.* events are accepted by the schema."""

    @pytest.mark.parametrize(
        "event_name",
        [
            "map.favourite.created",
            "map.favourite.deleted",
            "map.favourite.overlay_toggled",
            "map.favourite.shared",
        ],
    )
    def test_event_name_in_allowed_events(self, event_name: str) -> None:
        """Each map.favourite.* event name is a member of ALLOWED_EVENTS."""
        assert event_name in ALLOWED_EVENTS

    @pytest.mark.parametrize(
        "event_name",
        [
            "map.favourite.created",
            "map.favourite.deleted",
            "map.favourite.overlay_toggled",
            "map.favourite.shared",
        ],
    )
    def test_parse_payload_accepts_valid_envelope(self, event_name: str) -> None:
        """A well-formed single envelope carrying the event name parses cleanly."""
        envelope = {
            "event": event_name,
            "timestamp": "2026-07-18T10:00:00+00:00",
            "client_version": "2026.07.18.abc",
        }
        parsed = parse_payload(envelope)
        assert parsed == [envelope]

    def test_unknown_favourite_event_rejected(self) -> None:
        """A plausible-looking but undeclared favourite event is rejected."""
        envelope = {
            "event": "map.favourite.renamed",
            "timestamp": "2026-07-18T10:00:00+00:00",
            "client_version": "2026.07.18.abc",
        }
        with pytest.raises(TelemetrySchemaError):
            parse_payload(envelope)


class TestCommunityReportsEventsAllowlisted:
    """SNOW-419: map.community_reports.* events are accepted by the schema."""

    @pytest.mark.parametrize(
        "event_name",
        [
            "map.community_reports.overlay_toggled",
            "map.community_reports.marker_tapped",
        ],
    )
    def test_event_name_in_allowed_events(self, event_name: str) -> None:
        """Each map.community_reports.* event name is a member of ALLOWED_EVENTS."""
        assert event_name in ALLOWED_EVENTS

    @pytest.mark.parametrize(
        "event_name",
        [
            "map.community_reports.overlay_toggled",
            "map.community_reports.marker_tapped",
        ],
    )
    def test_parse_payload_accepts_valid_envelope(self, event_name: str) -> None:
        """A well-formed single envelope carrying the event name parses cleanly."""
        envelope = {
            "event": event_name,
            "timestamp": "2026-07-18T10:00:00+00:00",
            "client_version": "2026.07.18.abc",
        }
        parsed = parse_payload(envelope)
        assert parsed == [envelope]

    def test_unknown_community_reports_event_rejected(self) -> None:
        """A plausible-looking but undeclared event is rejected."""
        envelope = {
            "event": "map.community_reports.marker_dismissed",
            "timestamp": "2026-07-18T10:00:00+00:00",
            "client_version": "2026.07.18.abc",
        }
        with pytest.raises(TelemetrySchemaError):
            parse_payload(envelope)


class TestMutationDiscardedEventAllowlisted:
    """SNOW-462: pwa.mutation.discarded is accepted by the schema."""

    def test_event_name_in_allowed_events(self) -> None:
        """pwa.mutation.discarded is a member of ALLOWED_EVENTS."""
        assert "pwa.mutation.discarded" in ALLOWED_EVENTS

    def test_parse_payload_accepts_valid_envelope(self) -> None:
        """A well-formed single envelope carrying the event name parses cleanly."""
        envelope = {
            "event": "pwa.mutation.discarded",
            "timestamp": "2026-07-18T10:00:00+00:00",
            "client_version": "2026.07.18.abc",
            "properties": {"reason": "account_change", "count": 2},
        }
        parsed = parse_payload(envelope)
        assert parsed == [envelope]


class TestJsErrorEventAllowlisted:
    """SNOW-894: the client-side error reporter's event is accepted."""

    def test_event_name_in_allowed_events(self) -> None:
        """``js.error`` is a member of ALLOWED_EVENTS."""
        assert "js.error" in ALLOWED_EVENTS

    def test_parse_payload_accepts_the_opted_in_payload(self) -> None:
        """The full diagnostic payload an opted-in client sends parses cleanly."""
        envelope = {
            "event": "js.error",
            "timestamp": "2026-09-10T10:00:00+00:00",
            "client_version": "2026.09.10.abc",
            "properties": {
                "kind": "error",
                "pathname": "/",
                "message": "Failed to initialize WebGL",
                "filename": "/static/js/map.js",
                "lineno": 718,
                "colno": 12,
                "stack": "Error: Failed to initialize WebGL\n  at boot",
            },
        }
        assert parse_payload(envelope) == [envelope]

    def test_parse_payload_accepts_the_opted_out_payload(self) -> None:
        """The reduced payload an opted-out client sends parses cleanly too.

        ``js.error`` is a CRITICAL event client-side, so it is sent whatever
        the opt-in preference says; the reduced properties are what makes
        that acceptable (see ``static/js/error_reporting.js``). Both shapes
        have to reach the receiver — a schema that only knew the full one
        would 400 exactly the reports from people who opted out.
        """
        envelope = {
            "event": "js.error",
            "timestamp": "2026-09-10T10:00:00+00:00",
            "client_version": "2026.09.10.abc",
            "properties": {"kind": "error", "pathname": "/"},
            # telemetry.js strips both ids for an opted-out envelope.
            "session_id": None,
            "user_id": None,
        }
        assert parse_payload(envelope) == [envelope]

    def test_unknown_error_event_rejected(self) -> None:
        """A plausible neighbour that was never declared is still rejected."""
        envelope = {
            "event": "js.warning",
            "timestamp": "2026-09-10T10:00:00+00:00",
            "client_version": "2026.09.10.abc",
        }
        with pytest.raises(TelemetrySchemaError):
            parse_payload(envelope)


class TestContentCarriedEventAllowlisted:
    """SNOW-1311: pwa.sw.content_carried is accepted by the schema."""

    def test_event_name_in_allowed_events(self) -> None:
        """pwa.sw.content_carried is a member of ALLOWED_EVENTS."""
        assert "pwa.sw.content_carried" in ALLOWED_EVENTS

    def test_parse_payload_accepts_valid_envelope(self) -> None:
        """The envelope sw.js's activate handler emits parses cleanly."""
        envelope = {
            "event": "pwa.sw.content_carried",
            "timestamp": "2026-10-30T10:00:00+00:00",
            "client_version": "2026.10.30.abc",
            "properties": {
                "cache_version": "snowdesk-shell-abc123",
                "result": "incomplete",
                "copied": 41,
                "failed": 1,
            },
        }
        assert parse_payload(envelope) == [envelope]


_FAILURE: dict[str, object] = {"path": "/t/1.pbf", "status": 404, "kind": "not-found"}


def _download_failed(**overrides: object) -> dict[str, object]:
    """Return a well-formed ``pwa.download.failed`` envelope."""
    properties: dict[str, object] = {
        "run_kind": "region",
        "outcome": "failed",
        "stage": "content-plan",
        "reason": "failed",
        "kind": "not-found",
        "planned": 3,
        "ok": 2,
        "failed": 1,
        "failures": [{"path": "/api/ski-tours/", "status": 404, "kind": "not-found"}],
    }
    properties.update(overrides)
    return {
        "event": "pwa.download.failed",
        "timestamp": "2026-11-29T10:00:00+00:00",
        "client_version": "2026.11.29.abc",
        "properties": properties,
    }


class TestDownloadFailedEvent:
    """SNOW-1582: a failed download's event is accepted, and checked."""

    def test_event_name_in_allowed_events(self) -> None:
        """``pwa.download.failed`` is a member of ALLOWED_EVENTS."""
        assert "pwa.download.failed" in ALLOWED_EVENTS

    def test_parse_payload_accepts_the_event(self) -> None:
        """The shape download_run_log_core.js sends parses cleanly."""
        envelope = _download_failed()
        assert parse_payload(envelope) == [envelope]

    def test_a_connection_failure_has_a_null_status(self) -> None:
        """A rejected fetch has no status, and that is allowed."""
        envelope = _download_failed(
            failures=[{"path": "/t/1.pbf", "status": None, "kind": "connection"}]
        )
        assert parse_payload(envelope) == [envelope]

    @pytest.mark.parametrize(
        "overrides",
        [
            {"kind": "stopped", "outcome": "stopped", "failures": []},
            {"stage": "", "reason": "", "kind": ""},
            {"reason": "blob-failed"},
            {
                "failures": [
                    {"path": "/" + "t" * 299, "status": 404, "kind": "not-found"}
                ]
            },
            {"planned": 0, "ok": 0, "failed": 0},
            {"answered": 0},
            {"answered": 7},
        ],
    )
    def test_every_known_value_is_accepted(self, overrides: dict[str, object]) -> None:
        """The edges of each vocabulary parse."""
        envelope = _download_failed(**overrides)
        assert parse_payload(envelope) == [envelope]

    @pytest.mark.parametrize(
        "field", ["run_kind", "outcome", "stage", "kind", "reason"]
    )
    @pytest.mark.parametrize("value", [["warm"], {"stage": "warm"}])
    def test_a_list_or_dict_in_a_field_is_refused(
        self, field: str, value: object
    ) -> None:
        """An unhashable value is refused, not a TypeError."""
        with pytest.raises(TelemetrySchemaError):
            parse_payload(_download_failed(**{field: value}))

    @pytest.mark.parametrize("value", [-1, True, "1", None, 1.5])
    def test_answered_must_be_a_count(self, value: object) -> None:
        """``answered`` is optional, but a non-negative integer when sent."""
        with pytest.raises(TelemetrySchemaError, match="answered"):
            parse_payload(_download_failed(answered=value))

    @pytest.mark.parametrize("value", [["not-found"], {"kind": "not-found"}])
    def test_a_list_or_dict_as_a_failure_kind_is_refused(self, value: object) -> None:
        """The same for a failure's own kind."""
        with pytest.raises(TelemetrySchemaError):
            parse_payload(_download_failed(failures=[{**_FAILURE, "kind": value}]))

    @pytest.mark.parametrize(
        "overrides",
        [
            # run_kind, outcome, stage and kind: their vocabularies only.
            {"run_kind": "bulk"},
            {"run_kind": None},
            {"outcome": "ok"},
            {"stage": 3},
            {"stage": "warmup"},
            {"kind": "anything"},
            # reason: a slug of at most 40 characters.
            {"reason": ["failed"]},
            {"reason": "Blob Failed"},
            {"reason": "a" * 41},
            {"reason": "blob-failed: region-basemap-tiles 500"},
            # counts: non-negative integers.
            {"planned": -1},
            {"ok": "2"},
            {"failed": True},
            {"planned": None},
            # failures: at most five, each a short path, status, kind.
            {"failures": "none"},
            {"failures": [_FAILURE] * 6},
            {"failures": ["/t/1.pbf"]},
            {"failures": [{**_FAILURE, "path": "/t/1.pbf?key=secret"}]},
            {"failures": [{**_FAILURE, "path": "/t/1.pbf#frag"}]},
            {"failures": [{**_FAILURE, "path": "t/1.pbf"}]},
            {"failures": [{**_FAILURE, "path": "https://h.test/t/1.pbf"}]},
            {"failures": [{**_FAILURE, "path": "/" + "t" * 300}]},
            {"failures": [{**_FAILURE, "path": 7}]},
            {"failures": [{**_FAILURE, "status": "404"}]},
            {"failures": [{**_FAILURE, "status": True}]},
            {"failures": [{"path": "/t/1.pbf", "status": 404}]},
            {"failures": [{**_FAILURE, "kind": "stopped"}]},
        ],
    )
    def test_a_malformed_event_is_refused(self, overrides: dict[str, object]) -> None:
        """Anything outside the vocabularies, or malformed, is refused."""
        with pytest.raises(TelemetrySchemaError):
            parse_payload(_download_failed(**overrides))


class TestTabEvent:
    """SNOW-1758: a tap on the installed app's tab bar."""

    def test_parse_payload_accepts_it_with_its_properties(self) -> None:
        """The event, carrying what app_tab_taps.js sends, parses cleanly."""
        envelope = {
            "event": "map.tab.tapped",
            "timestamp": "2026-12-27T10:00:00+00:00",
            "client_version": "2026.12.27.abc",
            "properties": {
                "tab": "saved",
                "opens": True,
                "on_map": False,
                "bar": "app",
            },
        }
        assert parse_payload(envelope) == [envelope]


class TestIntroEvents:
    """SNOW-1729: the first-launch intro's three events replace map.welcome.chosen."""

    @pytest.mark.parametrize(
        ("event_name", "properties"),
        [
            ("map.intro.shown", {"trigger": "auto"}),
            ("map.intro.shown", {"trigger": "replay"}),
            ("map.intro.shown", {"trigger": "link"}),
            ("map.intro.card", {"index": 3, "key": "weather-map"}),
            ("map.intro.chosen", {"choice": "start", "index": 8}),
            ("map.intro.chosen", {"choice": "region", "index": 1}),
        ],
    )
    def test_parse_payload_accepts_each_with_its_properties(
        self, event_name: str, properties: dict[str, object]
    ) -> None:
        """Each event, carrying the properties map_intro.js sends, parses cleanly."""
        envelope = {
            "event": event_name,
            "timestamp": "2026-12-23T10:00:00+00:00",
            "client_version": "2026.12.23.abc",
            "properties": properties,
        }
        assert parse_payload(envelope) == [envelope]

    def test_the_welcome_event_is_retired(self) -> None:
        """The retired card's map.welcome.chosen is no longer accepted."""
        assert "map.welcome.chosen" not in ALLOWED_EVENTS
        with pytest.raises(TelemetrySchemaError):
            parse_payload(
                {
                    "event": "map.welcome.chosen",
                    "timestamp": "2026-12-23T10:00:00+00:00",
                    "client_version": "2026.12.23.abc",
                }
            )


class TestPhoneGuideEventsAllowlisted:
    """SNOW-1756: the cards that say how to use the phone's bar."""

    @pytest.mark.parametrize(
        ("event", "properties"),
        [
            ("map.phone_guide.shown", {"card": "controls", "trigger": "menu"}),
            # SNOW-1771: the walkthrough of the menus.
            ("map.phone_guide.shown", {"card": "tour", "trigger": "auto"}),
            ("map.phone_guide.shown", {"card": "tour", "trigger": "replay"}),
            ("map.phone_guide.chosen", {"choice": "done", "step": 8}),
            ("map.phone_guide.chosen", {"choice": "close", "step": 3}),
            ("map.help_menu.chosen", {"choice": "tour"}),
        ],
    )
    def test_parse_payload_accepts_it_with_its_properties(
        self, event: str, properties: dict[str, str | int]
    ) -> None:
        """Each event, carrying what phone_guide.js and map_help.js send, parses."""
        envelope = {
            "event": event,
            "timestamp": "2026-12-27T10:00:00+00:00",
            "client_version": "2026.12.27.abc",
            "properties": properties,
        }
        assert parse_payload(envelope) == [envelope]
