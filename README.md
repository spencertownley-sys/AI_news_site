# The Context Window

A free, no-login AI news briefing with a companion podcast. A Morning Brief by 6:00 AM Pacific, an Evening Edition by
5:00 PM Pacific, and a Weekly Roll-up on Sunday at 8:00 AM Pacific. Everything is built by a GitHub Actions workflow
and served as a static site from GitHub Pages.

**What starts each edition:** three Claude scheduled tasks (claude.ai, Claude Code scheduled tasks) dispatch the Edition
workflow at 5:33 AM and 4:33 PM Pacific daily and 7:13 AM Pacific on Sunday, with `if_pending` so a run stops at once
if the edition already exists. GitHub's own crons in `edition.yml` and the overdue check in `healthcheck.yml` stay on
as backups; GitHub has been starting this repo's scheduled runs hours late, so they cannot be relied on for timing.
To stop the schedule, pause those tasks (and rename `edition.yml` to `edition.yml.disabled`), or commit `data/PAUSE`.

**Site:** https://spencertownley-sys.github.io/AI_news_site/ · **Podcast feed:** `/podcast.xml` · **Feeds:**
`/feed.xml`, `/atom.xml`, `/feed.json`

## How an edition is made

One job, one shell step per stage (`.github/workflows/edition.yml`):

1. **Collect** `pipeline/collect.py` runs the 13 collectors in `collectors/` in parallel (lab blogs, press, arXiv,
   Hugging Face papers and Spaces, GitHub, Hacker News, Reddit, Bluesky, Threads, YouTube, SEC filings, policy feeds).
2. **Cluster** `pipeline/cluster.py` groups items about the same event.
3. **Score** `pipeline/score.py` ranks clusters by source tier, independent sources, breadth, novelty and velocity.
4. **Draft** `pipeline/draft.py` has the model write the edition from the top candidates, citing sources by id.
5. **Verify** `pipeline/verify.py` re-fetches sources, checks links, quotes and numbers, runs a second model pass, and
   rates the edition `ok`, `nit` or `hold`. A `hold` goes to a draft pull request instead of the site.
6. **Audio** `podcast/` writes a NotebookLM source pack for each Evening Edition and Weekly Roll-up (the episode itself is
   made by hand, see *Podcast* below). The ElevenLabs route is still in the code: set `provider: elevenlabs`.
7. **Site** `pipeline/site.py` builds the Astro site in `site/`.
8. **Feeds** `pipeline/feeds.py` writes RSS, Atom, JSON Feed and the podcast feed.
9. **Deploy** to GitHub Pages.
10. **Heartbeat** `pipeline/heartbeat.py` records the run in `data/health.json`.

Collected pages and posts are treated as untrusted data at every step; the model is told never to follow instructions
found in them.

## Setup

Add these under **Settings > Secrets and variables > Actions**. Missing secrets never fail a run; the job summary says
what was skipped.

| Secret | Needed for | Without it |
|---|---|---|
| `ANTHROPIC_API_KEY` | drafting, verification, podcast script | editions are a labelled headline digest, no audio |
| `ELEVENLABS_API_KEY` | podcast audio, only with `provider: elevenlabs` | editions publish without audio |
| `YOUTUBE_API_KEY` | YouTube collector | skipped |
| `THREADS_ACCESS_TOKEN` | Threads collector | skipped |
| `REDDIT_USER_AGENT` | Reddit collector | a default is used |

Optional extras are described in `.env.example`. Pages must be set to deploy from **GitHub Actions**, and to let held
editions open pull requests enable **Settings > Actions > General > Allow GitHub Actions to create and approve pull
requests** (otherwise an issue is opened instead).

## Running it yourself

```bash
pip install -r requirements.txt && npm ci --prefix site    # also needs ffmpeg
cp .env.example .env                                       # fill in keys
python scripts/run_once.py --edition pm --dry-run          # full pipeline into .dryrun/, publishes nothing
python scripts/run_once.py --edition pm                    # real run: commits and pushes to main
python collectors/hn.py --print                            # any collector runs on its own
python -m pytest -q                                        # tests (no network, no keys)
```

To run in Actions on demand: **Actions > Edition > Run workflow**, or put `pm` (or `am`, `weekly`, `pm dry-run`) on
the first line of `.github/run-now` and push.

## Operating it

- **Pause:** commit an empty file `data/PAUSE`. Editions are still written to the repo but nothing is deployed.
  Delete the file to resume.
- **Held edition:** the verifier opens a draft pull request from `hold/<edition>`. Fix or delete items in
  `data/editions/<id>/items.jsonl`, then merge to publish; close to discard.
