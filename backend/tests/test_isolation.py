"""Approved test runners run in a sandbox. Docker tests run when Docker and the image are available (always in CI)."""
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from app.config import get_settings
from app.tools import isolation
from app.tools.registry import ToolError
from app.tools.sandbox import run_allowlisted as run_command

SANDBOX_DIR = Path(__file__).resolve().parents[2] / "sandbox"


def image_ready() -> bool:
    try:
        return subprocess.run(["docker", "image", "inspect", "jarvis-sandbox"], capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


needs_docker = pytest.mark.skipif(not os.environ.get("JARVIS_TEST_DOCKER") and not image_ready(),
                                  reason="needs Docker and the jarvis-sandbox image")


@pytest.fixture
def mode(monkeypatch):
    return lambda m, url="": (monkeypatch.setattr(get_settings(), "sandbox", m), monkeypatch.setattr(get_settings(), "sandbox_url", url))


def run(argv, ws, timeout=60, cancel=None):
    return run_command(argv, ws, timeout, cancel or threading.Event(), 20_000)


def project(ws, code):
    (ws / "test_it.py").write_text(code, encoding="utf-8")
    return ["python", "-m", "pytest", "-q"]


def test_auto_refuses_instead_of_falling_back_to_the_host(workspace, mode, monkeypatch):
    mode("auto")
    monkeypatch.setattr(isolation.shutil, "which", lambda _: None)
    isolation._docker_works.cache_clear()
    argv = project(workspace, "def test_x():\n    open('ran.txt', 'w').write('x')\n")
    with pytest.raises(ToolError, match="no sandbox"):
        run(argv, workspace)
    assert not (workspace / "ran.txt").exists()
    isolation._docker_works.cache_clear()


def test_auto_prefers_the_sidecar(mode):
    mode("auto", "http://sandbox:9000")
    assert isolation.choose_mode() == "sidecar"


def test_git_still_runs_on_the_host(workspace, mode):
    mode("sidecar", "http://127.0.0.1:9")  # nothing listens there
    subprocess.run(["git", "init", "-q"], cwd=workspace, check=True)
    out = run(["git", "status"], workspace)
    assert out["exit_code"] == 0 and out["sandbox"] == "host"


def test_docker_command_has_every_limit(workspace):
    cmd = " ".join(isolation.docker_command(["pytest"], workspace, "n"))
    for flag in ("--network none", "--read-only", "--cpus 1", "--memory 256m", "--memory-swap 256m", "--pids-limit 128",
                 "--cap-drop ALL", "--security-opt no-new-privileges", "target=/workspace,readonly"):
        assert flag in cmd


@needs_docker
def test_docker_runs_a_real_suite_and_reports_failures(workspace, mode):
    mode("docker")
    ok = run(project(workspace, "def test_x():\n    assert 1 + 1 == 2\n"), workspace)
    assert ok["exit_code"] == 0 and "1 passed" in ok["output"] and ok["sandbox"] == "docker"
    bad = run(project(workspace, "def test_x():\n    assert False\n"), workspace)
    assert bad["exit_code"] == 1 and "1 failed" in bad["output"]


@needs_docker
def test_docker_contains_hostile_project_code(workspace, mode, monkeypatch):
    monkeypatch.setenv("JARVIS_LLM_API_KEY", "leak-me")
    mode("docker")
    out = run(project(workspace, """
import os, socket, subprocess, sys, pytest
def test_no_network():
    with pytest.raises(OSError):
        socket.create_connection(("1.1.1.1", 53), timeout=3)
def test_project_is_read_only():
    with pytest.raises(OSError):
        open("/workspace/evil.txt", "w")
def test_system_is_read_only():
    with pytest.raises(OSError):
        open("/usr/evil", "w")
def test_not_root_and_no_secrets():
    assert os.getuid() != 0 and "leak-me" not in str(dict(os.environ))
def test_memory_limit():
    hog = subprocess.run([sys.executable, "-c", "x = bytearray(400 * 1024 * 1024); print(len(x))"], capture_output=True)
    assert hog.returncode == -9 and not hog.stdout  # killed by the kernel at 256 MB
def test_process_limit():
    children = []
    with pytest.raises(OSError):
        for _ in range(200):
            children.append(subprocess.Popen(["sleep", "30"]))
    for c in children:
        c.kill()
    assert len(children) < 128
"""), workspace)
    assert out["exit_code"] == 0 and "6 passed" in out["output"], out["output"]
    assert not (workspace / "evil.txt").exists()


@needs_docker
@pytest.mark.parametrize("how", ["timeout", "cancel"])
def test_docker_container_is_really_stopped(workspace, mode, monkeypatch, how):
    mode("docker")
    monkeypatch.setattr(isolation, "new_container_name", lambda: f"jarvis-run-test-{how}")
    argv, cancel = project(workspace, "import time\ndef test_x():\n    time.sleep(60)\n"), threading.Event()
    if how == "cancel":
        threading.Timer(4, cancel.set).start()
    out = run(argv, workspace, timeout=4 if how == "timeout" else 60, cancel=cancel)
    assert out["timed_out"] is (how == "timeout") and out["cancelled"] is (how == "cancel")
    time.sleep(1)
    left = subprocess.run(["docker", "ps", "-aq", "--filter", f"name=jarvis-run-test-{how}"], capture_output=True, text=True).stdout
    assert left.strip() == ""


@needs_docker
def test_cancel_before_the_container_has_started(workspace, mode, monkeypatch):
    mode("docker")
    monkeypatch.setattr(isolation, "new_container_name", lambda: "jarvis-run-test-early")
    cancel = threading.Event()
    cancel.set()
    assert run(project(workspace, "import time\ndef test_x():\n    time.sleep(60)\n"), workspace, cancel=cancel)["cancelled"]
    time.sleep(3)
    left = subprocess.run(["docker", "ps", "-aq", "--filter", "name=jarvis-run-test-early"], capture_output=True, text=True).stdout
    assert left.strip() == ""


@needs_docker
def test_missing_image_is_explained(workspace, mode, monkeypatch):
    mode("docker")
    monkeypatch.setattr(get_settings(), "sandbox_image", "jarvis-no-such-image")
    with pytest.raises(ToolError, match="docker build"):
        run(project(workspace, ""), workspace)


@pytest.fixture
def sidecar(workspace):
    """The sidecar server inside its own container, with the same limits compose applies."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    name = f"jarvis-sidecar-test-{port}"
    limits = [x for x in isolation.LIMITS if x not in ("--network", "none")]
    subprocess.run(["docker", "run", "-d", "--rm", "--name", name, *limits, "-p", f"127.0.0.1:{port}:9000", "--mount",
                    f"type=bind,source={workspace},target=/workspace,readonly", "jarvis-sandbox"], check=True, capture_output=True)
    for _ in range(50):
        try:
            import urllib.request
            urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1)
            break
        except OSError:
            time.sleep(0.2)
    yield f"http://127.0.0.1:{port}", name
    subprocess.run(["docker", "kill", name], capture_output=True)


@needs_docker
def test_sidecar_runs_times_out_cancels_and_refuses(workspace, mode, sidecar):
    url, name = sidecar
    mode("auto", url)
    ok = run(project(workspace, "def test_x():\n    assert True\n"), workspace)
    assert ok["exit_code"] == 0 and "1 passed" in ok["output"] and ok["sandbox"] == "sidecar"

    slow = project(workspace, "import time\ndef test_x():\n    time.sleep(60)\n")
    assert run(slow, workspace, timeout=3)["timed_out"] is True
    cancel = threading.Event()
    threading.Timer(2, cancel.set).start()
    started = time.monotonic()
    assert run(slow, workspace, cancel=cancel)["cancelled"] is True and time.monotonic() - started < 10
    time.sleep(1)
    assert "pytest" not in subprocess.run(["docker", "top", name], capture_output=True, text=True).stdout

    with pytest.raises(ToolError, match="403"):  # the sidecar has its own allowlist
        isolation.run_in_sidecar(["sh", "-c", "id"], 5, threading.Event(), 1000)


def test_unreachable_sidecar_fails_closed(workspace, mode):
    mode("sidecar", "http://127.0.0.1:9")
    with pytest.raises(ToolError, match="sandbox service failed"):
        run(project(workspace, "def test_x(): pass\n"), workspace)


@pytest.mark.skipif(sys.platform == "win32", reason="server.py targets the Linux container")
def test_sidecar_source_compiles():
    compile((SANDBOX_DIR / "server.py").read_text(), "server.py", "exec")
