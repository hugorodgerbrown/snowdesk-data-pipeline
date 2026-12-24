"""
apps/social/services/briefing_post.py — The day's post: transitions and publishing.

Every change to a ``SocialPost`` goes through here: preparing the day's row,
the render job's two callbacks, staff's Hold / Release / Publish now /
Retry Facebook, and the publish flow itself.

**Claiming.** Publishing is claimed in one transaction — ``select_for_update``,
check the status, then a conditional update to ``PUBLISHING`` — so the
scheduler and a button can never both post. A row left ``PUBLISHING`` by a
run that died (no write for ``STALE_CLAIM``) may be claimed again; the saved
ids then let the new run resume.

**Idempotency.** Each Meta step's id is saved the moment Meta returns it, and
a retry skips every step whose id is already saved, so a run cut off after
Meta answered never posts Instagram twice. Meta can publish the carousel and
still answer ``media_publish`` with an error, or not at all, so a failure is
believed only once the live carousel is not among the account's latest media.
A retry whose container reads ``PUBLISHED`` finds it the same way instead of
publishing again. Repeating an action is a no-op
that returns the row as it is.

**Order.** Instagram first; Facebook only once Instagram is live. An
Instagram failure leaves the row ``FAILED`` and Facebook untouched; a
Facebook failure leaves it ``PARTIAL`` ("Posted to Instagram only"), which
Retry Facebook resumes.

**Starting the render.** ``dispatch_render`` asks GitHub to run the render
workflow at once, after prepare writes a ``PENDING`` row and after
Re-render sends one back (SNOW-1647): GitHub's cron runs it hours late. Only
production calls GitHub; the cron stays as the back-up.

**Telling Hugo.** Every failure is logged at ERROR (Sentry) and mailed to
``ADMINS`` once per row, guarded by ``admins_notified_at``. A mail that
could not be sent gives the guard back, so the next failure mails again.
"""

from __future__ import annotations

import datetime
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from http import HTTPStatus
from typing import Any

import requests
from django.conf import settings
from django.core.mail import mail_admins
from django.db import transaction
from django.utils import timezone
from django_tasks import task

from apps.public.social_briefing import (
    BRIEFING_TZ,
    SLIDE_COUNT,
    build_briefing,
    build_caption,
)
from apps.regions.models import Resort
from apps.social import rotation
from apps.social.models import SocialPost
from apps.social.services.meta import (
    CONTAINER_PUBLISHED,
    MetaClient,
    MetaError,
    missing_settings,
)

logger = logging.getLogger(__name__)

STATUS = SocialPost.STATUS
STAGE = SocialPost.ERROR_STAGE

# A PUBLISHING row nobody has written to for this long was left by a run that
# died; it may be claimed again, and resumes from its saved ids.
STALE_CLAIM = datetime.timedelta(minutes=10)

# Shown on the staff page for each outcome of an action.
MSG_HELD = "Held: the scheduled post will not go out."
MSG_ALREADY_HELD = "Already held."
MSG_CANNOT_HOLD = "Only a post that has not gone out can be held."
MSG_RELEASED = "Released."
MSG_NOT_HELD = "Not held."
MSG_NOT_READY = "Images not ready"
MSG_ALREADY_PUBLISHED = "Already published."
MSG_PUBLISHING = "Already publishing."
MSG_NOTHING_TO_PUBLISH = "Nothing to publish."
MSG_NOT_CONFIGURED = "Meta is not configured"
MSG_CANNOT_RETRY = "Only an Instagram or Facebook failure can be retried."
MSG_RERENDER = "Back to pending: the next render run photographs it again."
MSG_CANNOT_RERENDER = "Only a ready post that has not gone out can be re-rendered."

# SNOW-1647: the render workflow GitHub is asked to run, the branch it runs
# from, and how long the request may take.
RENDER_WORKFLOW = "social-briefing.yml"
RENDER_REF = "main"
DISPATCH_TIMEOUT_SECONDS = 10
GITHUB_API = "https://api.github.com"

# The failure stages a person may retry with Publish now: the images exist,
# and the saved Meta ids let the retry resume. A render or deadline failure
# has no images to post.
RETRIABLE_STAGES = frozenset({STAGE.INSTAGRAM, STAGE.FACEBOOK})

