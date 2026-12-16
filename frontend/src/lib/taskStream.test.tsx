import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { sseParser, useTask } from "./taskStream";

const base = { id: "t1", conversation_id: "c1", request: "tell me a joke", route: "general_question", success_criteria: [], summary: null as string | null,
  verification: null, error: null, created_at: "2026-01-01T00:00:00Z", steps: [], status: "running" };

const { task } = vi.hoisted(() => ({ task: vi.fn() }));
vi.mock("@/lib/api", async (orig) => ({ ...(await orig<typeof import("@/lib/api")>()), api: { task } }));
vi.mock("./api", async (orig) => ({ ...(await orig<typeof import("./api")>()), api: { task } }));

function controlledStream() {
  let ctl!: ReadableStreamDefaultController<Uint8Array>;
  const body = new ReadableStream<Uint8Array>({ start: (c) => { ctl = c; } });
  return { body, send: (s: string) => act(async () => { ctl.enqueue(new TextEncoder().encode(s)); await Promise.resolve(); }), close: () => act(async () => ctl.close()) };
}

function View() {
  const { data, live } = useTask("t1");
  return <><p data-testid="status">{data?.status}</p><p data-testid="live">{live.kind}:{live.text}</p></>;
}
const show = () => render(<QueryClientProvider client={new QueryClient()}><View /><View /></QueryClientProvider>);

describe("sseParser", () => {
  it("handles events split across chunks, comments and CRLF", () => {
    const got: [string, string][] = [];
    const feed = sseParser((e, d) => got.push([e, d]));
    feed(": keep-alive\n\nevent: tok"); feed('en\r\ndata: {"delta":"a"}\r\n\r\nda'); feed("ta: {}\n\n");
    expect(got).toEqual([["token", '{"delta":"a"}'], ["message", "{}"]]);
  });
});

describe("useTask", () => {
  beforeEach(() => { task.mockReset(); task.mockResolvedValue(base); });
  afterEach(() => vi.unstubAllGlobals());

  it("streams tokens, withdraws a rejected draft and finishes without polling, on one shared connection", async () => {
    const s = controlledStream();
    const fetchMock = vi.fn().mockResolvedValue(new Response(s.body, { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    show();
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    await s.send('event: start\ndata: {"kind":"draft"}\n\nevent: token\ndata: {"delta":"In "}\n\nevent: token\ndata: {"delta":"May"}\n\n');
    await waitFor(() => expect(screen.getAllByTestId("live")[0]).toHaveTextContent("draft:In May"));
    await s.send('event: start\ndata: {"kind":"draft"}\n\nevent: token\ndata: {"delta":"March 14 [1]"}\n\n');
    await waitFor(() => expect(screen.getAllByTestId("live")[1]).toHaveTextContent("draft:March 14 [1]"));
    await s.send(`data: ${JSON.stringify({ ...base, status: "succeeded", summary: "March 14 [1]" })}\n\n`);
    await s.close();
    await waitFor(() => expect(screen.getAllByTestId("status")[0]).toHaveTextContent("succeeded"));
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(task).toHaveBeenCalledTimes(1); // the initial load only
  });

  it("falls back to polling when the stream is unavailable", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("offline")));
    show();
    await screen.findAllByText("running");
    task.mockResolvedValue({ ...base, status: "succeeded" });
    await waitFor(() => expect(screen.getAllByTestId("status")[0]).toHaveTextContent("succeeded"), { timeout: 4000 });
  });
});
