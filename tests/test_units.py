"""Small pieces: URL normalisation, similarity, the budget cap, script cleaning, the heartbeat's collector states."""
import pytest

from collectors.common import canonical_url, looks_junk
from pipeline import core, llm
from pipeline.heartbeat import collector_state
from pipeline.textsim import TfidfIndex, cosine, tokenize
from podcast import script as script_mod


def test_canonical_url_strips_tracking_and_unifies_arxiv():
    assert canonical_url("https://example.com/a?utm_source=x&id=3#frag") == canonical_url("https://example.com/a?id=3")
    assert canonical_url("https://arxiv.org/pdf/2603.01234v2") == canonical_url("http://arxiv.org/abs/2603.01234")


def test_similar_headlines_score_higher_than_unrelated_ones():
    docs = [tokenize(t) for t in ("OpenAI launches Orion 2 reasoning model", "Introducing Orion 2, a new reasoning model",
                                  "Senate committee advances liability bill")]
    index = TfidfIndex(docs)
    a, b, c = (index.vector(d) for d in docs)
    assert cosine(a, b) > 0.3 > cosine(a, c)


def test_junk_filter():
    assert looks_junk("FREE unlimited API keys community fork 100 billion tokens per month")
    assert not looks_junk("A toolkit for building tool-using agents")


def test_budget_cap_stops_before_overspending(sandbox):
    budget = llm.Budget("2026-03-10-pm")
    budget.check(4.99, "a call")
    budget.record("anthropic", 3.0, {"stage": "draft"})
    budget.record("elevenlabs", 1.5, {"stage": "audio"})
    assert budget.summary()["total_usd"] == 4.5
    with pytest.raises(llm.BudgetExceeded):
        budget.check(0.6, "one more call")
    budget.check(0.4, "a small call")


def test_missing_key_is_reported_as_unavailable_not_as_a_crash(sandbox):
    with pytest.raises(llm.LLMUnavailable):
        llm.call_json(edition_id="2026-03-10-pm", stage="draft", system="s", user="u", schema={})


def test_script_lines_are_cleaned_for_speech():
    raw = {"title": "T", "description": "D", "chapters": [{"title": "Intro", "lines": [
        {"speaker": "A", "text": "Hello [laughs] there. See https://example.com/x for **more**."},
        {"speaker": "C", "text": ""}, {"speaker": "b", "text": "Second   line."}]}]}
    lines = script_mod.normalise(raw)["chapters"][0]["lines"]
    assert lines == [{"speaker": "A", "text": "Hello there. See for more."}, {"speaker": "B", "text": "Second line."}]
    long = script_mod.split_long("One sentence here. " * 80)
    assert len(long) > 1 and all(len(p) <= script_mod.MAX_LINE_CHARS for p in long)


def test_collector_states():
    assert collector_state({"count": 0, "notes": ["THREADS_ACCESS_TOKEN is not set; skipping Threads."]}) == "skipped"
    assert collector_state({"count": 0, "notes": ["r/x: HTTP 403 for https://reddit.com"]}) == "failing"
    assert collector_state({"count": 0, "error": "timed out after 420s", "notes": []}) == "failing"
    assert collector_state({"count": 0, "notes": []}) == "ok"                  # a quiet day is not a failure
    assert collector_state({"count": 12, "notes": ["one feed failed (HTTP 429)"]}) == "ok"


def test_edition_windows_and_ids(sandbox):
    ed = core.resolve_edition("pm", fresh=True)
    assert ed.id == "2026-03-10-pm" and ed.label == "Evening Edition"
    assert core.parse_iso(ed.window_end) > core.parse_iso(ed.window_start)
    assert core.edition_sort_key("2026-03-10-am") < core.edition_sort_key("2026-03-10-weekly") < core.edition_sort_key("2026-03-10-pm")


