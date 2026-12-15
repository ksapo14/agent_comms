import argparse
import sys

from .auth import DomainError, provision
from .config import load_settings
from .db import Database


def main():
    parser = argparse.ArgumentParser(prog="python -m agent_comms")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("tui", help="Open the independent terminal client.")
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
    if arguments.command == "tui":
        from .tui import Terminal, resolve_tui_settings
        try:
            settings = resolve_tui_settings(settings)
        except ValueError as exc:
            parser.exit(1, f"{exc}\n")
        Terminal(settings).run()
        return
    import uvicorn
    from .activity import configure_activity
    from .server import create_app
    app = create_app(settings)
    config = uvicorn.Config(app, host=settings.host, port=settings.port)
    configure_activity(settings)
    uvicorn.Server(config).run()


if __name__ == "__main__":
    sys.exit(main())
