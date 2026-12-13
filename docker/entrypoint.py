"""Container entry point.

One image must run on any host. Hosts differ on the port they give you, so
this file reads ``PORT`` and passes it to uvicorn. It also turns on proxy
headers, because the container usually sits behind a reverse proxy or a
front door such as Netlify.

Settings, all optional:

* ``PORT`` (default ``7860``) - the port uvicorn listens on.
* ``BIND_HOST`` (default ``0.0.0.0``) - the address uvicorn binds to.
* ``WEB_CONCURRENCY`` (default empty) - number of uvicorn worker processes.
* ``FORWARDED_ALLOW_IPS`` (default ``*``) - who may set ``X-Forwarded-*``.

Usage in a Dockerfile: ``ENTRYPOINT ["python", "/app/docker/entrypoint.py"]``.
"""

from __future__ import annotations

import os
import sys

DEFAULT_PORT = "7860"
DEFAULT_HOST = "0.0.0.0"


def build_command(env: dict[str, str], extra: list[str] | None = None) -> list[str]:
    """Return the uvicorn command line for the given environment."""
    port = env.get("PORT", DEFAULT_PORT).strip() or DEFAULT_PORT
    if not port.isdigit() or not 1 <= int(port) <= 65535:
        raise SystemExit(f"PORT must be a number from 1 to 65535. Current value: {port!r}.")
    host = env.get("BIND_HOST", DEFAULT_HOST).strip() or DEFAULT_HOST
    forwarded = env.get("FORWARDED_ALLOW_IPS", "").strip() or "*"
    workers = env.get("WEB_CONCURRENCY", "").strip()

    command = [
        "uvicorn",
        "app.main:app",
        "--host",
        host,
        "--port",
        port,
        "--proxy-headers",
        "--forwarded-allow-ips",
        forwarded,
    ]
    if workers:
        if not workers.isdigit() or int(workers) < 1:
            raise SystemExit(f"WEB_CONCURRENCY must be a positive number. Current value: {workers!r}.")
        command += ["--workers", workers]
    if extra:
        command += list(extra)
    return command


def main(argv: list[str] | None = None) -> None:
    """Replace this process with uvicorn, so signals reach the server."""
    command = build_command(dict(os.environ), list(sys.argv[1:] if argv is None else argv))
    os.execvp(command[0], command)


if __name__ == "__main__":
    main()