def test_aggregator_entries_are_credited_to_the_outlet_they_link_to():
    from collectors.press_rss import aggregated_link, outlet_name
    entry = {"summary": '<a href="https://www.bloomberg.com/news/articles/2026-12-09/openai-tests-calls">'
                        '<img src="http://www.techmeme.com/261209/i51.jpg"></a>'
                        '<p><a href="https://www.techmeme.com/261209/p51#a261209p51">permalink</a></p>'}
    url = aggregated_link(entry, "techmeme.com")
    assert url == "https://www.bloomberg.com/news/articles/2026-12-09/openai-tests-calls"
    assert outlet_name(url) == "Bloomberg"
    assert outlet_name("https://example-news.org/a") == "example-news.org"
    assert aggregated_link({"summary": '<a href="https://www.techmeme.com/x">x</a>'}, "techmeme.com") is None


def test_broad_company_blogs_keep_only_posts_about_ai():
    from types import SimpleNamespace
    from collectors.common import Watchlists
    from collectors.lab_blogs import about_ai
    ctx = SimpleNamespace(watch=Watchlists())
    ibm = {"name": "IBM", "filter": True}
    assert not about_ai(ctx, ibm, "How atomic clocks keep time", "IBM researchers explain timekeeping.")
    assert about_ai(ctx, ibm, "Granite 4 is a new open-weight model family", "")
    assert about_ai(ctx, {"name": "OpenAI"}, "Anything at all", "")   # AI-only labs are not filtered


def test_share_links_and_escaped_ampersands_match_the_plain_article_url():
    plain = "https://www.nytimes.com/2026/12/10/technology/jensen-huang-hearing.html"
    shared = plain + "?unlocked_article_code=1.W1E.xfB_.owtVIL6PfuGk&amp;smid=url-share"
    assert canonical_url(shared) == canonical_url(plain)
    assert canonical_url(plain + "?id=3&amp;page=2") == canonical_url(plain + "?id=3&page=2")
    assert canonical_url(plain + "?unlocked_article_code=x&amp%3Bsmid=url-share") == canonical_url(plain)


def _member(source, tier, publisher="", **raw):
    return {"source": source, "url": f"https://{source}.example/{publisher or tier}", "title": f"{source} {tier}",
            "summary": "", "raw": {"tier": tier, "publisher": publisher or source, **raw}}


def _cluster(*members, families=None):
    from pipeline.cluster import FAMILY
    return {"id": "c001", "members": list(members),
            "families": families or sorted({FAMILY.get(m["source"], "other") for m in members})}


def test_news_reported_stories_go_to_the_news_and_company_posts_to_their_own_section():
    from pipeline.score import pillar_of
    assert pillar_of(_cluster(_member("lab_blogs", "primary", "Anthropic"))) == "company"
    assert pillar_of(_cluster(_member("lab_blogs", "primary", "OpenAI"), _member("press_rss", "press", "BBC News"))) == "top"
    # A Hacker News link to a news article is the article: news.
    assert pillar_of(_cluster(_member("hn", "press", "theverge.com"))) == "top"
    # Videos, podcasts and social posts are talk, not reporting.
    assert pillar_of(_cluster(_member("podcasts", "social", "Podcast: Hard Fork"))) == "pulse"
    assert pillar_of(_cluster(_member("youtube", "press", "YouTube: Some Channel"), _member("lab_blogs", "primary"))) == "company"


