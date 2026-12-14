"""The command-line program."""

import argparse

import pytest
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

import run_agent
from talent_scout.state import AgentState


async def test_resuming_a_run_cut_off_mid_step(capsys):
    async def stops(state):
        raise RuntimeError("stopped")

    builder = StateGraph(AgentState)
    builder.add_node("fetch_postings", stops)
    builder.add_edge(START, "fetch_postings")
    builder.add_edge("fetch_postings", END)
    graph = builder.compile(checkpointer=MemorySaver())
    with pytest.raises(RuntimeError):
        await graph.ainvoke({"role": "Nurse"}, {"configurable": {"thread_id": "cut"}})

    with pytest.raises(SystemExit) as stopped:
        await run_agent.run(argparse.Namespace(thread_id="cut"), graph, store=None)
    assert stopped.value.code == "This run was interrupted mid-step; please start a new run."
