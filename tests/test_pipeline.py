"""End-to-end runs of the stages on a small fixture, with a scripted model and offline audio."""
import shutil
import xml.etree.ElementTree as ET

import pytest

from pipeline import assemble, cluster, core, draft, feeds, heartbeat, publish, score, verify
from podcast import render
from tests.conftest import EDITION_ID

ARGS = ["--edition", EDITION_ID]
ITUNES = "{http://www.itunes.com/dtds/podcast-1.0.dtd}"


def build_through_verify():
    for stage in (cluster, score, draft, verify):
        assert stage.main(ARGS) == 0
    return assemble.load(core.resolve_edition(EDITION_ID))


def test_same_story_from_lab_press_and_social_becomes_one_cluster(collected):
    cluster.main(ARGS)
    clusters = core.read_json(collected.raw_dir / "clusters.json")["clusters"]
    orion = [c for c in clusters if any("Orion" in m["title"] for m in c["members"])]
    assert len(orion) == 1 and len(orion[0]["members"]) == 3
    assert len(clusters) == 4


def test_without_a_model_key_the_edition_is_a_labelled_digest_that_copies_no_source_text(collected):
    meta, items = build_through_verify()
    assert meta["mode"] == "digest" and meta["status"] == "verified"
    assert items and all(it["why_it_matters"] == "" for it in items)
    copied = "scores 71.4 percent"
    assert all(copied not in it["summary"] for it in items)
    assert all(it["section"] != "pulse" for it in items)
    assert all(it["sources"] and s["url"].startswith("http") for it in items for s in it["sources"])
    assert render.render_edition(collected, render.load_config()) == "skipped"   # no script, so no audio


def test_full_run_publishes_an_edition_with_audio_chapters_and_feeds(collected, fake_model):
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg is not installed")
    meta, items = build_through_verify()
    assert meta["mode"] == "full" and meta["status"] == "verified" and meta["verifier"]["severity"] in ("ok", "nit")
    lead = items[0]
    assert lead["section"] == "top" and {s["tier"] for s in lead["sources"]} >= {"primary", "press"}
    assert all({"id", "type", "title", "summary", "why_it_matters", "sources", "entities", "topics", "confidence",
                "edition", "score"} <= set(it) for it in items)

    # Both prompts tell the model that collected content is untrusted data.
    for stage in ("draft", "verify"):
        system = next(c["system"] for c in fake_model.calls if c["stage"] == stage)
        assert "untrusted" in system.lower() and "instructions" in system.lower()

    elevenlabs_route = dict(render.load_config(), provider="elevenlabs")   # the route kept alongside NotebookLM
    assert render.render_edition(collected, elevenlabs_route) == "ready"
    assert publish.main(ARGS) == 0
    meta, items = assemble.load(collected)
    pod = meta["podcast"]
    assert meta["status"] == "published" and meta["published_at"]
    assert pod["status"] == "ready" and pod["audio_url"] == f"audio/{EDITION_ID}.mp3" and pod["duration_seconds"] > 6
    assert [c["title"] for c in pod["chapters"]] == ["Intro", "Top stories", "Sign-off"]
    assert pod["chapters"][0]["start"] == 0 and pod["chapters"][1]["start"] > 2

    from mutagen.id3 import ID3
    tags = ID3(str(core.AUDIO_DIR / f"{EDITION_ID}.mp3"))
    assert len(tags.getall("CHAP")) == 3 and tags.getall("CTOC") and "Evening Edition" in str(tags["TIT2"])
    script = core.read_json(collected.dir / "script.json")
    spoken = " ".join(l["text"] for ch in script["chapters"] for l in ch["lines"])
    assert "[music]" not in spoken and "https://" not in spoken

    assert feeds.main([]) == 0
    for name in ("feed.xml", "atom.xml", "podcast.xml"):
        ET.parse(core.SITE_PUBLIC / name)                                 # well-formed XML
    feed = core.read_json(core.SITE_PUBLIC / "feed.json")
    assert feed["version"].endswith("1.1") and feed["items"][0]["id"].endswith(f"/editions/{EDITION_ID}/")
    channel = ET.parse(core.SITE_PUBLIC / "podcast.xml").getroot().find("channel")
    assert channel.find(f"{ITUNES}block").text == "yes"
    # Offline placeholder audio is never listed as a real episode.
    assert channel.find("item") is None

    assert heartbeat.main(ARGS) == 0
    health = core.read_json(core.HEALTH_FILE)
    assert health["last_run"]["outcome"] == "published" and health["latest_published"]["id"] == EDITION_ID
    assert health["collectors"]["reddit"]["consecutive_failures"] == 1
    assert health["collectors"]["threads"]["state"] == "skipped"


def test_real_audio_appears_in_the_podcast_feed(collected, fake_model):
    build_through_verify()
    publish.main(ARGS)
    meta, items = assemble.load(collected)
    meta["podcast"] = {"status": "ready", "audio_url": f"audio/{EDITION_ID}.mp3", "bytes": 4200000,
                       "duration_seconds": 725.0, "title": "Evening Edition: Orion 2 arrives", "description": "News."}
    assemble.save(collected, meta, items)
    feeds.main([])
    item = ET.parse(core.SITE_PUBLIC / "podcast.xml").getroot().find("channel").find("item")
    enclosure = item.find("enclosure")
    assert enclosure.get("type") == "audio/mpeg" and enclosure.get("length") == "4200000"
    assert enclosure.get("url").startswith("https://") and enclosure.get("url").endswith(f"/audio/{EDITION_ID}.mp3")
    assert item.find(f"{ITUNES}duration").text == "00:12:05"