# How many images a row may publish with: today's SLIDE_COUNT, or the four a
# row rendered before SNOW-1637 added the snow slide holds. A four-image row
# mid-publish at the deploy (PARTIAL, or FAILED and retriable) can then
# finish with the images and Meta ids it started with. The render API still
# takes only SLIDE_COUNT, so no new row can hold four.
PRE_SNOW_SLIDE_COUNT = 4
PUBLISHABLE_IMAGE_COUNTS = frozenset({SLIDE_COUNT, PRE_SNOW_SLIDE_COUNT})


@dataclass(frozen=True)
class Outcome:
    """What an action did.

    Attributes:
        post: The row as it is now.
        message: What the staff page says about it.
        changed: Whether the action changed the row.

    """

    post: SocialPost
    message: str
    changed: bool


def today() -> datetime.date:
    """Return today's date on the briefing's clock (Europe/Zurich)."""
    return timezone.now().astimezone(BRIEFING_TZ).date()


def _save(post: SocialPost, **fields: Any) -> None:
    """Write ``fields`` to ``post`` now, in the instance and the database.

    A plain ``update`` rather than ``save``: it touches only the named
    columns, and ``updated_at`` with them, which keeps a live claim fresh.

    Args:
        post: The row.
        **fields: Column values.

    """
    fields["updated_at"] = timezone.now()
    SocialPost.objects.filter(pk=post.pk).update(**fields)
    for name, value in fields.items():
        setattr(post, name, value)


def notify_admins(post: SocialPost, subject: str, message: str) -> bool:
    """Mail ``ADMINS`` about ``post``, once per row.

    Args:
        post: The row that failed.
        subject: The mail's subject.
        message: The mail's body.

    With ``ADMINS`` empty nobody can be told: a warning is logged and
    ``admins_notified_at`` stays empty, so the row does not claim a mail
    that was never sent.

    Returns:
        True when this call sent the mail, False when one was sent before,
        there was nobody to send it to, or sending failed (the row is left
        unmarked, so a later failure mails again).

    """
    if not settings.ADMINS:
        logger.warning(
            "social: ADMINS is empty; nobody was told about post %s: %s",
            post.pk,
            subject,
        )
        return False
    now = timezone.now()
    claimed = SocialPost.objects.filter(
        pk=post.pk, admins_notified_at__isnull=True
    ).update(admins_notified_at=now)
    if not claimed:
        return False
    try:
        mail_admins(subject, message, fail_silently=False)
    except Exception:  # noqa: BLE001 — broad catch intentional: an SMTP failure must not undo the row's state; the error is logged for Sentry
        # Give the claim back, so the next failure on this row mails again.
        SocialPost.objects.filter(pk=post.pk, admins_notified_at=now).update(
            admins_notified_at=None
        )
        logger.exception(
            "social: could not mail admins about post %s; the next failure retries",
            post.pk,
        )
        return False
    post.admins_notified_at = now
    return True


def _fail(post: SocialPost, stage: str, error: str, *, status: str) -> None:
    """Record a failure on ``post``, log it and tell admins once.

    Args:
        post: The row.
        stage: An ``ERROR_STAGE`` value.
        error: What failed.
        status: ``FAILED`` or ``PARTIAL``.

    """
    _save(post, status=status, error_stage=stage, error=error)
    logger.error(
        "social: post %s (%s) %s at %s: %s",
        post.pk,
        post.day,
        status,
        stage,
        error,
    )
    label = "Posted to Instagram only" if status == STATUS.PARTIAL else "failed"
    notify_admins(
        post,
        f"Social briefing {post.day.isoformat()} {label} ({stage.lower()})",
        f"The social briefing for {post.day.isoformat()} {label} at the "
        f"{stage.lower()} step.\n\n{error}\n\nSee /_social/ on the site.",
    )


# ---------------------------------------------------------------------------
# Prepare
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Plan:
    """What preparing a day would write.

    Attributes:
        day: The day.
        resort: The resort, or None when no resort qualifies.
        caption: The caption, or "" with no resort.

    """

    day: datetime.date
    resort: Resort | None
    caption: str

    @property
    def status(self) -> str:
        """Return the status the row would be written with."""
        return STATUS.PENDING if self.resort is not None else STATUS.SKIPPED


