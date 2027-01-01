"""
apps/core/database_cache.py — Django's database cache, with counters that count.

``django_ratelimit`` counts requests with ``cache.incr``. Django's
``DatabaseCache`` inherits an ``incr`` that reads, adds and writes back
(SNOW-1790), which fails twice:

- requests answered at once read the same number, so a batch sent in parallel
  counts as one and gets past the limit;
- the write gives the entry the cache's default life of five minutes, so an
  hourly count starts again once five minutes pass without a request.

``config.settings.production`` uses this class for its default cache.
"""

from __future__ import annotations

import base64
import pickle
from typing import Any

from django.core.cache.backends.db import DatabaseCache
from django.db import connections, router

# How many times one ``incr`` starts again because another got in first. Each
# loss is another's success, so far more than a worker has threads.
_ATTEMPTS = 50


class CountingDatabaseCache(DatabaseCache):
    """``DatabaseCache`` whose ``incr`` is atomic and keeps the entry's expiry."""

    _table: str  # set by Django's own constructor

    def incr(self, key: str, delta: int = 1, version: int | None = None) -> int:
        """Add ``delta`` to a stored number.

        The write names the value it read, so it changes nothing when another
        request wrote in between, and is tried again.

        Args:
            key: The entry's key.
            delta: What to add.
            version: The key's version, or None for the cache's own.

        Returns:
            The new number.

        Raises:
            ValueError: There is no such entry, or others kept writing first.
                ``django_ratelimit`` refuses the request in both cases.

        """
        stored_key = self.make_and_validate_key(key, version=version)
        for _ in range(_ATTEMPTS):
            value = self.get(key, self._missing_key, version=version)
            if value is self._missing_key:
                raise ValueError(f"Key {key!r} not found")
            if self._replace(stored_key, value, value + delta):
                return int(value + delta)
        raise ValueError(f"Key {key!r} could not be incremented")

    def _replace(self, stored_key: str, old: Any, new: Any) -> bool:
        """Write ``new`` over ``old``, leaving the expiry alone.

        Returns:
            False when the entry no longer holds ``old``.

        """
        connection = connections[router.db_for_write(self.cache_model_class)]
        quote = connection.ops.quote_name
        with connection.cursor() as cursor:
            cursor.execute(
                f"UPDATE {quote(self._table)} SET {quote('value')} = %s "  # noqa: S608 -- names are quoted and ours; values are parameters
                f"WHERE {quote('cache_key')} = %s AND {quote('value')} = %s",
                [self._encode(new), stored_key, self._encode(old)],
            )
            return bool(cursor.rowcount == 1)

    def _encode(self, value: Any) -> str:
        """Encode a value as ``DatabaseCache`` stores it."""
        # The format DatabaseCache reads. This only writes, and only the number
        # incr worked out, so nothing untrusted is ever unpickled here.
        # nosemgrep: python.lang.security.deserialization.pickle.avoid-pickle
        return base64.b64encode(pickle.dumps(value, self.pickle_protocol)).decode()
