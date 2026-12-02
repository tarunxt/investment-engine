from __future__ import annotations

import datetime
import json
import math
import re

from openai import OpenAI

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
from app.domains.ai_providers.tools import web_search as web_search_tool
from app.domains.ai_providers.tools.public_queries import admitted_query
from app.domains.ai_providers.scorecard_output_limits import technical_record_output_limit
from app.domains.ai_providers.web_metadata import (
    extract_web_search_sources,
    merge_web_metadata,
)

PINNED_GPT_5_4_MINI = "gpt-5.4-mini-2026-03-17"

MODEL_PRICING_PER_1M_TOKENS = {
    "gpt-4o-mini": {
        "input": 0.15,
        "output": 0.60,
    },
    "gpt-4o": {
        "input": 2.50,
        "output": 10.00,
    },
    PINNED_GPT_5_4_MINI: {"input": 0.75, "cache_miss_input": 0.75, "cache_hit_input": 0.075, "output": 4.50},
}

SUPPORTED_MODELS = [
    "gpt-4.1",
    "gpt-4.1-mini",
    "gpt-4.1-nano",
    "gpt-4o",
    "gpt-4o-mini",
    "gpt-4.5-preview",
    "o4-mini",
    "o3",
    "o3-mini",
    PINNED_GPT_5_4_MINI,
]


