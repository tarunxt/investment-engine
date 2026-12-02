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
    is_rebalance_records_prompt,
)
from app.domains.ai_providers.scorecard_output_limits import technical_record_output_limit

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
        record_limit = technical_record_output_limit(prompt)
        scorecard_records = threats is not None or bool(record_limit) or is_rebalance_records_prompt(prompt)
        client, options = self.client, {}
        if scorecard_records:
            options["instrumentation_scope"] = "sdk_call_retries_disabled"
        if threats is not None:
            client = client.with_options(max_retries=0, timeout=threats.timeout_seconds)
            options["system"] = FROZEN_THREATS_INSTRUCTIONS
            if model in {"claude-opus-4-7", "claude-sonnet-4-6"}:
                options["output_config"] = {"format": {"type": "json_schema", "schema": threats.schema}}
        elif scorecard_records:
            client = client.with_options(max_retries=0)
        response = metered_call(
            client.messages.create, provider=self.provider_name, meter_model=model,
            phase="request", tariff_rates=MODEL_PRICING_PER_1M_TOKENS.get(model),
            model=model,
            max_tokens=threats.max_output_tokens if threats is not None else (record_limit or 8096),
            messages=[
                {"role": "user", "content": prompt},
            ],
            **options,
        )

        text_blocks = (block.text for block in response.content if isinstance(block, TextBlock))
        if threats is not None:
            content = "".join(text_blocks)
        else:
            # Keep the historical prefill for older prompts.
            content = "\n".join(text_blocks) if scorecard_records else "{" + next(text_blocks, "")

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
            finish_reason=getattr(response, "stop_reason", None) if scorecard_records else None,
            provider_model=getattr(response, "model", None) if scorecard_records else None,
            request_id=getattr(response, "_request_id", None) if scorecard_records else None,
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
