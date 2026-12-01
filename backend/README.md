# Mandarin backend (Cloudflare Worker)

A single Cloudflare Worker on the free tier. It has two read-only jobs:

1. **Audio clips.** `GET /v1/audio/clips/v<N>/<hash>.mp3` serves the prebuilt
   answer audio from the `mandarin-audio` R2 bucket. Keys are content hashes,
   so responses are cached for a year. Only keys of that exact shape are
   looked up; there is no listing.
2. **The `Character` subgraph.** A read-only GraphQL API at `/graphql`, built
   from the deck. `Character` is a federation entity (`@key(fields: "hanzi")`).

Accounts and progress live in `../server` (mandarin-api). The Worker's old
encrypted progress sync route (`/v1/blob/:id`) is retired: it accepted writes
and deletes without auth and nothing calls it anymore.

## Local development (no Cloudflare account needed)

```bash
cd backend
npm ci
npm run build-corpus   # regenerate src/corpus.json from ../public/mandarin-source.json
npm run dev            # wrangler dev on http://localhost:8787
npm run typecheck
```

Smoke test:

```bash
curl -s localhost:8787/graphql -H 'content-type: application/json' \
  -d '{"query":"{ course { characterCount hskLevels } character(hanzi:\"爱\"){ pinyin glossEn hsk } }"}'
```

The GraphQL route is public, so each request is kept small: a 16 KB body, a
2,000 character query of at most 400 tokens, and at most three `characters` or
`_entities` selections. Anything over a limit gets a 400 or 413.

The handlers are also unit tested from the app's Vitest suite
(`../tests/backendAudio.test.ts`, `../tests/backendGraphql.test.ts`).

## Deploy

```bash
cd backend
npx wrangler login     # opens a browser
npm run deploy
```

## API

| Method | Path | Purpose |
| ------ | ---- | ------- |
| GET | `/health` | Liveness. |
| GET, HEAD | `/v1/audio/clips/v<N>/<hash>.mp3` | One prebuilt audio clip. |
| POST | `/graphql` | Run a GraphQL query. |
| GET | `/graphql` | The subgraph SDL (or `?query=` for a quick check). |
