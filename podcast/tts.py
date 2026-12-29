"""Text-to-speech adapters.

The renderer only knows this interface:

    adapter.estimate_usd(lines)            -> float
    adapter.synth(text, speaker, out_path, previous_text="", next_text="")

`speaker` is "A" or "B". Adding a provider means adding one class here and a
branch in get_adapter(); nothing else in the pipeline changes. The NotebookLM
route is a manual one (podcast/notebooklm.py); its adapter here is only a placeholder.
"""
from __future__ import annotations

import hashlib
import subprocess
import threading
import time
from pathlib import Path

import requests

from pipeline import core
from pipeline.core import log

API = "https://api.elevenlabs.io"


class TTSUnavailable(RuntimeError):
    """Audio cannot be made right now (missing key, quota, outage). The edition still publishes."""


class Adapter:
    name = "base"
    ext = "mp3"          # what synth() writes; the renderer converts every line to WAV afterwards
    workers = None       # None: the renderer's default concurrency for hosted providers

    def estimate_usd(self, lines: list[dict]) -> float:
        return 0.0

    def synth(self, text: str, speaker: str, out_path: Path, previous_text: str = "", next_text: str = "") -> None:
        raise NotImplementedError

    def describe(self) -> dict:
        return {"provider": self.name}


class OfflineAdapter(Adapter):
    """No speech: a quiet tone per line, sized to the line's length. Costs nothing.
    Used for dry runs and tests so the whole audio path can be exercised without a key."""
    name = "offline"
    ext = "wav"
    workers = 1

    def synth(self, text, speaker, out_path, previous_text="", next_text=""):
        seconds = max(0.4, min(len(text.split()) / 2.6, 20.0))
        freq = 196 if speaker == "A" else 147
        subprocess.run(
            ["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
             f"sine=frequency={freq}:duration={seconds:.2f}", "-af", "volume=0.08", "-ar", "24000", "-ac", "1",
             str(out_path)], check=True)


class NotebookLMAdapter(Adapter):
    """Placeholder. To add it: turn the script (or the edition markdown) into one audio
    file, then return it from synth_episode(); render.py would skip the per-line path."""
    name = "notebooklm"

    def synth(self, *a, **k):
        raise TTSUnavailable("the NotebookLM adapter is not implemented; set provider: elevenlabs in podcast/config.yaml")


MODEL_BASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
MODEL_FILES = ("kokoro-v1.0.onnx", "voices-v1.0.bin")
KOKORO_VOICES = {"A": "af_heart", "B": "am_michael"}


