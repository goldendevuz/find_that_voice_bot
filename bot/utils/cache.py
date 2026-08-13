"""Inline-search result cache.

Two things matter here for latency. First, Django's ``cache.aget``/``aset``
wrappers are thread-sensitive, so they serialise alongside every ORM call; the
helpers below go through the real thread pool instead. Second, results are
keyed by a per-user version counter rather than by the query string, so a
single bump retires every entry that user has cached. The old approach deleted
one exact key, which left every other query stale.
"""

import hashlib

from asgiref.sync import sync_to_async
from django.core.cache import cache

# How long a rendered result page stays in Redis.
RESULTS_TTL = 300
# The version counter must outlive the result pages it stamps.
VERSION_TTL = 24 * 60 * 60


async def cache_get(key, default=None):
    return await sync_to_async(cache.get, thread_sensitive=False)(key, default)


async def cache_set(key, value, timeout=RESULTS_TTL):
    return await sync_to_async(cache.set, thread_sensitive=False)(key, value, timeout)


async def cache_delete(key):
    return await sync_to_async(cache.delete, thread_sensitive=False)(key)


def _version_key(user_id: int) -> str:
    return f"voice_ver:{user_id}"


async def get_version(user_id: int) -> int:
    """Current cache generation for a user, creating it on first use."""
    key = _version_key(user_id)
    version = await cache_get(key)
    if version is None:
        version = 1
        await cache_set(key, version, VERSION_TTL)
    return version


def cache_key(user_id: int, version: int, query: str = "", offset: int = 0) -> str:
    # The query is user supplied and routinely contains spaces and punctuation,
    # which are not legal in a cache key, so hash it instead of interpolating.
    digest = hashlib.blake2b(
        query.strip().lower().encode("utf-8"), digest_size=16
    ).hexdigest()
    return f"voice_search:{user_id}:{version}:{offset}:{digest}"


async def invalidate_inline_cache(user_id: int, query: str = "") -> None:
    """Retire every cached result page for a user by bumping their version."""
    key = _version_key(user_id)
    try:
        await sync_to_async(cache.incr, thread_sensitive=False)(key)
    except ValueError:
        # Counter expired or was never created; the next read starts fresh.
        await cache_set(key, 1, VERSION_TTL)
