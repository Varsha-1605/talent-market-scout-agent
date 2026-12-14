from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from talent_scout.analysis.analyse_postings import (
    analyse_batch,
    compute_market_stats,
    merge_batch_results,
    send_batches,
)
from talent_scout.brief.write_brief import decide_outlook, write_brief
from talent_scout.fetching.fetch_postings import broaden_search, fetch_postings, route_after_fetch
from talent_scout.planning.plan_request import (
    ask_clarifying_questions,
    check_request,
    load_preferences,
    plan_search,
    review_plan,
    route_after_check,
    route_after_clarify,
    route_after_review,
)
from talent_scout.settings import (
    is_supported_country,
    supported_countries_text,
)
from talent_scout.state import AgentState


async def finish_with_error(state: dict) -> dict:
    """End the run with a clear message.

    Args:
        state: the graph state.

    Returns:
        The state fields that change.
    """
    if state.get("error"):
        return {}
    if not is_supported_country(state.get("country_code")):
        code = state.get("country_code") or "unknown"
        return {
            "error": (
                f"The location '{state.get('location')}' is in a country Adzuna does not cover ({code}). "
                f"Supported countries: {supported_countries_text()}."
            )
        }
    if state.get("fetch_errors"):
        return {
            "error": "Could not get postings from Adzuna, so no brief was written. "
            "Adzuna said: " + " | ".join(state["fetch_errors"])
        }
    plan = state.get("search_plan", {})
    return {
        "error": (
            f"No relevant postings found for {', '.join(plan.get('title_variants', []))} "
            f"in {plan.get('location') or 'the whole country'} after {state.get('broaden_attempts', 0)} "
            "broader searches, so no brief was written."
        )
    }


def build_graph(checkpointer=None, store=None):
    """Compile the agent's graph.

    Args:
        checkpointer: saves paused runs; None keeps them in memory.
        store: holds preferences.

    Returns:
        The compiled graph.
    """
    graph = StateGraph(AgentState)

    graph.add_node("load_preferences", load_preferences)
    graph.add_node("check_request", check_request)
    graph.add_node("ask_clarifying_questions", ask_clarifying_questions)
    graph.add_node("plan_search", plan_search)
    graph.add_node("review_plan", review_plan)
    graph.add_node("fetch_postings", fetch_postings)
    graph.add_node("broaden_search", broaden_search)
    graph.add_node("compute_market_stats", compute_market_stats)
    graph.add_node("analyse_batch", analyse_batch)
    graph.add_node("merge_batch_results", merge_batch_results)
    graph.add_node("decide_outlook", decide_outlook)
    graph.add_node("write_brief", write_brief)
    graph.add_node("finish_with_error", finish_with_error)

    graph.add_edge(START, "load_preferences")
    graph.add_edge("load_preferences", "check_request")
    graph.add_conditional_edges(
        "check_request",
        route_after_check,
        ["ask_clarifying_questions", "plan_search", "finish_with_error"],
    )
    graph.add_conditional_edges(
        "ask_clarifying_questions",
        route_after_clarify,
        ["plan_search", "finish_with_error"],
    )
    graph.add_edge("plan_search", "review_plan")
    graph.add_conditional_edges("review_plan", route_after_review, ["fetch_postings", "finish_with_error"])
    graph.add_conditional_edges(
        "fetch_postings",
        route_after_fetch,
        {
            "enough": "compute_market_stats",
            "continue_with_few": "compute_market_stats",
            "broaden": "broaden_search",
            "fail": "finish_with_error",
        },
    )
    graph.add_edge("broaden_search", "fetch_postings")
    graph.add_conditional_edges("compute_market_stats", send_batches, ["analyse_batch"])
    graph.add_edge("analyse_batch", "merge_batch_results")
    graph.add_edge("merge_batch_results", "decide_outlook")
    graph.add_edge("decide_outlook", "write_brief")
    graph.add_edge("write_brief", END)
    graph.add_edge("finish_with_error", END)

    return graph.compile(checkpointer=checkpointer or MemorySaver(), store=store)
