"""Daily limits on started runs, per IP and in total, counted in the Store. They protect the API budget."""

import asyncio
from datetime import datetime, timezone

from langgraph.store.base import BaseStore

from talent_scout.settings import MAX_RUNS_PER_DAY, MAX_RUNS_PER_IP_PER_DAY


class RunLimiter:
    def __init__(self, store: BaseStore, per_ip: int = MAX_RUNS_PER_IP_PER_DAY, in_total: int = MAX_RUNS_PER_DAY):
        self.store = store
        self.per_ip = per_ip
        self.in_total = in_total
        self.lock = asyncio.Lock()  # so two requests can't both take the last run

    async def count_run(self, ip: str) -> str | None:
        """Count one new run. Returns None if allowed, else why not (and counts nothing)."""
        namespace = ("rate_limits", datetime.now(timezone.utc).date().isoformat())
        async with self.lock:
            total = await self.runs_so_far(namespace, "total")
            from_ip = await self.runs_so_far(namespace, f"ip:{ip}")
            if total >= self.in_total:
                return f"The daily limit of {self.in_total} runs has been reached. Please try again tomorrow (UTC)."
            if from_ip >= self.per_ip:
                return f"You have reached the limit of {self.per_ip} runs a day. Please try again tomorrow (UTC)."
            await self.store.aput(namespace, "total", {"runs": total + 1})
            await self.store.aput(namespace, f"ip:{ip}", {"runs": from_ip + 1})
        return None

    async def runs_so_far(self, namespace: tuple[str, str], key: str) -> int:
        item = await self.store.aget(namespace, key)
        return item.value["runs"] if item else 0
