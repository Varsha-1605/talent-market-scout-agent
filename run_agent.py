"""Command-line entry point: run the agent and answer its pauses in the terminal.

Examples:
    uv run run_agent.py "Data Analyst, Bangalore"
    uv run run_agent.py --role "Engineer" --location "Texas"
    uv run run_agent.py --thread-id <id>                 # resume a paused run (Postgres mode)
    uv run run_agent.py --save-currency USD             # save a preference for --user-id (default "cli")
    uv run run_agent.py "Data Analyst"                  # location from your saved preference
"""

import argparse
import io
import json
import sys
import uuid
from pathlib import Path
from typing import get_args

from langgraph.types import Command

from talent_scout.brief_markdown import write_brief_markdown, write_questions_markdown
from talent_scout.graph import build_graph
from talent_scout.models import Currency, HiringRequest, WorkMode
from talent_scout.plan_edits import apply_plan_edits
from talent_scout.storage import get_preferences, open_storage, run_with_database_event_loop, save_preferences


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Talent Market Scout Agent")
    parser.add_argument("request", nargs="?", help='Role and location in one string, e.g. "Data Analyst, Bangalore"')
    parser.add_argument("--role")
    parser.add_argument("--location")
    parser.add_argument("--seniority")
    parser.add_argument("--work-mode", choices=get_args(WorkMode))
    parser.add_argument("--currency", choices=get_args(Currency))
    parser.add_argument("--no-cache", action="store_true", help="Ignore cached Adzuna responses for this run")
    parser.add_argument("--thread-id", help="Resume the paused run with this id")
    parser.add_argument("--user-id", default="cli", help="Whose saved preferences to use (default: cli)")
    parser.add_argument(
        "--save-currency", choices=[*get_args(Currency), "none"], help="Save a preferred currency (none: remove)"
    )
    parser.add_argument("--save-location", help="Save a default location (none: remove)")
    parser.add_argument("--save-seniority", help="Save a default seniority, e.g. mid-level (none: remove)")
    return parser.parse_args()


def build_request(args: argparse.Namespace, saved: dict) -> HiringRequest:
    role, location = args.role, args.location
    if args.request:
        role, _, location = (part.strip() for part in args.request.partition(","))
    if not location and saved.get("location"):
        location = saved["location"]
        print(f"Location '{location}' comes from your saved preference.")
    if not role or not location:
        sys.exit('Give the request as "Role, Location" (or --role and --location), or save a default location.')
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
    edits: dict[str, str] = {}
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


def answer_pause(pause: dict) -> Command:
    if pause["kind"] == "questions":
        return Command(resume=ask_answers(pause["questions"]))
    if pause["kind"] == "plan":
        return Command(resume=ask_plan_review(pause["plan"]))
    sys.exit(f"Unknown pause: {pause}")


async def main() -> None:
    args = parse_args()
    async with open_storage() as (checkpointer, store, mode):
        print(f"Storage: {mode} mode")
        updates = {"currency": args.save_currency, "location": args.save_location, "seniority": args.save_seniority}
        updates = {key: "" if value.lower() == "none" else value for key, value in updates.items() if value}
        if updates:
            saved = await save_preferences(store, args.user_id, updates)
            print(f"Saved preferences for '{args.user_id}': {saved}")
            if not (args.request or args.role or args.thread_id):
                return
        await run(args, build_graph(checkpointer, store), store)


async def run(args: argparse.Namespace, graph, store) -> None:
    next_input: dict | Command | None
    if args.thread_id:
        thread_id = args.thread_id
        next_input = None  # resume from the saved checkpoint
    else:
        request = build_request(args, await get_preferences(store, args.user_id))
        thread_id = str(uuid.uuid4())
        next_input = {"request": request.model_dump(), "user_id": args.user_id}
    config = {"configurable": {"thread_id": thread_id}}
    print(f"Thread: {thread_id}")

    while True:
        if next_input is not None:
            await graph.ainvoke(next_input, config)
        snapshot = await graph.aget_state(config)
        if next_input is None and not snapshot.values:
            sys.exit(f"No saved run with thread id {thread_id} (in memory mode, runs don't survive a restart).")
        if not snapshot.interrupts:
            break
        try:
            next_input = answer_pause(snapshot.interrupts[0].value)
        except (EOFError, KeyboardInterrupt):
            print(f"\nPaused. Resume later with: uv run run_agent.py --thread-id {thread_id}")
            return

    if snapshot.next:  # steps left but no pause: the program stopped in the middle of one
        sys.exit("This run was interrupted mid-step; please start a new run.")

    state = snapshot.values
    if state.get("clarifying_answers"):
        print("\n--- Questions and answers ---")
        for question, answer in zip(state["clarifying_questions"], state["clarifying_answers"]):
            print(f"Q: {question}\nA: {answer or '(no answer)'}")
        print(
            f"Resolved: {state['role']} | {state['location']} | {state['country_code']} | seniority: "
            f"{state.get('seniority')}"
        )
    print("\n--- Run notes ---")
    for note in state.get("notes", []):
        print(f"- {note}")
    for assumption in state.get("assumptions", []):
        print(f"- Assumption: {assumption}")
    if state.get("error"):
        print(f"\nRun stopped: {state['error']}")
        return
    brief = state["brief"]
    folder = Path("output") / thread_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.json").write_text(json.dumps(brief, indent=2, ensure_ascii=False), encoding="utf-8")
    (folder / "brief.md").write_text(write_brief_markdown(brief), encoding="utf-8")
    (folder / "questions.md").write_text(write_questions_markdown(state), encoding="utf-8")
    print(
        f"\nOutlook: {brief['outlook']['label']} | insights: {len(brief['insights'])} | processing time: "
        f"{brief['processing_time_seconds']} s"
    )
    print(f"Brief written to {folder}: brief.json, brief.md, questions.md")


if __name__ == "__main__":
    # Notes use "→" and "₹"; piped or redirected output on Windows would otherwise fail to encode them.
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")
    run_with_database_event_loop(main())
