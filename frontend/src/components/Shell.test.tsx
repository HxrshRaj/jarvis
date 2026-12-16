import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "@/lib/api";
import { Shell } from "./Shell";

const m = vi.hoisted(() => ({ me: vi.fn(), auth: vi.fn(), authOptions: vi.fn(), logout: vi.fn() }));
vi.mock("@/lib/api", async (orig) => ({ ...(await orig<typeof import("@/lib/api")>()), api: m }));
vi.mock("next/navigation", () => ({ usePathname: () => "/" }));

const show = () => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><Shell><p>the app</p></Shell></QueryClientProvider>);
const unauthenticated = new ApiError(401, "Not authenticated");
const DEMO = { email: "demo@example.com", password: "try-jarvis-demo" };

beforeEach(() => { Object.values(m).forEach((f) => f.mockReset()); m.authOptions.mockResolvedValue({ registration: true, demo: null }); });
afterEach(() => vi.useRealTimers());

describe("Shell", () => {
  it("waits for a sleeping server and then continues by itself", async () => {
    vi.useFakeTimers();
    m.me.mockRejectedValueOnce(new ApiError(0, "down")).mockRejectedValueOnce(new ApiError(502, "bad gateway")).mockResolvedValue({ email: "a@b.c" });
    show();
    await act(() => vi.advanceTimersByTimeAsync(2600));
    expect(screen.getByRole("status")).toHaveTextContent("Waking up the server");
    await act(() => vi.advanceTimersByTimeAsync(6000));
    expect(screen.getByText("the app")).toBeInTheDocument();
    expect(m.me).toHaveBeenCalledTimes(3);
  });

  it("gives up with an explanation when the server stays away", async () => {
    vi.useFakeTimers();
    m.me.mockRejectedValue(new ApiError(0, "Cannot reach the JARVIS backend."));
    show();
    await act(() => vi.advanceTimersByTimeAsync(6 * 60_000));
    expect(screen.getByRole("alert")).toHaveTextContent("Cannot reach");
  });

  it("enters the demo with one click, and hides sign-up when the server has it switched off", async () => {
    m.me.mockRejectedValue(unauthenticated);
    m.authOptions.mockResolvedValue({ registration: false, demo: DEMO });
    m.auth.mockResolvedValue({ access_token: "ignored" });
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Try the demo" }));
    expect(await screen.findByText("the app")).toBeInTheDocument();
    expect(m.auth).toHaveBeenCalledWith("login", DEMO.email, DEMO.password);
  });

  it("offers sign-up but no demo on a normal installation", async () => {
    m.me.mockRejectedValue(unauthenticated);
    show();
    expect(await screen.findByRole("button", { name: /Need an account/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Try the demo" })).toBeNull();
  });

  it("signs out on the server, and says so when that fails", async () => {
    m.me.mockResolvedValue({ email: "a@b.c" });
    m.logout.mockRejectedValueOnce(new ApiError(500, "x")).mockResolvedValue(undefined);
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Sign out" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("may still be signed in");
    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
    expect(await screen.findByRole("form", { name: "Sign in" })).toBeInTheDocument();
  });
});