def plan_day(day: datetime.date, rotation_slugs: Sequence[str] | None = None) -> Plan:
    """Choose the day's resort and write its caption, saving nothing.

    Walks the rotation's candidates (``apps.social.rotation.candidates``)
    and takes the first whose briefing builds: a region whose bulletin
    cannot be read is passed over like one with no bulletin.

    Args:
        day: The day.
        rotation_slugs: The rotation; ``ROTATION`` when None.

    Returns:
        The plan.

    """
    for resort in rotation.candidates(day, rotation_slugs):
        briefing = build_briefing(resort, day)
        if briefing is None:
            logger.info("social: %s has no readable briefing on %s", resort.slug, day)
            continue
        return Plan(day=day, resort=resort, caption=build_caption(briefing))
    return Plan(day=day, resort=None, caption="")


def prepare(plan: Plan) -> tuple[SocialPost, bool]:
    """Write the plan's row, unless the day already has one.

    Args:
        plan: From ``plan_day``.

    Returns:
        The day's row and whether this call created it.

    """
    return SocialPost.objects.get_or_create(
        day=plan.day,
        defaults={
            "resort": plan.resort,
            "caption": plan.caption,
            "status": plan.status,
        },
    )


# ---------------------------------------------------------------------------
# Starting the render (SNOW-1647)
# ---------------------------------------------------------------------------


def _dispatch_failed(post: SocialPost, reason: str) -> bool:
    """Log that the render could not be started and tell admins once.

    Args:
        post: The row left waiting for a render.
        reason: Why it could not be started.

    Returns:
        False, for ``dispatch_render`` to return.

    """
    # Recorded at RENDER, as a failed render is: staff see why on /_social/,
    # and mark_ready gives the mail guard back once the cron renders the
    # row, so a later publish failure on it is still mailed.
    fields = {
        "error_stage": STAGE.RENDER,
        "error": reason,
        "updated_at": timezone.now(),
    }
    if SocialPost.objects.filter(pk=post.pk, status=STATUS.PENDING).update(**fields):
        for name, value in fields.items():
            setattr(post, name, value)
    logger.warning(
        "social: could not start the render for post %s (%s): %s",
        post.pk,
        post.day,
        reason,
    )
    notify_admins(
        post,
        f"Social briefing {post.day.isoformat()}: render not started",
        f"Snowdesk could not start the render for {post.day.isoformat()}.\n\n"
        f"{reason}\n\nThe post stays pending: GitHub's scheduled run, or "
        "the workflow run by hand with dry_run off, can still render it. "
        "See /_social/ on the site.",
    )
    return False


def dispatch_render(post: SocialPost) -> bool:
    """Ask GitHub to run the render workflow for ``post``'s day now.

    Only production calls GitHub: anywhere else this logs and returns. In
    production an empty ``SOCIAL_RENDER_DISPATCH_TOKEN``, a refused request
    or a network error is logged and mailed to admins (once per row), and
    the row stays ``PENDING`` for the workflow's cron. It never raises.

    Args:
        post: A ``PENDING`` row.

    Returns:
        True only when GitHub accepted the dispatch (HTTP 204).

    """
    if settings.SITE_ENVIRONMENT != "production":
        logger.info(
            "social: render not started for post %s (%s): environment %r",
            post.pk,
            post.day,
            settings.SITE_ENVIRONMENT,
        )
        return False
    token = str(settings.SOCIAL_RENDER_DISPATCH_TOKEN).strip()
    if not token:
        return _dispatch_failed(post, "SOCIAL_RENDER_DISPATCH_TOKEN is not set.")
    url = (
        f"{GITHUB_API}/repos/{settings.SOCIAL_RENDER_REPO}"
        f"/actions/workflows/{RENDER_WORKFLOW}/dispatches"
    )
    try:
        response = requests.post(
            url,
            json={
                "ref": RENDER_REF,
                "inputs": {"date": post.day.isoformat(), "dry_run": "false"},
            },
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            timeout=DISPATCH_TIMEOUT_SECONDS,
        )
    except requests.RequestException as exc:
        return _dispatch_failed(post, f"GitHub could not be reached: {exc}")
    if response.status_code != HTTPStatus.NO_CONTENT:
        return _dispatch_failed(
            post,
            f"GitHub answered {response.status_code}: {response.text[:500]}",
        )
    logger.info("social: render started for post %s (%s)", post.pk, post.day)
    return True