class KokoroAdapter(Adapter):
    """Free speech that runs on the machine itself: Kokoro-82M (Apache 2.0) through kokoro-onnx.
    No account, key or per-use cost. The model files (about 350 MB) download once to the cache
    directory and are never committed. It needs `pip install -r requirements-podcast.txt` and ffmpeg."""
    name = "kokoro"
    ext = "wav"
    workers = 1          # one model in memory; the CPU is already the limit

    def __init__(self, cfg: dict):
        self.cfg = cfg.get("kokoro", {}) or {}
        self.voices = {**KOKORO_VOICES, **(self.cfg.get("voices") or {})}
        self.speed = float(self.cfg.get("speed", 1.05))
        self.lang = str(self.cfg.get("lang", "en-us"))
        where = core.env("KOKORO_CACHE_DIR") or self.cfg.get("cache_dir") or "~/.cache/kokoro-onnx"
        self.cache_dir = Path(str(where)).expanduser()
        self.lock = threading.Lock()
        self.engine = self._load()          # fail now, so a missing model leaves the audio "pending", not half-made

    def describe(self) -> dict:
        return {"provider": self.name, "model": "Kokoro-82M", "voices": dict(self.voices)}

    def _fetch_models(self) -> tuple[Path, Path]:
        base = str(self.cfg.get("model_url_base") or MODEL_BASE)
        names = tuple(self.cfg.get("model_files") or MODEL_FILES)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        for name in names:
            dest = self.cache_dir / name
            if dest.exists() and dest.stat().st_size > 1_000_000:
                continue
            log(f"downloading the Kokoro voice model file {name} (one time)", stage="audio")
            part = dest.with_suffix(dest.suffix + ".part")
            try:
                with requests.get(base + name, stream=True, timeout=(15, 120),
                                  headers={"User-Agent": "the-context-window/1.0"}) as r:
                    r.raise_for_status()
                    want = int(r.headers.get("Content-Length") or 0)
                    with part.open("wb") as fh:
                        for chunk in r.iter_content(1 << 20):
                            fh.write(chunk)
                if part.stat().st_size < 1_000_000 or (want and part.stat().st_size != want):
                    raise OSError(f"incomplete download ({part.stat().st_size} of {want or 'unknown'} bytes)")
                part.replace(dest)
            except (requests.RequestException, OSError) as e:
                part.unlink(missing_ok=True)
                raise TTSUnavailable(f"could not download the Kokoro voice model ({name}): {e}") from e
        return self.cache_dir / names[0], self.cache_dir / names[1]

    def _load(self):
        try:
            from kokoro_onnx import Kokoro
            import soundfile  # noqa: F401 - checked here so a missing install is one clear message
        except ImportError as e:
            raise TTSUnavailable("Kokoro is not installed (pip install -r requirements-podcast.txt)") from e
        model, voices = self._fetch_models()
        try:
            return Kokoro(str(model), str(voices))
        except Exception as e:  # noqa: BLE001 - a damaged model file is a reason to stop, not to crash the edition
            for f in (model, voices):
                f.unlink(missing_ok=True)    # re-downloaded on the next run
            raise TTSUnavailable(f"the Kokoro voice model would not load ({type(e).__name__}: {e})") from e

    def synth(self, text, speaker, out_path, previous_text="", next_text=""):
        import numpy as np
        import soundfile as sf

        voice = self.voices.get(speaker) or self.voices["A"]
        audio, rate = None, 24000
        for attempt in range(2):
            try:
                with self.lock:
                    audio, rate = self.engine.create(text, voice=voice, speed=self.speed, lang=self.lang)
                break
            except Exception as e:  # noqa: BLE001
                if attempt:
                    raise TTSUnavailable(f"Kokoro could not voice a line ({type(e).__name__}: {e})") from e
        if audio is None or len(audio) < 240:
            audio = np.zeros(int(rate * 0.3), dtype="float32")    # a line of only punctuation: a short beat, not a failure
        sf.write(str(out_path), audio, rate)


