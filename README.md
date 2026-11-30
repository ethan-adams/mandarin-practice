# Mandarin Practice

An app for practicing spoken Mandarin. It shows you an English prompt, you say
the Chinese out loud, and the server checks the word and your tones. How you did
decides when that card comes back.

Try it at https://mandarin.ethanadams.dev

<img src="docs/hero.png" alt="Mandarin Practice home screen" width="320">

## Why I built this

I'm learning Mandarin and I take lessons with a tutor. I started this in June to
turn my lesson notes into call and response speaking practice I could do every
day.

Then I raised the bar a lot. I want it good enough that a stranger would actually
choose it to learn Chinese. And the feedback has to be true. If the app tells you
your tone was off, I want to know that's right, and not a guess that looks
convincing.

## What I was trying to learn

This turned into an ML and evals project, which I didn't really expect going in.

The first version of tone feedback used hand-tuned pitch rules. Then I built an
eval against labeled native recordings, and those rules scored 25.5% across four
tones, which is chance. That number changed how I worked on this. Now nothing that grades you
ships without a measured number behind it.

So I trained a small model instead. It learned from about 9,800 native syllables
from six speakers, and I tested it by holding out one whole speaker at a time, so
it's always graded on a voice it never heard. It gets 91.8% on average. The model
is an 11 KB file that runs as plain NumPy matrix math on a small server, no torch.

Some other things I ran into:

- Whisper only gets a single syllable on its own right about 41% of the time,
  even from native speakers. So if a one-syllable card comes back wrong, the app
  doesn't grade it and lets you rate it by ear.
- I picked the tone threshold from a measured error rate. At 90% confidence the
  model wrongly flags 1.9% of correct native syllables. Even then, a tone miss
  can only knock a card down to "hard." Tone never fails a card by itself.
- At one point the features used in training didn't match the ones on the
  server. I caught it, and now training and serving share one feature function.

The big gap is that every test clip is a native speaker. There's no labeled
learner audio yet, so I can't say how often the app lets a real mistake slide.
That's the next dataset I need.

## How it works

```
Browser (Svelte 5 + Vite, on Vercel)
  |-- GET  /v1/content, /v1/progress, /v1/auth/*   --> mandarin-api (FastAPI)
  |-- POST /v1/transcribe (clip + expected tones)  --> faster-whisper + pitch tracker + tone model
  |                                                    Postgres for content, users, progress
  '-- GET  audio clips                             --> Cloudflare Worker + R2
```

When you answer a card, the browser records a short clip and sends it to
`/v1/transcribe` with the tones it expects, like `[3, 3]`. The server runs
faster-whisper once to get the words and their timings. A pitch tracker written in
NumPy follows your voice over the clip, whisper's timings cut it into one piece
per syllable, and the tone model scores each piece. The response has the text, a
verdict and confidence for each syllable, and your pitch curve, which the app
draws next to the native speaker's curve.

`deriveAutoRating` (`src/lib/mandarin/logic/autoRating.ts`) turns that into a
rating for the scheduler. The word decides pass or fail. A missed word with more
than one syllable is wrong. A missed single syllable isn't graded. And on a one
syllable card, a tone miss the model is at least 90% sure about drops a correct
answer to "hard."

The scheduler (`src/lib/mandarin/logic/srs.ts`) doubles a card's interval when
you get it right (up to 30 days), brings it back tomorrow if it was hard, and
today if it was wrong.

| Part | Path | What it is |
| --- | --- | --- |
| Web app | `src/` | Svelte 5 and TypeScript. If the API isn't reachable it falls back to the deck bundled in `public/`. |
| API server | `server/` | FastAPI and Postgres. Content, accounts, progress, transcription and tone. See [server/README.md](server/README.md). |
| Audio Worker | `backend/` | Cloudflare Worker that serves the prebuilt audio clips from R2. |
| Evals | `eval/` | Scripts that score the tone model and the word check against labeled native audio. |
| Content pipeline | `factory/`, `scripts/` | Offline tools that build the cards, audio clips, HSK deck, dictionary, and stroke data. |

The deck has 3,222 cards in 119 lessons: HSK 1 to 3 (2,209 words), plus a 29
lesson unit of conversation sentences built from my own lesson notes.

## Evals

The scorecards are committed in `eval/scorecards/`. The audio isn't in git.
[eval/README.md](eval/README.md) has the method.

| Scorecard | What it measures | Result |
| --- | --- | --- |
| `tone_baseline.json` | The old hand-tuned pitch rules on FLEURS sentences (824 syllables) | 25.5%, about chance |
| `tone_model.json` | The trained model on Tone Perfect syllables, one speaker held out at a time (6 speakers) | 91.8% average (87.6% to 97.1% by speaker). By tone: T1 98.1%, T2 91.7%, T3 81.6%, T4 95.9% |
| `tone_confidence.json` | How often a correct native syllable gets flagged, by confidence threshold | At 0.90: confident on 78.1% of attempts, wrongly flags 1.9% (T3: 5.0%) |
| `word_recognition.json` | Whisper on native syllables, scored by sound | One syllable: 40.9% (n=739). Two syllables: 64.8% whole word, 75.4% per syllable (n=500) |

Right now the eval scripts write scorecards, but they don't fail a build when a
number drops. That's on the list.

To run them you need the server package, `eval/requirements.txt`, and the audio
datasets in `eval/data/` (gitignored). Tone Perfect is available on request from
Michigan State University (https://tone.lib.msu.edu).

```bash
cd server && uv venv && uv pip install -e ".[dev,transcribe]" \
  && uv pip install -r ../eval/requirements.txt && cd ..
server/.venv/bin/python eval/build_toneperfect.py      # features from the Tone Perfect clips
server/.venv/bin/python eval/eval_toneperfect.py       # writes eval/scorecards/tone_model.json
server/.venv/bin/python eval/eval_tone_confidence.py   # writes tone_confidence.json
server/.venv/bin/python eval/eval_word_recognition.py  # writes word_recognition.json
```

## Run it locally

You need Node 20.19 or newer (CI uses Node 22).

```bash
npm ci
npm run dev        # http://localhost:5173
```

With no config it uses the bundled deck and turns the speech check off. To use the
live API from your machine:

```bash
cp .env.example .env
npm run dev
```

`npm run dev` also serves `/tone-harness.html`, a page that shows the tone
feedback panel in every state without needing a microphone. To run the API server
locally, see [server/README.md](server/README.md).

## Tests

```bash
npm run check                 # type-check
npx vitest run                # unit and component tests
npm run build                 # production build into dist/

(cd server && .venv/bin/pytest)       # API tests, after the setup in server/README.md
(cd factory && make test)              # content pipeline tests (needs uv)
(cd backend && npm ci && npm run typecheck)
```

CI runs all of these on every push, plus a gitleaks scan, CodeQL, and Dependabot.
The API rate limits the speech check and logins, and only runs one transcription
at a time so it can't run the server out of memory. [SECURITY.md](SECURITY.md) has
the details and how to report a problem.

## Data and licenses

The code is MIT ([LICENSE](LICENSE)). The app uses the Complete HSK Vocabulary
list, Make Me a Hanzi, Tatoeba sentences, ancient character forms from Wikimedia
Commons, and hanzi-writer-data. The tone model is trained on Tone Perfect.
[NOTICE](NOTICE) lists each source and its license.