# ---------------------------------------------------------------------------
# Render callbacks
# ---------------------------------------------------------------------------


class TransitionRefused(Exception):
    """The row is not in a state that allows the transition."""

    def __init__(self, post: SocialPost, message: str) -> None:
        """Carry the row as it is."""
        self.post = post
        super().__init__(message)


def mark_ready(post_id: int, image_urls: Sequence[str]) -> Outcome:
    """Move a ``PENDING`` row to ``READY`` with its images.

    Allowed while held: rendering runs whatever Hold says. A ``READY`` row
    given the same images again is a no-op. A render error recorded by an
    earlier attempt is cleared, and with it ``admins_notified_at``: that
    problem is over, and a later failure is news again.

    Args:
        post_id: The row.
        image_urls: The five images' public URLs, in slide order.

    Returns:
        The outcome.

    Raises:
        SocialPost.DoesNotExist: No such row.
        TransitionRefused: The row is past ``PENDING``.

    """
    urls = list(image_urls)
    with transaction.atomic():
        post = SocialPost.objects.select_for_update().get(pk=post_id)
        if post.status == STATUS.READY and post.image_urls == urls:
            return Outcome(post, "Already ready.", changed=False)
        if post.status != STATUS.PENDING:
            raise TransitionRefused(post, f"Post is {post.status}, not PENDING.")
        fields: dict[str, Any] = {
            "status": STATUS.READY,
            "image_urls": urls,
            "error": "",
            "error_stage": "",
        }
        if post.error_stage == STAGE.RENDER:
            fields["admins_notified_at"] = None
        _save(post, **fields)
    logger.info("social: post %s (%s) is READY", post.pk, post.day)
    return Outcome(post, "Ready.", changed=True)


def mark_render_failed(post_id: int, message: str) -> Outcome:
    """Record a failed render on a row that stays ``PENDING``.

    The row keeps its place so the next render run (the workflow's later
    cron) tries again; ``error`` and ``error_stage=RENDER`` show the failure
    on the staff page, and admins are mailed once. Only the 08:55 deadline
    (``mark_deadline_failed``) turns a row still ``PENDING`` into ``FAILED``.

    Args:
        post_id: The row.
        message: What the render job reported.

    Returns:
        The outcome; a row already ``FAILED`` is left as it is.

    Raises:
        SocialPost.DoesNotExist: No such row.
        TransitionRefused: The row is past ``PENDING``.

    """
    with transaction.atomic():
        post = SocialPost.objects.select_for_update().get(pk=post_id)
        if post.status == STATUS.FAILED:
            return Outcome(post, "Already failed.", changed=False)
        if post.status != STATUS.PENDING:
            raise TransitionRefused(post, f"Post is {post.status}, not PENDING.")
        _save(post, error_stage=STAGE.RENDER, error=message)
    logger.error("social: post %s (%s) render failed: %s", post.pk, post.day, message)
    notify_admins(
        post,
        f"Social briefing {post.day.isoformat()}: render failed",
        f"The slide images for {post.day.isoformat()} could not be made.\n\n"
        f"{message}\n\nThe next render run tries again; if the images are "
        "still missing at the 08:55 attempt, nothing is posted that day. "
        "See /_social/ on the site.",
    )
    return Outcome(post, "Render failed; it will be retried.", changed=True)


def mark_deadline_failed(post: SocialPost) -> Outcome:
    """Fail a row still ``PENDING`` at the last publish attempt.

    Args:
        post: The day's row.

    Returns:
        The outcome; anything but an unheld ``PENDING`` row is left alone.

    """
    with transaction.atomic():
        locked = SocialPost.objects.select_for_update().get(pk=post.pk)
        if locked.status != STATUS.PENDING or locked.held:
            return Outcome(locked, "Not pending.", changed=False)
        _fail(locked, STAGE.DEADLINE, "images not ready", status=STATUS.FAILED)
    return Outcome(locked, "Failed: images not ready.", changed=True)


# ---------------------------------------------------------------------------
# Hold and Release
# ---------------------------------------------------------------------------


