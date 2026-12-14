"""Where paused runs and saved preferences live.

With DATABASE_URL (Neon Postgres): AsyncPostgresSaver (checkpoints) and AsyncPostgresStore (preferences),
so a paused run and saved preferences survive a restart. Without it: MemorySaver and InMemoryStore,
with a warning, so the agent still runs.
"""

import asyncio
import sys
from collections.abc import Coroutine
from contextlib import asynccontextmanager

from langgraph.checkpoint.memory import MemorySaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.store.base import BaseStore
from langgraph.store.memory import InMemoryStore
from langgraph.store.postgres.aio import AsyncPostgresStore
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from talent_scout.settings import DATABASE_URL

POOL_MAX_SIZE = 5
PREFERENCE_KEYS = ("currency", "location", "seniority")
PREFERENCES_KEY = "default"


def run_with_database_event_loop(main: Coroutine) -> None:
    """asyncio.run() with an event loop that psycopg works with."""
    if sys.platform == "win32":
        # psycopg's async connections need a selector event loop; Windows defaults to the proactor loop.
        asyncio.run(main, loop_factory=asyncio.SelectorEventLoop)
    else:
        asyncio.run(main)


@asynccontextmanager
async def open_storage():
    """Yield (checkpointer, store, mode). Created once per process (CLI run or server start)."""
    if not DATABASE_URL:
        print(
            "WARNING: DATABASE_URL is not set, so storage is in memory: paused runs and saved preferences "
            "are lost when the program stops.",
            file=sys.stderr,
        )
        yield MemorySaver(), InMemoryStore(), "memory"
        return

    pool = AsyncConnectionPool(
        DATABASE_URL,
        max_size=POOL_MAX_SIZE,
        # autocommit and dict rows are what the LangGraph Postgres classes expect;
        # prepare_threshold=None because Neon's pooled endpoint doesn't keep prepared statements.
        kwargs={"autocommit": True, "prepare_threshold": None, "row_factory": dict_row},
        check=AsyncConnectionPool.check_connection,  # Neon closes idle connections; test each one before use
        open=False,
    )
    await pool.open()
    try:
        checkpointer = AsyncPostgresSaver(pool)
        store = AsyncPostgresStore(pool)
        await checkpointer.setup()  # creates the tables on first use; safe to run every time
        await store.setup()
        yield checkpointer, store, "postgres"
    finally:
        await pool.close()


def preferences_namespace(user_id: str) -> tuple[str, str]:
    return ("preferences", user_id)


async def get_preferences(store: BaseStore | None, user_id: str | None) -> dict:
    """The user's saved preferences (currency, location, seniority), or {} if none."""
    if store is None or not user_id:
        return {}
    item = await store.aget(preferences_namespace(user_id), PREFERENCES_KEY)
    return dict(item.value) if item else {}


async def save_preferences(store: BaseStore, user_id: str, updates: dict) -> dict:
    """Merge the given preferences into the saved ones; an empty value removes that preference."""
    preferences = await get_preferences(store, user_id)
    for key, value in updates.items():
        if key not in PREFERENCE_KEYS:
            raise ValueError(f"Unknown preference '{key}'. Use one of: {', '.join(PREFERENCE_KEYS)}.")
        if value:
            preferences[key] = value
        else:
            preferences.pop(key, None)
    await store.aput(preferences_namespace(user_id), PREFERENCES_KEY, preferences)
    return preferences