def test_hype_counts_attention_across_channels_and_needs_a_real_headline():
    from pipeline.score import hype_of
    busy = _cluster(_member("press_rss", "press", "BBC News"), _member("press_rss", "press", "NPR"),
                    _member("bluesky", "social", "Bluesky @a", likes=500, reposts=100),
                    _member("hn", "social", "Hacker News", points=300, comments=120,
                            discussion_url="https://news.ycombinator.com/item?id=1"),
                    _member("podcasts", "social", "Podcast: Hard Fork"))
    quiet = dict(_cluster(_member("press_rss", "press", "BBC News")), id="c002")
    # Loud, but only a post's own words could name it: left out.
    post_only = dict(_cluster(_member("bluesky", "social", "Bluesky @b", likes=9000)), id="c003")
    # A post linking to an article: named by the article's own title and outlet.
    linked = dict(_cluster(_member("bluesky", "social", "Bluesky @c", likes=800, reposts=50,
                                   link_title="Op-ed title", links=["https://www.theguardian.com/x"])), id="c004")
    # A busy Ask HN thread: named by the thread's title.
    forum = dict(_cluster(_member("hn", "social", "Hacker News", points=400)), id="c005")
    hype = hype_of([quiet, post_only, linked, forum, busy], limit=5)
    assert [h["cluster_id"] for h in hype] == ["c001", "c004", "c005"]
    h = hype[0]
    assert h["signals"] == {"news_outlets": 2, "social_posts": 1, "social_engagement": 600, "hn_points": 300,
                            "hn_comments": 120, "podcast_episodes": 1}
    assert h["publisher"] == "BBC News" and h["discussion_url"].startswith("https://news.ycombinator.com/")
    by_id = {h["cluster_id"]: h for h in hype}
    assert (by_id["c004"]["title"], by_id["c004"]["publisher"]) == ("Op-ed title", "The Guardian")
    assert by_id["c005"]["publisher"] == "Hacker News"
    # A forum link post credited by its domain still shows the outlet's name.
    hn_link = dict(_cluster(_member("hn", "press", "npr.org", points=500)), id="c006")
    assert hype_of([hn_link], limit=1)[0]["publisher"] == "NPR"


def test_mastodon_trending_links_and_posts_count_as_mastodon_shares():
    from pipeline.score import hype_of
    c = _cluster(_member("press_rss", "press", "BBC News"),
                 _member("mastodon", "social", "Mastodon trending on mastodon.social", kind="trend", shares=30),
                 _member("mastodon", "social", "Mastodon @a@b.social", kind="post", likes=8, reposts=2))
    h = hype_of([c], limit=1)[0]
    assert h["signals"]["mastodon_shares"] == 31 and h["signals"]["social_engagement"] == 10
    assert h["channels"] == 2


def test_the_news_only_holds_press_reported_items():
    from types import SimpleNamespace
    from pipeline.draft import build_items, has_news
    ed = SimpleNamespace(id="2026-12-19-am")
    cands = [
        {"id": "c001", "score": 0.9, "topics": [], "members": [
            {"publisher": "Anthropic", "tier": "primary", "url": "https://anthropic.example/a", "source": "lab_blogs"}]},
        {"id": "c002", "score": 0.5, "topics": [], "members": [
            {"publisher": "OpenAI", "tier": "primary", "url": "https://openai.example/b", "source": "lab_blogs"},
            {"publisher": "BBC News", "tier": "press", "url": "https://bbc.example/b", "source": "press_rss"}]},
    ]
    drafted = [
        {"cluster_ids": ["c001"], "section": "top", "title": "Company post", "summary": "s", "source_ids": ["c001.1"]},
        {"cluster_ids": ["c002"], "section": "top", "title": "Reported", "summary": "s", "source_ids": ["c002.1"]},
    ]
    items, _ = build_items(ed, drafted, cands, {"top": 8, "company": 5}, [])
    by_title = {it["title"]: it for it in items}
    assert by_title["Company post"]["section"] == "company"
    # The editor cited only the company; the cluster's press source is added so it can stay in The News.
    assert by_title["Reported"]["section"] == "top" and has_news(by_title["Reported"]["sources"])
    assert [it["title"] for it in items if it["section"] == "top"] == ["Reported"]
    assert not has_news([{"tier": "press", "publisher": "Podcast: Hard Fork"}, {"tier": "press", "publisher": "YouTube: X"}])


def test_verifier_moves_unreported_items_out_of_the_news():
    from pipeline.verify import lead_ok
    assert lead_ok([{"tier": "press", "publisher": "NPR"}])
    assert not lead_ok([{"tier": "primary", "publisher": "Anthropic"}, {"tier": "social", "publisher": "Bluesky @a"}])


def test_hype_markdown_line():
    from pipeline.assemble import hype_line, hype_position
    assert hype_line({"news_outlets": 1, "hn_points": 1200, "podcast_episodes": 2}) == \
        "1 news outlet · 1,200 Hacker News points · 2 podcast episodes"
    assert hype_position([{"key": "top"}, {"key": "company"}, {"key": "research"}]) == 2


