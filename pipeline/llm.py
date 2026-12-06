"""Anthropic client wrapper with a per-edition spend cap.

Every call is priced before it is made (estimate) and after (actual usage).
The running total for an edition lives in data/raw/<edition>/cost.json so the
separate pipeline stages, and the ElevenLabs client, share one budget. A call
that would push the estimate past the cap raises BudgetExceeded and the run
stops.
"""
from __future__ import annotations

import json
from typing import Any

from . import core
from .core import log

BETA_FALLBACK = "server-side-fallback-2026-07-01"


class BudgetExceeded(RuntimeError):
    pass


class LLMUnavailable(RuntimeError):
    """No API key, or the API could not be reached / refused the credentials."""


class LLMRefused(LLMUnavailable):
    pass


# ------------------------------------------------------------------------ budget

class Budget:
    def __init__(self, edition_id: str):
        self.path = core.RAW / edition_id / "cost.json"
        cfg = core.pipeline_config()
        self.cap = float((cfg.get("budget") or {}).get("max_usd_per_edition", 5.0))
        self.prices = (cfg.get("anthropic") or {}).get("prices_per_mtok", {}) or {}

    def load(self) -> dict:
        return core.read_json(self.path, None) or {"anthropic_usd": 0.0, "elevenlabs_usd": 0.0, "calls": []}

    def spent(self) -> float:
        d = self.load()
        return float(d.get("anthropic_usd", 0)) + float(d.get("elevenlabs_usd", 0))

    def price(self, model: str) -> tuple[float, float]:
        if model in self.prices:
            p = self.prices[model]
            return float(p[0]), float(p[1])
        worst = max(self.prices.values(), key=lambda p: p[1], default=[8.0, 40.0])
        return float(worst[0]), float(worst[1])

    def check(self, estimate_usd: float, what: str) -> None:
        spent = self.spent()
        if spent + estimate_usd > self.cap:
            msg = (f"Budget stop before {what}: spent ${spent:.2f}, next call estimated at ${estimate_usd:.2f}, "
                   f"cap ${self.cap:.2f} per edition.")
            core.job_summary(f"**{msg}**")
            raise BudgetExceeded(msg)

    def record(self, provider: str, usd: float, detail: dict) -> None:
        d = self.load()
        key = f"{provider}_usd"
        d[key] = round(float(d.get(key, 0)) + usd, 4)
        d["total_usd"] = round(float(d.get("anthropic_usd", 0)) + float(d.get("elevenlabs_usd", 0)), 4)
        d.setdefault("calls", []).append({"provider": provider, "usd": round(usd, 4), **detail})
        core.write_json(self.path, d)

    def summary(self) -> dict:
        d = self.load()
        return {"anthropic_usd": round(float(d.get("anthropic_usd", 0)), 2),
                "elevenlabs_usd": round(float(d.get("elevenlabs_usd", 0)), 2),
                "total_usd": round(self.spent(), 2)}


# --------------------------------------------------------------------------- LLM

def available() -> bool:
    return bool(core.env("ANTHROPIC_API_KEY"))


def estimate_tokens(text: str) -> int:
    # Deliberately pessimistic (about 3 characters per token) so the cap errs low.
    return int(len(text) / 3.0) + 50


def call_json(
    *,
    edition_id: str,
    stage: str,
    system: str,
    user: str,
    schema: dict,
    max_tokens: int = 16000,
    expected_output_tokens: int = 6000,
) -> Any:
    """One structured-output call. Returns the parsed JSON object."""
    if not available():
        raise LLMUnavailable("ANTHROPIC_API_KEY is not set")
    import anthropic

    cfg = core.pipeline_config().get("anthropic", {}) or {}
    model = (cfg.get("models") or {}).get(stage, "claude-opus-5-5")
    effort = (cfg.get("effort") or {}).get(stage, "medium")
    budget = Budget(edition_id)
    p_in, p_out = budget.price(model)
    est_in = estimate_tokens(system) + estimate_tokens(user)
    estimate = (est_in * p_in + expected_output_tokens * p_out) / 1_000_000
    budget.check(estimate, f"the {stage} call")

    client = anthropic.Anthropic(max_retries=3, timeout=900.0)
    base = dict(
        model=model,
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": user}],
        output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
    )

    def run(use_fallbacks: bool):
        if use_fallbacks:
            # If a safety classifier declines, the API re-runs the request on a
            # fallback model inside the same call instead of failing the edition.
            with client.beta.messages.stream(**base, betas=[BETA_FALLBACK], fallbacks="default") as stream:
                return stream.get_final_message()
        with client.messages.stream(**base) as stream:
            return stream.get_final_message()

    try:
        try:
            message = run(True)
        except (anthropic.BadRequestError, anthropic.NotFoundError, TypeError) as e:
            # The fallback beta is optional; retry once without it before giving up.
            log(f"retrying without server-side fallbacks ({type(e).__name__}: {str(e)[:200]})", stage=stage)
            message = run(False)
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as e:
        raise LLMUnavailable(f"Anthropic rejected the API key: {e}") from e
    except anthropic.RateLimitError as e:
        raise LLMUnavailable(f"Anthropic rate limit after retries: {e}") from e
    except anthropic.APIStatusError as e:
        # Any other API error (bad request, overloaded, server error): the caller degrades
        # gracefully and the reason is surfaced in the job summary and the health record.
        raise LLMUnavailable(f"Anthropic API error {e.status_code}: {str(e)[:240]}") from e
    except anthropic.APIConnectionError as e:
        raise LLMUnavailable(f"Could not reach the Anthropic API: {e}") from e

    usage = message.usage
    tokens_in = (usage.input_tokens or 0) + (getattr(usage, "cache_read_input_tokens", 0) or 0) \
        + (getattr(usage, "cache_creation_input_tokens", 0) or 0)
    tokens_out = usage.output_tokens or 0
    cost = (tokens_in * p_in + tokens_out * p_out) / 1_000_000
    budget.record("anthropic", cost, {"stage": stage, "model": message.model, "input_tokens": tokens_in,
                                      "output_tokens": tokens_out, "stop_reason": message.stop_reason})
    log(f"{message.model}: {tokens_in} in / {tokens_out} out tokens, ${cost:.3f} (edition total ${budget.spent():.2f})",
        stage=stage)

    if message.stop_reason == "refusal":
        raise LLMRefused(f"the model declined the {stage} request")
    text = "".join(b.text for b in message.content if b.type == "text").strip()
    if message.stop_reason == "max_tokens":
        raise LLMUnavailable(f"the {stage} output was cut off at max_tokens={max_tokens}")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        try:
            return json.loads(text[start:end + 1])
        except json.JSONDecodeError as e:
            raise LLMUnavailable(f"the {stage} output was not valid JSON") from e
