"""Where approved test runners execute. They run project code, so by default they never run as the host user.

docker   one throwaway container per run (needs the Docker CLI): no network, read-only project, CPU/memory/process limits
sidecar  the locked-down `sandbox` service from docker-compose.yml, reached over a private network
host     as the backend's own OS user: an explicit opt-in for trusted projects
auto     sidecar if JARVIS_SANDBOX_URL is set, else docker if available, else refuse. Never silently falls back to host.
"""
from __future__ import annotations

import http.client
import json
import shutil
import socket
import subprocess
import threading
import time
import uuid
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse

from app.config import get_settings
from app.tools.registry import ToolError

LIMITS = ["--network", "none", "--read-only", "--tmpfs", "/tmp:rw,size=64m", "--cpus", "1", "--memory", "256m",
          "--memory-swap", "256m", "--pids-limit", "128", "--cap-drop", "ALL", "--security-opt", "no-new-privileges"]


@lru_cache(maxsize=1)
def _docker_works() -> bool:
    if not shutil.which("docker"):
        return False
    try:
        return subprocess.run(["docker", "info"], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def choose_mode() -> str:
    s = get_settings()
    if s.sandbox != "auto":
        return s.sandbox
    if s.sandbox_url:
        return "sidecar"
    if _docker_works():
        return "docker"
    _docker_works.cache_clear()  # Docker may be started later
    raise ToolError("no sandbox is available to run this safely. Start Docker and build the image "
                    "(docker build -t jarvis-sandbox ./sandbox), or set JARVIS_SANDBOX=host for projects you trust")


def docker_command(argv: list[str], workspace: Path, name: str) -> list[str]:
    return ["docker", "run", "--rm", "--name", name, *LIMITS, "-e", "PYTEST_ADDOPTS=-p no:cacheprovider", "-e", "CI=1",
            "--mount", f"type=bind,source={workspace.resolve()},target=/workspace,readonly", get_settings().sandbox_image, *argv]


def ensure_image() -> None:
    image = get_settings().sandbox_image
    if subprocess.run(["docker", "image", "inspect", image], capture_output=True, timeout=20).returncode:
        raise ToolError(f"the sandbox image '{image}' is missing. Build it once: docker build -t jarvis-sandbox ./sandbox")


def new_container_name() -> str:
    return f"jarvis-run-{uuid.uuid4().hex[:12]}"


def kill_container(name: str, cli: subprocess.Popen) -> None:
    """Killing the docker CLI does not stop the container, so stop the container itself.

    Retried because a very early cancel can arrive before the container exists."""
    for _ in range(20):
        if cli.poll() is not None or subprocess.run(["docker", "kill", name], capture_output=True, timeout=20).returncode == 0:
            return
        time.sleep(0.25)


def run_in_sidecar(argv: list[str], timeout: int, cancel: threading.Event, max_chars: int) -> dict:
    url = urlparse(get_settings().sandbox_url)
    conn = http.client.HTTPConnection(url.hostname, url.port or 80, timeout=timeout + 15)
    started, box = time.monotonic(), {}

    def call() -> None:
        try:
            body = json.dumps({"argv": argv, "timeout": timeout, "max_chars": max_chars})
            conn.request("POST", "/run", body, {"Content-Type": "application/json"})
            r = conn.getresponse()
            box["status"], box["body"] = r.status, json.loads(r.read())
        except (OSError, http.client.HTTPException, ValueError) as e:
            box["error"] = type(e).__name__

    t = threading.Thread(target=call, daemon=True)
    t.start()
    cancelled = False
    while t.is_alive():
        if cancel.is_set() and conn.sock:
            cancelled = True
            try:
                conn.sock.shutdown(socket.SHUT_RDWR)  # the sidecar kills the command when the connection drops
            except OSError:
                pass
            break
        t.join(0.05)
    t.join(2)
    conn.close()
    if cancelled:
        out = {"exit_code": None, "output": "", "truncated": False, "timed_out": False, "cancelled": True}
    elif box.get("status") == 200:
        out = {k: box["body"][k] for k in ("exit_code", "output", "truncated", "timed_out", "cancelled")}
    else:
        raise ToolError(f"the sandbox service failed ({box.get('error') or 'HTTP ' + str(box.get('status'))})")
    return {"command": argv, **out, "duration_seconds": round(time.monotonic() - started, 3), "sandbox": "sidecar"}
