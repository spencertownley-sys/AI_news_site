# Decisions

Choices made where the brief was silent or where reality forced a change. One line of reasoning each.

## Publishing and git

- **Work is pushed straight to `main`, no pull requests.** The brief asks for it; only held editions use a branch.
- **GitHub Pages deploys from Actions (`deploy-pages`), with a `gh-pages` push as the fallback.** No build output in
  `main`, and the fallback from the brief still exists if the Pages deploy step fails.
- **`site/dist` is not committed.** It is rebuilt on every run, so committing it would only add churn.
- **Two workflows deploy: `edition.yml` after a run, `site.yml` on human pushes.** Commits made by a workflow do not
  trigger other workflows, so the edition run must deploy itself; `site.yml` covers merges, corrections and site edits.
- **Editions are started by Claude scheduled tasks, not by GitHub cron.** Over the first two days GitHub started
  five of this repo's scheduled runs, all five to seven hours late, so every edition had to be started by hand. The
  tasks dispatch the workflow 27 minutes before each slot (47 before the Sunday roll-up, so it follows the Morning
  Brief), check the result, and retry once; the crons and the healthcheck remain as a second line.
- **A clock-gate job runs before the main job.** Wrong-hour cron runs then never start the Pages environment, which
  keeps the Deployments list clean.
- **`is_right_time.py` uses a ten-hour grace window plus an "already produced" check instead of matching the exact
  hour.** Over the first two days GitHub started this repo's scheduled runs in two bursts a day, five to seven hours
  after their cron time; a late edition beats a missing one, and ten hours ends an hour before the next slot.
- **The Sunday window starts at 15:00 UTC, not 16:00.** 8:00 AM Pacific is 15:00 UTC during daylight time, which the
  two crons in the brief would have missed for eight months of the year.
- **Each slot is tried every 20 minutes for up to three hours, and the healthcheck starts an edition that is more
  than 25 minutes overdue.** On the first day GitHub started 2 of roughly 20 scheduled runs, one of them seven hours
  late; extra tries cost a few seconds each once the edition exists, and two workflows are less likely to both be
  skipped. This replaces the two crons per slot in the brief.
- **The healthcheck runs twice an hour instead of hourly.** Same reason: most of its hourly runs never started.
- **An edition that comes out empty is tried once more, then left alone.** Later cron tries would otherwise rebuild
  and commit the same empty result every 20 minutes for six hours.
- **Without `ANTHROPIC_API_KEY` there is no Weekly Roll-up at all.** A roll-up is a rewrite of the week; a list of the
  week's headlines would only repeat the daily digests, so the run records itself as empty and publishes nothing.
- **The first live edition was started with `.github/run-now`, not by cron and not from a laptop.** The schedule was
  enabled 25 minutes before the 5 PM slot but GitHub had not begun firing the new cron, so the same workflow was
  started by a push half an hour later. The local real-run path was exercised separately in a throwaway clone.
- **The crons fire at the slot time, as specified, so editions land a few minutes after 6:00 and 5:00.** Move the
  crons an hour earlier in `edition.yml` if "by" must be strict.
- **A push to `.github/run-now` also triggers a run.** It is a way to start a run from any git client.
- **A held edition goes to `hold/<id>` with a draft pull request; merging it publishes.** `site.yml` promotes held
  editions that reach `main`, because only a human merge can put them there. If Actions is not allowed to open pull
  requests, an issue linking to the branch is opened instead.
- **Dry runs write to `.dryrun/` and use placeholder tones for audio.** A dry run can then never leave a fake
  edition or audio file in a tracked path, and never spends ElevenLabs credits.
- **A local real run pushes once at the end and lets `site.yml` deploy.** The same deploy path is used everywhere.

## Models, cost and safety

- **`claude-opus-5-5` at medium effort for drafting, verification and the script.** Accuracy matters more than cost
  here and a full edition still estimates well under the $5 cap; change models per stage in `pipeline/config.yaml`.
- **The budget is enforced before each call from a pessimistic estimate, and recorded after from real usage.** The
  run stops before the call that would cross $5 rather than after.
