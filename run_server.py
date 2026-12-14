"""Starts the web server.

uv run run_server.py                      # http://127.0.0.1:8000
uv run run_server.py --host 0.0.0.0       # reachable from other machines (e.g. in a container)
"""

import argparse

import uvicorn

from talent_scout.storage import run_with_database_event_loop
from talent_scout.web.app import create_app


def main() -> None:
    parser = argparse.ArgumentParser(description="Talent Market Scout web server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    server = uvicorn.Server(uvicorn.Config(create_app(), host=args.host, port=args.port))
    run_with_database_event_loop(server.serve())


if __name__ == "__main__":
    main()
