"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { api, ApiError, SIGNED_OUT } from "@/lib/api";
import { AuthPanel } from "./AuthPanel";

export const NAV = [
  { href: "/", label: "Command Center" },
  { href: "/history", label: "Conversations" },
  { href: "/tasks", label: "Tasks" },
  { href: "/knowledge", label: "Knowledge Base" },
  { href: "/documents", label: "Documents" },
  { href: "/code", label: "Code Assistant" },
  { href: "/memory", label: "Memory" },
  { href: "/tools", label: "Tools & Permissions" },
  { href: "/settings", label: "Models & Providers" },
  { href: "/evals", label: "Evaluation" },
  { href: "/audit", label: "Security & Audit" },
];

function useTheme() {
  const [theme, setTheme] = useState<"dark" | "light">("dark");
  useEffect(() => {
    try { const t = localStorage.getItem("jarvis.theme"); if (t === "light" || t === "dark") setTheme(t); } catch { /* storage unavailable */ }
  }, []);
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try { localStorage.setItem("jarvis.theme", theme); } catch { /* storage unavailable */ }
  }, [theme]);
  return [theme, () => setTheme((t) => (t === "dark" ? "light" : "dark"))] as const;
}

export function Shell({ children }: { children: React.ReactNode }) {
  const path = usePathname();
  const [authed, setAuthed] = useState<boolean | null>(null);
  const [theme, toggle] = useTheme();
  const [problem, setProblem] = useState<string | null>(null);
  const qc = useQueryClient();
  useEffect(() => {
    try { localStorage.removeItem("jarvis.token"); } catch { /* storage unavailable */ }  // left by versions before the cookie
    const signedOut = () => { qc.clear(); setAuthed(false); };  // never show one account's data to the next
    window.addEventListener(SIGNED_OUT, signedOut);
    api.me().then(() => setAuthed(true), (e) => {
      if (!(e instanceof ApiError && e.status === 401)) setProblem(e instanceof Error ? e.message : "Something went wrong");
      setAuthed(false);
    });
    return () => window.removeEventListener(SIGNED_OUT, signedOut);
  }, [qc]);
  async function signOut() {
    try { await api.logout(); } catch { setProblem("Sign-out did not reach the server. You may still be signed in."); return; }
    setProblem(null); qc.clear(); setAuthed(false);
  }

  if (authed === null) return null;
  if (!authed) return <><AuthPanel onDone={() => { setProblem(null); setAuthed(true); }} />{problem && <p role="alert" className="mt-4 text-center text-sm" style={{ color: "var(--danger)" }}>{problem}</p>}</>;
  return (
    <div className="mx-auto max-w-7xl px-4 py-4 md:px-6">
      <header className="mb-4 flex flex-wrap items-center gap-3">
        <span className="text-lg font-semibold tracking-[0.3em]" style={{ color: "var(--cyan)" }}>JARVIS</span>
        <div className="ml-auto flex gap-2">
          <button className="btn" onClick={toggle} aria-label={`Switch to ${theme === "dark" ? "light" : "dark"} theme`}>{theme === "dark" ? "☀ Light" : "🌙 Dark"}</button>
          <button className="btn" onClick={signOut}>Sign out</button>
        </div>
        <nav aria-label="Main" className="flex w-full flex-wrap gap-1">
          {NAV.map((l) => (
            <Link key={l.href} href={l.href} aria-current={path === l.href ? "page" : undefined}
              className="btn" style={path === l.href ? { background: "rgba(34,211,238,.15)" } : undefined}>{l.label}</Link>
          ))}
        </nav>
      </header>
      {problem && <p role="alert" className="mb-3 text-sm" style={{ color: "var(--danger)" }}>{problem}</p>}
      {children}
    </div>
  );
}
