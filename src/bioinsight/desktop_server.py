"""Desktop sidecar entry point.

The Electron shell starts this process, reads the ``BIOINSIGHT_READY <port>``
line from stdout, then loads ``http://127.0.0.1:<port>/app/`` into the window.
"""

from __future__ import annotations

import asyncio
import multiprocessing
import os
import sys
from pathlib import Path

import uvicorn

from bioinsight.api.app import create_app

DEFAULT_HOST = "127.0.0.1"
_EPHEMERAL_PORT = 0


def _resolve_port() -> int:
    raw = os.environ.get("BIOINSIGHT_PORT", "").strip()
    try:
        port = int(raw)
    except ValueError:
        return _EPHEMERAL_PORT
    return port if 0 < port < 65536 else _EPHEMERAL_PORT


def _prepare_data_dir() -> None:
    raw = os.environ.get("BIOINSIGHT_DATA_DIR", "").strip()
    if not raw:
        return
    root = Path(raw).expanduser()
    (root / "artifacts").mkdir(parents=True, exist_ok=True)


async def _serve() -> int:
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(),
            host=DEFAULT_HOST,
            port=_resolve_port(),
            access_log=False,
        )
    )
    task = asyncio.create_task(server.serve())
    while not server.started:
        if task.done():
            await task
            return 1
        await asyncio.sleep(0.05)
    bound_port = server.servers[0].sockets[0].getsockname()[1]
    print(f"BIOINSIGHT_READY {bound_port}", flush=True)
    await task
    return 0


def main() -> int:
    _prepare_data_dir()
    try:
        return asyncio.run(_serve())
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