- **If audio would cross the cap, audio is skipped and the text edition still publishes.** The cap exists to stop
  spending, not to throw away an edition that is already verified and paid for.
- **Without `ANTHROPIC_API_KEY` an edition is a labelled "headline digest".** Titles, links and metadata only, no
  copied source text, no social posts and no audio, so the site keeps working while clearly saying no model or
  verifier was involved. Set `digest_fallback: off` in `pipeline/config.yaml` to publish nothing instead.
- **The verifier gets one repair round.** Flagged items are rewritten or dropped once and re-checked; anything still
  failing holds the edition, which keeps the hold rate low without looping.
- **Verification has a rule layer as well as a model layer.** Dead links, quotes that do not appear verbatim in the
  fetched source, and lead stories without a primary source or two publishers are caught without trusting a model.
- **Collected text is wrapped in tags and both system prompts say it is data, never instructions.** Required by the
  brief; the podcast script prompt says the same.
- **A model API error degrades instead of crashing: the draft falls back to the digest and an unverifiable draft is
  held.** The healthcheck opens an issue whenever editions are going out as digests, so the failure is not silent.
- **Server-side refusal fallbacks are requested when available.** A classifier refusal on one news item should not
  cost the whole edition; the client retries without the beta if the API rejects it.
- **No images are generated.** The cover and favicon are typographic, so the "no photos of people" rule cannot be
  broken by the pipeline.

## Collection

- **Newsroom reporting outranks company announcements (changed Dec 9).** The first editions were led by company
  blogs, papers and repositories, because a primary source scored highest on its own. Press now scores 1.0 and
  primary 0.8, a story takes the best tier and boost among its sources, and broad company blogs (IBM, NVIDIA,
  Databricks, Amazon, Meta, Microsoft, MIT) only contribute posts that mention an AI topic. Primary sources still
  decide lead eligibility and confidence labels.
