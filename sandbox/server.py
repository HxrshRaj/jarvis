"""Tiny command runner for the docker compose sidecar (standard library only).

The backend container has no access to the Docker daemon (mounting its socket would hand out root on the host), so
compose runs this server in its own locked-down container: read-only filesystem, no internet, no capabilities, CPU,
memory and process limits. It accepts test runners only; git commands never reach it.

POST /run {"argv": [...], "timeout": 60, "max_chars": 20000}   Closing the connection kills the command.
"""
import json
import os
import select
import signal
import socket
import subprocess
import tempfile
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ALLOWED = (("python", "-m", "pytest"), ("pytest",), ("npm", "test"))
MAX_TIMEOUT = 120


def run(argv, timeout, max_chars, conn):
    started = time.monotonic()
    timed_out = cancelled = False
    with tempfile.TemporaryFile() as out:  # a file, not a pipe: a chatty process can never block on us
        proc = subprocess.Popen(argv, cwd="/workspace", stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                start_new_session=True)
        while proc.poll() is None:
            if time.monotonic() - started > timeout:
                timed_out = True
            elif select.select([conn], [], [], 0.05)[0] and not conn.recv(1, socket.MSG_PEEK):
                cancelled = True
            if timed_out or cancelled:
                break
        try:
            os.killpg(proc.pid, signal.SIGKILL)  # also reaps background children left behind by a finished run
        except ProcessLookupError:
            pass
        proc.wait()
        out.seek(0)
        text = out.read(max_chars * 4 + 1).decode("utf-8", errors="replace")
    return {"exit_code": proc.returncode, "output": text[:max_chars], "truncated": len(text) > max_chars,
            "timed_out": timed_out, "cancelled": cancelled}


class Handler(BaseHTTPRequestHandler):
    def reply(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.reply(200 if self.path == "/health" else 404, {"status": "ok"})

    def do_POST(self):
        try:
            body = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length", 0)), 65536)))
            argv = [str(a) for a in body["argv"]]
            timeout = max(1, min(int(body["timeout"]), MAX_TIMEOUT))
            max_chars = max(1, min(int(body["max_chars"]), 100_000))
        except (ValueError, KeyError, TypeError):
            return self.reply(400, {"error": "bad request"})
        if self.path != "/run" or not any(tuple(argv[: len(p)]) == p for p in ALLOWED):
            return self.reply(403, {"error": "command is not allowed"})
        result = run(argv, timeout, max_chars, self.connection)
        if not result["cancelled"]:
            self.reply(200, result)

    def log_message(self, *_):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "9000"))), Handler).serve_forever()
