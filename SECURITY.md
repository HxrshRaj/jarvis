# Security policy

JARVIS is a personal project, maintained on a best-effort basis. Only the latest commit on `main` is supported.

## Reporting a vulnerability
Please do **not** open a public issue. Use GitHub's private reporting: **Security → Report a vulnerability** on this repository. If
that button is missing, open an issue that only asks for a private contact channel and contains no details.

Useful to include: what an attacker can do, steps to reproduce, the commit, and your configuration without secrets. Please test only
on your own installation, not on the public demo or on other people's data.

## What is in scope
Reaching another user's data, running a command without approval or outside the sandbox, escaping the workspace folder, getting past
authentication or CSRF protection, and leaking secrets. Controls, the tests that cover them, and known gaps are listed in
[docs/SECURITY.md](docs/SECURITY.md).
