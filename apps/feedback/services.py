"""
apps/feedback/services.py — Saving a feedback message and telling Hugo.

``submit_feedback`` is the one way a ``FeedbackMessage`` is made. It saves
the row and enqueues ``send_feedback_notification``, which emails the
message to ``settings.FEEDBACK_NOTIFY_EMAIL`` with Reply-To set to the
sender, so a reply is one press in a mail client. The email is a task, never
sent on the request path (invariant 3). With the setting empty nothing is
enqueued: the message is in the admin and that is all.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from django.conf import settings
from django.core.mail import EmailMessage
from django.db import transaction
from django.template.loader import render_to_string
from django.urls import reverse
from django_tasks import task

from apps.feedback.models import FeedbackMessage

if TYPE_CHECKING:
    from django.contrib.auth.models import User

logger = logging.getLogger(__name__)

# The longest User-Agent kept; the column is this wide.
_USER_AGENT_MAX: int = 300


def submit_feedback(
    *,
    message: str,
    email: str,
    user: "User | None",
    page: str,
    release: str,
    user_agent: str,
) -> FeedbackMessage:
    """Save one feedback message and queue the email that announces it.

    Args:
        message: What the reader wrote, already stripped.
        email: Where a reply goes; the account's address for a signed-in
            reader, else what they typed, else blank.
        user: The signed-in reader, or None.
        page: The same-site path they came from, already checked.
        release: The release label they were on.
        user_agent: Their browser's User-Agent.

    Returns:
        The saved FeedbackMessage.

    """
    feedback = FeedbackMessage.objects.create(
        message=message,
        email=email,
        user=user,
        page=page,
        release=release,
        user_agent=user_agent[:_USER_AGENT_MAX],
    )
    logger.info("Feedback %s received from %s", feedback.pk, page or "(no page)")
    if settings.FEEDBACK_NOTIFY_EMAIL:
        # On commit, so the worker never looks for a row that rolled back.
        transaction.on_commit(lambda: send_feedback_notification.enqueue(feedback.pk))
    return feedback


@task()
def send_feedback_notification(feedback_id: int) -> None:
    """Email one feedback message to the feedback address.

    Reply-To is the sender's email when there is one, so replying in a mail
    client answers the reader directly. A row deleted before the worker ran
    is skipped.

    Args:
        feedback_id: The FeedbackMessage's primary key.

    """
    feedback = FeedbackMessage.objects.filter(pk=feedback_id).first()
    if feedback is None:
        logger.info("Feedback %s is gone; nothing to send", feedback_id)
        return
    recipient = settings.FEEDBACK_NOTIFY_EMAIL
    if not recipient:
        return
    admin_path = reverse("admin:feedback_feedbackmessage_change", args=[feedback.pk])
    context = {
        "feedback": feedback,
        "admin_url": f"{settings.SITE_BASE_URL.rstrip('/')}{admin_path}",
    }
    body = render_to_string("feedback/emails/feedback_notification.txt", context)
    email = EmailMessage(
        subject=f"Snowdesk feedback: {feedback.excerpt}",
        body=body,
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[recipient],
        reply_to=[feedback.email] if feedback.email else None,
    )
    email.send()
    logger.info("Feedback %s emailed", feedback.pk)