def test_headline_is_about_handles_clipped_titles():
    from pipeline.verify import headline_is_about
    assert headline_is_about("Former employees say OpenAI…", "Former employees say OpenAI and Anthropic prioritized")
    assert not headline_is_about("Something else", "Former employees say OpenAI")
    assert not headline_is_about("", "Anything")


def test_techmeme_front_page_counts_outlets_and_reactions():
    from collectors.techmeme import parse
    html = ('<DIV CLASS="clus"><CITE>A Writer / <A HREF="https://news.example/">News Co</A>:</CITE>'
            '<STRONG><A CLASS="ourh" HREF="https://news.example/a">OpenAI does a thing</A></STRONG>'
            '<SPAN CLASS="drhed">More:</SPAN>&nbsp;<span class="bls"><A HREF="https://b.example/x">B</A>, '
            '<A HREF="https://c.example/y">C</A></span>'
            '<SPAN CLASS="drhed">X:</SPAN>&nbsp;<span class="bls"><A HREF="https://x.com/u/status/11">@u</A>, '
            '<A HREF="https://x.com/v/status/12">@v</A></span>'
            '<SPAN CLASS="drhed">LinkedIn:</SPAN>&nbsp;<span class="bls"><A HREF="https://www.linkedin.com/posts/z">Z</A></span>'
            '</DIV>')
    [s] = parse(html)
    assert (s["outlet"], s["url"], len(s["more"]), len(s["x"]), len(s["linkedin"])) == \
        ("News Co", "https://news.example/a", 2, 2, 1)


def test_ainews_recap_bullets_keep_x_links_and_reddit_activity():
    from collectors.ainews import Bullets
    p = Bullets()
    p.feed('<h1>AI Twitter Recap</h1><ul><li><p><strong>Gemini Helium</strong> launched '
           '(<a href="https://x.com/a/status/1">a</a>, <a href="https://x.com/b/status/2">b</a>)</p>'
           '<ul><li>nested <a href="https://x.com/c/status/3">c</a></li></ul></li></ul>'
           '<h1>AI Reddit Recap</h1><ul><li><a href="https://www.reddit.com/r/LocalLLaMA/comments/abc/x/">'
           '<b>New model</b></a> (Activity: 1,204): details</li></ul>')
    tw, rd = p.bullets
    assert tw["section"] == "AI Twitter Recap" and len(tw["links"]) == 3 and "Gemini Helium" in "".join(tw["bold"])
    assert rd["section"] == "AI Reddit Recap" and "(Activity: 1,204)" in "".join(rd["text"])


def test_x_posts_cited_by_techmeme_and_ainews_count_once():
    from pipeline.score import hype_signals, hype_name
    members = [_member("press_rss", "press", "BBC News"),
               _member("techmeme", "social", "Techmeme front page", kind="techmeme", outlets=12,
                       x_ids=["1", "2"], linkedin_posts=1, outlet="News Co"),
               _member("ainews", "social", "AINews: AI Twitter Recap", kind="x_recap", x_ids=["2", "3"])]
    sig = hype_signals(members)
    assert (sig["x_posts"], sig["news_outlets"], sig["linkedin_posts"]) == (3, 12, 1)
    # No news report among the members: Techmeme's headline and outlet name it.
    name = hype_name(members[1:], {"hn_points": 150, "reddit_points": 300, "x_posts": 6})
    assert name[2] == "News Co" and name[3] == "techmeme"


def test_every_collector_module_is_in_the_configured_run_list():
    from pathlib import Path
    from pipeline import core
    listed = set(core.load_yaml(core.ROOT / "pipeline" / "config.yaml", {})["collect"]["collectors"])
    modules = {p.stem for p in (core.ROOT / "collectors").glob("*.py") if p.stem not in ("__init__", "common")}
    assert modules <= listed, f"collectors that never run: {sorted(modules - listed)}"