def hold(post_id: int) -> Outcome:
    """Hold a ``PENDING`` or ``READY`` row, so the scheduler leaves it.

    Args:
        post_id: The row.

    Returns:
        The outcome.

    Raises:
        SocialPost.DoesNotExist: No such row.

    """
    with transaction.atomic():
        post = SocialPost.objects.select_for_update().get(pk=post_id)
        if post.held:
            return Outcome(post, MSG_ALREADY_HELD, changed=False)
        if post.status not in {STATUS.PENDING, STATUS.READY}:
            return Outcome(post, MSG_CANNOT_HOLD, changed=False)
        _save(post, held=True, held_at=timezone.now())
    logger.info("social: post %s (%s) held", post.pk, post.day)
    return Outcome(post, MSG_HELD, changed=True)


def rerender(post_id: int) -> Outcome:
    """Send a ``READY`` row back to ``PENDING``, so the render job runs again.

    For images that are wrong or missing from the bucket: the render job
    photographs only a ``PENDING`` row, so without this a ``READY`` one can
    never be rendered again. Once committed, the render is started at once
    (``dispatch_render``, SNOW-1647). The uploaded URLs are cleared; nothing has
    gone to Meta from a ``READY`` row, so there is nothing else to undo.
    The hold flag is kept.

    Args:
        post_id: The row.

    Returns:
        The outcome.

    Raises:
        SocialPost.DoesNotExist: No such row.

    """
    with transaction.atomic():
        post = SocialPost.objects.select_for_update().get(pk=post_id)
        if post.status != STATUS.READY:
            return Outcome(post, MSG_CANNOT_RERENDER, changed=False)
        _save(post, status=STATUS.PENDING, image_urls=[], error="", error_stage="")
        # SNOW-1647: start the render once the row is PENDING for it to find.
        transaction.on_commit(lambda: dispatch_render(post))
    logger.info("social: post %s (%s) sent back to render", post.pk, post.day)
    return Outcome(post, MSG_RERENDER, changed=True)


def release(post_id: int) -> Outcome:
    """Clear ``held``; the row's status is untouched.

    Args:
        post_id: The row.

    Returns:
        The outcome.

    Raises:
        SocialPost.DoesNotExist: No such row.

    """
    with transaction.atomic():
        post = SocialPost.objects.select_for_update().get(pk=post_id)
        if not post.held:
            return Outcome(post, MSG_NOT_HELD, changed=False)
        _save(post, held=False)
    logger.info("social: post %s (%s) released", post.pk, post.day)
    return Outcome(post, MSG_RELEASED, changed=True)


# ---------------------------------------------------------------------------
# Claiming and publishing
# ---------------------------------------------------------------------------


def is_retriable(post: SocialPost) -> bool:
    """Return whether ``post`` is a FAILED row a person may publish again.

    Args:
        post: The row.

    Returns:
        True for ``FAILED`` at ``INSTAGRAM`` or ``FACEBOOK`` with its images.

    """
    return (
        post.status == STATUS.FAILED
        and post.error_stage in RETRIABLE_STAGES
        and len(post.image_urls or []) in PUBLISHABLE_IMAGE_COUNTS
    )


def claim(post_id: int, *, manual: bool) -> SocialPost | None:
    """Claim a row for publishing, or return None when it is not claimable.

    The scheduler (``manual=False``) claims an unheld ``READY`` row; a person
    (``manual=True``) claims a ``READY`` row held or not, a ``PARTIAL``
    one to retry Facebook, and a ``FAILED`` one ``is_retriable`` accepts.
    Either may claim a stale ``PUBLISHING`` row. A won claim clears the last
    error; a new failure records its own.

    Args:
        post_id: The row.
        manual: Publish now / Retry Facebook rather than the scheduler.

    Returns:
        The claimed row, now ``PUBLISHING``, or None.

    """
    allowed = {STATUS.READY, STATUS.PARTIAL} if manual else {STATUS.READY}
    now = timezone.now()
    with transaction.atomic():
        post = SocialPost.objects.select_for_update().filter(pk=post_id).first()
        if post is None:
            return None
        stale = post.status == STATUS.PUBLISHING and post.updated_at < now - (
            STALE_CLAIM
        )
        retry = manual and is_retriable(post)
        if post.status not in allowed and not stale and not retry:
            return None
        if post.held and not manual:
            return None
        fields: dict[str, Any] = {
            "status": STATUS.PUBLISHING,
            "updated_at": now,
            "error": "",
            "error_stage": "",
        }
        if manual:
            fields["held"] = False
        won = SocialPost.objects.filter(pk=post.pk, status=post.status).update(**fields)
        if not won:
            return None
        for name, value in fields.items():
            setattr(post, name, value)
    logger.info("social: post %s (%s) claimed for publishing", post.pk, post.day)
    return post