class ElevenLabsAdapter(Adapter):
    name = "elevenlabs"

    def __init__(self, cfg: dict):
        self.cfg = cfg.get("elevenlabs", {}) or {}
        self.hosts = cfg.get("hosts", {}) or {}
        self.key = core.env("ELEVENLABS_API_KEY")
        if not self.key:
            raise TTSUnavailable("ELEVENLABS_API_KEY is not set")
        self.model = self.cfg.get("model_id", "eleven_turbo_v2_5")
        self.models_left = [m for m in self.cfg.get("fallback_models", []) if m != self.model]
        self.voices = {k: (v or {}).get("voice_id", "") for k, v in self.hosts.items()}
        self.lock = threading.Lock()
        self.voices_resolved = False
        self.chars_billed = 0
        self.session = requests.Session()
        self.session.headers.update({"xi-api-key": self.key, "User-Agent": "the-context-window/1.0"})
        self.cache = core.CACHE / "tts"

    def describe(self) -> dict:
        return {"provider": self.name, "model": self.model, "voices": dict(self.voices)}

    def estimate_usd(self, lines):
        chars = sum(len(l["text"]) for l in lines)
        return chars / 1000.0 * float(self.cfg.get("usd_per_1k_chars", 0.15))

    # -- recovery helpers ------------------------------------------------------

    def _resolve_voices(self) -> None:
        """The configured voice ids are not in this account: pick two voices that are."""
        with self.lock:
            if self.voices_resolved:
                return
            self.voices_resolved = True
            r = self.session.get(f"{API}/v1/voices", timeout=30)
            if r.status_code != 200:
                raise TTSUnavailable(f"could not list ElevenLabs voices (HTTP {r.status_code})")
            voices = r.json().get("voices", [])
            if len(voices) < 2:
                raise TTSUnavailable("the ElevenLabs account has fewer than two voices available")
            by_name = {v.get("name", "").split(" ")[0].lower(): v for v in voices}
            picked: dict[str, dict] = {}
            for key, host in self.hosts.items():
                v = by_name.get(str((host or {}).get("voice_name", "")).lower())
                if v and v["voice_id"] not in {p["voice_id"] for p in picked.values()}:
                    picked[key] = v
            rest = [v for v in voices if v["voice_id"] not in {p["voice_id"] for p in picked.values()}]
            for key in self.hosts:
                if key not in picked:
                    other = {(p.get("labels") or {}).get("gender") for p in picked.values()}
                    choice = next((v for v in rest if (v.get("labels") or {}).get("gender") not in other), rest[0])
                    picked[key] = choice
                    rest.remove(choice)
            self.voices = {k: v["voice_id"] for k, v in picked.items()}
            log("configured voices were not available; using " +
                ", ".join(f"{k}={v.get('name')}" for k, v in picked.items()), stage="audio")

    def _next_model(self) -> bool:
        with self.lock:
            if not self.models_left:
                return False
            self.model = self.models_left.pop(0)
            log(f"switching ElevenLabs model to {self.model}", stage="audio")
            return True

    # -- synthesis -------------------------------------------------------------

    def synth(self, text, speaker, out_path, previous_text="", next_text=""):
        for attempt in range(8):
            voice, model = self.voices.get(speaker) or "", self.model
            key = hashlib.sha1(f"{voice}|{model}|{text}".encode()).hexdigest()
            cached = self.cache / f"{key}.mp3"
            if cached.exists() and cached.stat().st_size > 500:
                out_path.write_bytes(cached.read_bytes())
                return
            body = {"text": text, "model_id": model,
                    "voice_settings": self.cfg.get("voice_settings") or {"stability": 0.5, "similarity_boost": 0.75}}
            if previous_text:
                body["previous_text"] = previous_text[-300:]
            if next_text:
                body["next_text"] = next_text[:300]
            try:
                r = self.session.post(f"{API}/v1/text-to-speech/{voice}",
                                      params={"output_format": self.cfg.get("output_format", "mp3_44100_128")},
                                      json=body, timeout=120)
            except requests.RequestException as e:
                if attempt >= 3:
                    raise TTSUnavailable(f"ElevenLabs is unreachable: {type(e).__name__}") from e
                time.sleep(2 * (attempt + 1))
                continue
            if r.status_code == 200 and len(r.content) > 500:
                self.cache.mkdir(parents=True, exist_ok=True)
                cached.write_bytes(r.content)
                out_path.write_bytes(r.content)
                with self.lock:
                    self.chars_billed += len(text)
                return
            detail = ""
            try:
                d = r.json().get("detail")
                detail = (d.get("status", "") + " " + d.get("message", "")) if isinstance(d, dict) else str(d)
            except ValueError:
                detail = r.text[:200]
            low = detail.lower()
            if "quota" in low or r.status_code == 402:
                raise TTSUnavailable(f"ElevenLabs quota exceeded: {detail.strip()[:200]}")
            if r.status_code in (401, 403) and "voice" not in low and "model" not in low:
                raise TTSUnavailable(f"ElevenLabs rejected the API key (HTTP {r.status_code}): {detail.strip()[:200]}")
            if "voice" in low and not self.voices_resolved:
                self._resolve_voices()
                continue
            if r.status_code in (400, 422) and (previous_text or next_text):
                # Some models reject the context hints; they only smooth prosody, so drop them.
                previous_text = next_text = ""
                continue
            if r.status_code in (400, 404, 422) and self._next_model():
                continue
            if r.status_code == 429 or r.status_code >= 500:
                if attempt >= 4:
                    raise TTSUnavailable(f"ElevenLabs is busy (HTTP {r.status_code})")
                time.sleep(3 * (attempt + 1))
                continue
            raise TTSUnavailable(f"ElevenLabs error HTTP {r.status_code}: {detail.strip()[:200]}")
        raise TTSUnavailable("ElevenLabs did not return audio after several attempts")


def get_adapter(cfg: dict, offline: bool = False) -> Adapter:
    provider = "offline" if offline else str(cfg.get("provider", "elevenlabs")).lower()
    if provider == "offline":
        return OfflineAdapter()
    if provider == "kokoro":
        return KokoroAdapter(cfg)
    if provider == "notebooklm":
        return NotebookLMAdapter()
    return ElevenLabsAdapter(cfg)
