"""Database access helpers for the bot's async handlers.

``asgiref.sync_to_async`` defaults to ``thread_sensitive=True``, which routes
every call through one shared executor thread. In a bot that handles updates
concurrently that turns the ORM into a serial queue: a slow query blocks every
other update behind it. These helpers opt into the real thread pool instead and
take over the connection lifecycle that Django normally drives from its
request signals.
"""

from asgiref.sync import sync_to_async
from django.db import close_old_connections


async def run_db(func, *args, **kwargs):
    """Run a blocking ORM callable off the event loop, concurrently."""

    def call():
        # No request cycle here to do it for us, so retire connections that
        # outlived CONN_MAX_AGE before reusing this thread's connection.
        close_old_connections()
        return func(*args, **kwargs)

    return await sync_to_async(call, thread_sensitive=False)()
