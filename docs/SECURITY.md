# Security & privacy notes

Honest scope: this is a single-user/local-first application with real security controls, **not** a hardened multi-tenant
service and not security-certified.

## Controls implemented (and tested)
| Area | Control | Tests |
|---|---|---|
| Authn | scrypt password hashing; HMAC-signed expiring tokens; tampered/expired tokens rejected | `test_auth_and_access.py` |
| Browser session | `HttpOnly`, `SameSite=Lax` cookie (`Secure` with `JARVIS_COOKIE_SECURE=true`), never readable by scripts; writes also need a custom header that other sites cannot send (CSRF); data cache cleared on sign-out; framing refused | `test_hardening.py`, `api.test.ts`, e2e |
| Sandbox | approved `pytest`/`npm test` runs in a container: no network, no secrets, non-root, read-only project and system, 1 CPU, 256 MB, 128 processes, no capabilities; killed on timeout and cancel; without a sandbox the run is **refused** | `test_isolation.py` (hostile test code against real Docker), e2e |
| Authz | every resource row carries `user_id`; foreign IDs return 404; tasks, conversations, memories, documents, chunks, audit isolated | `test_auth_and_access.py`, `test_knowledge.py` |
| LLM is untrusted | plan validated (typed args + allowlist) before storage; approvals enforced by the engine; classifier label cannot change approval | `test_planner_and_registry.py`, `test_task_engine.py`, `test_ml.py` |
| Prompt injection | file/document/image text never becomes plan steps; RAG answers must cite valid sources else fall back; retrieved text is fenced and marked as data | `test_task_engine.py`, `test_knowledge.py` |
| Filesystem | all paths resolved and confined to `JARVIS_WORKSPACE_ROOT` (incl. symlinks); `.env*`, keys, `.ssh`, `.git`, DB files refused | `test_sandbox.py` |
| Commands | argv allowlist (`git status/diff/log`, `pytest`, `npm test`), no shell, flag denylist, safe-arg regex, scrubbed env (no inherited secrets), timeout, cancel kills the process, output capped | `test_sandbox.py`, `test_task_engine.py` |
| Approvals | commands that execute project code and memory writes pause until the user approves; reject never executes | `test_task_engine.py`, `test_knowledge.py`, e2e |
| Uploads | size caps, magic-byte checks (PDF/image), extension allowlist, UTF-8/binary checks, encrypted PDFs refused, filename sanitised | `test_knowledge.py` |
| Memory | refuses passwords/keys/tokens/SSN/card-shaped strings (also not echoed to the audit log); can be disabled; export and delete | `test_knowledge.py` |
| Secrets | provider keys only from environment; never stored/returned (`/settings/provider` shows `api_key_configured`) | `test_knowledge.py` |
| Abuse | per-user rate limit; strict per-IP and per-account sign-in limits, shared through Redis if configured; `/metrics` needs a token; CORS allowlist (no credentials); safe 500s; `nosniff`, `no-referrer` | `test_evals_and_infra.py`, `test_hardening.py` |
| Audit | logins, plans, approvals, tool executions, memory/document/vision/voice events | `test_task_engine.py` |
| Privacy | vision images are never stored (metadata-only audit); microphone is only opened while push-to-talk is held and released afterwards; no continuous listening, no wake word | `test_knowledge.py`, `VoiceControls.test.tsx` |

## Known gaps (please read)
- **The sandbox is a container, not a virtual machine.** It shares the host's kernel. `JARVIS_SANDBOX=host` switches it off and runs
  project code as your own user: only use it for projects you trust. In the sidecar, runs share one container one after another.
- Projects with dependencies must have them in the workspace or in the sandbox image, because the sandbox has no network.
- Tokens are stateless (no server-side revocation list); rotate `JARVIS_SECRET_KEY` to invalidate all sessions.
- Signing out clears the cookie, but a copied token stays valid until it expires (see above).
- Behind a proxy, set `JARVIS_CLIENT_IP_HEADER` to the header that proxy overwrites. If clients can also reach the backend directly, they
  can forge it; the per-account sign-in limit still applies.
- While Redis is unreachable, limits are counted per process.
- The sklearn artifact is a pickle (`joblib`): never load artifacts you did not train. The torch checkpoint loads with `weights_only=True`.
- Screen capture, browser automation and desktop control are **not implemented**, so there is nothing to misuse there.
- Dependency auditing (`npm audit`, `pip-audit`) is not wired into CI yet.
- Retention: conversations/documents/memories are user-deletable; tasks and audit rows are retained (no automatic expiry).
