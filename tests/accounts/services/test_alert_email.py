"""
tests/accounts/services/test_alert_email.py — The bulletin alert email (SNOW-1327).

send_alert_email sends from the alerts sender with RFC 8058 one-click
headers, says whether it sent (SNOW-1362), declines an account that turned
email off or never verified, and lets an SMTP failure propagate.
"""

from __future__ import annotations

import smtplib
from typing import Any
from unittest.mock import patch

import pytest
from django.core import mail
from django.core.mail import EmailMultiAlternatives

from apps.accounts.models import Account
from apps.accounts.services.alert_email import (
    account_for_unsubscribe,
    send_alert_email,
    unsubscribe_token,
)
from tests.factories import AccountFactory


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
        """Both parts link to /feedback/ from the Today page (SNOW-1503)."""
        send_alert_email(AccountFactory.create(), "T", "Body.", "/map/")
        (message,) = mail.outbox
        link = "/feedback/?from=%2Ftoday%2F%3Fvia%3Dalert-email"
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
def test_unsubscribe_token_round_trip() -> None:
    """A token names its account; a forged one names nobody."""
    account = AccountFactory.create()
    assert account_for_unsubscribe(unsubscribe_token(account)) == account
    assert account_for_unsubscribe("forged:token") is None