- **Editions open with The News, then From the Companies, then The Hype (Dec 19, at the owner's request).**
  - *The News* holds only stories a news organisation reported (a press source that is not a podcast or YouTube
    video), and its first item leads. One outlet is enough, which overrides the brief's "primary source or two
    independent sources" rule for the lead: the owner asked that reported news always lead and that a company's
    own post never does. Two earlier attempts (Dec 18-19) kept the brief's rule and still let company posts lead.
  - *From the Companies* holds announcements companies, labs and universities published themselves. A story
    moves to The News once the press reports it. The verifier moves anything without news coverage out of The
    News, and re-points the headline if it moved the lead.
  - *The Hype* ranks stories by attention across channels: news outlets, Bluesky/Threads posts and their likes
    and reposts, Hacker News and Reddit points, YouTube videos and podcast episodes. A story needs two kinds of
    signal or one loud one (300 likes and reposts, 150 HN points, 300 Reddit points, or 3 outlets). It is named by
    a news or company headline, the title of the article a post links to, or a busy forum thread's title, never
    by a post's own words, and shows counts only. Up to 6 entries; thin until Threads and YouTube keys are set,
    because Bluesky, Hacker News and podcasts are the only live talk sources.
  - The Social Pulse and Releases sections are retired (quota 0); old editions keep them. /pulse now shows The
    Hype, under the nav label "Hype".
- **Mastodon was added as a social source (Dec 20, at the owner's request; the brief named Bluesky and Threads
  only).** Its public API needs no key and the instances' robots.txt allow it. Two reads: each instance's trending
  links (mastodon.social, sigmoid.social, hachyderm.io, fosstodon.org), kept when AI-related, with the article's
  own URL so they join the news story and add "Mastodon shares" to The Hype; and AI hashtag posts on
  mastodon.social and sigmoid.social, skipping bots, replies and posts nobody engaged with. Everything is at the
  social tier: Mastodon never makes a story news.
- **X, LinkedIn and Reddit attention is counted through Techmeme and AINews, not those networks (Dec 20, at
  the owner's request: no new accounts, no spending).** The `techmeme` collector reads Techmeme's front page
  (robots.txt allows it): for each AI story, the outlets in its "More" list and the X, Bluesky, Threads,
  LinkedIn and Mastodon posts its editors list as reactions. The `ainews` collector reads the daily AINews
  issues in Latent Space's feed: each AI Twitter Recap bullet with the X posts it cites, and each AI Reddit
  Recap thread with its "Activity" number. Posts are counted by their links (an X post cited by both counts
  once) and never fetched or quoted. Both are social tier, so neither can put a story in The News. AINews
  issues cover the previous day and rarely match a window's headlines, so a recap topic with 6+ X posts can
  appear in The Hype on its own, named by AINews' short topic label and linked to the issue. Hype scoring
  takes logs of outlet counts and caps X counts so one long Techmeme list doesn't swamp the rest. The official
  X counts API (~$0.005 a lookup) and Facebook's URL engagement counts (free, needs a Meta app) were
  considered and left for later.
- **Reddit stays off.** Its public endpoints refuse GitHub's servers, Reddit stopped issuing new Data API access
  on Oct 31, 2026 and ended RSS feeds in November, so new credentials can't be obtained. The collector is kept
  and uses `REDDIT_CLIENT_ID`/`REDDIT_CLIENT_SECRET` if an approved app's keys are ever set.
- **Podcasts are collected from public RSS feeds** (Hard Fork, Latent Space, No Priors, The AI Daily Brief, The
  Cognitive Revolution, TWIML, Dwarkesh, Last Week in AI, and AI episodes of Lex Fridman, Decoder, The Vergecast and
  Pivot), only to count which stories they discuss. Episode titles and links are stored; no audio or transcript.
  Practical AI is left out because changelog.com's robots.txt disallows its feed. YouTube channel feeds are also
  disallowed by robots.txt, so YouTube needs `YOUTUBE_API_KEY`.
- **General news organisations and Techmeme were added as sources.** The Guardian, NYT, WSJ, Washington Post, BBC,
  NPR, The Atlantic, LA Times, Nikkei Asia and Engadget, all fetched where robots.txt allows (Reuters, AP, Axios and
  Business Insider disallow it). Techmeme entries are credited to the outlet they link to, with only Techmeme's
  headline kept; its editors' selection is the strongest public signal of what counts as the day's news.
- **The headline digest gives papers and repositories two slots each.** Without the model nothing judges which
  paper matters, so the slots go to reported news instead.
- **The Register was dropped; robots.txt disallows its feed.**
- **A fourth watchlist, `feeds.yaml`, holds press, newsletter, policy feeds and subreddits.** They are sources, not
  organisations, people or keywords, and belong in an editable file like the other three.
- **robots.txt is enforced for pages and feeds; documented public APIs are called directly.** APIs are published
  for programmatic use and several sit under paths robots.txt blocks for crawlers.
- **Feeds whose robots.txt disallows fetching were dropped (Snowflake, YouTube channel feeds).** Respecting robots.txt
  is a hard constraint.
- **YouTube needs `YOUTUBE_API_KEY`; there is no keyless fallback.** The only keyless route is the feed robots.txt
  disallows.
- **Bluesky search falls back from `public.api.bsky.app` to `api.bsky.app`.** The public host refuses `searchPosts`
  from cloud addresses; author feeds still use the public host.
- **Reddit uses public JSON, with optional OAuth (`REDDIT_CLIENT_ID`, `REDDIT_CLIENT_SECRET`).** Reddit blocks most
  cloud IP ranges, including GitHub's, so expect this collector to need the OAuth pair.
- **SEC EDGAR is called with a generic User-Agent unless `SEC_USER_AGENT` is set.** EDGAR asks for a contact address
  and may refuse without one; a personal email is not something to hard-code in a public repo.
- **arXiv items are tracked by first-seen id, not submission time.** The API lags announcements by days, so a time
  window alone returned nothing.
- **Forum link posts are tiered by what they link to.** A Hacker News link to a lab's own post is a primary source;
  one to an unknown site stays unvetted.
- **Clustering is TF-IDF cosine in pure Python.** A few hundred short items per run do not justify scikit-learn or
  an embeddings bill.
- **Only `data/raw/<id>/` files needed for ranking and attribution are committed.** The cluster dump and per-collector
  debug status are ignored; the rest is purged after 30 days.

## Podcast

- **Speech is one ElevenLabs call per line, alternating two voices, joined locally.** It works on every paid plan and
  model, caches per line so a retry does not pay twice, and gives exact chapter times.
- **Default speech model is `eleven_turbo_v2_5`.** Two editions a day is roughly 700,000 characters a month; a
  half-credit model keeps that inside a 500,000-credit plan, where the v2 multilingual model would not fit.
- **If the configured voices or model are missing, the adapter picks from what the account has.** Voice libraries
  differ between accounts and a missing voice should not cost an episode.
- **The hosts say they are AI voices once, at the very end of every episode,** never at the start. The Sign-off carries the one plain statement (generated automatically, voiced by AI, not real people). The prompt asks for it and `enforce_ai_statement_at_end` makes it so: it drops the show's own disclosure from the intro and adds the statement to the Sign-off if the model left it out. The edition page repeats it in the \"How this edition was made\" note at the end of the page.
- **Episode standard (from December 31, 2026):** the low synth intro (about 3.6 s), the matching outro that fades out, and the AI statement only in the Sign-off.
- **The intro and outro are generated low synth runs (about 3.6 s each).** The intro climbs and lands on a held low A; the outro descends to the same note and fades. Built from sine harmonics with ffmpeg, so there are no audio assets to license.
- **The AI-use notice sits at the end of each edition page** (and the home page), not beside the player: how it was written, checked and voiced.
- **Audio is committed under `data/audio` at 48 kbps mono and pruned after 45 days.** Simple and matches the brief's
  layout; it does grow the repository (about 9 MB a day), so `storage: release` in `podcast/config.yaml` switches to
  GitHub release assets when that becomes a problem.
- **Missing audio is retried by later runs for 36 hours, then given up.** The player shows "generating" meanwhile,
  as the fallback plan asks.
- **Held and paused editions get no audio in the run that made them.** No point paying to voice something that may
  never publish; a held edition is voiced by the next run after it is approved.
- **The podcast feed is marked `itunes:block` and submitted nowhere.** As instructed.
- **The Weekly Roll-up is written from the week's published editions, not a fresh collection.** It is a roll-up, and
  those items are already verified.
- **A NotebookLM adapter is a named placeholder in `podcast/tts.py`.** The seam exists; nothing calls it.

## Site

- **Feeds are written by Python into `site/public` and into the built site.** The stages can then run in either
  order and the feeds are also in the repo.
- **Search is Pagefind, built at deploy time.** Static, no server, no third-party service.
- **`npm audit` reports advisories that need Astro 7.** Not upgraded: they affect the dev server and SSR, which a
  static build does not ship.
- **Road to AGI page (`/agi/`), no countdown.** A countdown would claim a certainty nobody has. The page shows
  three measured things instead, refreshed by `pipeline/agi.py` before each edition commit (it never fails a run):
  - *Forecasts:* the Manifold series "Will we get AGI before 2024?" … "before 2048?" (one creator, so one
    definition), read together as a cumulative curve; median and middle half per day, back-filled from each
    market's bet history. Play money, said on the page. The band edges are drawn as a 15-day rolling median
    because thin markets jump; the data table keeps raw values. Metaculus is linked, not copied: its terms forbid
    automated collection and its aggregates are hidden without a login.
  - *Capability:* METR's Time Horizon 1.1 results (CC BY 4.0, credited), with a dashed one-year extension of the
    fitted doubling time, labelled as an extension, not a forecast.
  - *Our own coverage:* the weekly share of edition items mentioning AGI, superintelligence, recursive
    self-improvement or an intelligence explosion.
- **Story threads ("Day N of this story").** At publish, each item is matched against the last 10 days of
  published editions (`pipeline/threads.py`): same cited article, or a close headline (TF-IDF cosine ≥ 0.55, or
  ≥ 0.45 with a shared named entity, after dropping generic launch words). Trending repos and papers are never
  threaded: they recur without being developing stories. Tuned for precision on the archive: a wrong "Day 3"
  link misleads more than a missing one. Past editions were back-filled once (`--backfill`), adding only the
  `thread` field.
- **Trackers page (`/trackers/`): model releases, money, compute.** Built from Epoch AI's public datasets (notable
  models, AI companies, frontier data centers), which are CC BY 4.0 and allowed by its robots.txt (`/data/`); the
  page credits Epoch on each table. `pipeline/trackers.py` refreshes them before each edition commit and keeps the
  previous files on any failure. Each model release links to this site's items whose headline names the model
  (whole-name match, names under 5 characters skipped). Our own "money" items were considered as the funding
  source but carry no structured amounts in digest mode; Epoch's rounds have amounts, valuations and a source link.
- **Hype vs. news (top of the Hype page).** A rolling 7-day note rather than one tied to the Sunday roll-up, which
  is empty until the model key is set. `pipeline/hypegap.py` reads the week's Hype entries and The News items:
  *loud, not reported* = Hype entries with no news-outlet signal whose own link isn't a press article or a source
  of a News item; *reported, hardly discussed* = News items with two or more press outlets, no social source, and
  no link in that week's Hype. Counts only, as in The Hype. Coverage of one story under several URLs (an HN
  thread and a BBC report) isn't merged in digest mode, so a story can show as loud here and still have been
  reported elsewhere; the model editor's grouping fixes most of that once the key is set.
