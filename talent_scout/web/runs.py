import asyncio
import logging
import time

from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

logger = logging.getLogger(__name__)

PAUSE_STATUSES = {"questions": "waiting_for_answers", "plan": "waiting_for_plan"}
FINISHED_RUN_KEPT_SECONDS = 24 * 60 * 60  # then a finished run is dropped from this server's memory
INTERRUPTED_MESSAGE = "This run was interrupted mid-step; please start a new run."


class RunError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code


# A run's progress is kept here in memory; its pauses and results are in the checkpointer, so a paused
# or finished run is still found after a restart.
class BackgroundRuns:
    def __init__(self, graph):
        self.graph = graph
        self.tasks: dict[str, asyncio.Task] = {}
        self.steps_done: dict[str, list[str]] = {}
        self.errors: dict[str, str] = {}
        self.finished_at: dict[str, float] = {}  # time.monotonic() when a run ended, in success or failure
        self.lock = asyncio.Lock()  # so one pause can't be answered twice

    def start(self, thread_id: str, graph_input: dict | Command) -> None:
        """Run the graph in the background until its next pause or end.

        Args:
            thread_id: the run.
            graph_input: the request, or the reply to a pause.
        """
        self.errors.pop(thread_id, None)
        self.tasks[thread_id] = asyncio.create_task(self.run_until_pause(thread_id, graph_input))

    async def run_until_pause(self, thread_id: str, graph_input: dict | Command) -> None:
        await self.forget_old_runs()
        steps = self.steps_done.setdefault(thread_id, [])
        paused = False
        try:
            async for update in self.graph.astream(graph_input, config_for(thread_id), stream_mode="updates"):
                paused = paused or "__interrupt__" in update
                for node in update:
                    # Parallel batches report one update each; list the step once.
                    if node != "__interrupt__" and steps[-1:] != [node]:
                        steps.append(node)
        except Exception as error:  # shown as the run's status; the server keeps running
            logger.exception("Run %s failed", thread_id)
            self.errors[thread_id] = f"The run failed ({type(error).__name__}). Please start a new run."
        if not paused:  # a run waiting at a pause is not finished
            self.finished_at[thread_id] = time.monotonic()

    async def forget_old_runs(self) -> None:
        """Drop long-finished runs from memory; Postgres keeps their state."""
        oldest_kept = time.monotonic() - FINISHED_RUN_KEPT_SECONDS
        forgotten = [thread_id for thread_id, finished in self.finished_at.items() if finished <= oldest_kept]
        for thread_id in forgotten:
            del self.finished_at[thread_id]
            self.tasks.pop(thread_id, None)
            self.steps_done.pop(thread_id, None)
            self.errors.pop(thread_id, None)
        if isinstance(self.graph.checkpointer, MemorySaver):
            for thread_id in forgotten:
                await self.graph.checkpointer.adelete_thread(thread_id)

    async def status(self, thread_id: str) -> dict:
        """Say what a run is doing.

        Args:
            thread_id: the run.

        Returns:
            The status, with a pause's contents or an error.
        """
        task = self.tasks.get(thread_id)
        running = task is not None and not task.done()
        snapshot = await self.graph.aget_state(config_for(thread_id))
        if task is None and not snapshot.values:
            raise RunError(404, "No run with this id.")

        report = {
            "thread_id": thread_id,
            "status": "running",
            "current_step": snapshot.next[0] if snapshot.next else None,
            "steps_done": self.steps_done.get(thread_id, []),
            "error": None,
        }
        if running:
            return report
        if thread_id in self.errors:
            return report | {"status": "error", "error": self.errors[thread_id]}
        if snapshot.interrupts:
            pause = snapshot.interrupts[0].value
            shown = {key: value for key, value in pause.items() if key != "kind"}  # "questions" or "plan"
            return report | {"status": PAUSE_STATUSES[pause["kind"]]} | shown
        if snapshot.next:  # steps left, no pause and no task: the server stopped in the middle of one
            return report | {"status": "interrupted", "error": INTERRUPTED_MESSAGE}
        if snapshot.values.get("error"):
            return report | {"status": "error", "error": snapshot.values["error"]}
        return report | {"status": "done"}

    async def resume(self, thread_id: str, expected_status: str, reply) -> None:
        """Answer a pause, if the run is waiting at it.

        Args:
            thread_id: the run.
            expected_status: the pause being answered.
            reply: the answer.
        """
        async with self.lock:
            status = (await self.status(thread_id))["status"]
            if status != expected_status:
                raise RunError(
                    409, f"This run is not {expected_status.replace('_', ' ')}; it is {status.replace('_', ' ')}."
                )
            self.start(thread_id, Command(resume=reply))

    async def brief(self, thread_id: str) -> dict:
        """Get a finished run's brief.

        Args:
            thread_id: the run.

        Returns:
            The brief.
        """
        status = (await self.status(thread_id))["status"]
        if status != "done":
            raise RunError(409, f"There is no brief yet: the run is {status.replace('_', ' ')}.")
        snapshot = await self.graph.aget_state(config_for(thread_id))
        return snapshot.values["brief"]

    async def cancel_all(self) -> None:
        """Stop the background runs at shutdown."""
        for task in self.tasks.values():
            task.cancel()
        await asyncio.gather(*self.tasks.values(), return_exceptions=True)


def config_for(thread_id: str) -> dict:
    return {"configurable": {"thread_id": thread_id}}
