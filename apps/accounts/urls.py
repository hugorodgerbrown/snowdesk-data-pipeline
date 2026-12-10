"""
apps/accounts/urls.py — URL configuration for the accounts app.

All URLs are mounted under the ``/account/`` prefix by the root URLconf
(SNOW-430 remounted the app from ``/subscribe/``; a permanent redirect from
``/subscribe/*`` preserves in-flight links and emails).

URL map
-------
/account/                             hub                   301 → /map/?panel=favourites
/account/settings/                    settings               GET  — settings (authed)
/account/settings/time-zone/          time_zone              POST — SNOW-1551
/account/settings/pace/               pace                   POST — SNOW-1650
/account/favourites/                  favourites            301 → /map/?panel=favourites
/account/observations/                observations           301 → /map/?panel=reports
/account/routes/                      routes                 301 → /map/?panel=routes
/account/register/                    register               GET/POST — registration
/account/verify/<token>/              verify                 GET/POST — verify email
/account/setup/                       setup                  GET — credential setup
/account/setup/password/              set_password           POST — set a password
/account/reset-password/              reset_password         GET/POST — request a reset
/account/reset-password/<token>/      reset_password_confirm GET/POST — new password
/account/change-email/                change_email           GET/POST — request a change
/account/change-email/<token>/        change_email_confirm   GET/POST — confirm a change
/account/sign-in/                     sign_in                GET/POST — sign-in page
/account/access/<token>/              account                GET/POST — access token
/account/manage/                      manage                301 → /map/?panel=favourites
/account/manage/delete/               delete_account         POST HTMX
/account/deleted/                     account_deleted        GET  — deletion done
/account/manage/passkeys/<uuid>/delete/ passkey_delete       POST HTMX
/account/sign-out/                    sign_out               POST
/account/webauthn/auth-request/       passkey_auth_request   GET
/account/webauthn/auth-response/      passkey_auth_response  POST
/account/webauthn/register-request/   passkey_register_request  GET
/account/webauthn/register-response/  passkey_register_response POST
/account/push/register/               push_register          POST — Web Push spike
/account/push/unregister/             push_unregister        POST
/account/push/test/                   push_test              POST
/account/push/receipt/                push_receipt           POST — SW delivery receipt
/account/push/subscriptions/          push_subscriptions     GET
/account/partials/alerts/             alert_settings         POST HTMX (SNOW-939)
/account/partials/alerts/<uuid>/      alert_place            POST HTMX, one place
/account/alerts/test/                 alert_test             POST (SNOW-1325)
/account/alerts/recent/               alert_recent           GET JSON (SNOW-1333)
/account/alerts/unsubscribe/<token>/  alert_unsubscribe      GET/POST — stop alert email
"""

from django.urls import path
from django.views.generic import RedirectView

from . import alert_views, push_views, views, views_passkey

app_name = "accounts"

urlpatterns = [
    # SNOW-802: the hub — the Subscriptions page — is gone. A subscription
    # was a bookmark on a region, and bookmarks are pins on the map, so the
    # account root 301s to the map with the pins sheet open (``?panel=`` is
    # consumed by static/js/map.js). The name is kept: older emails and
    # bookmarks reverse it, and a redirect is the sensible place to land.
    path(
        "",
        RedirectView.as_view(url="/map/?panel=favourites", permanent=True),
        name="hub",
    ),
    path("settings/", views.settings_view, name="settings"),
    # SNOW-1551: the settings select and the sign-in notice's actions.
    path("settings/time-zone/", views.time_zone_view, name="time_zone"),
    # SNOW-1650: "Your pace" — save the rates set by hand, or clear them.
    path("settings/pace/", views.pace_view, name="pace"),
    # SNOW-803: the three account list pages were second renderings of
    # sheets the map already has (docs/decisions/two-documents-and-a-map.md).
    # Each URL stays as a permanent redirect to the map with the matching
    # sheet open — ``?panel=`` is consumed by static/js/map.js — so a
    # bookmark still lands somewhere. Same shape as the ``manage/``
    # redirect below; the names are kept so an old reverse still resolves.
    path(
        "favourites/",
        RedirectView.as_view(url="/map/?panel=favourites", permanent=True),
        name="favourites",
    ),
    path(
        "observations/",
        RedirectView.as_view(url="/map/?panel=reports", permanent=True),
        name="observations",
    ),
    path(
        "routes/",
        RedirectView.as_view(url="/map/?panel=routes", permanent=True),
        name="routes",
    ),
    path("register/", views.register_view, name="register"),
    path("verify/<str:token>/", views.verify_view, name="verify"),
    path("setup/", views.setup_view, name="setup"),
    path("setup/password/", views.set_password_view, name="set_password"),
    path(
        "reset-password/",
        views.reset_password_request_view,
        name="reset_password",
    ),
    path(
        "reset-password/<str:token>/",
        views.reset_password_confirm_view,
        name="reset_password_confirm",
    ),
    path("change-email/", views.change_email_view, name="change_email"),
    path(
        "change-email/<str:token>/",
        views.change_email_confirm_view,
        name="change_email_confirm",
    ),
    path("sign-in/", views.sign_in_view, name="sign_in"),
    path("access/<str:token>/", views.account_view, name="account"),
    # SNOW-667: /account/manage/ was the single stacked page this ticket
    # split up. Kept as a permanent redirect so bookmarks, and the reverses
    # in older emails, still land somewhere sensible. Mirrors the
    # /subscribe/ -> /account/ precedent in config/urls.py (SNOW-430).
    path(
        "manage/",
        RedirectView.as_view(url="/map/?panel=favourites", permanent=True),
        name="manage",
    ),
    path("manage/delete/", views.delete_account, name="delete_account"),
    path("deleted/", views.account_deleted_view, name="account_deleted"),
    path("sign-out/", views.sign_out, name="sign_out"),
    path(
        "manage/passkeys/<str:passkey_uuid>/delete/",
        views_passkey.passkey_delete,
        name="passkey_delete",
    ),
    # WebAuthn / passkey API endpoints
    path(
        "webauthn/auth-request/",
        views_passkey.passkey_auth_request,
        name="passkey_auth_request",
    ),
    path(
        "webauthn/auth-response/",
        views_passkey.passkey_auth_response,
        name="passkey_auth_response",
    ),
    path(
        "webauthn/register-request/",
        views_passkey.passkey_register_request,
        name="passkey_register_request",
    ),
    path(
        "webauthn/register-response/",
        views_passkey.passkey_register_response,
        name="passkey_register_response",
    ),
    # Web Push (spike)
    path("push/register/", push_views.push_register, name="push_register"),
    path("push/unregister/", push_views.push_unregister, name="push_unregister"),
    path("push/test/", push_views.push_test, name="push_test"),
    path("push/receipt/", push_views.push_receipt, name="push_receipt"),
    path(
        "partials/alerts/",
        alert_views.alert_settings,
        name="alert_settings",
    ),
    path(
        "partials/alerts/<uuid:favourite_uuid>/",
        alert_views.alert_place,
        name="alert_place",
    ),
    path("alerts/test/", alert_views.alert_test, name="alert_test"),
    path("alerts/recent/", alert_views.alert_recent, name="alert_recent"),
    path(
        "alerts/unsubscribe/<str:token>/",
        alert_views.alert_unsubscribe,
        name="alert_unsubscribe",
    ),
    path(
        "push/subscriptions/",
        push_views.push_subscriptions,
        name="push_subscriptions",
    ),
]
