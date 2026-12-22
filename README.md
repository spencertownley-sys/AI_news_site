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

## Podcast (NotebookLM, made by hand)

Each Evening Edition and Weekly Roll-up leaves a source pack in `data/notebooklm/<edition id>/`: `source.md` (the
edition as plain text) and `prompt.txt` (a short brief for the hosts). The run's job summary links to it. To make an
episode, whenever you like (an edition stays waiting until you upload one, so weekly works):

1. Open `source.md` on GitHub, click *Copy raw file*.
2. In NotebookLM, create a notebook, add a **Copied text** source and paste it.
3. Generate an **Audio Overview**; in *Customize* paste `prompt.txt`. Choose *Deep Dive* (or *Brief* for a short one).
4. Download the audio.
5. Upload it to this repository: *Add file > Upload files* into `data/audio/inbox/` and commit to `main`. Name it
   `<edition id>.mp3` (e.g. `2026-12-21-pm.mp3`) to pick the edition; any other name goes to the newest edition that is
   waiting. GitHub's upload limit is 25 MB: for a bigger file, open *Releases*, create a release with the tag `inbox`
   (once), attach the file, and publish it.
6. The Site workflow converts it to a mono MP3, tags it, marks the edition ready, rebuilds the site and the podcast feed,
   and deletes the upload, usually in 3 to 5 minutes. The result is in that run's job summary.

The audio is generated by Google NotebookLM from the edition, so it can differ from the text; the episode description
says so. Not every edition needs an episode, and an edition that never gets one simply has none.

## Layout

```
.github/workflows/   edition.yml, site.yml, healthcheck.yml
collectors/          one file per source, plus common.py (fetching, robots.txt, cache, watchlists)
pipeline/            the stages above, config.yaml and weights.yaml
podcast/             NotebookLM source packs and upload ingest, plus the ElevenLabs script writer and renderer
site/                Astro + Tailwind static site
data/                watchlists, raw/<edition>, editions/<id>, audio, health.json
scripts/             run_once, is_right_time, healthcheck, prune, git_publish, promote_held
```

Design choices and their reasons are in [DECISIONS.md](DECISIONS.md).
