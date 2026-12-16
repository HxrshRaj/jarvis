"use client";
import { useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import { api, openTaskStream, Task, TERMINAL } from "./api";

/** Text the model is still writing. `draft` means its citations have not been verified yet and it may be withdrawn. */
export type Live = { connected: boolean; kind: "answer" | "draft"; text: string };
const IDLE: Live = { connected: false, kind: "answer", text: "" };

/** Incremental parser for text/event-stream. Feed it chunks; it calls back once per complete event. */
export function sseParser(onEvent: (event: string, data: string) => void) {
  let buffer = "";
  return (chunk: string) => {
    buffer += chunk.replace(/\r\n/g, "\n");
    let end: number;
    while ((end = buffer.indexOf("\n\n")) >= 0) {
      const lines = buffer.slice(0, end).split("\n");
      buffer = buffer.slice(end + 2);
      const data = lines.filter((l) => l.startsWith("data:")).map((l) => l.slice(5).trimStart()).join("\n");
      const event = lines.find((l) => l.startsWith("event:"))?.slice(6).trim() ?? "message";
      if (data) onEvent(event, data);
    }
  };
}

async function follow(id: string, qc: QueryClient, signal: AbortSignal): Promise<void> {
  const setLive = (f: (l: Live) => Live) => qc.setQueryData<Live>(["live", id], (l) => f(l ?? IDLE));
  try {
    const res = await openTaskStream(id, signal);
    if (!res.ok || !res.body) return;
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    setLive(() => ({ ...IDLE, connected: true }));
    const parse = sseParser((event, data) => {
      const d = JSON.parse(data);
      if (event === "start") setLive((l) => ({ ...l, kind: d.kind, text: "" }));
      else if (event === "token") setLive((l) => ({ ...l, text: l.text + d.delta }));
      else if (event === "message") qc.setQueryData(["task", id], Task.parse(d));
    });
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      parse(decoder.decode(value, { stream: true }));
    }
  } catch { /* dropped connection: polling takes over until the next reconnect */ } finally {
    if (!signal.aborted) setLive(() => IDLE);
  }
}

// One connection per task, shared by every component that shows it.
const open = new Map<string, { users: number; stop: AbortController }>();

function subscribe(id: string, qc: QueryClient): () => void {
  let entry = open.get(id);
  if (!entry) {
    entry = { users: 0, stop: new AbortController() };
    open.set(id, entry);
    const { signal } = entry.stop;
    void (async () => {
      while (!signal.aborted) {
        await follow(id, qc, signal);
        const t = qc.getQueryData<{ status: string }>(["task", id]);
        if (t && TERMINAL.includes(t.status)) return;
        await new Promise((r) => setTimeout(r, 2000));
      }
    })();
  }
  const mine = entry;
  mine.users += 1;
  return () => {
    mine.users -= 1;
    if (mine.users > 0) return;
    mine.stop.abort();
    if (open.get(id) === mine) open.delete(id);
    qc.setQueryData<Live>(["live", id], IDLE);
  };
}

/** Task state pushed by the server. Polls every 2 s only while the stream is unavailable. */
export function useTask(id: string | null) {
  const qc = useQueryClient();
  const live = useQuery<Live>({ queryKey: ["live", id], enabled: false, initialData: IDLE, queryFn: () => IDLE }).data;
  const query = useQuery({
    queryKey: ["task", id], enabled: !!id, queryFn: () => api.task(id!),
    refetchInterval: (q) => (live.connected || (q.state.data && TERMINAL.includes(q.state.data.status)) ? false : 2000),
  });
  const active = !!query.data && !TERMINAL.includes(query.data.status);
  useEffect(() => (id && active ? subscribe(id, qc) : undefined), [id, active, qc]);
  return { ...query, live };
}
