# Security

## Reporting a problem

Please report security issues privately through GitHub's private vulnerability
reporting: the **Security** tab of this repository, then **Report a
vulnerability**. Please don't open a public issue for them.

## What is in scope

- The web app at https://mandarin.ethanadams.dev (`src/`, headers in
  `vercel.json`).
- The API at https://mandarin-api.ethanadams.dev (`server/`).
- The audio Worker (`backend/`).

## What is in place

- **Accounts:** argon2id password hashes with pinned parameters, signed bearer
  tokens, login and sign-up rate limits, and the same hash work for unknown
  emails. The API refuses to start in production with a weak session secret.
- **Speech check:** per-account and per-IP rate limits, a cap on concurrent
  whisper runs, and size and duration caps on clips. Clips are transcribed and
  then discarded, not stored.
- **Web:** a Content Security Policy that only allows the app's own origin, its
  fonts, its audio host, and its API, plus `frame-ancestors 'none'` and
  `nosniff`.
- **Supply chain:** Dependabot, CodeQL, and a gitleaks secret scan in CI.

Limits and their settings are listed in [server/README.md](server/README.md).