def test_agi_forecast_quantiles_from_yearly_markets():
    from datetime import date
    from pipeline.agi import make_cdf, quantile_date, row_for
    probs = {2025: 0.9, 2027: 0.2, 2028: 0.15, 2030: 0.6, 2035: 0.8}
    cdf = make_cdf(probs, date(2026, 6, 1))
    # past years dropped; a later year can't be less likely than an earlier one
    assert cdf == [(date(2027, 1, 1), 0.2), (date(2028, 1, 1), 0.2), (date(2030, 1, 1), 0.6), (date(2035, 1, 1), 0.8)]
    assert quantile_date(cdf, 0.4) == date(2029, 1, 1)  # halfway between 2028 and 2030
    assert quantile_date(cdf, 0.9) is None  # beyond the last market
    row = row_for(date(2026, 6, 1), probs)
    assert row["median"] == "2029-07-02" and row["p_before_2030"] == 0.6


def test_threads_link_follow_ups_and_skip_repos():
    from pipeline import threads
    def it(i, ed, title, ents=(), url="", typ="story"):
        return {"id": f"{ed}-{i:03d}", "edition": ed, "type": typ, "title": title, "entities": list(ents),
                "sources": [{"url": url, "tier": "press"}] if url else []}
    d1 = [it(1, "2026-12-10-am", "Nvidia CEO Jensen Huang faces US lawmakers over chip exports", ["Nvidia"]),
          it(2, "2026-12-10-am", "Meta launches Muse Video 2 model", ["Meta"]),
          it(3, "2026-12-10-am", "acme/agent: a fleet of bots", typ="project", url="https://github.com/acme/agent")]
    threads.link("2026-12-10-am", d1, [])
    d2 = [it(1, "2026-12-11-pm", "Lawmakers grill Jensen Huang again over Nvidia chip exports", ["Nvidia"]),
          it(2, "2026-12-11-pm", "Meta opens WhatsApp to rival chatbots in the UK", ["Meta"]),
          it(3, "2026-12-11-pm", "acme/agent: a fleet of bots", typ="project", url="https://github.com/acme/agent")]
    assert threads.link("2026-12-11-pm", d2, d1) == 1
    assert d2[0]["thread"] == {"started": "2026-12-10-am", "day": 2,
                               "earlier": [{"id": "2026-12-10-am-001", "edition": "2026-12-10-am",
                                            "title": d1[0]["title"]}]}
    assert "thread" not in d2[1] and "thread" not in d2[2]  # same company, different story; trending repo
    d3 = [it(1, "2026-12-13-am", "Different headline entirely", url="https://ft.com/x")]
    d2[0]["sources"] = [{"url": "https://www.ft.com/x?utm_source=rss", "tier": "press"}]
    threads.link("2026-12-13-am", d3, d1 + d2)
    assert d3[0]["thread"]["day"] == 4 and [e["edition"] for e in d3[0]["thread"]["earlier"]] == ["2026-12-10-am", "2026-12-11-pm"]


def test_trackers_coverage_matches_whole_model_names_only():
    from pipeline.trackers import coverage, untag
    items = [{"id": "a", "edition": "e", "title": "OpenAI launches GPT-6.3 Astra"},
             {"id": "b", "edition": "e", "title": "GPT-6.3 Astra-Mini beats its sibling"},
             {"id": "c", "edition": "e", "title": "gpt-6.3 astra review"}]
    assert [i["id"] for i in coverage("GPT-6.3 Astra", items)] == ["a", "c"]
    assert coverage("o3", items) == []  # too short to match safely
    assert untag("Anthropic #confident, Cursor #likely") == "Anthropic, Cursor"


