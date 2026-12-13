"""Command-line entry point: run the agent and answer its pauses in the terminal.

Examples:
    uv run run_agent.py "Data Analyst, Bangalore"
    uv run run_agent.py --role "Engineer" --location "Texas"
"""

import argparse
import asyncio
import json
import sys
import uuid

from langgraph.types import Command

from talent_scout.graph import build_graph
from talent_scout.models import HiringRequest
from talent_scout.plan_edits import apply_plan_edits


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Talent Market Scout Agent")
    parser.add_argument("request", nargs="?", help='Role and location in one string, e.g. "Data Analyst, Bangalore"')
    parser.add_argument("--role")
    parser.add_argument("--location")
    parser.add_argument("--seniority")
    parser.add_argument("--work-mode", choices=["remote", "hybrid", "on-site"])
    parser.add_argument("--currency", choices=["INR", "USD"])
    parser.add_argument("--no-cache", action="store_true", help="Ignore cached Adzuna responses for this run")
    return parser.parse_args()


def build_request(args: argparse.Namespace) -> HiringRequest:
    role, location = args.role, args.location
    if args.request:
        if "," not in args.request:
            sys.exit('Give the request as "Role, Location", or use --role and --location.')
        role, location = (part.strip() for part in args.request.split(",", 1))
    if not role or not location:
        sys.exit("Both a role and a location are needed.")
    request = HiringRequest(
        role=role, location=location, seniority=args.seniority, work_mode=args.work_mode, currency=args.currency
    )
    if args.no_cache:
        request.use_cache = False
    return request


def ask_answers(questions: list[str]) -> list[str]:
    print("\nThe agent needs a few details:")
    answers = []
    for number, question in enumerate(questions, start=1):
        answers.append(input(f"  {number}. {question}\n     > "))
    return answers


def show_plan(plan: dict) -> None:
    print("\nSearch plan:")
    print(f"  titles   : {'; '.join(plan['title_variants'])}")
    print(f"  location : {plan['location']}")
    print(f"  country  : {plan['country_code']}")
    print(f"  days     : postings from the last {plan['max_days_old']} days")
    print(f"  target   : {plan['target_postings']} postings")


def read_edits() -> dict | None:
    """Read key=value lines until a blank line. Returns None if the user types 'cancel'."""
    print("Press Enter to approve, or type edits one per line as key=value, then a blank line.")
    print("  e.g. days=60   titles=Data Analyst;BI Analyst   (type 'cancel' to stop the run)")
    edits = {}
    while True:
        line = input("  > ").strip()
        if not line:
            return edits
        if line.lower() == "cancel":
            return None
        if "=" not in line:
            print("    Use key=value, e.g. days=60")
            continue
        key, value = (part.strip() for part in line.split("=", 1))
        edits[key] = value


def ask_plan_review(plan: dict) -> dict:
    show_plan(plan)
    while True:
        edits = read_edits()
        if edits is None:
            return {"approved": False}
        _, accepted, rejected = apply_plan_edits(plan, edits)
        for change in accepted:
            print(f"    Accepted: {change}")
        for reason in rejected:
            print(f"    Rejected: {reason}")
        if not rejected:
            return {"approved": True, "edits": edits}
        if input("Press Enter to go on without the rejected edits, or type r to retype: ").strip().lower() != "r":
            return {"approved": True, "edits": edits}


async def main() -> None:
    args = parse_args()
    request = build_request(args)
    graph = build_graph()
    thread_id = str(uuid.uuid4())
    config = {"configurable": {"thread_id": thread_id}}
    print(f"Thread: {thread_id}")

    next_input = {"request": request.model_dump(), "user_id": "cli"}
    while True:
        await graph.ainvoke(next_input, config)
        snapshot = await graph.aget_state(config)
        if not snapshot.interrupts:
            break
        pause = snapshot.interrupts[0].value
        if pause["kind"] == "questions":
            next_input = Command(resume=ask_answers(pause["questions"]))
        elif pause["kind"] == "plan":
            next_input = Command(resume=ask_plan_review(pause["plan"]))
        else:
            sys.exit(f"Unknown pause: {pause}")

    state = snapshot.values
    if state.get("clarifying_answers"):
        print("\n--- Questions and answers ---")
        for question, answer in zip(state["clarifying_questions"], state["clarifying_answers"]):
            print(f"Q: {question}\nA: {answer or '(no answer)'}")
        print(f"Resolved: {state['role']} | {state['location']} | {state['country_code']} | seniority: {state.get('seniority')}")
    print("\n--- Run notes ---")
    for note in state.get("notes", []):
        print(f"- {note}")
    for assumption in state.get("assumptions", []):
        print(f"- Assumption: {assumption}")
    if state.get("error"):
        print(f"\nRun stopped: {state['error']}")
        return
    print("\n--- Search plan used ---")
    print(json.dumps(state.get("search_plan"), indent=2))
    print(f"Plan edits: {state.get('plan_edits') or 'none'}")
    postings = state.get("postings", [])
    print(f"\nRelevant postings kept: {len(postings)} (Adzuna market size: {state.get('market_size')})")
    print(
        f"Adzuna calls: {state.get('adzuna_calls_used')} | from cache: {state.get('cache_hits')} | "
        f"retries: {state.get('adzuna_retries')}"
    )
    if state.get("market_stats"):
        print("\n--- Market stats (computed in Python) ---")
        print(json.dumps(state["market_stats"], indent=2, ensure_ascii=False))
    if state.get("skill_counts") is not None:
        print("\n--- Posting analysis (parallel batches, merged in Python) ---")
        for skill in state["skill_counts"]:
            print(f"  {skill['skill']}: {skill['postings']} postings ({skill['share']:.0%})")
        print(f"Work mode: {json.dumps(state['work_mode_shares'])}")
        print(f"Seniority: {json.dumps(state['seniority_shares'])}")
        print(f"Requested seniority matches: {state.get('requested_seniority_matches')}")
        print(f"Requested work mode matches: {state.get('requested_work_mode_matches')}")
    for posting in postings[:5]:
        print(f"  - {posting['title']} | {posting['company']} | {posting['location']}")


if __name__ == "__main__":
    asyncio.run(main())