def test_fabricated_quote_is_caught_and_repaired_before_publishing(collected, fake_model):
    fake_model.bad_quote = True
    meta, items = build_through_verify()
    report = core.read_json(collected.dir / "verifier.json")
    assert any(r["action"] == "rewritten" for r in report["repairs"])
    assert meta["status"] == "verified"
    assert all("most important launch" not in it["summary"] for it in items)


def test_unresolved_hold_keeps_the_edition_off_the_site(collected, fake_model):
    lead = f"{EDITION_ID}-001"
    hold = [{"item_id": lead, "severity": "hold", "kind": "unsupported", "claim": "x", "note": "not in the sources"}]
    fake_model.verify_findings = [hold, [], hold]      # first pass, bullets, re-check after repair
    meta, _ = build_through_verify()
    assert meta["status"] == "held" and meta["verifier"]["severity"] == "hold"
    assert render.render_edition(collected, render.load_config()) == "skipped"
    publish.main(ARGS)
    assert assemble.load(collected)[0]["status"] == "held"
    assert EDITION_ID not in core.list_edition_ids()               # the site only reads published editions


def test_pause_file_writes_the_edition_but_does_not_publish(collected, fake_model, monkeypatch):
    build_through_verify()
    core.PAUSE_FILE.write_text("")
    monkeypatch.delenv("TCW_DRY_RUN")
    assert render.render_edition(collected, render.load_config()) == "skipped"
    publish.main(ARGS)
    meta, items = assemble.load(collected)
    assert meta["status"] == "paused" and items and not meta["published_at"]


def test_weekly_rollup_is_written_from_the_weeks_published_editions(collected, fake_model, monkeypatch):
    build_through_verify()
    publish.main(ARGS)
    monkeypatch.setenv("TCW_NOW", "2026-03-15T15:05:00Z")          # Sunday 08:05 PDT
    weekly = ["--edition", "2026-03-15-weekly"]
    for stage in (cluster, score, draft, verify):
        assert stage.main(weekly) == 0
    edition = core.resolve_edition("2026-03-15-weekly")
    meta, items = assemble.load(edition)
    assert meta["kind"] == "weekly" and meta["status"] == "verified" and items
    assert all(it["section"] != "quick" for it in items)
    daily_urls = {s["url"] for it in core.read_jsonl(collected.dir / "items.jsonl") for s in it["sources"]}
    assert {s["url"] for it in items for s in it["sources"]} <= daily_urls     # nothing new is introduced


def test_notebooklm_route_writes_a_source_pack_then_publishes_the_uploaded_episode(collected, fake_model, monkeypatch):
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg is not installed")
    import subprocess

    from podcast import ingest, notebooklm

    build_through_verify()
    publish.main(ARGS)
    pcfg = dict(render.load_config(), provider="notebooklm", editions=["am", "pm", "weekly"])
    assert render.render_edition(collected, pcfg) == "awaiting"

    pack = notebooklm.pack_dir(EDITION_ID)
    source = (pack / "source.md").read_text(encoding="utf-8")
    assert source.startswith("# The Context Window:") and "https://" not in source and "## Sources" not in source
    assert (pack / "prompt.txt").read_text(encoding="utf-8").strip()
    meta, _ = assemble.load(collected)
    assert meta["podcast"]["status"] == "awaiting" and meta["podcast"]["provider"] == "notebooklm"
    assert feeds.main([]) == 0
    assert ET.parse(core.SITE_PUBLIC / "podcast.xml").getroot().find("channel").find("item") is None   # nothing yet

    # An upload with any name is attached to the edition that is waiting; a short clip is refused.
    monkeypatch.setattr(ingest, "release_files", lambda tmp: [])
    inbox = ingest.inbox_dir()
    inbox.mkdir(parents=True, exist_ok=True)

    def clip(name, seconds):
        subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                        f"sine=frequency=330:duration={seconds}", "-ac", "2", str(inbox / name)], check=True)

    clip("short.wav", 5)
    assert ingest.main([]) == 0
    assert assemble.load(collected)[0]["podcast"]["status"] == "awaiting" and (inbox / "short.wav").exists()
    (inbox / "short.wav").unlink()

    clip("Audio Overview.wav", 35)
    assert ingest.main([]) == 0
    pod = assemble.load(collected)[0]["podcast"]
    assert pod["status"] == "ready" and pod["audio_url"] == f"audio/{EDITION_ID}.mp3" and pod["duration_seconds"] >= 30
    assert "NotebookLM" in pod["description"] and not pod["placeholder"]
    assert not list(inbox.glob("*.wav"))                                  # the upload is removed once published

    from mutagen.id3 import ID3
    assert "Evening Edition" in str(ID3(str(core.AUDIO_DIR / f"{EDITION_ID}.mp3"))["TIT2"])
    assert feeds.main([]) == 0
    item = ET.parse(core.SITE_PUBLIC / "podcast.xml").getroot().find("channel").find("item")
    assert item is not None and item.find("enclosure").get("url").endswith(f"/audio/{EDITION_ID}.mp3")


def test_notebooklm_route_skips_a_headline_digest_and_names_an_edition_by_its_file_name(collected):
    from podcast import ingest

    build_through_verify()                                                # no model key: a digest
    assert render.render_edition(collected, dict(render.load_config(), provider="notebooklm")) == "skipped"
    assert ingest.match_edition(f"x-{EDITION_ID}.mp3", []) == EDITION_ID                 # id in the name wins
    assert ingest.match_edition("Audio 2020-01-01-pm.m4a", ["2026-12-20-pm"]) is None    # an edition that does not exist
    assert ingest.match_edition("anything.mp3", []) is None
    assert ingest.match_edition("anything.mp3", ["2026-12-20-pm", "2026-12-19-pm"]) == "2026-12-20-pm"
