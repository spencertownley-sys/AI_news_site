"""Stage 6: audio. Writes the script if needed, voices it line by line, joins the
lines with a short intro and outro tone, normalises loudness, tags the MP3 with
ID3 chapters and records the result in the edition.

    python -m podcast.render --edition pm          # the edition being built
    python -m podcast.render --retry-pending       # editions still waiting for audio

Audio never blocks an edition: on a missing key, a quota error or an outage the
podcast is left "pending" and a later run tries again.
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
import wave
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

from pipeline import assemble, core, llm
from pipeline.core import log

from . import script as script_mod
from .tts import TTSUnavailable, get_adapter

FF = ["ffmpeg", "-nostdin", "-loglevel", "error", "-y"]


def load_config() -> dict:
    return core.load_yaml(core.ROOT / "podcast" / "config.yaml", {}) or {}


def to_wav(src: Path, dst: Path, rate: int) -> None:
    subprocess.run(FF + ["-i", str(src), "-ar", str(rate), "-ac", "1", "-c:a", "pcm_s16le", str(dst)], check=True)


def make_intro(dst: Path, rate: int) -> None:
    """The episode's opening sound: a fast, low, minor-key synth run (A2 E3 A3 C4 E4 C4 A3 E3) that settles on a
    held low A with a sub-bass swell. Synthesised from sine harmonics, so there are no samples or licences. A
    distorted, high-passed copy of the low end is mixed back in so phone speakers, which cannot play the
    sub-bass, still hear the notes."""
    def saw(f: float, det: float = 0.0) -> str:
        return "+".join(f"sin(2*PI*{f * (1 + det) * k:.4f}*t)/{k}" for k in range(1, 7))

    def stab(f: float, g: float = 0.7) -> str:
        return f"{g}*min(1,t*200)*exp(-9*t)*({saw(f)}+{saw(f, 0.01)})/3"

    notes = [(i * 0.125, stab(f), 0.5) for i, f in enumerate((110.0, 164.81, 220.0, 261.63, 329.63, 261.63, 220.0, 164.81))]
    notes.append((1.0, f"0.6*min(1,t*40)*exp(-1.1*t)*({saw(110.0)}+{saw(110.0, 0.006)})/3", 2.4))
    notes.append((1.0, "0.7*sin(PI*t/2.4)*sin(2*PI*55*t)", 2.4))
    inputs, parts = [], []
    for i, (start, expr, dur) in enumerate(notes):
        inputs += ["-f", "lavfi", "-i", f"aevalsrc='{expr}':d={dur}:s={rate}"]
        ms = int(start * 1000)
        parts.append(f"[{i}:a]adelay={ms}|{ms}[n{i}]")
    mix = "".join(f"[n{i}]" for i in range(len(notes)))
    graph = (";".join(parts) + f";{mix}amix=inputs={len(notes)}:normalize=0,lowpass=f=2200,"
             "aecho=0.8:0.55:90|170:0.32|0.18,asplit[dry][exc];"
             "[exc]volume=5,asoftclip=type=tanh,highpass=f=170,lowpass=f=1800,volume=0.5[har];"
             "[dry][har]amix=inputs=2:normalize=0,alimiter=limit=0.9,loudnorm=I=-18:TP=-2:LRA=7,"
             f"aresample={rate}[o]")
    subprocess.run(FF + inputs + ["-filter_complex", graph, "-map", "[o]", "-ar", str(rate), "-ac", "1",
                                  "-c:a", "pcm_s16le", str(dst)], check=True)


def make_sting(dst: Path, seconds: float, rate: int, notes: tuple[float, ...]) -> None:
    """A short three-note chime (sine tones, one after the other). No samples, no licences."""
    inputs, parts = [], []
    for i, f in enumerate(notes):
        inputs += ["-f", "lavfi", "-i", f"sine=frequency={f}:duration={seconds}"]
        fade = max(0.2, seconds * 0.45)
        parts.append(f"[{i}:a]afade=t=in:d=0.02,afade=t=out:st={seconds - fade:.2f}:d={fade:.2f},"
                     f"adelay={int(i * 250)}|{int(i * 250)},volume=0.24[n{i}]")
    mix = "".join(f"[n{i}]" for i in range(len(notes)))
    graph = ";".join(parts) + f";{mix}amix=inputs={len(notes)}:normalize=0,aresample={rate}[o]"
    subprocess.run(FF + inputs + ["-filter_complex", graph, "-map", "[o]", "-ar", str(rate), "-ac", "1",
                                  "-c:a", "pcm_s16le", str(dst)], check=True)


def read_frames(path: Path) -> bytes:
    with wave.open(str(path), "rb") as w:
        return w.readframes(w.getnframes())


def tag_mp3(path: Path, *, title: str, show: str, date: str, description: str, chapters: list[dict], duration: float,
            url: str) -> None:
    from mutagen.id3 import CHAP, COMM, CTOC, ID3, TALB, TCON, TDRC, TIT2, TPE1, WOAS, CTOCFlags

    tags = ID3()
    tags.add(TIT2(encoding=3, text=[title]))
    tags.add(TPE1(encoding=3, text=[show]))
    tags.add(TALB(encoding=3, text=[show]))
    tags.add(TDRC(encoding=3, text=[date]))
    tags.add(TCON(encoding=3, text=["Podcast"]))
    tags.add(COMM(encoding=3, lang="eng", desc="", text=[description]))
    if url:
        tags.add(WOAS(url=url))
    ids = [f"ch{i}" for i in range(len(chapters))]
    if ids:
        tags.add(CTOC(element_id="toc", flags=CTOCFlags.TOP_LEVEL | CTOCFlags.ORDERED, child_element_ids=ids,
                      sub_frames=[TIT2(encoding=3, text=["Chapters"])]))
        for i, ch in enumerate(chapters):
            end = chapters[i + 1]["start"] if i + 1 < len(chapters) else duration
            tags.add(CHAP(element_id=ids[i], start_time=int(ch["start"] * 1000), end_time=int(end * 1000),
                          start_offset=0xFFFFFFFF, end_offset=0xFFFFFFFF,
                          sub_frames=[TIT2(encoding=3, text=[ch["title"]])]))
    tags.save(str(path), v2_version=3)


def store(edition, mp3: Path, pcfg: dict) -> str:
    """Put the finished file where the site can serve it. Returns podcast.audio_url."""
    size_mb = mp3.stat().st_size / 1e6
    want_release = str(pcfg.get("storage", "repo")) == "release" or size_mb > float(pcfg.get("max_repo_mb", 25))
    repo = core.site_config().get("repo", "")
    if want_release and not core.is_dry_run() and shutil.which("gh") and repo:
        tag = f"audio-{edition.date[:7]}"
        try:
            if subprocess.run(["gh", "release", "view", tag, "-R", repo], capture_output=True).returncode != 0:
                subprocess.run(["gh", "release", "create", tag, "-R", repo, "--title", f"Podcast audio {edition.date[:7]}",
                                "--notes", "Episode audio for The Context Window. Uploaded automatically."],
                               check=True, capture_output=True)
            # A re-run never overwrites an earlier episode: if the file name is taken, the new take gets a new name.
            have = subprocess.run(["gh", "release", "view", tag, "-R", repo, "--json", "assets", "--jq",
                                   ".assets[].name"], capture_output=True, text=True, check=True).stdout.split()
            name = f"{edition.id}.mp3"
            if name in have:
                name = f"{edition.id}.{core.now_utc().strftime('%Y%m%dT%H%M%SZ')}.mp3"
                log(f"{edition.id}.mp3 already exists in the release; uploading this take as {name}", stage="audio")
            named = mp3.with_name(name)
            if named != mp3:
                shutil.copyfile(mp3, named)
            subprocess.run(["gh", "release", "upload", tag, str(named), "-R", repo], check=True, capture_output=True)
            return f"https://github.com/{repo}/releases/download/{tag}/{name}"
        except (subprocess.CalledProcessError, OSError) as e:
            log(f"release upload failed ({e}); keeping the file in the repository instead", stage="audio")
    core.AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    dest = core.AUDIO_DIR / f"{edition.id}.mp3"
    if dest.exists() and dest.read_bytes() != mp3.read_bytes():
        # A re-run of the same edition never overwrites an earlier episode: the old file is set aside, not lost.
        keep = core.AUDIO_DIR / "superseded"
        keep.mkdir(exist_ok=True)
        stamp = core.now_utc().strftime("%Y%m%dT%H%M%SZ")
        shutil.move(str(dest), str(keep / f"{edition.id}.{stamp}.mp3"))
        log(f"kept the earlier episode as superseded/{edition.id}.{stamp}.mp3", stage="audio")
    shutil.copyfile(mp3, dest)
    return f"audio/{edition.id}.mp3"


def set_podcast(edition, **fields) -> dict:
    meta, items = assemble.load(edition)
    pod = dict(meta.get("podcast") or {})
    pod.update(fields)
    meta["podcast"] = pod
    meta["cost"] = llm.Budget(edition.id).summary()
    assemble.save(edition, meta, items)
    return pod


def check_voice_key(pcfg: dict) -> None:
    """Dry runs voice the episode offline to save credits; this voices one short line with the real
    provider instead, so a dry run still shows whether the key works. Never fails the run."""
    import os
    provider = str(pcfg.get("provider", "elevenlabs")).lower()
    if provider == "kokoro":
        out = core.RAW / "voice-key-check.wav"
        out.parent.mkdir(parents=True, exist_ok=True)
        try:
            get_adapter(pcfg).synth("Testing.", "A", out)
            size = out.stat().st_size
            out.unlink(missing_ok=True)
            log(f"voice check: Kokoro voiced one word ({size} bytes)", stage="audio")
            core.job_summary(f"### Voice check\n\nKokoro works: one test word voiced ({size} bytes).")
        except Exception as e:  # noqa: BLE001 - a check must never stop the run
            log(f"voice check FAILED: {e}", stage="audio")
            core.job_summary(f"### Voice check\n\n**Kokoro check failed:** {e}")
        return
    if provider != "elevenlabs" or not os.environ.get("ELEVENLABS_API_KEY"):
        log("voice key check skipped: ELEVENLABS_API_KEY is not set", stage="audio")
        core.job_summary("### Voice key\n\n**ELEVENLABS_API_KEY is not set.**")
        return
    out = core.RAW / "voice-key-check.mp3"
    try:
        get_adapter(pcfg).synth("Testing.", "A", out)
        size = out.stat().st_size
        out.unlink(missing_ok=True)
        log(f"voice key check: ElevenLabs returned {size} bytes of audio for one word", stage="audio")
        core.job_summary(f"### Voice key\n\nElevenLabs key works: one test word voiced ({size} bytes).")
    except Exception as e:  # noqa: BLE001 - a key check must never stop the run
        log(f"voice key check FAILED: {e}", stage="audio")
        core.job_summary(f"### Voice key\n\n**ElevenLabs key check failed:** {e}")


def render_edition(edition, pcfg: dict) -> str:
    """Returns the podcast status it left behind: ready | pending | awaiting | skipped."""
    meta, items = assemble.load(edition)
    status = meta.get("status")
    if status not in ("verified", "published"):
        set_podcast(edition, status="skipped", reason=f"edition status is {status}")
        log(f"skipped: edition status is {status}", stage="audio")
        return "skipped"
    kinds = [str(k).lower() for k in (pcfg.get("editions") or ["am", "pm", "weekly"])]
    if edition.kind not in kinds:
        names = {"am": "Morning Brief", "pm": "Evening Edition", "weekly": "Weekly Roll-up"}
        only = " and ".join(names.get(k, k) for k in kinds) or "no edition"
        set_podcast(edition, status="skipped", reason=f"the podcast is made for the {only} only")
        log(f"skipped: no episode for this edition (podcast editions: {', '.join(kinds)})", stage="audio")
        return "skipped"
    if core.PAUSE_FILE.exists() and status != "published":
        set_podcast(edition, status="skipped", reason="publishing is paused")
        log("skipped: data/PAUSE is present", stage="audio")
        return "skipped"

    if str(pcfg.get("provider", "")).lower() == "notebooklm":
        from . import notebooklm   # the manual route: a source pack now, the audio uploaded later
        return notebooklm.prepare(edition, pcfg)

    offline = core.is_dry_run() or str(pcfg.get("provider", "")).lower() == "offline"
    try:
        outcome, reason = script_mod.write_script(edition, pcfg)
    except llm.BudgetExceeded as e:
        outcome, reason = "skipped", str(e)
    if outcome in ("skipped", "pending"):
        set_podcast(edition, status=outcome, reason=reason)
        log(f"{outcome}: {reason}", stage="audio")
        core.job_summary(f"### Audio\n\n**No audio ({outcome}):** {reason}")
        return outcome
    script = core.read_json(edition.dir / "script.json", {}) or {}
    lines = [dict(l, chapter=ci) for ci, ch in enumerate(script["chapters"]) for l in ch["lines"]]

    if offline and core.is_dry_run():
        check_voice_key(pcfg)
    try:
        adapter = get_adapter(pcfg, offline=offline)
        budget = llm.Budget(edition.id)
        estimate = adapter.estimate_usd(lines)
        budget.check(estimate, f"the {adapter.name} speech calls")
    except TTSUnavailable as e:
        set_podcast(edition, status="pending", reason=str(e))
        log(f"pending: {e}", stage="audio")
        core.job_summary(f"### Audio\n\n**Audio not generated:** {e}. The edition publishes without it and a later run retries.")
        return "pending"
    except llm.BudgetExceeded as e:
        set_podcast(edition, status="skipped", reason=str(e))
        log(f"skipped: {e}", stage="audio")
        return "skipped"

    acfg = pcfg.get("audio", {}) or {}
    rate = int(acfg.get("sample_rate", 24000))
    chars = sum(len(l["text"]) for l in lines)
    log(f"voicing {len(lines)} lines ({chars} characters, estimated ${estimate:.2f}) with {adapter.name}", stage="audio")
    with tempfile.TemporaryDirectory(prefix="tcw-audio-") as tmp:
        tmpdir = Path(tmp)

        def voice(i: int) -> None:
            raw = tmpdir / f"line{i:04d}.{adapter.ext}"
            prev_text = lines[i - 1]["text"] if i else ""
            next_text = lines[i + 1]["text"] if i + 1 < len(lines) else ""
            adapter.synth(lines[i]["text"], lines[i]["speaker"], raw, prev_text, next_text)
            to_wav(raw, tmpdir / f"line{i:04d}.pcm.wav", rate)

        workers = adapter.workers or int((pcfg.get("elevenlabs") or {}).get("concurrency", 3))
        try:
            with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
                list(pool.map(voice, range(len(lines))))
        except TTSUnavailable as e:
            billed = getattr(adapter, "chars_billed", 0)
            if billed:
                budget.record("elevenlabs", billed / max(chars, 1) * estimate, {"stage": "audio", "characters": billed,
                                                                                 "note": "partial; lines are cached"})
            set_podcast(edition, status="pending", reason=str(e))
            log(f"pending: {e}", stage="audio")
            core.job_summary(f"### Audio\n\n**Audio not generated:** {e}. The edition publishes without it and a later "
                             "run retries (finished lines are cached).")
            return "pending"
        billed = getattr(adapter, "chars_billed", 0)
        if billed:
            budget.record("elevenlabs", billed / max(chars, 1) * estimate, {"stage": "audio", "characters": billed})

        sting = float(acfg.get("sting_seconds", 2.0))
        chime = (523.25, 659.25, 783.99)          # C5, E5, G5, at the end
        make_intro(tmpdir / "intro.wav", rate)           # the low synth run that opens every episode
        make_sting(tmpdir / "outro.wav", sting, rate, chime)
        gap = b"\x00\x00" * int(rate * int(acfg.get("line_gap_ms", 220)) / 1000)
        chapter_gap = b"\x00\x00" * int(rate * int(acfg.get("chapter_gap_ms", 650)) / 1000)

        joined = tmpdir / "joined.wav"
        chapters, frames = [], 0
        with wave.open(str(joined), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(rate)

            def put(data: bytes) -> None:
                nonlocal frames
                out.writeframes(data)
                frames += len(data) // 2

            put(read_frames(tmpdir / "intro.wav"))
            put(gap)
            current = -1
            for i, line in enumerate(lines):
                if line["chapter"] != current:
                    if current >= 0:
                        put(chapter_gap)
                    current = line["chapter"]
                    chapters.append({"start": round(frames / rate, 1), "title": script["chapters"][current]["title"]})
                put(read_frames(tmpdir / f"line{i:04d}.pcm.wav"))
                put(gap)
            put(read_frames(tmpdir / "outro.wav"))
        if chapters:
            chapters[0]["start"] = 0.0

        mp3 = tmpdir / "episode.mp3"
        lufs = float(acfg.get("loudness_lufs", -16))
        subprocess.run(FF + ["-i", str(joined), "-af", f"loudnorm=I={lufs}:TP=-1.5:LRA=11", "-ar", str(rate), "-ac", "1",
                             "-c:a", "libmp3lame", "-b:a", str(acfg.get("bitrate", "48k")), str(mp3)], check=True)
        from mutagen.mp3 import MP3

        duration = round(MP3(str(mp3)).info.length, 1)
        show = (pcfg.get("show") or {}).get("title", "The Context Window")
        title = f"{edition.label}, {edition.title()}: {script.get('title') or meta.get('headline', '')}".strip(": ")
        description = script.get("description") or meta.get("headline", "")
        page = f"{core.site_config()['root']}/editions/{edition.id}/"
        tag_mp3(mp3, title=title, show=show, date=edition.date, description=description, chapters=chapters,
                duration=duration, url=page)
        size = mp3.stat().st_size
        audio_url = store(edition, mp3, pcfg)

    set_podcast(edition, status="ready", reason="", audio_url=audio_url, duration_seconds=duration, bytes=size,
                title=title, description=description, chapters=chapters, generated_at=core.to_iso(core.now_utc()),
                placeholder=bool(script.get("placeholder")) or adapter.name == "offline", **adapter.describe())
    log(f"ready: {duration / 60:.1f} min, {size / 1e6:.1f} MB, {len(chapters)} chapters -> {audio_url}", stage="audio")
    core.job_summary(f"### Audio\n\n{duration / 60:.1f} minutes, {size / 1e6:.1f} MB, {len(chapters)} chapters, "
                     f"provider `{adapter.name}`. Edition spend so far: ${llm.Budget(edition.id).spent():.2f}.")
    return "ready"


def pending_editions(pcfg: dict, skip: str = "") -> list:
    hours = float(pcfg.get("retry_pending_hours", 36))
    cutoff = core.now_utc() - timedelta(hours=hours)
    out = []
    for eid in core.list_edition_ids():
        if eid == skip:
            continue
        meta = core.read_json(core.EDITIONS / eid / "edition.json", {}) or {}
        when = core.parse_iso(meta.get("published_at"))
        kinds = pcfg.get("editions") or ["am", "pm", "weekly"]
        if (meta.get("podcast") or {}).get("status") == "pending" and meta.get("mode") != "digest" and when and when >= cutoff \
                and eid.rsplit("-", 1)[-1] in kinds:
            out.append(core.resolve_edition(eid))
    return out


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--retry-pending", action="store_true")
    known, _ = p.parse_known_args(argv)
    edition, _ = core.edition_from_args(argv, __doc__ or "")
    pcfg = load_config()
    if known.retry_pending:
        todo = pending_editions(pcfg)
        if not todo:
            log("no editions are waiting for audio", stage="audio")
        for ed in todo:
            log(f"retrying audio for {ed.id}", stage="audio")
            render_edition(ed, pcfg)
        return 0
    if not (edition.dir / "edition.json").exists():
        log(f"no edition at {edition.dir}; nothing to voice", stage="audio")
        return 0
    render_edition(edition, pcfg)
    return 0


if __name__ == "__main__":
    sys.exit(main())
