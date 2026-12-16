"""Session cookie, CSRF, rate limits (in-process and Redis), /metrics access and tracing."""
import os

import pytest

from app.config import Settings, get_settings
from app.llm.providers import LLMError, OpenAICompatProvider, set_provider_override
from app.security import COOKIE
from app.services import metrics, telemetry
from app.services.ratelimit import RateLimiter, RedisRateLimiter, make_limiter
from tests.conftest import make_user, submit, wait_for

API = "/api/v1"
CREDS = {"email": "cookie@example.com", "password": "correct-horse-battery"}
CSRF = {"X-Jarvis-CSRF": "1"}


# --- session cookie -------------------------------------------------------------------------------------------------
def test_cookie_session_lifecycle(client):
    r = client.post(f"{API}/auth/register", json=CREDS)
    cookie = r.headers["set-cookie"].lower()
    assert cookie.startswith(COOKIE) and "httponly" in cookie and "samesite=lax" in cookie and "; secure" not in cookie
    assert client.get(f"{API}/auth/me").json()["email"] == CREDS["email"]  # no Authorization header needed
    assert client.post(f"{API}/auth/logout").status_code == 204
    assert client.get(f"{API}/auth/me").status_code == 401


def test_cookie_is_secure_when_served_over_https(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "cookie_secure", True)
    assert "; secure" in client.post(f"{API}/auth/register", json=CREDS).headers["set-cookie"].lower()


def test_cookie_writes_need_the_csrf_header_but_bearer_does_not(client):
    token = client.post(f"{API}/auth/register", json=CREDS).json()["access_token"]
    body = {"message": "what is the mean of 1, 2, 3"}
    assert client.post(f"{API}/chat", json=body).status_code == 403
    assert client.post(f"{API}/chat", json=body, headers=CSRF).status_code == 202
    client.cookies.clear()
    assert client.post(f"{API}/chat", json=body, headers={"Authorization": f"Bearer {token}"}).status_code == 202


