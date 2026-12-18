"""The ``moviehub`` console entry point.

Installed by the wheel's ``[project.scripts]`` entry point. Defaults to serving
the FastAPI app (migrations are applied optionally via ``--migrate``).

```bash
moviehub                  # serve on 0.0.0.0:8000
moviehub --migrate       # apply alembic upgrade head, then serve
uv run moviehub --host 127.0.0.1 --port 8000
```
"""

from __future__ import annotations

import argparse
from pathlib import Path


def _serve(args: argparse.Namespace) -> int:
    import uvicorn

    if getattr(args, "migrate", False):
        from alembic import command
        from alembic.config import Config

        ini = str(Path(__file__).resolve().parent / "alembic.ini")
        command.upgrade(Config(ini), "head")
    uvicorn.run("app.main:app", host=args.host, port=args.port)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="moviehub", description="MovieHub server and admin CLI tools")
    parser.add_argument("--host", default="0.0.0.0", help="bind host (default 0.0.0.0)")
    parser.add_argument("--port", type=int, default=8000, help="bind port (default 8000)")
    parser.add_argument("--migrate", action="store_true", help="apply alembic upgrade head before serving")
    args = parser.parse_args(argv)
    return _serve(args)


if __name__ == "__main__":
    raise SystemExit(main())
