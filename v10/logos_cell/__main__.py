import argparse
import asyncio
from pathlib import Path

from hypercorn.asyncio import serve
from hypercorn.config import Config

from .engine import V7BooleanEngine
from .service import create_app
from .store import TaskStore


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the Logos v10 cell HTTP service.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", default=8710, type=int)
    parser.add_argument("--ssl-certfile", type=Path, help="PEM certificate chain for HTTPS.")
    parser.add_argument("--ssl-keyfile", type=Path, help="PEM private key for HTTPS.")
    parser.add_argument(
        "--database", type=Path,
        default=Path(__file__).resolve().parents[1] / ".state" / "tasks.sqlite3",
        help="SQLite file for queued tasks and results.",
    )
    args = parser.parse_args()
    if (args.ssl_certfile is None) != (args.ssl_keyfile is None):
        parser.error("--ssl-certfile and --ssl-keyfile must be supplied together")
    try:
        engine = V7BooleanEngine()
    except RuntimeError as error:
        parser.error(str(error))
    host = args.host
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    config = Config()
    config.bind = [f"{host}:{args.port}"]
    config.accesslog = "-"
    config.errorlog = "-"
    config.certfile = args.ssl_certfile
    config.keyfile = args.ssl_keyfile
    app = create_app(TaskStore(args.database), engine)
    asyncio.run(serve(app, config))


if __name__ == "__main__":
    main()
