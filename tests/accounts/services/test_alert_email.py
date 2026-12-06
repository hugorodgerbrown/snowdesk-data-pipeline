"""
tests/accounts/services/test_alert_email.py — The bulletin alert email (SNOW-1327).

send_alert_email sends from the alerts sender with RFC 8058 one-click
headers, says whether it sent (SNOW-1362), declines an account that turned
email off or never verified, and lets an SMTP failure propagate.

SNOW-1552: given rows, the email names the day and every place: its
subject and preheader, the Snowdesk mark, who released it and when in the
reader's zone, a level tile per place in its EAWS colour, the button to /today/
and the footer, in both parts; and every message has its own
``X-Entity-Ref-ID``.

The level tile holds the figure ("2", "–" unrated) and replaced SNOW-1576's
alert icon on place rows; a move shows, "no change" does not.
"""

from __future__ import annotations

import datetime
import re
import smtplib
from typing import Any
from unittest.mock import patch

import pytest
from django.core import mail
from django.core.mail import EmailMultiAlternatives

from apps.accounts.models import Account
from apps.accounts.services.alert_email import (
    _chip_rows,
    account_for_unsubscribe,
    release_lines,
    send_alert_email,
    unsubscribe_token,
)
from apps.bulletins.services.alert_wording import (
    PlaceAlert,
    SnowAlert,
    email_rows,
    email_snow_rows,
)
from apps.bulletins.services.bulletin_change import (
    BulletinState,
    ProblemState,
    summarise_change,
)
from tests.factories import AccountFactory

MONDAY = datetime.date(2026, 1, 19)
# 16:00 in London, 17:00 in the Alps.
RELEASED = datetime.datetime(2026, 1, 18, 16, 0, tzinfo=datetime.UTC).isoformat()
WIND = ProblemState("wind_slab", ("N", "NE", "E"), lower=2400, rating="considerable")


def _place(
    label: str, before: str | None, after: str, *problems: ProblemState
) -> PlaceAlert:
    """Return one place moving from ``before`` to ``after``."""
    previous = BulletinState(rating=before) if before is not None else None
    return PlaceAlert(
        region_id="CH-4115",
        label=label,
        target_date=MONDAY,
        kind="new",
        change=summarise_change(
            previous, BulletinState(rating=after, problems=problems)
        ),
    )


def _tile(bg: str, fg: str, text: str) -> re.Pattern[str]:
    """Return a pattern for a level tile in ``bg``/``fg`` holding ``text``."""
    return re.compile(rf'background: {bg}; color: {fg}">\s*{re.escape(text)}\s*</div>')


def two_rows() -> list[dict[str, Any]]:
    """Return Verbier up to Considerable and Val d'Hérens held at Moderate."""
    return email_rows(
        [
            _place("Val d'Hérens", "moderate", "moderate", WIND),
            _place("Verbier", "moderate", "considerable", WIND),
        ]
    )


def send_new(account: Account, **overrides: Any) -> EmailMultiAlternatives:
    """Send the SNOW-1552 email for two places and return it."""
    kwargs: dict[str, Any] = {
        "rows": two_rows(),
        "subject": "Switzerland · Monday's bulletin: Verbier, Val d'Hérens",
        "released_at": RELEASED,
        "day": "Monday",
    } | overrides
    assert send_alert_email(
        account, "Monday's avalanche bulletin", "SLF", "/today/", **kwargs
    )
    message = mail.outbox[-1]
    assert isinstance(message, EmailMultiAlternatives)
    return message


def html_of(message: EmailMultiAlternatives) -> str:
    """Return the message's HTML part, a tag's close joined to its text."""
    html, _ = message.alternatives[0]
    return re.sub(r'"\s+>', '">', str(html))


