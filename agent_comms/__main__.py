import argparse
import sys

from .auth import DomainError, provision
from .config import load_settings
from .db import Database


def main():
    parser = argparse.ArgumentParser(prog="python -m agent_comms")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("serve", help="Start the Streamable HTTP MCP server.")
    provision_parser = commands.add_parser("provision", help="Create an agent and print its credential once.")
    provision_parser.add_argument("agent_id")
    arguments = parser.parse_args()
    settings = load_settings()
    if arguments.command == "provision":
        try:
            print(provision(Database(settings.db), arguments.agent_id))
        except DomainError as exc:
            parser.exit(1, f"{exc}\n")
        return
    import uvicorn
    from .server import create_app
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port)


if __name__ == "__main__":
    sys.exit(main())
