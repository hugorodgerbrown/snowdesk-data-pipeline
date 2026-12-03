"""
tests/public/test_smoke.py — Smoke test: seeded dataset + canonical URLs.

Verifies the contract-level guarantee that seeding a freshly migrated DB brings
it to a fully navigable state. The dataset is built by ``seed_test_dataset``
(``loaddata`` of the EAWS fixtures + ``import_resorts --commit`` +
``seed_test_data --all --commit``) — the
factory-based path that replaced the old ``loaddata test_data`` fixture.

Each URL below must return HTTP 200 against the seeded data:

  - ``/ch-4115/martigny-verbier/2026-04-08/``, the canonical preview date.
  - ``/ch-4115/martigny-verbier/2026-04-02/``, the Lighthouse URL (a detail
    region date that is not the map's reference date).
  - ``/ch-4115/martigny-verbier/2026-02-17/``, the sample bulletin the home
    page's intro overlay links to, which must never land on a 404 or "No
    bulletin available".
  - ``/examples/random/``, which picks a random bulletin from the seed.

The seed is slow (it builds every render model), so it runs once for the
module rather than once per URL: the pages only read it. The module fixture
commits it outside any test transaction and flushes on teardown, and the
xdist group keeps every URL on the worker that seeded.

The ``_disable_inline_weather_warmup`` autouse fixture in ``conftest.py``
patches out ``apps.public.views.fetch_weather_async`` so the implicit warmup
triggered by a past-date render never reaches the network here.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from django.core.management import call_command
from django.test import Client
from pytest_django import DjangoDbBlocker

from tests.seeding import no_live_hosts, seed_test_dataset


@pytest.fixture(scope="module")
def _seeded(
    django_db_setup: None,
    django_db_blocker: DjangoDbBlocker,
) -> Iterator[None]:
    """Seed the navigable dataset once for the module, then empty the DB."""
    del django_db_setup
    with django_db_blocker.unblock(), no_live_hosts():
        seed_test_dataset()

    yield

    with django_db_blocker.unblock():
        call_command("flush", interactive=False, verbosity=0)


@pytest.mark.django_db
@pytest.mark.xdist_group(name="seeded_smoke")
@pytest.mark.usefixtures("_seeded")
@pytest.mark.parametrize(
    "url",
    [
        "/ch-4115/martigny-verbier/2026-04-08/",
        "/ch-4115/martigny-verbier/2026-04-02/",
        "/ch-4115/martigny-verbier/2026-02-17/",
        "/examples/random/",
    ],
)
def test_seeded_url_returns_200(url: str) -> None:
    """GET ``url`` on the seeded dataset returns HTTP 200."""
    response = Client().get(url)
    assert response.status_code == 200, (
        f"Expected 200 from {url} but got {response.status_code}"
    )
