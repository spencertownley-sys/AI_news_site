"""The manual NotebookLM route, part 1: a source pack for each edition.

With `provider: notebooklm` in podcast/config.yaml nothing is voiced by this repository. Instead every
edition in `editions:` gets a pack in data/notebooklm/<edition id>/:

    source.md    the edition as plain text, to add to a NotebookLM notebook as a source
    prompt.txt   a short instruction to paste into NotebookLM's "Customize" box

and the edition's podcast is marked "awaiting" until an episode is uploaded (podcast/ingest.py).
"""
from __future__ import annotations

import re

from pipeline import core
from pipeline.core import log

PACK_DIR_NAME = "notebooklm"

DEFAULT_PROMPT = (
    "Two hosts give a calm, precise news briefing. Start with The News, then briefly cover what the companies "
    "announced, then what people are talking about. Say who reported each story, and keep confirmed, reported and "
    "unconfirmed claims apart. No hype, no speculation beyond the text. Do not read out links."
)

DISCLOSURE = ("This episode was generated with Google NotebookLM from the text of the edition; the hosts are "
              "synthetic voices, not real people.")


def pack_dir(edition_id: str):
    return core.DATA / PACK_DIR_NAME / edition_id


def source_text(markdown: str, label: str, date: str) -> str:
    """The edition as plain prose for NotebookLM: links become their text, the link list at the end goes."""
    text = markdown.split("\n## Sources", 1)[0]
    text = re.sub(r"\[([^\]]+)\]\((?:https?://|/)[^)\s]*\)", r"\1", text)   # [text](url) -> text
    text = re.sub(r"<[^>]+>", "", text)                                     # stray html
    text = re.sub(r"\A\s*# [^\n]*\n", "", text)                            # the edition's own title line
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return f"# The Context Window: {label}, {date}\n\n{text}\n"


def prepare(edition, pcfg: dict) -> str:
    """Write the pack and leave the episode 'awaiting' an upload. Returns the podcast status."""
    from .render import set_podcast   # imported here: render imports this module

    from pipeline import assemble

    if (assemble.load(edition)[0].get("mode")) == "digest":
        set_podcast(edition, status="skipped", reason="a headline digest has too little text for an episode")
        log("skipped: headline digest", stage="audio")
        return "skipped"
    md_path = edition.dir / "edition.md"
    if not md_path.exists():
        set_podcast(edition, status="skipped", reason="no edition text to build a NotebookLM source from")
        log("skipped: edition.md is missing", stage="audio")
        return "skipped"
    out = pack_dir(edition.id)
    out.mkdir(parents=True, exist_ok=True)
    (out / "source.md").write_text(source_text(md_path.read_text(encoding="utf-8"), edition.label, edition.date),
                                   encoding="utf-8")
    prompt = str((pcfg.get("notebooklm") or {}).get("prompt") or DEFAULT_PROMPT).strip()
    (out / "prompt.txt").write_text(prompt + "\n", encoding="utf-8")

    repo = core.site_config().get("repo", "")
    rel = f"data/notebooklm/{edition.id}"
    link = f"https://github.com/{repo}/blob/main/{rel}/source.md" if repo else rel
    reason = f"waiting for a NotebookLM episode: add data/audio/inbox/{edition.id}.mp3 (see README, 'Podcast')"
    set_podcast(edition, status="awaiting", reason=reason, provider="notebooklm")
    log(f"awaiting upload: NotebookLM source pack written to {rel}", stage="audio")
    core.job_summary(
        f"### Podcast: NotebookLM source ready\n\n"
        f"1. Open [{rel}/source.md]({link}) and copy its text (or download the file).\n"
        f"2. In NotebookLM, create a notebook, add it as a source (paste text), and generate an Audio Overview. "
        f"Paste `{rel}/prompt.txt` into the Customize box.\n"
        f"3. Download the audio and upload it to `data/audio/inbox/` in this repository (any file name; "
        f"`{edition.id}.mp3` is clearest). Files over 25 MB go on the `inbox` release instead. The site "
        f"publishes it within minutes.")
    return "awaiting"
