from django.core.cache import cache

def cache_key(user_id: int, query: str) -> str:
    """Generate a cache key for inline voice search."""
    return f"voice_search:{user_id}:{query.strip().lower()}"

async def invalidate_inline_cache(user_id: int, query: str = ""):
    """Invalidate cached inline results for a specific user.
    If `query` is empty, only the generic key is removed; otherwise the specific key is cleared.
    """
    # Specific query cache
    await cache.adelete(cache_key(user_id, query))
    # General fallback (used when query is empty)
    await cache.adelete(f"voice_search:{user_id}:")
