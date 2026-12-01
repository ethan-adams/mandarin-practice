# mandarin-api

The backend for Mandarin Practice: content, accounts, progress, and speech
checking (word recognition plus a per-syllable tone verdict). FastAPI on Python
3.11+, Postgres through SQLAlchemy and asyncpg. It runs as a docker-compose
service on a small Lightsail box (2 vCPU, 2 GB RAM) and reuses the Postgres
already there. See `../VISION.md` and `../docs/BUILD-PLAN.md` for the history.

## Local dev

```sh
cd server
uv venv && source .venv/bin/activate
uv pip install -e ".[dev]"          # add ,transcribe to run the real whisper path
uvicorn app.main:app --reload       # http://localhost:8000/health
pytest
```

The tests need no Postgres (they use SQLite through aiosqlite) and no
faster-whisper (the transcriber and tone analyzer are injected, so tests swap in
fakes). Running the real content, auth, and progress routes locally needs a
Postgres at `MANDARIN_DATABASE_URL`.

## Config (env, `MANDARIN_` prefix)

| var | default | notes |
|-----|---------|-------|
| `MANDARIN_DATABASE_URL` | local Postgres | a `mandarin` database in the box's Postgres |
| `MANDARIN_SESSION_SECRET` | dev-only | **must** be set in production |
| `MANDARIN_CORS_ORIGINS` | localhost:5173 | comma-separated app origins |
| `MANDARIN_CORS_ORIGIN_REGEX` | empty | extra origins, such as Vercel previews |
| `MANDARIN_WHISPER_MODEL` | `base` | `tiny` if RAM is tight |
| `MANDARIN_ENV` | `development` | `production` (set in the Dockerfile) refuses to start with the dev or a short session secret, and hides `/docs` |
| `MANDARIN_TRANSCRIBE_ALLOW_GUESTS` | `true` | `false` makes the speech check signed-in only |

Abuse limits, all overridable with the same prefix (see `app/config.py`):

| limit | default |
|-------|---------|
| speech check, guests | 30 per IP per 10 minutes |
| speech check, signed in | 120 per account per 10 minutes |
| whisper runs at once | 1, with up to 4 more waiting 15 s; the rest get 429 |
| clip | 1 MB and 15 s of audio (413 past either), WebM, Ogg, MP4, or WAV only |
| login | 10 per IP and 10 per email per 5 minutes |
| sign up | 5 per IP per hour |
| request body | 4 MB |
| progress snapshot | 4 MB after the merge (413 past it) |
| progress saves | 300 per account per 10 minutes |

The limits live in memory, so the server runs one uvicorn worker. Rate limits
key on the client IP from `X-Forwarded-For` (one key per IPv4 address or IPv6
/64). uvicorn only believes that header from a proxy on a private address
(`FORWARDED_ALLOW_IPS` in the Dockerfile) and skips any address the caller put
in the header itself.

## Deploy

- `deploy/box-deploy.sh` (run on the box with sudo) creates the `mandarin`
  database in the existing Postgres container if needed, builds the image,
  generates a session secret on first run, starts the container on the box's
  docker network, waits for `/health`, seeds the deck, and checks it.
- `deploy/box-expose.sh` adds a Caddy site for the public subdomain, which gets
  a Let's Encrypt certificate once DNS points at the box.
- `docker-compose.fragment.yml` is the same service written as a compose entry,
  for a box that manages services with one compose file.

Whisper borrows a few hundred MB per request, so give the box a 2 GB swapfile
as a safety net.

## Endpoints

- `GET /health`: liveness.
- `GET /v1/content`: the deck (units, lessons, cards) from Postgres.
- `POST /v1/transcribe`: a short audio clip in, recognized text out. If the
  form also carries the card's expected tones, the response adds a per-syllable
  tone verdict from the same whisper pass. A bearer token is optional: signed-in
  users get their own, larger rate limit.
- `POST /v1/auth/register`, `POST /v1/auth/login`, `GET /v1/auth/me`: email and
  password accounts (argon2id hashes, signed session tokens).
- `GET /v1/progress`, `PUT /v1/progress`: the account's progress snapshot.
  A PUT merges with what the server has (the more-progressed card wins), so two
  devices never overwrite each other.
