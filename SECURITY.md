# Security Policy

## Supported Versions

| Version | Supported |
|---|---|
| `main` / v1 prototype (`feat/hahlou-v1`) | Yes |
| Legacy `VaniGuard` snapshots | No |

## Reporting a Vulnerability

Please **do not** open a public issue for security vulnerabilities. Report them privately through GitHub Security Advisories:

- **Report:** https://github.com/Likhith-Ram/hahlou/security/advisories/new

Include:
1. Affected file(s), endpoint(s), or component (`api/`, `src/`, `mobile/`, `frontend/`).
2. Minimal steps to reproduce.
3. Expected vs. actual security impact.

Please note that Hahlou v1 is an MVP prototype: OTP SMS dispatch is mocked, mobile accounts are stored locally (`AsyncStorage`), and default dev API keys (`dev-key-change-me`) must be replaced with strong secrets via `.env` before any public deployment.