@pytest.mark.django_db
class TestSendAlertEmail:
    """send_alert_email sends synchronously and returns whether it went."""

    def test_sends_with_one_click_headers(self, settings: Any) -> None:
        """The message carries List-Unsubscribe and the one-click POST header."""
        settings.ALERTS_FROM_EMAIL = "alerts@example.com"
        account = AccountFactory.create()
        assert (
            send_alert_email(
                account, "Verbier · Saturday: Moderate (2)", "Body.", "/map/"
            )
            is True
        )
        (message,) = mail.outbox
        assert isinstance(message, EmailMultiAlternatives)
        assert message.from_email == "alerts@example.com"
        assert message.subject == "Verbier · Saturday: Moderate (2)"
        assert message.extra_headers["List-Unsubscribe-Post"] == (
            "List-Unsubscribe=One-Click"
        )
        assert (
            "/account/alerts/unsubscribe/" in message.extra_headers["List-Unsubscribe"]
        )
        assert "Body." in message.body
        html, _ = message.alternatives[0]
        assert "Open the bulletin" in str(html)

    def test_carries_a_feedback_link(self) -> None:
        """Both parts link to /feedback/ from the alert's page (SNOW-1503)."""
        send_alert_email(AccountFactory.create(), "T", "Body.", "/CH-4115/")
        (message,) = mail.outbox
        link = "/feedback/?from=%2FCH-4115%2F"
        assert "Tell me what you think:" in message.body
        assert link in message.body
        assert isinstance(message, EmailMultiAlternatives)
        html, _ = message.alternatives[0]
        assert link in str(html)

    def test_reply_to_is_the_feedback_mailbox_when_set(self, settings: Any) -> None:
        """ALERTS_REPLY_TO_EMAIL becomes the Reply-To (SNOW-1503)."""
        settings.ALERTS_REPLY_TO_EMAIL = "feedback@example.com"
        send_alert_email(AccountFactory.create(), "T", "Body.", "/map/")
        (message,) = mail.outbox
        assert message.reply_to == ["feedback@example.com"]

    def test_no_reply_to_when_unset(self, settings: Any) -> None:
        """Empty adds no Reply-To; a reply goes to the From:."""
        settings.ALERTS_REPLY_TO_EMAIL = ""
        send_alert_email(AccountFactory.create(), "T", "Body.", "/map/")
        (message,) = mail.outbox
        assert message.reply_to == []

    def test_never_is_not_emailed(self) -> None:
        """An account that stopped alert email is not emailed: False."""
        account = AccountFactory.create(alert_email=Account.AlertEmail.NEVER)
        assert send_alert_email(account, "t", "b", "/") is False
        assert mail.outbox == []

    def test_force_emails_a_never_account(self) -> None:
        """An operator's resend (SNOW-1493) overrides NEVER."""
        account = AccountFactory.create(alert_email=Account.AlertEmail.NEVER)
        assert send_alert_email(account, "t", "b", "/", force=True) is True
        assert len(mail.outbox) == 1

    def test_force_still_skips_unverified(self) -> None:
        """Forcing never emails an unproven address."""
        account = AccountFactory.create(is_verified=False)
        assert send_alert_email(account, "t", "b", "/", force=True) is False
        assert mail.outbox == []

    def test_unverified_is_not_emailed(self) -> None:
        """An unproven address is never emailed: False."""
        account = AccountFactory.create(is_verified=False)
        assert send_alert_email(account, "t", "b", "/") is False
        assert mail.outbox == []

    def test_no_address_is_not_emailed(self) -> None:
        """An account with no address on file: False, nothing sent."""
        account = AccountFactory.create()
        account.user.email = ""
        assert send_alert_email(account, "t", "b", "/") is False
        assert mail.outbox == []

    def test_backend_that_sends_nothing_is_false(self) -> None:
        """A backend that accepts no message: False."""
        account = AccountFactory.create()
        with patch.object(EmailMultiAlternatives, "send", return_value=0):
            assert send_alert_email(account, "t", "b", "/") is False

    def test_smtp_failure_propagates(self) -> None:
        """An SMTP error is not swallowed: the delivery worker records it."""
        account = AccountFactory.create()
        with (
            patch.object(
                EmailMultiAlternatives,
                "send",
                side_effect=smtplib.SMTPException("down"),
            ),
            pytest.raises(smtplib.SMTPException),
        ):
            send_alert_email(account, "t", "b", "/")
        assert mail.outbox == []


