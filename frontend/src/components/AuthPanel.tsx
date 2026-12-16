"use client";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "@/lib/api";

export function AuthPanel({ onDone }: { onDone: () => void }) {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const { data: options } = useQuery({ queryKey: ["auth-options"], queryFn: api.authOptions });
  const demo = options?.demo;

  async function enter(how: "login" | "register", email: string, password: string) {
    setBusy(true); setError(null);
    try {
      await api.auth(how, email, password);  // the session arrives as an httpOnly cookie
      onDone();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong");
    } finally { setBusy(false); }
  }

  return (
    <main className="mx-auto mt-24 max-w-sm px-4">
      {demo && (
        <section className="panel mb-4 space-y-3 p-6" aria-label="Demo">
          <button className="btn btn-primary w-full" disabled={busy} onClick={() => enter("login", demo.email, demo.password)}>{busy ? "Working…" : "Try the demo"}</button>
          <p className="muted text-sm">No sign-up. You get your own private copy of the sample data, deleted after 24 hours. Please do not enter personal data.</p>
        </section>
      )}
      <form onSubmit={(e) => { e.preventDefault(); void enter(mode, email, password); }} className="panel space-y-4 p-6" aria-label="Sign in">
        <h1 className="text-2xl font-semibold tracking-[0.3em]" style={{ color: "var(--cyan)" }}>JARVIS</h1>
        <p className="muted text-sm">{mode === "login" ? "Sign in to your local workspace." : "Create a local account (password ≥ 10 characters)."}</p>
        <label className="block text-sm">Email
          <input className="input mt-1" type="email" required value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" />
        </label>
        <label className="block text-sm">Password
          <input className="input mt-1" type="password" required minLength={10} value={password} onChange={(e) => setPassword(e.target.value)} autoComplete={mode === "login" ? "current-password" : "new-password"} />
        </label>
        {error && <p role="alert" className="text-sm" style={{ color: "var(--danger)" }}>{error}</p>}
        <button className="btn btn-primary w-full" disabled={busy}>{busy ? "Working…" : mode === "login" ? "Sign in" : "Create account"}</button>
        {options?.registration !== false && <button type="button" className="muted w-full text-sm underline" onClick={() => setMode(mode === "login" ? "register" : "login")}>
          {mode === "login" ? "Need an account? Register" : "Have an account? Sign in"}
        </button>}
      </form>
    </main>
  );
}