def test_hype_gap_splits_loud_from_reported(tmp_path, monkeypatch):
    from datetime import date
    from pipeline import core, hypegap
    monkeypatch.setattr(core, "EDITIONS", tmp_path)
    ed = tmp_path / "2026-12-20-am"
    ed.mkdir()
    core.write_json(ed / "edition.json", {"status": "published", "hype": [
        {"title": "Ask HN: a busy thread", "url": "https://news.ycombinator.com/item?id=1", "publisher": "Hacker News",
         "signals": {"hn_points": 900}},
        {"title": "Reported and loud", "url": "https://www.bbc.co.uk/news/x", "publisher": "BBC News",
         "signals": {"news_outlets": 3, "social_posts": 4}},
    ]})
    core.write_jsonl(ed / "items.jsonl", [
        {"id": "2026-12-20-am-001", "section": "top", "title": "Quiet story",
         "sources": [{"url": "https://ft.com/a", "publisher": "Financial Times", "tier": "press"},
                     {"url": "https://bloomberg.com/a", "publisher": "Bloomberg", "tier": "press"}]},
        {"id": "2026-12-20-am-002", "section": "top", "title": "Single-outlet story",
         "sources": [{"url": "https://ft.com/b", "publisher": "Financial Times", "tier": "press"}]},
    ])
    gap = hypegap.build(date(2026, 12, 21), ["2026-12-20-am"])
    assert [h["title"] for h in gap["loud_unreported"]] == ["Ask HN: a busy thread"]
    assert [q["title"] for q in gap["reported_quiet"]] == ["Quiet story"]


def test_aggregator_links_to_a_research_org_or_a_blog_are_not_press(sandbox, monkeypatch):
    from datetime import timedelta

    from collectors import press_rss
    from collectors.common import Ctx, Watchlists

    ed = core.resolve_edition("pm", fresh=True)
    when = core.parse_iso(ed.window_end) - timedelta(hours=1)
    links = {"epoch": "https://epoch.ai/data-insights/laptop-open-models-eci-gap",
             "blog": "https://someone.substack.com/p/ai-agents-and-oversight",
             "news": "https://www.theguardian.com/technology/2026/dec/23/ai-chips",
             "other": "https://example-news.org/ai-model-launch"}
    entries = [{"title": f"AI model news {k}", "link": "https://www.techmeme.com/x",
                "summary": f'<a href="{u}">story</a>'} for k, u in links.items()]
    monkeypatch.setattr(press_rss, "read_feed", lambda ctx, url: entries)
    monkeypatch.setattr(press_rss, "entry_date", lambda e: when)
    ctx = Ctx(name="press_rss", edition=ed, window_start=core.parse_iso(ed.window_start),
              window_end=core.parse_iso(ed.window_end), watch=Watchlists())
    feed = {"name": "Techmeme", "url": "https://www.techmeme.com/feed.xml", "aggregator": True}
    tiers = {i["title"].rsplit(" ", 1)[1]: i["raw"]["tier"] for i in press_rss.collect_feeds(ctx, [feed], "press_rss")}
    assert tiers == {"epoch": "primary", "blog": "social", "news": "press", "other": "press"}


def _fake_kokoro(monkeypatch, tmp_path):
    """A stand-in for kokoro_onnx: records the voice each line was asked for and returns a short tone."""
    import sys
    import types

    import numpy as np

    calls = []

    class FakeKokoro:
        def __init__(self, model, voices):
            assert model.endswith("kokoro-v1.0.onnx") and voices.endswith("voices-v1.0.bin")

        def create(self, text, voice, speed, lang):
            calls.append({"text": text, "voice": voice, "speed": speed, "lang": lang})
            if not text.strip(" .,"):
                return np.zeros(0, dtype="float32"), 24000
            t = np.arange(int(24000 * 0.4)) / 24000
            return (0.1 * np.sin(2 * np.pi * 220 * t)).astype("float32"), 24000

    monkeypatch.setitem(sys.modules, "kokoro_onnx", types.SimpleNamespace(Kokoro=FakeKokoro))
    cache = tmp_path / "kokoro-cache"
    cache.mkdir()
    for name in ("kokoro-v1.0.onnx", "voices-v1.0.bin"):
        (cache / name).write_bytes(b"\0" * 1_100_000)
    monkeypatch.setenv("KOKORO_CACHE_DIR", str(cache))
    return calls