@pytest.mark.django_db
class TestTheEmailNamesEachPlace:
    """The email names the day and every place (SNOW-1552)."""

    def test_subject_and_preheader(self) -> None:
        """The subject names the places; the preview leads with the first."""
        message = send_new(AccountFactory.create(time_zone="Europe/London"))
        assert (
            message.subject == "Switzerland · Monday's bulletin: Verbier, Val d'Hérens"
        )
        assert (
            "Considerable (3) in Verbier, up from Moderate. "
            "SLF released it at 16:00 GMT." in html_of(message)
        )
        assert "display: none" in html_of(message)

    def test_a_label_with_a_newline_keeps_the_subject_on_one_line(self) -> None:
        """A favourite's name is the person's text; the header stays valid."""
        message = send_new(
            AccountFactory.create(), subject="Switzerland · Monday's bulletin: Hut\nA"
        )
        assert message.subject == "Switzerland · Monday's bulletin: Hut A"

    def test_a_label_is_escaped_in_the_html(self) -> None:
        """Markup in a place's name renders as text, never as HTML."""
        rows = two_rows()
        rows[0] = {**rows[0], "label": '<b>Hut</b> & "Co"'}
        html = html_of(send_new(AccountFactory.create(), rows=rows))
        assert "<b>Hut</b>" not in html
        assert "&lt;b&gt;Hut&lt;/b&gt; &amp;" in html

    def test_wordmark_and_mark(self, settings: Any) -> None:
        """The Snowdesk name and the app icon, by an absolute URL."""
        settings.SITE_BASE_URL = "https://snowdesk.example"
        html = html_of(send_new(AccountFactory.create()))
        assert "Snowdesk" in html
        assert 'src="https://snowdesk.example/static/icons/pwa/icon-192' in html

    def test_release_line_in_a_london_account(self) -> None:
        """One time, in the account's zone, named by its abbreviation."""
        message = send_new(AccountFactory.create(time_zone="Europe/London"))
        line = "Released by SLF at 16:00 GMT"
        assert line in html_of(message)
        assert line in message.body
        assert "SLF released it at 16:00 GMT." in html_of(message)
        assert "your time" not in html_of(message)
        assert "in the Alps" not in html_of(message)

    def test_release_line_with_no_zone_is_alps_time(self) -> None:
        """No zone saved: the Alps' clock, named CET."""
        message = send_new(AccountFactory.create(time_zone=""))
        assert "Released by SLF at 17:00 CET" in html_of(message)
        assert "Alps time" not in html_of(message)
        assert "SLF released it at 17:00 CET." in html_of(message)

    @pytest.mark.parametrize(
        ("zone", "released", "expected"),
        [
            ("Europe/Zurich", "2026-07-18T15:00:00+00:00", "17:00 CEST"),
            ("America/New_York", "2026-01-18T16:00:00+00:00", "11:00 EST"),
            ("UTC", "2026-01-18T16:00:00+00:00", "16:00 UTC"),
        ],
    )
    def test_release_line_names_the_zone(
        self, zone: str, released: str, expected: str
    ) -> None:
        """Summer time and other zones carry their own abbreviation."""
        account = AccountFactory.create(time_zone=zone)
        line, preview = release_lines(account, "SLF", released)
        assert line == f"Released by SLF at {expected}"
        assert preview == f"SLF released it at {expected}."

    def test_a_queued_no_change_is_still_blanked(self) -> None:
        """A row queued before 2026-12-06 may carry "no change": left out."""
        rows = email_rows([_place("Verbier", "considerable", "considerable", WIND)])
        [row] = _chip_rows([{**rows[0], "trend": "no change"}])
        assert row["trend"] == ""

    def test_release_lines(self) -> None:
        """A zone on the Alps' clock, several times, and no provider."""
        paris = AccountFactory.create(time_zone="Europe/Paris")
        assert release_lines(paris, "SLF", RELEASED) == (
            "Released by SLF at 17:00 CET",
            "SLF released it at 17:00 CET.",
        )
        assert release_lines(paris, "SLF and ALBINA", "") == (
            "Released by SLF and ALBINA",
            "Released by SLF and ALBINA.",
        )
        assert release_lines(paris, "", RELEASED) == ("", "")

    def test_every_place_has_a_row_with_its_tile(self) -> None:
        """Each place, its lead problem and move, and a tile in its colour."""
        message = send_new(AccountFactory.create())
        html = html_of(message)
        assert "Verbier" in html and "Val d&#x27;Hérens" in html
        assert "Wind slab on N, NE, E above 2,400 m" in html
        assert "up from Moderate" in html and "no change" not in html
        assert _tile("#ff9900", "#1a1916", "3").search(html)
        assert _tile("#ffff00", "#1a1916", "2").search(html)
        assert 'title="3 Considerable"' in html
        assert html.index("Verbier") < html.index("Val d&#x27;Hérens")

    @pytest.mark.parametrize(
        ("rating", "tile"),
        [
            ("low", ("#ccff66", "#1a1916", "1")),
            ("high", ("#ff0000", "#ffffff", "4")),
            ("very_high", ("#820100", "#ffffff", "5")),
            ("", ("#f5f3ef", "#6b6860", "–")),
        ],
    )
    def test_tile_colour_per_level(
        self, rating: str, tile: tuple[str, str, str]
    ) -> None:
        """Every level takes the EAWS palette's colour; unrated is neutral."""
        rows = email_rows([_place("Verbier", None, rating)])
        assert _tile(*tile).search(
            html_of(send_new(AccountFactory.create(), rows=rows))
        )

    def test_place_row_has_no_level_icon(self) -> None:
        """The tile replaced SNOW-1576's alert icon on a place's row."""
        rows = email_rows([_place("Verbier", None, "considerable")])
        [row] = _chip_rows(rows)
        assert "icon_url" not in row
        html = html_of(send_new(AccountFactory.create(), rows=rows))
        assert "alert-level-" not in html

    def test_no_change_is_left_out(self) -> None:
        """Only a move is written; "no change" is blanked in both parts."""
        rows = email_rows([_place("Verbier", "considerable", "considerable", WIND)])
        [row] = _chip_rows(rows)
        assert row["trend"] == ""
        message = send_new(AccountFactory.create(), rows=rows)
        assert "no change" not in html_of(message)
        assert "no change" not in message.body

    def test_sends_with_no_staticfiles_manifest(
        self, settings: Any, tmp_path: Any
    ) -> None:
        """The task worker's case: manifest storage, nothing collected.

        Production's worker builds headless, with no collectstatic, so
        ``static()`` raised for every image and no detailed alert email
        went out from 30 November to 4 December 2026.
        """
        settings.SITE_BASE_URL = "https://snowdesk.example"
        settings.DEBUG = False  # with DEBUG on, static() never reads the manifest
        settings.STATIC_ROOT = tmp_path
        settings.STORAGES = {
            **settings.STORAGES,
            "staticfiles": {
                "BACKEND": "django.contrib.staticfiles.storage."
                "ManifestStaticFilesStorage"
            },
        }
        rows = email_rows([_place("Verbier", None, "considerable")])
        html = html_of(send_new(AccountFactory.create(), rows=rows))
        assert 'src="https://snowdesk.example/static/icons/pwa/icon-192.png"' in html

    def test_unrated_row_has_a_neutral_tile(self) -> None:
        """A place with no rating shows a dash, named "No rating"."""
        rows = email_rows([_place("Verbier", None, "")])
        html = html_of(send_new(AccountFactory.create(), rows=rows))
        assert 'title="No rating"' in html
        assert "Danger level" not in html

    def test_button_opens_today(self, settings: Any) -> None:
        """The button names the day and opens the Today page."""
        settings.SITE_BASE_URL = "https://snowdesk.example"
        message = send_new(AccountFactory.create())
        html = html_of(message)
        assert "See Monday's bulletins</a>" in html
        assert 'href="https://snowdesk.example/today/"' in html
        assert "Open the bulletin" not in html
        assert "See Monday's bulletins: https://snowdesk.example/today/" in (
            message.body
        )

    def test_footer_keeps_its_three_links(self) -> None:
        """Change what you get, Stop alert emails, Tell me what you think."""
        message = send_new(AccountFactory.create())
        for words in ("Change what you get", "Stop alert emails", "Tell me what"):
            assert words in html_of(message)
            assert words in message.body
        assert "/account/alerts/unsubscribe/" in html_of(message)
        assert "/feedback/?from=%2Ftoday%2F" in html_of(message)

    def test_every_send_has_its_own_entity_ref(self) -> None:
        """X-Entity-Ref-ID differs per message, so Gmail never threads them."""
        account = AccountFactory.create()
        first = send_new(account)
        second = send_new(account)
        assert send_alert_email(account, "t", "b", "/")
        ids = {m.extra_headers["X-Entity-Ref-ID"] for m in mail.outbox}
        assert len(ids) == 3
        assert first.extra_headers["X-Entity-Ref-ID"]
        assert second.extra_headers["X-Entity-Ref-ID"]

    def test_text_part_carries_the_same_facts(self) -> None:
        """The plain part: title, release line, each row, the button's link."""
        body = send_new(AccountFactory.create(time_zone="Europe/London")).body
        assert body.startswith("Monday's avalanche bulletin\n")
        assert "Verbier: 3 Considerable" in body
        assert "Wind slab on N, NE, E above 2,400 m · up from Moderate" in body
        assert "Val d'Hérens: 2 Moderate" in body
        assert (
            "Val d'Hérens: 2 Moderate\n  Wind slab on N, NE, E above 2,400 m\n" in body
        )
        assert "&#x27;" not in body

    def test_no_rows_renders_the_earlier_email(self) -> None:
        """A task queued before SNOW-1552: title as subject, body, old button."""
        account = AccountFactory.create()
        send_alert_email(
            account,
            "New avalanche bulletin",
            "Bulletin released at 17:00 by SLF.",
            "/today/",
            subject="ignored",
        )
        (message,) = mail.outbox
        assert message.subject == "New avalanche bulletin"
        assert "Bulletin released at 17:00 by SLF." in message.body
        assert isinstance(message, EmailMultiAlternatives)
        assert "Open the bulletin" in html_of(message)