def _publish_carousel(post: SocialPost, client: MetaClient, ig_user_id: str) -> str:
    """Publish the row's finished carousel; return the live media's id.

    A failed ``media_publish`` does not mean nothing was posted, so the
    account's latest media are read before the failure is believed.

    Args:
        post: The claimed row, whose container is ready.
        client: The Graph API client.
        ig_user_id: The Instagram account.

    Returns:
        The live media's id.

    Raises:
        MetaError: Publishing failed and the carousel is not live.

    """
    try:
        return client.publish_media(ig_user_id, post.ig_carousel_id)
    except MetaError as exc:
        media_id = client.find_after_failed_publish(
            ig_user_id, post.caption, post.created_at
        )
        if media_id is None:
            raise
        logger.warning(
            "social: post %s is live as Instagram media %s although Meta answered: %s",
            post.pk,
            media_id,
            exc,
        )
        return media_id


def _publish_instagram(post: SocialPost, client: MetaClient, ig_user_id: str) -> None:
    """Run every Instagram step ``post`` has not done yet, saving each id.

    Args:
        post: The claimed row.
        client: The Graph API client.
        ig_user_id: The Instagram account.

    Raises:
        MetaError: A step failed.

    """
    if not post.ig_media_id:
        containers = list(post.ig_container_ids)
        for image_url in post.image_urls[len(containers) :]:
            containers.append(client.create_image_container(ig_user_id, image_url))
            _save(post, ig_container_ids=list(containers))
        if not post.ig_carousel_id:
            carousel = client.create_carousel_container(
                ig_user_id, containers, post.caption
            )
            _save(post, ig_carousel_id=carousel)
        status = client.wait_until_finished(post.ig_carousel_id)
        if status == CONTAINER_PUBLISHED:
            # An earlier media_publish went through but its answer was lost
            # (a timeout, or the run died before saving): find the live
            # carousel instead of publishing again, which Meta would refuse.
            media_id = client.find_published_carousel(
                ig_user_id, post.caption, post.created_at
            )
            logger.warning(
                "social: post %s recovered Instagram media %s from a lost publish",
                post.pk,
                media_id,
            )
        else:
            media_id = _publish_carousel(post, client, ig_user_id)
        _save(post, ig_media_id=media_id)
    if not post.ig_permalink:
        _save(post, ig_permalink=client.media_permalink(post.ig_media_id))


def _publish_facebook(post: SocialPost, client: MetaClient, page_id: str) -> None:
    """Run every Facebook step ``post`` has not done yet, saving each id.

    Args:
        post: The claimed row, live on Instagram.
        client: The Graph API client.
        page_id: The Facebook Page.

    Raises:
        MetaError: A step failed.

    """
    if not post.fb_post_id:
        photos = list(post.fb_photo_ids)
        for image_url in post.image_urls[len(photos) :]:
            photos.append(client.upload_unpublished_photo(page_id, image_url))
            _save(post, fb_photo_ids=list(photos))
        _save(post, fb_post_id=client.create_feed_post(page_id, post.caption, photos))
    if not post.fb_permalink:
        _save(post, fb_permalink=client.post_permalink(post.fb_post_id))