def test_kokoro_gives_each_host_its_own_voice_and_never_fails_on_an_empty_line(monkeypatch, tmp_path):
    import soundfile as sf

    from podcast.tts import KokoroAdapter, get_adapter

    calls = _fake_kokoro(monkeypatch, tmp_path)
    adapter = get_adapter({"provider": "kokoro"})
    assert isinstance(adapter, KokoroAdapter) and adapter.estimate_usd([{"text": "x" * 5000}]) == 0.0
    assert adapter.ext == "wav" and adapter.workers == 1
    a, b, beat = tmp_path / "a.wav", tmp_path / "b.wav", tmp_path / "c.wav"
    adapter.synth("Welcome to the show.", "A", a)
    adapter.synth("Thanks, and today is Tuesday.", "B", b)
    adapter.synth(".", "A", beat)
    assert [c["voice"] for c in calls] == ["af_heart", "am_michael", "af_heart"]
    assert calls[0]["speed"] == 1.05 and calls[0]["lang"] == "en-us"
    assert sf.info(str(a)).duration > 0.3 and 0.2 < sf.info(str(beat)).duration < 0.5   # silence, not an error
    assert adapter.describe()["voices"] == {"A": "af_heart", "B": "am_michael"}


def test_kokoro_leaves_audio_pending_when_the_package_or_model_is_missing(monkeypatch, tmp_path):
    import builtins
    import sys

    from podcast.tts import KokoroAdapter, TTSUnavailable

    monkeypatch.delitem(sys.modules, "kokoro_onnx", raising=False)
    real_import = builtins.__import__

    def no_kokoro(name, *a, **k):
        if name == "kokoro_onnx":
            raise ImportError("not installed")
        return real_import(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", no_kokoro)
    with pytest.raises(TTSUnavailable, match="not installed"):
        KokoroAdapter({})
    monkeypatch.setattr(builtins, "__import__", real_import)

    calls = _fake_kokoro(monkeypatch, tmp_path)           # package present, model files absent and not downloadable
    for f in (tmp_path / "kokoro-cache").iterdir():
        f.unlink()

    def no_network(*a, **k):
        raise __import__("requests").ConnectionError("offline")

    monkeypatch.setattr("podcast.tts.requests.get", no_network)
    with pytest.raises(TTSUnavailable, match="could not download"):
        KokoroAdapter({})
    assert calls == []


def test_weekly_cleanup_never_deletes_episodes_or_scripts(sandbox, monkeypatch):
    import importlib

    prune = importlib.import_module("scripts.prune")
    core.AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    old = "2024-01-05-am"                                       # far older than any retention would allow
    (core.AUDIO_DIR / f"{old}.mp3").write_bytes(b"x")
    core.write_json(core.EDITIONS / old / "edition.json", {"podcast": {"status": "ready"}})
    core.write_json(core.EDITIONS / old / "script.json", {"chapters": [1]})
    monkeypatch.setattr("sys.argv", ["prune"])
    monkeypatch.setattr(core, "is_dry_run", lambda: False)
    assert prune.main() == 0
    assert (core.AUDIO_DIR / f"{old}.mp3").exists() and (core.EDITIONS / old / "script.json").exists()
    assert core.read_json(core.EDITIONS / old / "edition.json")["podcast"]["status"] == "ready"


def test_a_rerun_sets_the_earlier_episode_aside_instead_of_overwriting_it(sandbox):
    from podcast import render

    class Ed:
        id, date = "2026-12-30-am", "2026-12-30"

    first, second = sandbox / "a.mp3", sandbox / "b.mp3"
    first.write_bytes(b"first take")
    second.write_bytes(b"second take")
    render.store(Ed, first, {"storage": "repo"})
    render.store(Ed, second, {"storage": "repo"})
    assert (core.AUDIO_DIR / "2026-12-30-am.mp3").read_bytes() == b"second take"
    kept = list((core.AUDIO_DIR / "superseded").glob("2026-12-30-am.*.mp3"))
    assert len(kept) == 1 and kept[0].read_bytes() == b"first take"


def test_release_storage_never_overwrites_an_earlier_episode_and_falls_back_to_the_repo(sandbox, monkeypatch):
    import subprocess
    from types import SimpleNamespace

    from podcast import render

    class Ed:
        id, date = "2026-12-30-pm", "2026-12-30"

    mp3 = sandbox / "ep.mp3"
    mp3.write_bytes(b"audio")
    ran = []
    existing = {"names": ""}

    def fake_run(cmd, **kw):
        ran.append(cmd)
        if cmd[:3] == ["gh", "release", "view"] and "--json" in cmd:
            return SimpleNamespace(returncode=0, stdout=existing["names"], stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(render.subprocess, "run", fake_run)
    monkeypatch.setattr(render.shutil, "which", lambda name: "/usr/bin/gh")
    monkeypatch.setattr(render.core, "is_dry_run", lambda: False)
    monkeypatch.setattr(render.core, "site_config", lambda: {"repo": "o/r"})
    cfg = {"storage": "release"}

    url = render.store(Ed, mp3, cfg)
    assert url == "https://github.com/o/r/releases/download/audio-2026-12/2026-12-30-pm.mp3"
    assert not any("--clobber" in c for c in ran)

    existing["names"] = "2026-12-30-pm.mp3\n"                     # the same edition is voiced again
    again = render.store(Ed, mp3, cfg)
    assert again != url and again.startswith("https://github.com/o/r/releases/download/audio-2026-12/2026-12-30-pm.2")

    def failing(cmd, **kw):
        raise subprocess.CalledProcessError(1, cmd)

    monkeypatch.setattr(render.subprocess, "run", failing)
    assert render.store(Ed, mp3, cfg) == "audio/2026-12-30-pm.mp3"   # the release failed: the file stays in the repository
    assert (core.AUDIO_DIR / "2026-12-30-pm.mp3").exists()


def test_episode_intro_is_the_low_synth_run(tmp_path):
    """The opening sound is built from code (no samples): a few seconds of mono audio at the episode's sample rate,
    audible and not clipped."""
    import wave
    from podcast import render
    dst = tmp_path / "intro.wav"
    render.make_intro(dst, 44100)
    with wave.open(str(dst), "rb") as w:
        assert w.getframerate() == 44100 and w.getnchannels() == 1
        seconds = w.getnframes() / w.getframerate()
        samples = w.readframes(w.getnframes())
    assert 3.0 < seconds < 4.5
    import array
    a = array.array("h"); a.frombytes(samples)
    peak = max(abs(x) for x in a) / 32768
    assert 0.1 < peak < 0.99
    outro = tmp_path / "outro.wav"
    render.make_outro(outro, 44100)
    with wave.open(str(outro), "rb") as w:
        assert w.getframerate() == 44100 and w.getnchannels() == 1
        assert 3.0 < w.getnframes() / w.getframerate() < 4.5
        tail = array.array("h"); tail.frombytes(w.readframes(w.getnframes()))
    assert abs(tail[-1]) < 300                      # it fades out instead of cutting off


def test_ai_statement_is_only_at_the_end_of_the_script():
    from podcast.script import AI_USE, enforce_ai_statement_at_end
    script = {"chapters": [
        {"title": "Intro", "lines": [
            {"speaker": "A", "text": "Welcome to The Context Window."},
            {"speaker": "B", "text": "A quick note: this show is generated automatically and voiced by AI."},
            {"speaker": "A", "text": "The headline today is about chips."}]},
        {"title": "Policy", "lines": [{"speaker": "A", "text": "A story about AI voices in ads."}]},
        {"title": "Sign-off", "lines": [
            {"speaker": "A", "text": "Sources are on the site."},
            {"speaker": "B", "text": "Thanks for listening."}]},
    ]}
    assert enforce_ai_statement_at_end(script) is True
    intro, middle, last = script["chapters"]
    assert not any(AI_USE.search(l["text"]) for l in intro["lines"]) and len(intro["lines"]) == 2
    assert len(middle["lines"]) == 1                               # stories are untouched
    texts = [l["text"] for l in last["lines"]]
    assert sum(bool(AI_USE.search(x)) for x in texts) == 1 and "thank" in texts[-1].lower()   # before the thanks
    assert enforce_ai_statement_at_end(script) is False            # a script that already follows the standard is left alone
