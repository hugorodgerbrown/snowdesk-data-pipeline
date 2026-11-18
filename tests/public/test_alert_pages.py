"""
tests/public/test_alert_pages.py — The bulletin alert surfaces on the
public site (SNOW-1325, SNOW-1328, SNOW-949).

Covers:
  - The region body's "Since <day>'s bulletin" strip: behind the
    bulletin_alerts flag, in the alert's own words, absent without a
    bulletin the day before.
  - The region body's "Alerts for this region" switch (SNOW-1498, which
    replaced SNOW-1325's one-line prompt): on when a place in the region
    alerts, a line while the account's alerts are off, at the foot of the
    bulletin page and above "Sync with map terrain" in the map sheet;
    nothing signed out or with the flag off.
  (The page every alert opens, /today/, is tests/public/test_today_page.py.)
  - /_alerts-replay/: staff only, a season grouped by week.
"""

from __future__ import annotations

import datetime
import re
from typing import Any
from unittest.mock import patch

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from waffle.testutils import override_flag

from apps.accounts.models import Account
from apps.bulletins.services.render_model import RENDER_MODEL_VERSION
from apps.bulletins.services.replay import ReplayedAlert
from tests.factories import (
    AccountFactory,
    BulletinFactory,
    FavouriteFactory,
    MicroRegionFactory,
    RegionBulletinFactory,
    RegionDayRatingFactory,
    ResortFactory,
    UserFactory,
)
from tests.map.test_region_sheet import _TILES, _render_model


def _publish(
    region: Any,
    day: datetime.date,
    key: str,
    *,
    subdivision: str | None = None,
    problems: list[dict[str, Any]] | None = None,
) -> None:
    """Make a bulletin at ``key`` authoritative for (region, day), linked too."""
    start = datetime.datetime.combine(day, datetime.time.min, tzinfo=datetime.UTC)
    rm = _render_model()
    rm["danger"]["key"] = key
    rm["danger"]["subdivision"] = subdivision
    if problems is not None:
        rm["traits"][0]["problems"] = problems
    bulletin = BulletinFactory.create(
        source="SLF",
        pdf_url="https://www.slf.ch/bulletin.pdf",
        issued_at=start,
        valid_from=start,
        valid_to=start + datetime.timedelta(days=1),
        render_model=rm,
        render_model_version=RENDER_MODEL_VERSION,
    )
    RegionBulletinFactory.create(bulletin=bulletin, region=region)
    RegionDayRatingFactory.create(
        region=region, date=day, max_rating=key, source_bulletin=bulletin
    )


def _sheet(client: Client, region: Any) -> str:
    """Return the region sheet body for today."""
    url = reverse(
        "public:region_sheet_partial", kwargs={"region_id": region.region_id.lower()}
    )
    return client.get(url, HTTP_HX_REQUEST="true").content.decode()


@pytest.fixture()
def flag(db: Any) -> Any:
    """Turn bulletin_alerts on."""
    with override_flag("bulletin_alerts", active=True):
        yield


@pytest.fixture()
def region(db: Any) -> Any:
    """Return a region rated moderate yesterday and considerable today."""
    region = MicroRegionFactory.create(name="Martigny-Verbier")
    today = timezone.localdate()
    _publish(region, today - datetime.timedelta(days=1), "moderate")
    _publish(region, today, "considerable")
    return region


@pytest.fixture()
def signed_in(client: Client, db: Any) -> None:
    """Sign the test client in: the strip is never shown to anonymous pages."""
    client.force_login(AccountFactory.create().user)


