"""A fake the_lab.api server, started where the lab manager starts ``<python> -m uvicorn ...``.

Run as a program it ignores everything on the command line except ``--uds <path>`` and serves,
on that Unix socket, the few routes the lab manager and the proxy use, behind HTTP Basic with
``THE_LAB_USER`` and ``THE_LAB_PASSWORD``. The registry is kept in ``$HOME/registry.json`` (as
the real server keeps its in the lab repository), so it survives a restart; every request is
appended to ``$HOME/requests.jsonl``. Imported, it offers :func:`route`, the routes as a
function, which the in-process fake of ``tests/conftest.py`` shares.

Routes: ``POST /api/v1/messages`` (answers 201 and keeps nothing; the request log has it),
``POST /api/v1/agents/register`` (``resume_agent_id`` of an unknown id answers 404, and a registration
past the cap 429, as the real server does), ``GET`` and ``DELETE /api/v1/agents/<id>``, ``GET /openapi.json``,
``PUT /api/v1/resources/<name>`` (answers the body). The
real server and its patches are tested in ``tests/the_lab_api``; the registration route is
checked against it in ``tests/test_sessions_real_server.py``.
"""

import base64
import http.server
import json
import os
import socketserver
import sys
import threading
import uuid
from pathlib import Path


def route(registry, method, path, body, limit=64):
    """Answer one request; return ``(status, result)``. ``registry`` is changed in place.

    ``limit`` is the cap on registered agents (the real server's ``THE_LAB_MAX_AGENTS``, default 64): a registration past it, other
    than the resumption of a registered id, answers 429.
    """
    if path == "/openapi.json":
        return 200, {"openapi": "3.1.0", "paths": {}, "components": {}}
    if method == "PUT" and path.startswith(
        "/api/v1/resources/"
    ):  # WP9b: Submission.configure_servers
        return 200, body
    if method == "POST" and path == "/api/v1/messages":
        return 201, {"id": 1}
    known = path.removeprefix("/api/v1/agents/")
    if method == "POST" and path == "/api/v1/agents/register":
        wanted = body.get("resume_agent_id")
        if len(registry) >= limit and wanted not in registry:
            return 429, {
                "detail": f"agent registration limit reached ({len(registry)}/{limit})"
            }
        if wanted and wanted not in registry:
            return 404, {"detail": f"unknown past agent '{wanted}'"}
        agent = wanted or f"agent-{uuid.uuid4().hex[:8]}"
        registry[agent] = {"role": body.get("role"), "pid": None, "host": None}
        return 200, {"agent_id": agent, "role": body.get("role")}
    if method == "GET" and known in registry:
        return 200, registry[known]
    if method == "DELETE" and known in registry:
        del registry[known]
        return 200, {"ok": True}
    return 404, {"detail": "not found"}


def main():
    home = Path(os.environ["HOME"])
    (home / "env.json").write_text(json.dumps(dict(os.environ)))
    login = base64.b64encode(
        f"{os.environ['THE_LAB_USER']}:{os.environ['THE_LAB_PASSWORD']}".encode()
    ).decode()

    class Handler(http.server.BaseHTTPRequestHandler):
        def handle_any(self):
            size = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(size)) if size else {}
            with (home / "requests.jsonl").open("a") as log:
                log.write(
                    json.dumps(
                        {"method": self.command, "path": self.path, "body": body}
                    )
                    + "\n"
                )
            file = home / "registry.json"
            registry = json.loads(file.read_text()) if file.exists() else {}
            if self.headers.get("Authorization") != f"Basic {login}":
                status, result = 401, {"detail": "unauthorized"}
            else:
                status, result = route(registry, self.command, self.path.split("?")[0], body, int(os.environ.get("THE_LAB_MAX_AGENTS") or 64))  # fmt: skip  # the query is in the log, not in the route
                temporary = file.with_name(
                    f".registry.{os.getpid()}.{threading.get_ident()}.tmp"
                )
                temporary.write_text(json.dumps(registry))
                os.replace(
                    temporary, file
                )  # whole or not at all: a reader never sees half a file
            data = json.dumps(result).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST = do_PUT = do_DELETE = handle_any  # noqa: N815

        def log_message(self, *args):
            pass

        def address_string(self):
            return "unix"

    class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
        daemon_threads = True

    Server(sys.argv[sys.argv.index("--uds") + 1], Handler).serve_forever()


if __name__ == "__main__":
    main()
