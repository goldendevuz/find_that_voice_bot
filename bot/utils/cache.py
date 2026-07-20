from django.core.cache import cache


def cache_key(user_id: int, query: str = "") -> str:
    return f"voice_search:{user_id}:{query.strip().lower()}"


async def invalidate_inline_cache(user_id: int, query: str = ""):
    key = cache_key(user_id, query)
    await cache.adelete(key)