class OpenAIProvider(BaseAIProvider):
    provider_name = "openai"

    supported_models = SUPPORTED_MODELS
    _max_tool_rounds = 8

    @classmethod
    def is_configured(cls) -> bool:
        return bool(settings.openai_api_key)

    def __init__(self) -> None:
        if not settings.openai_api_key:
            raise ValueError("OPENAI_API_KEY is not configured")

        self.client = OpenAI(
            **({"max_retries": 0} if budget_active() else {}),
            api_key=settings.openai_api_key,
        )

    def generate(
        self,
        *,
        prompt: str,
        model: str,
        threats: FrozenThreatsRequest | None = None,
    ) -> AIProviderResponse:
        if threats is not None:
            return self._generate_frozen_threats(prompt, model, threats)
        if self._requires_live_web_context(prompt):
            return self._generate_with_tools(prompt=prompt, model=model)

        return self._generate_simple(prompt=prompt, model=model)

    def _generate_frozen_threats(self, prompt: str, model: str,
                                 request: FrozenThreatsRequest) -> AIProviderResponse:
        client = self.client.with_options(max_retries=0, timeout=request.timeout_seconds)
        response = metered_call(
            client.responses.create, provider=self.provider_name, meter_model=model,
            phase="request", tariff_rates=MODEL_PRICING_PER_1M_TOKENS.get(model),
            instrumentation_scope="sdk_call_retries_disabled",
            model=model, instructions=FROZEN_THREATS_INSTRUCTIONS, input=prompt,
            tools=[], max_output_tokens=request.max_output_tokens,
            text={"format": {"type": "json_schema", "name": "threats_decisions",
                             "schema": request.schema, "strict": True}},
        )
        usage = getattr(response, "usage", None)
        tokens_in = getattr(usage, "input_tokens", 0) or 0
        tokens_out = getattr(usage, "output_tokens", 0) or 0
        return AIProviderResponse(
            content=(response.output_text or "").strip(), tokens_in=tokens_in, tokens_out=tokens_out,
            cost=self._estimate_cost(model=model, tokens_in=tokens_in, tokens_out=tokens_out),
            provider=self.provider_name, model=getattr(response, "model", None) or model,
            finish_reason=(getattr(getattr(response, "incomplete_details", None), "reason", None)
                           or getattr(response, "status", None)),
            provider_model=getattr(response, "model", None), request_id=getattr(response, "_request_id", None),
        )

    def _generate_simple(
        self,
        *,
        prompt: str,
        model: str,
    ) -> AIProviderResponse:

        record_limit = technical_record_output_limit(prompt)
        pinned_technical = (model == PINNED_GPT_5_4_MINI and "[TECHNICAL_V3]" in prompt
                            and "[STAGE2_SHARED_EVIDENCE_ONLY]" in prompt)
        scorecard_records = bool(record_limit) or is_rebalance_records_prompt(prompt) or pinned_technical
        client = self.client.with_options(max_retries=0) if scorecard_records else self.client
        scorecard_options = {
            "max_output_tokens": record_limit or 16384,
            "instrumentation_scope": "sdk_call_retries_disabled",
        } if scorecard_records else {}
        if pinned_technical:
            scorecard_options["reasoning"] = {"effort": "none"}
        response = metered_call(
            client.responses.create, provider=self.provider_name, meter_model=model,
            phase="request", tariff_rates=MODEL_PRICING_PER_1M_TOKENS.get(model),
            model=model,
            input=prompt,
            **scorecard_options,
        )

        usage = getattr(response, "usage", None)

        tokens_in = getattr(usage, "input_tokens", 0) or 0
        tokens_out = getattr(usage, "output_tokens", 0) or 0

        content = (response.output_text or "").strip()

        if not scorecard_records and self._requires_table_output(prompt) and not self._looks_like_markdown_table(content):
            needs_stock_recommendation_table = self._requires_stock_recommendation_output(prompt)
            minimum_rows = 5 if needs_stock_recommendation_table else 1
            rewrite = metered_call(
                self.client.responses.create, provider=self.provider_name, meter_model=model,
                phase="format_repair", tariff_rates=MODEL_PRICING_PER_1M_TOKENS.get(model),
                model=model,
                input=(
                    "Return ONLY one valid markdown table. "
                    "No preamble, no explanation, no code fences. "
                    f"Include header row, separator row, and at least {minimum_rows} data row"
                    f"{'' if minimum_rows == 1 else 's'}.\n\n"
                    f"Original user request:\n{prompt}\n\n"
                    f"Previous assistant output:\n{content}"
                ),
            )
            rewrite_usage = getattr(rewrite, "usage", None)
            tokens_in += getattr(rewrite_usage, "input_tokens", 0) or 0
            tokens_out += getattr(rewrite_usage, "output_tokens", 0) or 0
            rewritten = (rewrite.output_text or "").strip()
            if rewritten:
                content = rewritten

        return AIProviderResponse(
            content=content,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            cost=self._estimate_cost(
                model=model,
                tokens_in=tokens_in,
                tokens_out=tokens_out,
            ),
            provider=self.provider_name,
            model=model,
            web_search_used=False,
            web_search_queries=[],
            web_sources=[],
            finish_reason=(
                getattr(getattr(response, "incomplete_details", None), "reason", None)
                or getattr(response, "status", None)
            ) if scorecard_records else None,
            provider_model=getattr(response, "model", None) if scorecard_records else None,
            request_id=getattr(response, "_request_id", None) if scorecard_records else None,
        )

    def _generate_with_tools(
        self,
        *,
        prompt: str,
        model: str,
    ) -> AIProviderResponse:
        current_date = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
        messages: list[dict] = [
            {
                "role": "system",
                "content": (
                    "You have access to a web_search tool that fetches live information from the web. "
                    "When the user asks for current, latest, live, or fresh market context, you must use "
                    "the tool before finalizing the answer. Do not rely on stale training-data memory for "
                    "current prices, earnings dates, market breadth, or macro levels. "
                    "If search results are empty, generic, or weak, reformulate the query with the ticker/symbol, "
                    "official company or investor-relations wording, and event-specific keywords before concluding "
                    "that no data exists. Current UTC date: "
                    f"{current_date}."
                ),
            },
            {
                "role": "user",
                "content": prompt,
            },
        ]

        tokens_in = 0
        tokens_out = 0
        content = ""
        web_search_used = False
        web_search_queries: list[str] = []
        web_sources: list[str] = []

        for _round in range(self._max_tool_rounds):
            response = metered_call(
                self.client.chat.completions.create, provider=self.provider_name, meter_model=model,
                phase="request" if _round == 0 else "tool_round", tariff_rates=MODEL_PRICING_PER_1M_TOKENS.get(model),
                model=model,
                messages=messages,
                tools=web_search_tool.TOOL_DEFINITIONS,
                tool_choice="auto",
            )
            usage = getattr(response, "usage", None)
            tokens_in += getattr(usage, "prompt_tokens", 0) or getattr(usage, "input_tokens", 0) or 0
            tokens_out += getattr(usage, "completion_tokens", 0) or getattr(usage, "output_tokens", 0) or 0

            choices = getattr(response, "choices", []) or []
            if not choices:
                break

            message = choices[0].message
            tool_calls = getattr(message, "tool_calls", None) or []
            if not tool_calls:
                content = (getattr(message, "content", "") or "").strip()
                break

            messages.append(
                {
                    "role": "assistant",
                    "content": getattr(message, "content", "") or "",
                    "tool_calls": [
                        {
                            "id": tool_call.id,
                            "type": "function",
                            "function": {
                                "name": tool_call.function.name,
                                "arguments": tool_call.function.arguments,
                            },
                        }
                        for tool_call in tool_calls
                    ],
                }
            )

            for tool_call in tool_calls:
                arguments = self._safe_tool_arguments(tool_call.function.arguments)
                result = web_search_tool.execute(tool_call.function.name, arguments)
                query = admitted_query(result)
                web_search_used, web_search_queries, web_sources = merge_web_metadata(
                    web_search_used,
                    web_search_queries,
                    web_sources,
                    response_used=query is not None,
                    response_queries=[query] if isinstance(query, str) and query.strip() else None,
                    response_sources=extract_web_search_sources(result),
                )
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tool_call.id,
                        "content": result,
                    }
                )

        if not content:
            raise RuntimeError(f"{self.provider_name}/{model} returned empty output after tool-assisted generation")

        needs_table = self._requires_table_output(prompt)
        needs_stock_recommendation_table = self._requires_stock_recommendation_output(prompt)
        if needs_table and not self._looks_like_markdown_table(content):
            minimum_rows = 5 if needs_stock_recommendation_table else 1
            rewrite = metered_call(
                self.client.responses.create, provider=self.provider_name, meter_model=model,
                phase="format_repair", tariff_rates=MODEL_PRICING_PER_1M_TOKENS.get(model),
                model=model,
                input=(
                    "Return ONLY one valid markdown table. "
                    "No preamble, no explanation, no code fences. "
                    f"Include header row, separator row, and at least {minimum_rows} data row"
                    f"{'' if minimum_rows == 1 else 's'}.\n\n"
                    f"Original user request:\n{prompt}\n\n"
                    f"Previous assistant output:\n{content}"
                ),
            )
            rewrite_usage = getattr(rewrite, "usage", None)
            tokens_in += getattr(rewrite_usage, "input_tokens", 0) or 0
            tokens_out += getattr(rewrite_usage, "output_tokens", 0) or 0
            rewritten = (rewrite.output_text or "").strip()
            if rewritten:
                content = rewritten

        return AIProviderResponse(
            content=content,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            cost=self._estimate_cost(
                model=model,
                tokens_in=tokens_in,
                tokens_out=tokens_out,
            ),
            provider=self.provider_name,
            model=model,
            web_search_used=web_search_used,
            web_search_queries=web_search_queries,
            web_sources=web_sources,
        )

    @staticmethod
    def _requires_table_output(prompt: str) -> bool:
        text = (prompt or "").lower()
        return (
            "return only one markdown table" in text
            or OpenAIProvider._requires_stock_recommendation_output(prompt)
        )

    @staticmethod
    def _requires_stock_recommendation_output(prompt: str) -> bool:
        text = (prompt or "").lower()
        return "table columns:" in text or ("stock name" in text and "units to buy" in text)

    @staticmethod
    def _requires_live_web_context(prompt: str) -> bool:
        text = (prompt or "").lower()
        if "[stage2_shared_evidence_only]" in text:
            return False
        if "[enable_web_search]" in text:
            return True
        keywords = (
            "latest available market data",
            "latest market data",
            "latest available",
            "latest data",
            "latest news",
            "live price",
            "earnings updates",
            "market breadth",
            "sector rotation",
            "macro conditions",
            "institutional flow",
            "current portfolio",
            "current market",
            "today",
        )
        return any(keyword in text for keyword in keywords)

    @staticmethod
    def _looks_like_markdown_table(content: str) -> bool:
        lines = [line.strip() for line in (content or "").splitlines() if line.strip()]
        pipe_lines = [line for line in lines if line.count("|") >= 2]
        if len(pipe_lines) < 3:
            return False
        has_sep = any(re.fullmatch(r"\|?[\s:\-|\t]+\|?", line) for line in pipe_lines)
        return has_sep

    @staticmethod
    def _safe_tool_arguments(arguments: str | None) -> dict:
        if not arguments:
            return {}
        try:
            parsed = json.loads(arguments)
            return parsed if isinstance(parsed, dict) else {}
        except (json.JSONDecodeError, TypeError):
            return {}

    @staticmethod
    def _estimate_cost(
        *,
        model: str,
        tokens_in: int,
        tokens_out: int,
    ) -> float:

        pricing = MODEL_PRICING_PER_1M_TOKENS.get(model)

        if not pricing:
            return 0.0

        return round(
            (tokens_in / 1_000_000) * pricing["input"]
            + (tokens_out / 1_000_000) * pricing["output"],
            6,
        )

    @staticmethod
    def estimate_prompt_cost_usd(model: str, prompt: str) -> float:
        pricing = MODEL_PRICING_PER_1M_TOKENS.get(model, {"input": 0.15, "output": 0.60})
        prompt_tokens = max(1, math.ceil(len(prompt) / 4))
        expected_output_tokens = 1800
        return round(
            (prompt_tokens / 1_000_000) * pricing["input"]
            + (expected_output_tokens / 1_000_000) * pricing["output"],
            6,
        )