@pytest.mark.usefixtures("flag", "signed_in")
class TestSinceStrip:
    """The strip at the top of the region body."""

    def test_names_the_move(self, client: Client, region: Any) -> None:
        """Yesterday moderate, today considerable: up, both tiles, in words too."""
        content = _sheet(client, region)
        assert 'data-testid="since-strip"' in content
        assert 'data-direction="up"' in content
        assert "Since " in content
        # The tiles are decorative; the move is said for a screen reader.
        assert '<span class="sr-only">Up from Moderate (2).</span>' in content
        assert re.search(
            r'data-level="moderate"[^>]*data-testid="since-strip-previous"', content
        )
        assert re.search(
            r'data-level="considerable"[^>]*data-testid="since-strip-current"',
            content,
        )

    def test_level_only_move_says_the_problems_held(
        self, client: Client, region: Any
    ) -> None:
        """A level move with the same problems never claims the level held."""
        content = _sheet(client, region)
        assert "No change to the problems." in content
        assert "No change to the level or the problems." not in content

    def test_held_level_still_shows_both_tiles(self, client: Client, db: Any) -> None:
        """A held level draws both tiles and the held mark (Hugo, 2026-11-18)."""
        held = MicroRegionFactory.create()
        today = timezone.localdate()
        _publish(held, today - datetime.timedelta(days=1), "considerable")
        _publish(held, today, "considerable")
        content = _sheet(client, held)
        assert 'data-direction="held"' in content
        assert 'data-testid="since-strip-previous"' in content
        assert 'data-testid="since-strip-current"' in content
        assert "▸◂" in content

    def test_neutral_sub_rating_reads_as_the_cards_do(
        self, client: Client, db: Any
    ) -> None:
        """SLF's neutral "=" shows on the tile, though it is no move."""
        region = MicroRegionFactory.create()
        today = timezone.localdate()
        _publish(region, today - datetime.timedelta(days=1), "considerable")
        _publish(region, today, "considerable", subdivision="=")
        content = _sheet(client, region)
        assert 'data-direction="held"' in content
        assert re.search(r'data-testid="since-strip-current"\s*>3=<', content)
        assert "No change to the level or the problems." in content

    def test_rows_say_what_moved_not_how(self, client: Client, db: Any) -> None:
        """A row per problem that came, changed or went; no aspects or heights."""
        region = MicroRegionFactory.create()
        today = timezone.localdate()
        base = _render_model()["traits"][0]["problems"][0]
        _publish(
            region,
            today - datetime.timedelta(days=1),
            "considerable",
            problems=[base, {**base, "problem_type": "wet_snow"}],
        )
        _publish(
            region,
            today,
            "considerable",
            problems=[
                {**base, "aspects": ["N", "NE", "E", "SE"]},
                {**base, "problem_type": "new_snow"},
            ],
        )
        content = _sheet(client, region)
        rows = re.findall(
            r'data-testid="since-strip-row"\s*data-status="(\w+)"', content
        )
        assert rows == ["new", "changed", "gone"]
        assert "New snow" in content
        assert "Conditions changed" in content
        assert "Aspect changed" not in content
        assert "Wet snow" in content
        strip = content.split('data-testid="since-strip"', 1)[1].split("</ul>", 1)[0]
        assert "2,200" not in strip
        assert "above" not in strip

    def test_quiet_day(self, client: Client, db: Any) -> None:
        """A day that moved nothing says so in one line."""
        quiet = MicroRegionFactory.create()
        today = timezone.localdate()
        _publish(quiet, today - datetime.timedelta(days=1), "considerable")
        _publish(quiet, today, "considerable")
        assert "No change to the level or the problems." in _sheet(client, quiet)

    def test_absent_without_the_day_before(self, client: Client, db: Any) -> None:
        """No bulletin yesterday: no strip."""
        first = MicroRegionFactory.create()
        _publish(first, timezone.localdate(), "low")
        assert "since-strip" not in _sheet(client, first)


@pytest.mark.usefixtures("flag")
def test_strip_is_not_shown_signed_out(client: Client, region: Any) -> None:
    """Anonymous pages skip the strip, and the flag lookup with it."""
    assert "since-strip" not in _sheet(client, region)


@pytest.mark.usefixtures("signed_in")
def test_strip_is_flag_gated(client: Client, region: Any) -> None:
    """Without the flag the strip does not render."""
    with override_flag("bulletin_alerts", active=False):
        assert "since-strip" not in _sheet(client, region)


_SLOT = 'data-testid="region-alerts-slot"'


def _page(client: Client, region: Any) -> str:
    """Return the region's bulletin page for today."""
    return client.get(region.get_absolute_url()).content.decode()


def _switch(client: Client, content: str) -> str:
    """Load the switch the way the slot in ``content`` does, over htmx."""
    url = re.search(r'data-testid="region-alerts-slot"\s+hx-get="([^"]+)"', content)
    assert url, "no region alerts slot"
    return client.get(url.group(1), HTTP_HX_REQUEST="true").content.decode()


def _switch_is_on(content: str) -> bool:
    """Whether the rendered region alerts switch is checked."""
    tag = re.search(r'<input\s[^>]*id="region-alerts-toggle"[^>]*>', content)
    assert tag, "no region alerts switch"
    return re.search(r"\bchecked\b", tag.group(0)) is not None