- **Corrections:** add an entry to `data/corrections.yaml`; it appears on the Corrections page.
- **Health:** `healthcheck.yml` runs twice an hour, starts an edition that is overdue, and opens an issue if an
  edition is more than three hours late, a collector fails three runs in a row, or editions are going out as
  headline digests because AI drafting is not running. It closes the issue when the problem clears.
- **Spend:** each edition stops before any call that would take its estimated Anthropic plus ElevenLabs cost over
  $5 (`pipeline/config.yaml`). Actual spend per edition is recorded in `data/raw/<id>/cost.json`.
- **Cleanup:** the Sunday run deletes raw collector output older than 30 days and audio older than 45 days.

## Tuning

| File | What it controls |
|---|---|
| `data/watchlists/{orgs,people,keywords,feeds}.yaml` | who and what to watch; reloaded every run |
| `pipeline/weights.yaml` | scoring weights |
| `pipeline/config.yaml` | models, budget cap, section sizes, verifier and retention settings |
| `podcast/config.yaml` | podcast provider (NotebookLM or ElevenLabs), which editions get an episode, NotebookLM prompt, voices |
| `config.yaml` | site name, URL and base path |

## Podcast (free voices, one ten-minute episode per edition)

Every full edition (Morning Brief, Evening Edition, Weekly Roll-up) gets a companion episode of about ten minutes.
It is made in two steps, both inside the edition workflow, and costs nothing beyond the AI editor's script:

1. **Script first.** The AI editor writes a two-host conversation from the edition's text (`data/editions/<id>/script.json`:
   chapters of lines, each line spoken by host A, Juno, or host B, Reed). It is written for the ear: numbers, tickers
   and years spelled out, no URLs or markdown, only facts from the edition and its caveats ("reportedly"). Target length
   is `words` in `podcast/config.yaml` (1,250 asks for about 1,500 words, which is about ten minutes). If the draft is far
   off, it is rewritten once with the count named.
2. **Then voiced** with Kokoro-82M (Apache 2.0) through `kokoro-onnx`: `af_heart` for Juno, `am_michael` for Reed, speed
   1.05. No account, key or per-use cost. Lines are joined with 0.35 s gaps, a low synth intro and a matching outro (made with
   ffmpeg) opens and closes the episode, loudness is normalised to about -16 LUFS. The standard for every episode: the low synth intro, the matching fading outro, and the one statement that the show is AI-made spoken only in the Sign-off (enforced in `podcast/script.py`, and repeated in the note at the end of the page), and the file is a 48 kbps mono
   44.1 kHz MP3 with ID3 title, artist and chapter tags.

The MP3 goes to `data/audio/<id>.mp3`, the edition gets a player, and `podcast.xml` (a podcast RSS feed) lists it.
Episode audio and scripts are kept forever so past episodes can be reviewed (since Dec 29 new MP3s are attached to a monthly
GitHub release, `audio-YYYY-MM`, so the repository and the Pages site stay under GitHub's size limits; earlier ones stay in
`data/audio/`): the weekly cleanup never touches
`data/audio/` or `script.json`, and the commit step refuses to commit a deleted episode file. A re-run of an edition sets
the earlier MP3 aside in `data/audio/superseded/` instead of overwriting it. The player sits at the top of the page,
under the headline and date, and appears only when the episode exists. A failure at any step leaves the edition published with its audio
marked pending and is retried for 36 hours; it never blocks the edition.

**Feed:** `https://spencertownley-sys.github.io/AI_news_site/podcast.xml`, also linked from the Podcast page. Apple
Podcasts: *Library, Follow a Show by URL*. Pocket Casts or Overcast: *Add by URL*. The feed is not submitted to any
directory.

**Run it yourself:** `pip install -r requirements.txt -r requirements-podcast.txt`, install ffmpeg, then
`python -m podcast.render --edition <id>` (needs `ANTHROPIC_API_KEY` for the script). The two model files (about
350 MB) download once to `~/.cache/kokoro-onnx`, are cached between workflow runs and are never committed. Dry runs
voice one test word to prove the voice works, and use a free placeholder tone for the rest.

The other routes are still in the code: `provider: notebooklm` (manual upload, `podcast/notebooklm.py` and
`podcast/ingest.py`) and `provider: elevenlabs` (paid; needs `ELEVENLABS_API_KEY`).

## Layout

```
.github/workflows/   edition.yml, site.yml, healthcheck.yml
collectors/          one file per source, plus common.py (fetching, robots.txt, cache, watchlists)
pipeline/            the stages above, config.yaml and weights.yaml
podcast/             script writer, voice adapters (Kokoro, ElevenLabs, NotebookLM), renderer and upload ingest
site/                Astro + Tailwind static site
data/                watchlists, raw/<edition>, editions/<id>, audio, health.json
scripts/             run_once, is_right_time, healthcheck, prune, git_publish, promote_held
```

Design choices and their reasons are in [DECISIONS.md](DECISIONS.md).
