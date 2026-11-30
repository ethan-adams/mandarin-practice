# Mandarin Practice

A web app for practicing spoken Mandarin. You see an English prompt, say the
Chinese out loud, and the app checks the word and the tone on a server, then
schedules the card with spaced repetition.

**Live:** https://mandarin.ethanadams.dev (API: https://mandarin-api.ethanadams.dev/health)

<img src="docs/hero.png" alt="Mandarin Practice home screen" width="320">

## What it does

- **Speak, get judged, move on.** Record your answer. The server transcribes it
  with whisper and grades each syllable's tone with a small trained model. The
  result sets the review schedule, so there are no Again/Good/Easy buttons.
- **Spaced repetition.** Correct doubles a card's interval (up to 30 days),
  hard brings it back tomorrow, wrong brings it back today
  (`src/lib/mandarin/logic/srs.ts`).
- **Native audio.** Every card has a prebuilt neural-voice clip. The browser's
  own Chinese voice is the fallback.
- **Characters.** Stroke-order tracing, component breakdown, etymology, and
  oracle bone to seal to modern forms where they exist.
- **Accounts.** Email and password. Progress lives on the server and merges
  across devices.

The deck has 3,222 cards in 119 lessons: HSK 1 to 3 (2,209 words) plus a
29-lesson unit of conversation sentences built from the author's lesson notes
by `factory/`.

## Architecture

```
Browser (Svelte 5 + Vite, on Vercel)
  |-- GET  /v1/content, /v1/progress, /v1/auth/*   --> mandarin-api (FastAPI, Lightsail box)
  |-- POST /v1/transcribe (clip + expected tones)  --> faster-whisper + YIN pitch + tone MLP
  |                                                    Postgres for content, users, progress
  '-- GET  audio clips                             --> Cloudflare Worker + R2
```

| Part | Path | What it is |
| --- | --- | --- |
| Web app | `src/` | Svelte 5, TypeScript. Session flow, scheduler, auto-judge, character views. Falls back to the bundled deck in `public/` when the API is not set or not reachable. |
| API server | `server/` | FastAPI, SQLAlchemy, asyncpg. Content, accounts (argon2id), progress merge, transcription, and tone. See [server/README.md](server/README.md). |
| Audio Worker | `backend/` | Cloudflare Worker that serves the prebuilt clips from R2, plus a read-only `Character` GraphQL API. |
| Eval harness | `eval/` | Offline scripts that score the tone model and the word check against labeled native audio and write scorecards. |
| Content pipeline | `factory/`, `scripts/` | Offline tools: turn lesson PDFs into cards, generate audio clips and reference pitch contours, and build the HSK deck, dictionary, example sentences, and stroke data. |

## How speech checking works

1. The browser records a short clip (MediaRecorder) and posts it to
   `POST /v1/transcribe` with the card's expected tones, for example `[3, 3]`.
2. The server runs faster-whisper (`base`, int8, CPU, `language=zh`) once, with
   word timestamps (`server/app/transcribe_engine.py`).
3. A YIN pitch tracker in plain NumPy finds the pitch over the clip
   (`server/app/tone_engine.py`). Whisper's timings cut it into one window per
   expected syllable, or even splits when the timings do not line up.
4. Each syllable's pitch goes through a 20-number feature vector and a
   one-hidden-layer MLP (48 units) stored as an 11 KB `.npz` and run with
   NumPy matmuls (`server/app/tone_model.py`). No torch on the server. The
   same feature function is used in training and serving.
5. The response holds the text, a per-syllable verdict with the model's
   confidence, and a pitch contour. The client compares the text by sound
   (so homophones count) and shows the contour against the native clip's
   contour.
6. `deriveAutoRating` (`src/lib/mandarin/logic/autoRating.ts`) turns that into
   a schedule rating:
   - the word decides pass or fail;
   - a missed multi-syllable word is "wrong";
   - a missed single syllable is not graded (the learner rates it by ear),
     because whisper often fails on one syllable alone (see below);
   - on a one-syllable card, a tone miss the model is at least 90% sure of
     lowers a correct word to "hard". Tone never fails a card.

## Evaluation

`eval/` is the ground-truth layer: labeled native recordings, scored by the
same code the server runs, with the results committed in `eval/scorecards/`.
The audio is not in git. [eval/README.md](eval/README.md) has the method and
the reasoning.

| Scorecard | What it measures | Recorded result |
| --- | --- | --- |
| `tone_baseline.json` | Old hand-tuned pitch rules on FLEURS sentences (824 syllables) | 25.5% tone accuracy, about chance |
| `tone_model.json` | Trained model on Tone Perfect isolated syllables, leave one speaker out (6 speakers) | 91.8% mean (87.6% to 97.1% by speaker). Recall by tone: T1 98.1%, T2 91.7%, T3 81.6%, T4 95.9% |
| `tone_confidence.json` | How often a correct native syllable gets flagged as a miss, by confidence threshold | At 0.90: confident on 78.1% of attempts, wrongly flags 1.9% (T3: 5.0%) |
| `word_recognition.json` | Production whisper on native citation syllables, scored by sound | One syllable: 40.9% (n=739). Two syllables: 64.8% whole word, 75.4% per syllable (n=500) |

Known limits: every test clip is a native speaker
reading a syllable in isolation. There is no labeled learner speech yet, the
two-syllable set is two clips joined with a short gap rather than natural
speech, and the scripts write scorecards but do not fail a build on a
regression.

## Run it locally

Needs Node 20.19 or newer (CI uses Node 22).

```bash
npm ci
npm run dev        # http://localhost:5173
```

With no config the app uses the bundled deck in `public/` and turns the speech
check off. To use the live API from your machine (it allows
`http://localhost:5173`):

```bash
cp .env.example .env
npm run dev
```

`npm run dev` also serves `/tone-harness.html`, a dev page that shows the tone
feedback panel in each state without a microphone.

To run the API server locally, see [server/README.md](server/README.md).

## Tests

```bash
npm run check                 # svelte-check type-check
npx vitest run                # unit and component tests (npm test is watch mode)
npm run build                 # production build into dist/

(cd server && .venv/bin/pytest)       # API tests, after the setup in server/README.md
(cd factory && make test)              # content pipeline tests (needs uv)
(cd backend && npm ci && npm run typecheck)
```

GitHub Actions runs all of these on every push and pull request
(`.github/workflows/ci.yml`), along with a gitleaks secret scan. CodeQL and
Dependabot cover code scanning and dependency updates. See
[SECURITY.md](SECURITY.md) for how to report a problem and what limits the API
enforces.

## Running the evals

The evals need the server package plus `eval/requirements.txt`, and the audio
datasets in the gitignored `eval/data/`. Tone Perfect is available on request
from Michigan State University (https://tone.lib.msu.edu).

```bash
cd server && uv venv && uv pip install -e ".[dev,transcribe]" \
  && uv pip install -r ../eval/requirements.txt && cd ..
server/.venv/bin/python eval/build_toneperfect.py      # features from the Tone Perfect clips
server/.venv/bin/python eval/eval_toneperfect.py       # writes eval/scorecards/tone_model.json
server/.venv/bin/python eval/eval_tone_confidence.py   # writes tone_confidence.json
server/.venv/bin/python eval/eval_word_recognition.py  # writes word_recognition.json
```

## Data and licenses

Code is MIT ([LICENSE](LICENSE)). The app ships or builds from the Complete HSK
Vocabulary list, Make Me a Hanzi, Tatoeba sentences, Wikimedia Commons ancient
character forms, and hanzi-writer-data. The tone model is trained on Tone
Perfect. [NOTICE](NOTICE) lists each source and its license.