def snow_rows() -> list[dict[str, Any]]:
    """Return Zermatt's 35 cm by Monday, danger rising to 4 (SNOW-1575)."""
    return email_snow_rows(
        [
            SnowAlert(
                label="Zermatt",
                total_cm=35.0,
                snow_day=MONDAY,
                onset_at=datetime.datetime(2026, 1, 18, 20, tzinfo=datetime.UTC),
                snow_day_level=4,
                today_level=3,
            )
        ]
    )


@pytest.mark.django_db
class TestTheEmailCarriesNewSnow:
    """SNOW-1575: the powder lines, with a bulletin alert or alone."""

    def test_joined_to_a_bulletin_email(self) -> None:
        """A 'New snow' heading and a line per place, in both parts."""
        message = send_new(AccountFactory.create(), snow_rows=snow_rows())
        html = html_of(message)
        assert "New snow" in html
        assert "35 cm by Monday. Danger rising to 4." in html
        assert _tile("#ff0000", "#ffffff", "4").search(html)
        assert 'title="Danger level 4"' in html
        assert "alert-level-" not in html
        assert "Zermatt: 35 cm by Monday. Danger rising to 4." in message.body
        assert "See Monday's bulletins" in message.body

    def test_a_line_with_no_level_has_a_neutral_tile(self) -> None:
        """A place with no level on either day shows the unrated dash."""
        rows = [{**snow_rows()[0], "level": 0}]
        html = html_of(send_new(AccountFactory.create(), snow_rows=rows))
        assert _tile("#f5f3ef", "#6b6860", "–").search(html)
        assert "Danger level" not in html

    def test_a_powder_only_email(self) -> None:
        """No bulletin rows: the snow alone, opening the forecast."""
        assert send_alert_email(
            AccountFactory.create(),
            "New snow at Zermatt",
            "",
            "/weather/abc/",
            subject="New snow at Zermatt",
            day="Monday",
            snow_rows=snow_rows(),
        )
        message = mail.outbox[-1]
        assert isinstance(message, EmailMultiAlternatives)
        assert message.subject == "New snow at Zermatt"
        html = html_of(message)
        assert "Zermatt: 35 cm by Monday. Danger rising to 4." in html  # preheader
        assert ">See the forecast</a>" in html
        assert "bulletins" not in message.body.split("---")[0].replace(
            "bulletin alerts", ""
        )
        assert "Zermatt: 35 cm by Monday. Danger rising to 4." in message.body
        assert "See the forecast: http" in message.body

    def test_respects_the_alert_email_setting(self) -> None:
        """Email off: a powder email is not sent either."""
        account = AccountFactory.create(alert_email=Account.AlertEmail.NEVER)
        assert not send_alert_email(
            account, "New snow at Zermatt", "", "/today/", snow_rows=snow_rows()
        )
        assert mail.outbox == []


@pytest.mark.django_db
def test_unsubscribe_token_round_trip() -> None:
    """A token names its account; a forged one names nobody."""
    account = AccountFactory.create()
    assert account_for_unsubscribe(unsubscribe_token(account)) == account
    assert account_for_unsubscribe("forged:token") is None