def test_bad_authorization_header_does_not_fall_back_to_the_cookie(client):
    client.post(f"{API}/auth/register", json=CREDS)
    assert client.get(f"{API}/auth/me", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get(f"{API}/auth/me", headers={"Authorization": "Basic abc"}).status_code == 401


def test_cookie_works_for_the_event_stream(client):
    client.post(f"{API}/auth/register", json=CREDS)
    task = client.post(f"{API}/chat", json={"message": "what is the mean of 1, 2, 3"}, headers=CSRF).json()["task_id"]
    with client.stream("GET", f"{API}/tasks/{task}/events") as r:
        assert r.status_code == 200 and any("succeeded" in line for line in r.iter_lines())


# --- rate limits ----------------------------------------------------------------------------------------------------
def test_login_is_limited_per_account_across_addresses(client, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "login_rate_limit_per_minute", 3)
    monkeypatch.setattr(s, "client_ip_header", "x-real-ip")
    wrong = {**CREDS, "password": "wrong-password-1"}
    codes = [client.post(f"{API}/auth/login", json=wrong, headers={"x-real-ip": f"10.0.0.{i}"}).status_code for i in range(5)]
    assert codes == [401, 401, 401, 429, 429]
    other = {**wrong, "email": "someone-else@example.com"}
    assert client.post(f"{API}/auth/login", json=other, headers={"x-real-ip": "10.0.0.9"}).status_code == 401


def test_client_ip_header_is_ignored_unless_configured(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "auth_rate_limit_per_minute", 2)
    codes = [client.post(f"{API}/auth/login", json={**CREDS, "email": f"u{i}@example.com"},
                         headers={"x-real-ip": f"10.0.0.{i}"}).status_code for i in range(3)]
    assert codes == [401, 401, 429]  # a forged header must not buy extra attempts


def test_limiter_window_and_factory():
    r = RateLimiter()
    assert [r.allow("k", 2, 60) for _ in range(3)] == [True, True, False] and r.allow("other", 2, 60)
    assert isinstance(make_limiter(""), RateLimiter) and isinstance(make_limiter("redis://localhost:1"), RedisRateLimiter)


def test_redis_url_accepts_the_plain_and_the_prefixed_name(monkeypatch):
    monkeypatch.setenv("REDIS_URL", "redis://plain")
    assert Settings().redis_url == "redis://plain"
    monkeypatch.delenv("REDIS_URL")
    monkeypatch.setenv("JARVIS_REDIS_URL", "redis://prefixed")
    assert Settings().redis_url == "redis://prefixed"


def test_redis_outage_keeps_limits_on():
    class Down:
        calls = 0

        def eval(self, *a):
            self.calls += 1
            raise ConnectionError

    r = RedisRateLimiter(Down())
    assert [r.allow("k", 2) for _ in range(4)] == [True, True, False, False]
    assert r.client.calls == 1  # not retried on every request


@pytest.mark.skipif(not os.environ.get("JARVIS_TEST_REDIS_URL"), reason="set JARVIS_TEST_REDIS_URL")
def test_real_redis_shares_limits_between_replicas():
    import time
    import uuid

    url, key = os.environ["JARVIS_TEST_REDIS_URL"], uuid.uuid4().hex
    a, b = make_limiter(url), make_limiter(url)
    assert [a.allow(key, 3, 1), b.allow(key, 3, 1), a.allow(key, 3, 1), b.allow(key, 3, 1)] == [True, True, True, False]
    assert a.retry_at == b.retry_at == 0  # really answered by Redis, not by the fallback
    time.sleep(1.1)
    assert b.allow(key, 3, 1)


# --- metrics --------------------------------------------------------------------------------------------------------
def test_metrics_access(client, monkeypatch):
    s = get_settings()
    assert client.get("/metrics").status_code == 200  # local development
    monkeypatch.setattr(s, "secret_key", "x" * 40)
    assert client.get("/metrics").status_code == 401  # a real deployment without a token stays closed
    monkeypatch.setattr(s, "metrics_token", "scrape-me")
    assert client.get("/metrics", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert client.get("/metrics", headers={"Authorization": "Bearer scrape-me"}).status_code == 200


def test_histogram_and_label_escaping():
    h = metrics.Histogram("h", "help", ("route",), (0.1, 1))
    for v in (0.05, 0.1, 0.5, 3):
        h.observe(v, 'a"b\\c\nd')
    text = "\n".join(h.lines())
    label = 'route="a\\"b\\\\c\\nd"'
    assert f'h_bucket{{{label},le="0.1"}} 2' in text and f'h_bucket{{{label},le="1"}} 3' in text
    assert f'h_bucket{{{label},le="+Inf"}} 4' in text and f"h_count{{{label}}} 4" in text


def test_healthz(client):
    assert client.get("/healthz").json() == client.get("/health").json()


# --- tracing --------------------------------------------------------------------------------------------------------
@pytest.fixture
def spans(monkeypatch):
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    exporter, provider = InMemorySpanExporter(), TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(telemetry, "tracer", provider.get_tracer("test"))
    return exporter


def fake_llm(monkeypatch, content="Forty-two."):
    import httpx

    sse = ('data: {"choices":[{"delta":{"content":"%s"}}]}\n\n' % content
           + 'data: {"choices":[],"usage":{"prompt_tokens":100,"completion_tokens":20}}\n\ndata: [DONE]\n\n')

    def handler(request):
        import json
        if json.loads(request.content).get("stream"):
            return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"steps":[]}'}}],
                                         "usage": {"prompt_tokens": 100, "completion_tokens": 20}})

    real = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(httpx, "post", lambda url, **kw: real(transport=httpx.MockTransport(handler)).post(url, **kw))
    monkeypatch.setattr(httpx, "stream", lambda m, url, **kw: real(transport=httpx.MockTransport(handler)).stream(m, url, **kw))
    return OpenAICompatProvider("http://llm.test/v1", "SECRET-KEY", "test-model", 5, name="stub")


def test_one_trace_per_request_with_tokens_and_cost(client, auth, spans, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "price_prompt_per_mtok", 1.0)
    monkeypatch.setattr(s, "price_completion_per_mtok", 2.0)
    set_provider_override(fake_llm(monkeypatch))
    try:
        t = wait_for(client, auth, submit(client, auth, "PRIVATE-QUESTION about life"), ("succeeded", "failed"))
    finally:
        set_provider_override(None)
    assert t["status"] == "succeeded", t
    from app.services.engine import engine
    engine.wait_idle(5)

    done = {x.name: x for x in spans.get_finished_spans()}
    request, task, chat = done["POST /api/v1/chat"], done["task.run"], done["chat test-model"]
    assert {x.context.trace_id for x in (request, task, done["task.plan"], chat)} == {request.context.trace_id}
    assert chat.attributes["gen_ai.usage.input_tokens"] == 100 and chat.attributes["gen_ai.usage.output_tokens"] == 20
    assert chat.attributes["jarvis.estimated_cost_usd"] == pytest.approx(140 / 1e6)
    calls = task.attributes["jarvis.llm.calls"]
    assert calls >= 2 and task.attributes["jarvis.estimated_cost_usd"] == pytest.approx(calls * 140 / 1e6)

    everything = " ".join(str(dict(x.attributes)) + x.name for x in spans.get_finished_spans())
    assert "PRIVATE-QUESTION" not in everything and "SECRET-KEY" not in everything

    usage = client.get(f"{API}/tasks/{t['id']}", headers=auth).json()["verification"]["usage"]
    assert usage["calls"] == calls and usage["prompt_tokens"] == 100 * calls and usage["seconds"] >= 0
    text = client.get("/metrics").text
    assert 'jarvis_llm_tokens_total{provider="stub",model="test-model",type="prompt"}' in text
    assert 'jarvis_llm_request_seconds_count{provider="stub",model="test-model"}' in text