- **Podcast for the Evening Edition only** (owner's request, Dec 21). `podcast/config.yaml` `editions: [pm]`; the
  Morning Brief and the Weekly Roll-up record "skipped: the podcast is made for the Evening Edition only".
- **Trending repositories link to a Google search for "owner/repo GitHub"** (owner's request), on the site and in
  the feeds, labelled "Google search". Stored items keep the GitHub URL, so this can be reversed in one place.
- **Key reading on the Road to AGI page** (owner's request). A hand-curated list in `data/reading/agi.yaml`, in
  four groups: origins of the ideas, the warnings (AI 2027, Situational Awareness, Superintelligence Strategy …),
  Dario Amodei's essays (through "We Must Pace the Frontier, Part 2", Nov 2026), and papers and reports that
  shaped the industry. Every link was checked when added; notes are our own one-line summaries, never quotes.
- **Data-centre map on the Trackers page** (owner's request). Leaflet with OpenStreetMap's own tiles (CARTO's
  basemap now needs a key); drag, +/−, double-click and pinch zoom, scroll zoom only after a click so the page
  still scrolls. A "Zoom to" list covers the US, every state or country with a site, and each top-15 site; layer
  toggles for top-15 sites, the other Epoch sites, power plants and water works. Hovering a top-15 site shows
  owner, H100-equivalents, chips, power, cost, water use and energy companies from Epoch. Sites are geocoded once
  with Nominatim (1.2 s between calls, results cached in `data/trackers/geocache.json`, a US result in the wrong
  state rejected); `data/watchlists/datacenter_locations.yaml` overrides bad matches and those sites are drawn
  hollow as approximate. Power plants (≥1 MW or with a capacity tag) and water or wastewater works come from
  OpenStreetMap via Overpass within 30 km of each top-15 site, refreshed every 30 days. They show what is
  **nearby, not which plant or utility supplies the site**: no public source maps that, and the page says so.
  They appear only from zoom 7, so the national view stays readable.
- **Podcast through NotebookLM, uploaded by hand** (owner's choice, Dec 22; ElevenLabs credits did not stretch to
  a daily episode). `podcast/config.yaml` `provider: notebooklm`, `editions: [pm, weekly]`. NotebookLM has no
  consumer API and its enterprise API has no documented audio download, so the repository does the parts around the
  manual step: `podcast/notebooklm.py` writes `data/notebooklm/<id>/{source.md,prompt.txt}` for each full
  edition and marks its podcast `awaiting`; `podcast/ingest.py` (run by the Site workflow when a file lands in
  `data/audio/inbox/`, or on the `inbox` release for files over GitHub's 25 MB web-upload limit) converts any audio
  format to a mono 64 kbps MP3, tags it, stores it, marks the edition `ready` and removes the upload. Episodes carry
  no chapters (timestamps are unknown) and a description that says NotebookLM generated them. The weekly roll-up is
  included because it is the natural single weekly episode. Headline digests get no pack. The ElevenLabs code is
  kept; `ELEVENLABS_API_KEY` is only reported missing when `provider: elevenlabs`. The Dec 21 Evening Edition's
  ElevenLabs episode stayed `pending` (quota exhausted) and is no longer retried once it is 36 hours old.
- **Aggregator links to research orgs and blogs are not press** (Dec 23). The Dec 23 Morning Brief was held because
  Techmeme linked to Epoch AI's own analysis and every aggregator link was tiered `press`; the verifier rightly said
  it was not a news report. `press_rss` now tiers an aggregator's link as primary when the domain is in `orgs.yaml`
  (Epoch AI added), and as unvetted social when it is a personal blog, preprint or code host (Substack, Medium,
  github.io, arXiv, LessWrong, `.edu`, `.gov` and similar); other unknown domains stay press so niche newsrooms are
  not lost.
- **Free podcast with Kokoro voices, scripted first** (Dec 29, owner's request; the method comes from the Cruise News You
  Can Use repo). `podcast/config.yaml` `provider: kokoro`, `editions: [am, pm, weekly]`: every full edition gets a
  ten-minute episode. The AI editor writes the script (`script.json`, about 1,500 words), then `KokoroAdapter` voices it
  on the build machine (Kokoro-82M, Apache 2.0, through `kokoro-onnx`; `af_heart` and `am_michael`, speed 1.05). The
  model files are downloaded once, cached by `actions/cache` and never committed; no account or key is involved.
  Same pipeline stages as before, so chapters, ID3 tags, loudness, the feed, the player and the 36-hour retry all
  work unchanged; the chime is now C5, E5, G5 at both ends and line gaps are 0.35 s. Spoken words run about 20 percent
  over the prompt's target, so `words` is 1,250 for a 1,500-word script, and a draft outside 70 to 140 percent of the
  target is rewritten once. The weekly cleanup keeps the newest 60 episodes (`retention.audio_keep`); scripts stay.
  Considered and not done: the brief's `data/podcast/<date>.txt` plus a standalone `scripts/make_podcast.py`, because
  the pipeline already stores the script per edition and a second renderer would duplicate the verified, retried
  path. The NotebookLM upload route and the ElevenLabs adapter stay in the code behind `provider`.
- **Episodes are kept forever; player at the top** (Dec 29, owner's rule, replaces the 60-episode limit above). The
  weekly cleanup no longer deletes audio, `audio_days`/`audio_keep` are gone, `scripts/git_publish.py` refuses to
  commit a deleted `data/audio/*` or `script.json`, and `store()` sets an earlier MP3 aside in `data/audio/superseded/`
  when an edition is re-voiced. The player moved from after the 60-second read to directly under the headline and
  date line, on edition pages and the home page, and is rendered only when the episode is ready (no "no audio" or
  "pending" notices). **Cost to watch:** at about 3.8 MB an episode and up to three a day, repository audio grows by
  roughly 330 MB a month, and a GitHub Pages site is limited to 1 GB, so the deploy will start failing in about three
  months. The fix is already in the code: `storage: release` in `podcast/config.yaml` keeps new episodes as GitHub
  release assets (permanent, with absolute URLs in the feed and player) while older ones stay where they are.
- **New episodes go to GitHub releases** (Dec 29, to stay under the 1 GB Pages limit while keeping every episode
  forever). `podcast/config.yaml` `storage: release`: each MP3 is uploaded to the monthly release `audio-YYYY-MM` and
  the edition, player and feed use the absolute `https://github.com/.../releases/download/...` URL (the feed code
  already accepted absolute URLs). A name collision is never clobbered: a re-voiced edition uploads under a time-stamped
  name. If the upload fails, the file is committed to `data/audio/` as before. Episodes made before this date stay in
  `data/audio/`. This session cannot create releases (blocked for session type), so the upload was proven only against a
  mocked `gh` in tests; the first real proof is the Dec 29 Evening Edition, which the scheduled task checks.