@pytest.mark.usefixtures("flag")
class TestRegionAlertsSwitch:
    """The "Alerts for this region" switch at the foot of the bulletin."""

    def test_off_for_an_unfollowed_region(self, client: Client, region: Any) -> None:
        """Signed in, nothing followed here: the switch, off, and no old line."""
        account = AccountFactory.create(notify_when=Account.NotifyWhen.CHANGES)
        client.force_login(account.user)
        page = _page(client, region)
        assert "You get alerts for this region." not in page
        # SNOW-1325's old "Turn on alerts" link. Not the installed app's
        # first-launch card, "Turn on alerts?" (SNOW-1513), which every page
        # carries hidden for a signed-in reader with alerts on.
        assert not re.search(r"Turn on alerts(?!\?)", page)
        switch = _switch(client, page)
        assert "Alerts for this region" in switch
        assert not _switch_is_on(switch)
        assert "region-alerts-account-off" not in switch

    def test_on_when_a_resort_in_the_region_alerts(
        self, client: Client, region: Any
    ) -> None:
        """A saved resort in the region, alerts on: the switch is on."""
        account = AccountFactory.create(notify_when=Account.NotifyWhen.CHANGES)
        FavouriteFactory.create(
            user=account.user, resort=ResortFactory.create(region=region)
        )
        client.force_login(account.user)
        assert _switch_is_on(_switch(client, _page(client, region)))

    def test_off_when_the_followed_place_is_switched_off(
        self, client: Client, region: Any
    ) -> None:
        """A region pin with its alerts off leaves the switch off."""
        account = AccountFactory.create(notify_when=Account.NotifyWhen.CHANGES)
        FavouriteFactory.create(
            user=account.user, region=region, region_pin=True, alerts=False
        )
        client.force_login(account.user)
        assert not _switch_is_on(_switch(client, _sheet(client, region)))

    def test_account_off_says_so_with_a_link(self, client: Client, region: Any) -> None:
        """notify_when OFF: the switch still shows, and the settings line."""
        account = AccountFactory.create(notify_when=Account.NotifyWhen.OFF)
        FavouriteFactory.create(user=account.user, region=region, region_pin=True)
        client.force_login(account.user)
        switch = _switch(client, _page(client, region))
        assert _switch_is_on(switch)
        assert "Alerts are off for your account." in switch
        assert f"{reverse('accounts:settings')}#settings-alerts" in switch

    def test_the_page_body_ends_with_it(self, client: Client, region: Any) -> None:
        """On the bulletin page it is the body's last block: one slot."""
        client.force_login(AccountFactory.create().user)
        content = _page(client, region)
        assert content.count(_SLOT) == 1
        assert (
            reverse("favourites:region_alerts", kwargs={"region_id": region.region_id})
            in content
        )
        # The page carries no reader's state: it is cached by bulletin.
        assert "region-alerts-toggle" not in content

    def test_the_sheet_draws_it_above_the_terrain_switch(
        self, client: Client, region: Any, settings: Any
    ) -> None:
        """In the map sheet, once, directly above "Sync with map terrain"."""
        settings.TERRAIN_CLASS_TILE_URL = _TILES
        client.force_login(AccountFactory.create().user)
        content = _sheet(client, region)
        assert content.count(_SLOT) == 1
        assert content.index(_SLOT) < content.index(
            'data-testid="region-sheet-terrain"'
        )

    def test_nothing_signed_out(self, client: Client, region: Any) -> None:
        """A visitor gets no switch, on the page or in the sheet."""
        assert "region-alerts" not in _page(client, region)
        assert "region-alerts" not in _sheet(client, region)

    def test_nothing_without_an_account(self, client: Client, region: Any) -> None:
        """A user with no Account (createsuperuser) has no alerts to switch."""
        client.force_login(UserFactory.create())
        assert "region-alerts" not in _sheet(client, region)


@pytest.mark.usefixtures("signed_in")
def test_switch_is_flag_gated(client: Client, region: Any) -> None:
    """Without the flag the switch does not render."""
    with override_flag("bulletin_alerts", active=False):
        assert "region-alerts" not in _page(client, region)
        assert "region-alerts" not in _sheet(client, region)


class TestReplayPage:
    """/_alerts-replay/."""

    def test_staff_only(self, client: Client, db: Any) -> None:
        """A non-staff user is sent to the admin sign-in."""
        client.force_login(AccountFactory.create().user)
        assert client.get("/_alerts-replay/").status_code == 302

    def test_groups_by_week(self, client: Client, db: Any) -> None:
        """Sent alerts render, grouped by week; skipped only with all=1."""
        when = datetime.datetime(2026, 1, 16, 16, 0, tzinfo=datetime.UTC)
        alerts = [
            ReplayedAlert(
                when,
                when,
                datetime.date(2026, 1, 17),
                "new",
                "SENT",
                "Verbier · Saturday: Moderate (2)",
                "Body.",
                "/map/",
            ),
            ReplayedAlert(
                when,
                when,
                datetime.date(2026, 1, 17),
                "new",
                "SKIPPED",
                "Skipped title",
                "Body.",
                "/map/",
            ),
        ]
        client.force_login(UserFactory.create())
        with patch("apps.public.debug_views.replay_archive", return_value=alerts):
            content = client.get("/_alerts-replay/?source=bogus&mode=bogus").content
            assert b"Verbier \xc2\xb7 Saturday" in content
            assert b"Skipped title" not in content
            content = client.get("/_alerts-replay/?all=1").content
            assert b"Skipped title" in content
            assert content.count(b'data-testid="replay-week"') == 1
