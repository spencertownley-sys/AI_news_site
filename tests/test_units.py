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
