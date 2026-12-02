from __future__ import annotations

import math

import anthropic
from anthropic.types import TextBlock

from app.domains.runs.spend_guard import budget_active
from app.domains.api_usage.metering import metered_call
from app.core.config import settings
from app.domains.ai_providers.base import (
    AIProviderResponse,
    BaseAIProvider,
    FROZEN_THREATS_INSTRUCTIONS,
    FrozenThreatsRequest,
)

MODEL_PRICING_PER_1M_TOKENS = {
    "claude-opus-4-7": {"input": 15.00, "output": 75.00},
    "claude-sonnet-4-6": {"input": 3.00, "output": 15.00},
}

SUPPORTED_MODELS = [
    "claude-opus-4-7",
    "claude-sonnet-4-6",
    "claude-3-7-sonnet-latest",
    "claude-3-5-sonnet-latest",
    "claude-3-5-haiku-latest",
    "claude-3-opus-latest",
    "claude-3-sonnet-20240229",
    "claude-3-haiku-20240307",
]


class AnthropicProvider(BaseAIProvider):
    provider_name = "anthropic"
    supported_models = SUPPORTED_MODELS

    @classmethod
    def is_configured(cls) -> bool:
        return bool(settings.anthropic_api_key)

    def __init__(self) -> None:
        if not settings.anthropic_api_key:
            raise ValueError("ANTHROPIC_API_KEY is not configured")
        self.client = anthropic.Anthropic(
            api_key=settings.anthropic_api_key,
            **({"max_retries": 0} if budget_active() else {}),
        )

    def generate(self, *, prompt: str, model: str,
                 threats: FrozenThreatsRequest | None = None) -> AIProviderResponse:
        client, options = self.client, {}
        if threats is not None:
            client = client.with_options(max_retries=0, timeout=threats.timeout_seconds)
            options["system"] = FROZEN_THREATS_INSTRUCTIONS
            if model in {"claude-opus-4-7", "claude-sonnet-4-6"}:
                options["output_config"] = {"format": {"type": "json_schema", "schema": threats.schema}}
        response = metered_call(
            client.messages.create, provider=self.provider_name, meter_model=model,
            phase="request", tariff_rates=MODEL_PRICING_PER_1M_TOKENS.get(model),
            model=model,
            max_tokens=threats.max_output_tokens if threats is not None else 8096,
            messages=[
                {"role": "user", "content": prompt},
            ],
            **options,
        )

        if threats is not None:
            content = "".join(b.text for b in response.content if isinstance(b, TextBlock))
        else:
            raw = next((b.text for b in response.content if isinstance(b, TextBlock)), "")
            content = "{" + raw  # restore the prefill character Anthropic strips from the reply

        usage = response.usage
        tokens_in = getattr(usage, "input_tokens", 0) or 0
        tokens_out = getattr(usage, "output_tokens", 0) or 0

        return AIProviderResponse(
            content=content.strip(),
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            cost=self._estimate_cost(
                model=model,
                tokens_in=tokens_in,
                tokens_out=tokens_out,
            ),
            provider=self.provider_name,
            model=(getattr(response, "model", None) or model) if threats is not None else model,
            finish_reason=getattr(response, "stop_reason", None) if threats is not None else None,
        )

    @staticmethod
    def _estimate_cost(*, model: str, tokens_in: int, tokens_out: int) -> float:
        pricing = MODEL_PRICING_PER_1M_TOKENS.get(model, {"input": 3.00, "output": 15.00})
        return round(
            (tokens_in / 1_000_000) * pricing["input"]
            + (tokens_out / 1_000_000) * pricing["output"],
            6,
        )

    @staticmethod
    def estimate_prompt_cost_usd(model: str, prompt: str) -> float:
        pricing = MODEL_PRICING_PER_1M_TOKENS.get(model, {"input": 3.00, "output": 15.00})
        prompt_tokens = max(1, math.ceil(len(prompt) / 4))
        expected_output_tokens = 1800
        return round(
            (prompt_tokens / 1_000_000) * pricing["input"]
            + (expected_output_tokens / 1_000_000) * pricing["output"],
            6,
        )