def test_failed_model_calls_are_counted(client, auth, spans):
    before = dict(metrics.LLM_REQUESTS.values)
    p = OpenAICompatProvider("http://127.0.0.1:9/v1", "", "gone", 5, name="stub2")
    with pytest.raises(LLMError):
        p.complete("s", "u")
    new = {k: v for k, v in metrics.LLM_REQUESTS.values.items() if v != before.get(k)}
    assert [(k[0], k[3]) for k in new] == [("stub2", "error")]
    assert spans.get_finished_spans()[-1].status.description == "LLMError"


def test_tracing_is_off_by_default(monkeypatch):
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    assert telemetry.setup() is False


def test_two_users_do_not_share_a_cookie(client):
    make_user(client, "one@example.com")
    assert client.get(f"{API}/auth/me").status_code == 401


def test_made_up_tokens_do_not_buy_a_fresh_allowance(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "rate_limit_per_minute", 3)
    codes = [client.get(f"{API}/tools", headers={"Authorization": f"Bearer fake-{i}"}).status_code for i in range(5)]
    assert codes == [401, 401, 401, 429, 429]


def test_real_otlp_export_has_one_span_per_request_and_no_user_data(tmp_path):
    """In a subprocess, because OpenTelemetry's provider is global to the process."""
    import subprocess
    import sys

    script = """
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
bodies = []
class H(BaseHTTPRequestHandler):
    def do_POST(self):
        bodies.append(self.rfile.read(int(self.headers["Content-Length"]))); self.send_response(200); self.end_headers()
    def log_message(self, *a): pass
srv = HTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
import os
os.environ["OTEL_EXPORTER_OTLP_ENDPOINT"] = f"http://127.0.0.1:{srv.server_port}"
from fastapi.testclient import TestClient
from app.main import create_app
with TestClient(create_app()) as c:
    r = c.post("/api/v1/auth/register", json={"email": "trace@example.com", "password": "correct-horse-battery"})
    assert r.status_code == 201
    c.get("/api/v1/workspace/list?path=PRIVATE-FOLDER"); c.get("/api/v1/tasks/PRIVATE-ID"); c.get("/healthz")
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest as R
names = []
for b in bodies:
    m = R(); m.ParseFromString(b); names += [s.name for x in m.resource_spans for y in x.scope_spans for s in y.spans]
    assert b"PRIVATE" not in b and b"trace@example.com" not in b
print(sorted(names))
"""
    env = {**os.environ, "JARVIS_DATABASE_URL": f"sqlite:///{(tmp_path / 't.db').as_posix()}", "JARVIS_WORKSPACE_ROOT": str(tmp_path)}
    r = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, env=env, timeout=120)
    assert r.returncode == 0, r.stderr[-2000:]
    assert r.stdout.strip() == str(["GET /api/v1/tasks/{task_id}", "GET /api/v1/workspace/list", "POST /api/v1/auth/register"])


def test_grafana_dashboard_only_uses_metrics_that_exist():
    import json
    import re
    from pathlib import Path

    f = Path(__file__).resolve().parents[2] / "ops" / "grafana-dashboard.json"
    exprs = [t["expr"] for p in json.loads(f.read_text(encoding="utf-8"))["panels"] for t in p["targets"]]
    known = {m.name for m in metrics._ALL} | {"jarvis_tasks"}
    used = {re.sub(r"_(bucket|sum|count)$", "", n) for e in exprs for n in re.findall(r"jarvis_\w+", e)}
    assert exprs and used <= known, used - known
