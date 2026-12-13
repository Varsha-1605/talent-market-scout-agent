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


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Talent Market Scout Agent")
    parser.add_argument("request", nargs="?", help='Role and location in one string, e.g. "Data Analyst, Bangalore"')
    parser.add_argument("--role")
    parser.add_argument("--location")
    parser.add_argument("--seniority")
    parser.add_argument("--work-mode", choices=["remote", "hybrid", "on-site"])
    parser.add_argument("--currency", choices=["INR", "USD"])
    return parser.parse_args()


def build_request(args: argparse.Namespace) -> HiringRequest:
    role, location = args.role, args.location
    if args.request:
        if "," not in args.request:
            sys.exit('Give the request as "Role, Location", or use --role and --location.')
        role, location = (part.strip() for part in args.request.split(",", 1))
    if not role or not location:
        sys.exit("Both a role and a location are needed.")
    return HiringRequest(
        role=role, location=location, seniority=args.seniority, work_mode=args.work_mode, currency=args.currency
    )


def ask_answers(questions: list[str]) -> list[str]:
    print("\nThe agent needs a few details:")
    answers = []
    for number, question in enumerate(questions, start=1):
        answers.append(input(f"  {number}. {question}\n     > "))
    return answers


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
    print("\n--- Search plan ---")
    print(json.dumps(state.get("search_plan"), indent=2))
    postings = state.get("postings", [])
    print(f"\nPostings fetched: {len(postings)} (Adzuna market size: {state.get('market_size')})")
    for posting in postings[:5]:
        print(f"  - {posting['title']} | {posting['company']} | {posting['location']}")


if __name__ == "__main__":
    asyncio.run(main())
