"""
apps/suunto/apps.py — AppConfig for the suunto application.

The suunto app owns Snowdesk's one integration as an OAuth CLIENT of a
third party (SNOW-1535): a reader connects their Suunto account in
Settings, and a saved route's "…" menu sends it to the Suunto app, which
syncs it to their watch. It holds the ``SuuntoConnection`` model (each
reader's encrypted tokens), the outbound client, and the connect, callback,
disconnect and send views. Why it is an app of its own, and why the tokens
are encrypted at rest:
``docs/decisions/suunto-tokens-are-stored-encrypted-in-their-own-app.md``.
"""

from django.apps import AppConfig


class SuuntoConfig(AppConfig):
    """AppConfig for the suunto application."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.suunto"
    verbose_name = "Suunto"