def publish(
    post: SocialPost, client: MetaClient, *, ig_user_id: str, page_id: str
) -> SocialPost:
    """Post a claimed row: Instagram, then Facebook.

    Args:
        post: A row ``claim`` returned.
        client: The Graph API client.
        ig_user_id: The Instagram account.
        page_id: The Facebook Page.

    Returns:
        The row, now ``PUBLISHED``, ``PARTIAL`` or ``FAILED``.

    """
    if len(post.image_urls) not in PUBLISHABLE_IMAGE_COUNTS:
        _fail(
            post,
            STAGE.INSTAGRAM,
            f"expected {SLIDE_COUNT} images, have {len(post.image_urls)}",
            status=STATUS.FAILED,
        )
        return post
    try:
        _publish_instagram(post, client, ig_user_id)
    except Exception as exc:  # noqa: BLE001 — broad catch intentional: any failure here must leave the row FAILED, not stuck PUBLISHING
        message = str(exc) if isinstance(exc, MetaError) else repr(exc)
        # Live already (only the permalink failed): Facebook may still go.
        if not post.ig_media_id:
            _fail(post, STAGE.INSTAGRAM, message, status=STATUS.FAILED)
            return post
        logger.warning("social: post %s permalink failed: %s", post.pk, message)
    try:
        _publish_facebook(post, client, page_id)
    except Exception as exc:  # noqa: BLE001 — broad catch intentional: any failure here must leave the row PARTIAL, not stuck PUBLISHING
        message = str(exc) if isinstance(exc, MetaError) else repr(exc)
        _fail(post, STAGE.FACEBOOK, message, status=STATUS.PARTIAL)
        return post
    _save(
        post,
        status=STATUS.PUBLISHED,
        error="",
        error_stage="",
        published_at=timezone.now(),
    )
    logger.info("social: post %s (%s) PUBLISHED", post.pk, post.day)
    return post


def claim_and_publish(post_id: int, client: MetaClient, *, manual: bool) -> Outcome:
    """Claim ``post_id`` and, if this caller won it, publish it.

    Args:
        post_id: The row.
        client: The Graph API client.
        manual: A person pressed Publish now / Retry Facebook.

    Returns:
        The outcome; ``changed`` is False when the row could not be claimed.

    """
    post = claim(post_id, manual=manual)
    if post is None:
        current = SocialPost.objects.get(pk=post_id)
        return Outcome(current, _unclaimable_message(current), changed=False)
    publish(
        post,
        client,
        ig_user_id=settings.META_IG_USER_ID,
        page_id=settings.META_PAGE_ID,
    )
    return Outcome(post, post.get_status_display(), changed=True)


def _unclaimable_message(post: SocialPost) -> str:
    """Return why ``post`` could not be claimed, for the staff page."""
    if post.status == STATUS.PENDING:
        return MSG_NOT_READY
    if post.status == STATUS.PUBLISHED:
        return MSG_ALREADY_PUBLISHED
    if post.status == STATUS.PUBLISHING:
        return MSG_PUBLISHING
    if post.status == STATUS.READY and post.held:
        return "Held."
    if post.status == STATUS.FAILED:
        return MSG_CANNOT_RETRY
    return MSG_NOTHING_TO_PUBLISH


@task()
def publish_post_task(post_id: int) -> str:
    """Publish now / Retry Facebook, off the request path.

    Args:
        post_id: The row.

    Returns:
        The row's status afterwards.

    """
    try:
        client = MetaClient.from_settings()
    except Exception:  # noqa: BLE001 — broad catch intentional: a misconfigured worker must log, not crash the task runner
        logger.exception("social: cannot publish post %s", post_id)
        return SocialPost.objects.get(pk=post_id).status
    return claim_and_publish(post_id, client, manual=True).post.status


def publish_now(post_id: int) -> Outcome:
    """Staff's Publish now (and Retry Facebook): queue the publish if it can go.

    ``READY`` (held or not), ``PARTIAL`` and a ``FAILED`` row
    ``is_retriable`` accepts (Retry) are queued; ``PENDING`` answers "Images
    not ready" and changes nothing; ``PUBLISHED`` and the rest are no-ops.
    The task claims the row itself, so pressing twice posts once, and a
    retry resumes from the saved ids, so Instagram is never posted twice.

    Args:
        post_id: The row.

    Returns:
        The outcome, with the row as it is after the task (immediate in
        development and tests, queued in production).

    Raises:
        SocialPost.DoesNotExist: No such row.

    """
    post = SocialPost.objects.get(pk=post_id)
    if post.status not in {STATUS.READY, STATUS.PARTIAL} and not is_retriable(post):
        return Outcome(post, _unclaimable_message(post), changed=False)
    if missing_settings():
        return Outcome(post, MSG_NOT_CONFIGURED, changed=False)
    before = post.updated_at
    publish_post_task.enqueue(post.pk)
    post.refresh_from_db()
    # Untouched: the task is still waiting on the worker.
    message = "Queued." if post.updated_at == before else post.get_status_display()
    return Outcome(post, message, changed=True)
