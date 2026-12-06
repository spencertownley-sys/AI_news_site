"""Shared fixtures: an isolated data directory and a scripted stand-in for the model."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from pipeline import core, llm  # noqa: E402

EDITION_ID = "2026-03-10-pm"
NOW = "2026-03-11T00:05:00Z"   # 17:05 Pacific on March 10


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """Point every data path at a temp dir; no network, no keys, dry-run semantics."""
    data = tmp_path / "data"
    for name, value in {
        "DATA": data, "RAW": data / "raw", "EDITIONS": data / "editions", "STATE": data / "state",
        "AUDIO_DIR": data / "audio", "HEALTH_FILE": data / "health.json", "PAUSE_FILE": data / "PAUSE",
        "CACHE": tmp_path / "cache", "SITE_PUBLIC": tmp_path / "public", "SITE_DIST": tmp_path / "dist",
    }.items():
        monkeypatch.setattr(core, name, value)
    monkeypatch.setenv("TCW_NOW", NOW)
    monkeypatch.setenv("TCW_DRY_RUN", "1")
    for key in ("ANTHROPIC_API_KEY", "ELEVENLABS_API_KEY", "GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(core, "_env_loaded", True)
    real_config = core.pipeline_config()
    real_config.setdefault("verify", {})["fetch_sources"] = False
    monkeypatch.setattr(core, "pipeline_config", lambda: real_config)
    return tmp_path


def raw_item(source, n, title, summary, *, url=None, tier="press", publisher="Example News", topics=("models",),
             entities=("OpenAI",), **raw):
    return {
        "source": source, "id": f"{source}-{n}", "url": url or f"https://example.com/{source}/{n}",
        "author": raw.pop("author", ""), "published_at": "2026-03-10T20:00:00Z", "title": title, "summary": summary,
        "entities": list(entities), "topics": list(topics),
        "raw": {"tier": tier, "publisher": publisher, "relevance": 3, **raw},
    }


@pytest.fixture
def collected(sandbox):
    """A small, realistic set of collector output for one evening edition."""
    edition = core.resolve_edition(EDITION_ID, fresh=True)
    edition.raw_dir.mkdir(parents=True)
    core.save_edition_meta(edition)
    rows = {
        "lab_blogs": [
            raw_item("lab_blogs", 1, "Introducing Orion 2, our new reasoning model",
                     "Orion 2 scores 71.4 percent on the public benchmark and is available in the API today.",
                     url="https://openai.com/index/orion-2", tier="primary", publisher="OpenAI"),
        ],
        "press_rss": [
            raw_item("press_rss", 1, "OpenAI launches Orion 2 reasoning model",
                     "The company says Orion 2 is available to API customers starting today.",
                     url="https://www.theverge.com/ai/orion-2", publisher="The Verge"),
            raw_item("press_rss", 2, "Senate committee advances AI liability bill",
                     "A Senate committee voted 14 to 8 to advance a bill on AI liability.",
                     url="https://www.reuters.com/tech/ai-bill", publisher="Reuters", topics=("AI policy",),
                     entities=()),
        ],
        "arxiv": [
            raw_item("arxiv", 1, "Sparse attention routing for long-context transformers",
                     "We propose a routing method that cuts memory use by 40 percent on long inputs.",
                     url="https://arxiv.org/abs/2603.01234", tier="primary", publisher="arXiv", topics=("research",),
                     entities=()),
        ],
        "github_trending": [
            raw_item("github_trending", 1, "acme/agent-kit: a small toolkit for building agents",
                     "Toolkit for building tool-using agents.", url="https://github.com/acme/agent-kit",
                     tier="primary", publisher="GitHub", topics=("agents",), entities=(), stars=5200, stars_delta=900),
        ],
        "bluesky": [
            raw_item("bluesky", 1, "OpenAI launches Orion 2, its new reasoning model, in the API today",
                     "OpenAI launches Orion 2, its new reasoning model, in the API today. Traces are much shorter.",
                     url="https://bsky.app/profile/someone.bsky.social/post/abc", tier="social",
                     publisher="Bluesky", author="someone.bsky.social", likes=420, reposts=80),
        ],
    }
    statuses = []
    for name, items in rows.items():
        core.write_jsonl(edition.raw_dir / f"{name}.jsonl", items)
        statuses.append({"collector": name, "ok": True, "count": len(items), "error": "", "notes": []})
    statuses.append({"collector": "threads", "ok": True, "count": 0, "error": "",
                     "notes": ["THREADS_ACCESS_TOKEN is not set; skipping Threads."]})
    statuses.append({"collector": "reddit", "ok": True, "count": 0, "error": "",
                     "notes": ["r/x/hot: HTTP 403 for https://www.reddit.com/r/x/hot.json"]})
    core.write_json(edition.raw_dir / "_status.json", {"edition": edition.id, "total": 6, "collectors": statuses})
    return edition


class FakeModel:
    """Scripted replacement for llm.call_json. Records every call."""

    def __init__(self):
        self.calls: list[dict] = []
        self.verify_findings: list[list[dict]] = []   # popped per verify call
        self.bad_quote = False

    def __call__(self, *, edition_id, stage, system, user, schema, **_):
        self.calls.append({"stage": stage, "system": system, "user": user})
        props = schema["properties"]
        if "action" in props.get("items", {}).get("items", {}).get("properties", {}):   # repair call
            ids = [json.loads(line)["id"] for line in user.split("<items>\n")[1].split("\n</items>")[0].strip().splitlines()]
            return {"items": [{"id": i, "action": "revise", "title": "Revised title",
                               "summary": "Revised to match the sources.", "why_it_matters": "", "confidence": "reported"}
                              for i in ids]}
        if "headline" in props:
            cands = [json.loads(line) for line in user.split("<candidates>\n")[1].split("\n</candidates>")[0].strip().splitlines()]
            items = []
            for c in cands:
                text = c["sources"][0]["text"]
                summary = f"{c['sources'][0]['publisher']} says: {text}"
                if self.bad_quote and not items:
                    summary += ' The chief executive called it "the most important launch in our history".'
                items.append({
                    "cluster_ids": [c["id"]], "section": c["suggested_section"] if items else "top",
                    "type": "story", "title": c["sources"][0]["headline"], "summary": summary,
                    "why_it_matters": "It changes what developers can build.", "confidence": "confirmed",
                    "entities": c["entities"][:3], "topics": [], "source_ids": [s["id"] for s in c["sources"]][:3]})
            return {"headline": items[0]["title"], "sixty_second_read": [i["title"] for i in items[:3]], "items": items}
        if "findings" in props:
            return {"findings": self.verify_findings.pop(0) if self.verify_findings else [], "summary": "Checked."}
        if "chapters" in props:
            return {"title": "Orion 2 arrives", "description": "The evening's AI news in ten minutes.", "chapters": [
                {"title": "Intro", "lines": [
                    {"speaker": "A", "text": "This is The Context Window. [music] This show is generated automatically and voiced by AI."},
                    {"speaker": "B", "text": "Sources are linked on the site. Read more at https://example.com/x"}]},
                {"title": "Top stories", "lines": [
                    {"speaker": "A", "text": "OpenAI released Orion 2 today, according to the company's post."},
                    {"speaker": "B", "text": "It scores 71.4 percent on the public benchmark."}]},
                {"title": "Sign-off", "lines": [{"speaker": "A", "text": "That is the edition. See you next time."}]}]}
        raise AssertionError(f"unexpected stage {stage}")


@pytest.fixture
def fake_model(monkeypatch):
    model = FakeModel()
    monkeypatch.setattr(llm, "call_json", model)
    monkeypatch.setattr(llm, "available", lambda: True)
    return model
