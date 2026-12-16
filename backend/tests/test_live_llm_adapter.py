"""The OpenAI-compatible adapter over real HTTP against a local stub, native tool planning, and SSE token streaming."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from app.config import get_settings, resolve_llm
from app.llm import providers
from app.llm.providers import LLMError, OpenAICompatProvider, ToolCall, set_provider_override
from app.services import stream
from app.services.planner import make_plan
from app.tools.registry import get_registry
from tests.conftest import DONE, submit, wait_for


@pytest.fixture
def stub():
    """Local HTTP server; queue (status, headers, body) replies. Requests are recorded."""
    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            srv.requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            status, headers, body = srv.replies.pop(0)
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(status)
            for k, v in headers.items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    srv.requests, srv.replies = [], []
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    srv.provider = OpenAICompatProvider(f"http://127.0.0.1:{srv.server_port}/v1", "secret-key", "m", 5)
    yield srv
    srv.shutdown()
    srv.server_close()


def tool_reply(*calls):
    return {"choices": [{"message": {"content": None, "tool_calls": [
        {"id": "x", "type": "function", "function": {"name": n, "arguments": a}} for n, a in calls]}}]}


def test_presets_apply_only_where_nothing_is_configured():
    s = get_settings().model_copy(update={"llm_provider": "groq", "llm_base_url": "", "llm_model": ""})
    assert resolve_llm(s) == ("https://api.groq.com/openai/v1", "openai/gpt-oss-20b", s.llm_timeout_seconds)
    s = s.model_copy(update={"llm_provider": "ollama", "llm_model": "qwen3"})
    assert resolve_llm(s) == ("http://localhost:11434/v1", "qwen3", 300.0)


def test_tool_calls_are_parsed(stub):
    stub.replies = [(200, {}, tool_reply(("read_file", '{"path": "a.txt"}'), ("task_history", "")))]
    assert stub.provider.call_tools("s", "u", []) == [ToolCall("read_file", {"path": "a.txt"}), ToolCall("task_history", {})]


@pytest.mark.parametrize("args", ["{not json", "[1, 2]"])
def test_malformed_tool_arguments_are_an_error(stub, args):
    stub.replies = [(200, {}, tool_reply(("read_file", args)))]
    with pytest.raises(LLMError, match="malformed"):
        stub.provider.call_tools("s", "u", [])


def test_streaming_yields_tokens_and_records_usage(stub, monkeypatch):
    rows = []
    monkeypatch.setattr(providers, "usage_sink", rows.append)
    events = [{"choices": [{"delta": {"role": "assistant"}}]}, {"choices": [{"delta": {"content": "Hel"}}]},
              {"choices": [{"delta": {"content": "lo"}}]}, {"choices": [], "usage": {"prompt_tokens": 7, "completion_tokens": 2}}]
    body = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
    stub.replies = [(200, {"Content-Type": "text/event-stream"}, body.encode())]
    assert list(stub.provider.stream("s", "u")) == ["Hel", "lo"]
    assert rows[0]["prompt_tokens"] == 7 and rows[0]["completion_tokens"] == 2


def test_rate_limit_is_retried_once_then_reported(stub):
    ok = {"choices": [{"message": {"content": "hi"}}]}
    stub.replies = [(429, {"Retry-After": "0"}, {}), (200, {}, ok)]
    assert stub.provider.complete("s", "u") == "hi" and len(stub.requests) == 2
    stub.replies = [(429, {"Retry-After": "0"}, {}), (429, {"Retry-After": "0"}, {})]
    with pytest.raises(LLMError, match="rate limit"):
        stub.provider.complete("s", "u")


def test_errors_never_contain_the_key_or_response_body(stub):
    stub.replies = [(401, {}, {"error": "bad key secret-key"}), (500, {}, {"error": "secret-key"})]
    with pytest.raises(LLMError) as a:
        stub.provider.complete("s", "u")
    with pytest.raises(LLMError) as b:
        list(stub.provider.stream("s", "u"))
    assert "HTTP 401" in str(a.value) and "HTTP 500" in str(b.value) and "secret-key" not in str(a.value) + str(b.value)


class ToolFake:
    name, is_real, supports_vision, supports_speech = "fake-tools", True, False, False

    def __init__(self, calls=(), chunks=(), plan="not json"):
        self.calls, self.chunks, self.plan, self.tools = calls, chunks, plan, None

    def call_tools(self, system, user, tools):
        self.tools = tools
        if isinstance(self.calls, Exception):
            raise self.calls
        return list(self.calls)

    def complete(self, system, user, *, json_mode=False):
        return self.plan if json_mode else "".join(self.chunks)

    def stream(self, system, user):
        yield from self.chunks


def test_native_tool_plan_is_used_and_validated():
    fake = ToolFake([ToolCall("read_file", {"path": "README.md"})])
    r = make_plan("open the readme", get_registry(), fake)
    assert r.source == "llm_tools" and r.plan.steps[0].args == {"path": "README.md"}
    assert {t["function"]["name"] for t in fake.tools} == {t.name for t in get_registry().all()}


@pytest.mark.parametrize("calls", [
    [ToolCall("shell", {"cmd": "rm -rf /"})], [ToolCall("read_file", {})],
    [ToolCall("run_command", {"argv": ["bash", "-c", "id"]})], LLMError("down")])
def test_bad_tool_calls_fall_back_to_json_then_rules(calls):
    good = '{"steps":[{"tool":"task_history","args":{}}]}'
    assert make_plan("list the files", get_registry(), ToolFake(calls, plan=good)).source == "llm"
    r = make_plan("list the files in the project", get_registry(), ToolFake(calls))
    assert r.source == "rules" and [s.tool for s in r.plan.steps] == ["list_directory"] and len(r.notes) == 3


def test_native_tool_call_cannot_skip_approval(client, auth):
    set_provider_override(ToolFake([ToolCall("run_command", {"argv": ["python", "-m", "pytest"]})]))
    try:
        t = wait_for(client, auth, submit(client, auth, "check it"), {"awaiting_approval"} | DONE)
    finally:
        set_provider_override(None)
    assert t["status"] == "awaiting_approval" and t["steps"][0]["output"] is None


def sse(client, auth, tid):
    out = []
    with client.stream("GET", f"/api/v1/tasks/{tid}/events", headers=auth) as r:
        assert "no-transform" in r.headers["cache-control"]
        for block in "".join(r.iter_text()).split("\n\n"):
            fields = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line and not line.startswith(":"))
            if "data" in fields:
                out.append((fields.get("event", "message"), json.loads(fields["data"])))
    return out


class Slow(ToolFake):
    """Streams its chunks only after the test has connected to the SSE endpoint."""
    def __init__(self, chunks):
        super().__init__((), chunks)
        self.go = threading.Event()

    def stream(self, system, user):
        for c in self.chunks:
            yield c
            self.go.wait(0.15)


def test_direct_answer_streams_tokens_over_sse(client, auth):
    set_provider_override(Slow(["Why ", "did ", "the ", "chicken..."]))
    try:
        events = sse(client, auth, submit(client, auth, "tell me a joke"))
    finally:
        set_provider_override(None)
    tokens = [d["delta"] for e, d in events if e == "token"]
    assert len(tokens) >= 2 and "".join(tokens).startswith("Why did")  # arrived in pieces, before completion
    assert events[-1][0] == "message" and events[-1][1]["summary"] == "Why did the chicken..."


def test_rejected_rag_draft_is_withdrawn(client, auth):
    client.post("/api/v1/documents", files={"file": ("f.md", b"Project Falcon launches on March 14.")}, headers=auth)
    fake = Slow(["Launch ", "is ", "in ", "May."])  # no citation: rejected twice
    fake.calls = [ToolCall("search_documents", {"query": "falcon launch"})]
    set_provider_override(fake)
    try:
        events = sse(client, auth, submit(client, auth, "when does falcon launch"))
    finally:
        set_provider_override(None)
    starts = [d["kind"] for e, d in events if e == "start"]
    assert starts == ["draft", "draft"] and "May" not in events[-1][1]["summary"]


def test_cancel_stops_generation(client, auth):
    set_provider_override(Slow(["word "] * 200))
    try:
        tid = submit(client, auth, "tell me a very long story")
        for _ in range(100):
            if (live := stream.get(tid)) and live.text:
                break
            threading.Event().wait(0.05)
        client.post(f"/api/v1/tasks/{tid}/cancel", headers=auth)
        from app.services.engine import engine
        assert engine.wait_idle(5)
    finally:
        set_provider_override(None)
    t = client.get(f"/api/v1/tasks/{tid}", headers=auth).json()
    assert t["status"] == "cancelled" and t["summary"] is None and stream.get(tid) is None


def test_citation_rules_learned_from_live_models():
    from app.agents.rag_graph import _normalise, verify_citations

    assert verify_citations("[1]", 1)[0] is False  # llama3.2 answered with a bare citation
    assert verify_citations("16 weeks [1]", 1)[0] is True
    assert _normalise("It launches March 14\u30101\u3011.") == "It launches March 14[1]."  # gpt-oss bracket style
    assert _normalise(" NOT_IN_SOURCES. ") == "NOT_IN_SOURCES"


def test_list_arguments_sent_as_text_are_parsed_then_validated():
    ok = make_plan("mean", get_registry(), ToolFake([ToolCall("calculate_statistics", {"values": "[3, 5, 10]"})]))
    assert ok.source == "llm_tools" and ok.plan.steps[0].args == {"values": [3, 5, 10]}
    bad = make_plan("mean", get_registry(), ToolFake([ToolCall("calculate_statistics", {"values": "[a, b]"})]))
    assert bad.source == "rules"


@pytest.mark.parametrize("question, direct", [("why is the sky blue", True), ("what do you remember about the sky?", False)])
def test_pointless_memory_search_still_gets_an_answer(client, auth, question, direct):
    set_provider_override(ToolFake([ToolCall("search_memory", {"query": "sky"})], ["Rayleigh scattering."]))
    try:
        t = wait_for(client, auth, submit(client, auth, question), DONE)
    finally:
        set_provider_override(None)
    assert t["status"] == "succeeded" and ("Rayleigh" in t["summary"]) is direct
    if direct:
        assert "nothing was verified" in t["verification"]["note"]


def test_search_commands_are_rephrased_as_questions():
    from app.services.engine import _as_question

    assert _as_question("search my documents for the falcon launch date") == "What do the sources say about the falcon launch date?"
    assert _as_question("when does falcon launch?") == "when does falcon launch?"
