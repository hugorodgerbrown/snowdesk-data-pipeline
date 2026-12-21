"""
config/wsgi.py — WSGI entry point for production deployment.

Exposes the Django application as a WSGI callable named `application`, then
warms the process (``apps.core.warm_up``): every URL conf loaded and the
project's templates compiled, so the first visitor to a new gunicorn worker
does not wait about 3 s for that one-time set-up. Gunicorn imports this
module in each worker as it boots, before the worker takes a request.
"""

import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.production")

application = get_wsgi_application()

# Imported after get_wsgi_application(), which sets Django up.
from apps.core.warm_up import warm_up  # noqa: E402 -- needs Django set up first

warm_up()
