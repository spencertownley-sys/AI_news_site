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


def _item(title, section, rank, tiers, score=0.5):
    return {"title": title, "section": section, "type": core.SECTION_TYPE[section], "rank": rank, "score": score,
            "sources": [{"url": f"https://x/{title}/{i}", "publisher": f"P{i}", "tier": t} for i, t in enumerate(tiers)]}


def test_lead_prefers_a_news_reported_top_story():
    from pipeline.draft import promote_news_lead
    items = [_item("company post", "top", 0, ["primary"]), _item("reported", "top", 1, ["press", "press"])]
    lead = promote_news_lead(items)
    assert lead["title"] == "reported"
    assert min(items, key=lambda it: it["rank"])["title"] == "reported"


def test_lead_pulls_in_news_from_another_section_when_top_has_none():
    from pipeline.draft import promote_news_lead
    items = [_item("company post", "top", 0, ["primary"]), _item("repo", "projects", 1, ["press"], 0.9),
             _item("brief", "quick", 2, ["press", "press"], 0.8), _item("deal", "money", 3, ["press", "press"], 0.4)]
    lead = promote_news_lead(items)
    assert lead["title"] == "deal" and lead["section"] == "top" and lead["type"] == core.SECTION_TYPE["top"]
    assert lead["rank"] < 0


def test_lead_unchanged_when_already_reported_or_no_news_exists():
    from pipeline.draft import promote_news_lead
    assert promote_news_lead([_item("reported", "top", 0, ["press"]), _item("b", "top", 1, ["primary"])]) is None
    assert promote_news_lead([_item("company post", "top", 0, ["primary"]), _item("chat", "pulse", 1, ["press"])]) is None


def test_promoted_lead_must_meet_the_lead_sourcing_rule():
    from pipeline.draft import promote_news_lead
    one_outlet = _item("one outlet", "quick", 1, ["press", "social"], 0.9)
    two_outlets = _item("two outlets", "policy", 2, ["press", "press"], 0.3)
    items = [_item("company post", "top", 0, ["primary"]), one_outlet, two_outlets]
    assert promote_news_lead(items)["title"] == "two outlets"
    assert one_outlet["section"] == "quick"
    assert promote_news_lead([_item("company post", "top", 0, ["primary"]), _item("solo", "money", 1, ["press"])]) is None


def test_headline_is_about_handles_clipped_titles():
    from pipeline.verify import headline_is_about
    assert headline_is_about("Former employees say OpenAI…", "Former employees say OpenAI and Anthropic prioritized")
    assert not headline_is_about("Something else", "Former employees say OpenAI")
    assert not headline_is_about("", "Anything")
