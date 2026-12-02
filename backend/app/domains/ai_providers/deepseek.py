from __future__ import annotations

import datetime
import json
import logging
import math
import re

from openai import OpenAI

from app.domains.runs.spend_guard import budget_active
from app.domains.api_usage.metering import metered_call
from app.core.config import settings
from app.domains.api_usage.recorder import record_provider_usage_call
from app.domains.ai_providers.deepseek_billing import reported_cost_usd, tariff_rates
from app.domains.ai_providers.scorecard_output_limits import (
    REBALANCE_LEAN_OUTPUT_TOKENS,
    REBALANCE_LEAN_TIMEOUT_SECONDS,
    lean_rebalance_prompt,
    technical_record_output_limit,
)
from app.domains.ai_providers.base import (
    AIProviderResponse,
    BaseAIProvider,
    FROZEN_THREATS_INSTRUCTIONS,
    FrozenThreatsRequest,
    ProviderCallError,
    is_rebalance_records_prompt,
)
from app.domains.ai_providers.tools import web_search as web_search_tool
from app.domains.ai_providers.tools.public_queries import admitted_query
from app.domains.ai_providers.web_metadata import (
    extract_web_search_sources,
    merge_web_metadata,
)

logger = logging.getLogger("app")

SUPPORTED_MODELS = [
    "deepseek-v4-flash",
    "deepseek-v4-pro",
]

current_date = datetime.datetime.now().strftime("%Y-%m-%d")

_SYSTEM_MESSAGE: dict = {
    "role": "system",
    "content": (
        "You have access to a web_search tool that fetches live data from the internet. "
        "ALWAYS use it to get current stock prices, market indices, news, and any "
        "real-time information before making analysis or recommendations. "
        "Never rely on your training data for current prices or market levels. "
        f"Current date: {current_date}. "
        "After using tools, always produce a final answer in the exact format requested by the user."
    ),
}

_MAX_TOOL_ROUNDS = 8
_MAX_DSML_RECOVERY_SEARCHES = 4
_MAX_EMPTY_FINAL_RECOVERY_ATTEMPTS = 2
_DISABLE_TOOL_MARKER = "[STAGE2_SHARED_EVIDENCE_ONLY]"
_REBALANCE_MAX_COMPLETION_TOKENS = 8192
# DeepSeek counts generated reasoning against the same cap as final output.
_REBALANCE_MAX_THINKING_TOKENS = 2 * _REBALANCE_MAX_COMPLETION_TOKENS
_PAIR_LINES_MARKER = "[PAIR_RECORDS_V3]"


def _looks_like_tool_trace(text: str) -> bool:
    lowered = text.lower()
    return (
        "<| dsml" in lowered
        or "tool_calls" in lowered
        or "invoke name=" in lowered
        or "<| parameter name=" in lowered
    )


def _looks_like_valid_markdown_table(text: str) -> bool:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    pipe_lines = [line for line in lines if line.count("|") >= 2]
    if len(pipe_lines) < 3:
        return False
    has_separator = any(re.fullmatch(r"\|?[\s:\-|\t]+\|?", line) for line in pipe_lines)
    return has_separator


def _requires_markdown_table_output(prompt: str) -> bool:
    text = (prompt or "").lower()
    return (
        "return only one markdown table" in text
        or "return a valid markdown table" in text
        or "return only a markdown table" in text
        or "table columns:" in text
    )


def _requires_json_output(prompt: str) -> bool:
    text = (prompt or "").lower()
    json_markers = (
        "return strict json",
        "return only valid json",
        "return valid json",
        "return json only",
        "return strict json only",
        "json schema",
        "top-level \"markets\"",
        "do not include markdown",
    )
    return any(marker in text for marker in json_markers)


def _determine_output_kind(prompt: str) -> str:
    # This card validates independent JSON lines and salvages valid subsets itself.
    if _PAIR_LINES_MARKER in (prompt or "")[:180]:
        return "plain"
    if _requires_json_output(prompt):
        return "json"
    if _requires_markdown_table_output(prompt):
        return "markdown_table"
    return "plain"


def _extract_json_value_from_text(text: str) -> object | None:
    trimmed = (text or "").strip()
    if not trimmed:
        return None

    candidates: list[str] = []

    def register(candidate: str | None) -> None:
        if not candidate:
            return
        normalized = candidate.strip()
        if normalized and normalized not in candidates:
            candidates.append(normalized)

    for match in re.finditer(r"```(?:json)?\s*([\s\S]*?)```", trimmed, flags=re.IGNORECASE):
        register(match.group(1))
    register(trimmed)

    object_start = trimmed.find("{")
    object_end = trimmed.rfind("}")
    if object_start >= 0 and object_end > object_start:
        register(trimmed[object_start : object_end + 1])

    array_start = trimmed.find("[")
    array_end = trimmed.rfind("]")
    if array_start >= 0 and array_end > array_start:
        register(trimmed[array_start : array_end + 1])

    for candidate in candidates:
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            continue

    return None


def _normalize_json_output_text(text: str) -> str | None:
    parsed = _extract_json_value_from_text(text)
    if parsed is None:
        return None
    return json.dumps(parsed, ensure_ascii=False)


def _extract_dsml_web_search_calls(text: str) -> list[dict[str, int | str]]:
    calls: list[dict[str, int | str]] = []
    segments = re.findall(
        r'invoke name="web_search">(.*?)</[^>]*invoke>',
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    for segment in segments:
        query_match = re.search(
            r'parameter name="query"[^>]*>(.*?)</[^>]*parameter>',
            segment,
            flags=re.IGNORECASE | re.DOTALL,
        )
        if not query_match:
            continue
        query = " ".join(query_match.group(1).split()).strip()
        if not query:
            continue

        max_results = 5
        max_results_match = re.search(
            r'parameter name="max_results"[^>]*>(.*?)</[^>]*parameter>',
            segment,
            flags=re.IGNORECASE | re.DOTALL,
        )
        if max_results_match:
            digits = re.search(r"\d+", max_results_match.group(1))
            if digits:
                max_results = int(digits.group(0))
        calls.append({"query": query, "max_results": max(1, min(max_results, 8))})
    return calls


class DeepSeekProvider(BaseAIProvider):
    provider_name = "deepseek"
    supported_models = SUPPORTED_MODELS

    @classmethod
    def is_configured(cls) -> bool:
        return bool(settings.deepseek_api_key)

    def __init__(self) -> None:
        if not settings.deepseek_api_key:
            raise ValueError("DEEPSEEK_API_KEY is not configured")
        self.client = OpenAI(
            **({"max_retries": 0} if budget_active() else {}),
            api_key=settings.deepseek_api_key,
            base_url=settings.deepseek_api_base or "https://api.deepseek.com/v1",
        )

    def _recover_from_dsml_tool_trace(
        self,
        *,
        prompt: str,
        tool_trace: str,
        model: str,
        output_kind: str,
    ) -> tuple[str, dict[str, int], list[str], list[str], float]:
        empty_token_usage = self._token_usage_from_response_usage(None)
        search_calls = _extract_dsml_web_search_calls(tool_trace)
        if not search_calls:
            return tool_trace, empty_token_usage, [], [], 0.0

        search_payloads: list[dict[str, str | int]] = []
        search_queries: list[str] = []
        search_sources: list[str] = []
        seen_queries: set[str] = set()
        for call in search_calls:
            query = str(call["query"]).strip()
            if not query or query in seen_queries:
                continue
            seen_queries.add(query)
            result = web_search_tool.execute(
                "web_search",
                {
                    "query": query,
                    "max_results": int(call["max_results"]),
                },
            )
            admitted = admitted_query(result)
            if admitted is not None:
                search_queries.append(admitted)
                payload = json.loads(result)
                if payload.get("answer") or payload.get("results"):
                    search_sources.extend(extract_web_search_sources(result))
                    search_payloads.append({"query": admitted, "result": result})
            if len(seen_queries) >= _MAX_DSML_RECOVERY_SEARCHES:
                break

        if search_payloads:
            evidence_instruction = "Use only the collected search results for live web evidence."
            evidence = f"Collected search results JSON:\n{json.dumps(search_payloads, ensure_ascii=False)}"
        else:
            evidence_instruction = "No live search evidence is available. Disclose this limitation."
            evidence = "Do not infer current facts or invent sources."

        if output_kind == "json":
            recovery_instruction = (
                "Return ONLY valid JSON in the exact schema and shape requested by the user."
            )
        elif output_kind == "markdown_table":
            recovery_instruction = (
                "Return ONLY one valid markdown table with a header row, separator row, "
                "and at least 5 data rows in the exact format requested by the user."
            )
        else:
            recovery_instruction = (
                "Return the clean final answer immediately in the exact format requested by the user."
            )

        recovery_response = metered_call(
            self.client.chat.completions.create, provider=self.provider_name, meter_model=model,
            phase="recovery", tariff_rates=tariff_rates(model),
            model=model,
            messages=[
                {
                    "role": "system",
                    "content": (
                        f"{evidence_instruction} "
                        "Do not call tools. Do not output XML, DSML, or tool traces. "
                        f"{recovery_instruction}"
                    ),
                },
                {
                    "role": "user",
                    "content": (
                        f"Original user request:\n{prompt}\n\n"
                        "Return the final answer in the requested format.\n\n"
                        f"{evidence}"
                    ),
                },
            ],
            tool_choice="none",
        )
        usage = getattr(recovery_response, "usage", None)
        token_usage = self._token_usage_from_response_usage(usage)
        cost = self._record_response_usage(recovery_response, model, token_usage)
        choices = getattr(recovery_response, "choices", []) or []
        recovered = tool_trace
        if choices:
            recovered = (
                getattr(choices[0].message, "content", "") or ""
            ).strip() or tool_trace
        return recovered, token_usage, search_queries, search_sources, cost

    def _generate_scorecard_records(self, *, prompt: str, model: str, technical_limit: int | None) -> AIProviderResponse:
        # The scorecard worker validates individual NDJSON records, preserves
        # complete prefixes after truncation, and owns its bounded row repair.
        # Provider-side rewriting or automatic transport retries would spend
        # outside that retry budget and can overwrite valid lines.
        lean = lean_rebalance_prompt(prompt) and model in {"deepseek-v4-flash", "deepseek-v4-pro"}
        client_options = {"max_retries": 0}
        if lean:
            client_options["timeout"] = REBALANCE_LEAN_TIMEOUT_SECONDS
        client = self.client.with_options(**client_options)
        non_thinking = lean or technical_limit is not None or (
            settings.rebalance_deepseek_non_thinking and model == "deepseek-v4-flash"
        )
        options = {"extra_body": {"thinking": {"type": "disabled"}}} if non_thinking else {}
        rebalance_limit = _REBALANCE_MAX_COMPLETION_TOKENS if non_thinking else _REBALANCE_MAX_THINKING_TOKENS
        limit = technical_limit or (REBALANCE_LEAN_OUTPUT_TOKENS if lean else rebalance_limit)
        response = metered_call(
            client.chat.completions.create,
            provider=self.provider_name,
            meter_model=model,
            tariff_rates=tariff_rates(model),
            instrumentation_scope="sdk_call_retries_disabled",
            model=model,
            messages=[
                {"role": "system", "content": "Use only supplied evidence. Return newline-delimited JSON records."},
                {"role": "user", "content": prompt},
            ],
            tool_choice="none",
            max_tokens=limit,
            **options,
        )
        usage = getattr(response, "usage", None)
        token_usage = self._token_usage_from_response_usage(usage)
        cost = self._record_response_usage(response, model, token_usage)
        choice = response.choices[0] if response.choices else None
        return AIProviderResponse(
            content=(choice.message.content or "").strip() if choice else "",
            tokens_in=token_usage["tokens_in"],
            tokens_out=token_usage["tokens_out"],
            cost=cost,
            provider=self.provider_name,
            model=model,
            finish_reason=getattr(choice, "finish_reason", None),
            provider_model=getattr(response, "model", None),
            request_id=getattr(response, "_request_id", None) or getattr(response, "id", None),
            cache_hit_tokens=token_usage["cache_hit_tokens"],
            cache_miss_tokens=token_usage["cache_miss_tokens"],
            reasoning_tokens=self._usage_int(getattr(usage, "completion_tokens_details", None), "reasoning_tokens"),
            billing_source="provider_reported" if reported_cost_usd(usage) is not None else "catalog_estimate",
        )

    def generate(self, *, prompt: str, model: str,
                 threats: FrozenThreatsRequest | None = None) -> AIProviderResponse:
        if model not in self.supported_models:
            raise ProviderCallError(
                provider=self.provider_name,
                requested_model=model,
                actual_model=None,
                execution_phase="capability_check",
                safe_message=f"DeepSeek model '{model}' is not supported by this adapter.",
                retryable=False,
            )

        if threats is not None:
            return self._generate_frozen_threats(prompt, model, threats)
        technical_limit = technical_record_output_limit(prompt)
        if technical_limit or is_rebalance_records_prompt(prompt):
            return self._generate_scorecard_records(prompt=prompt, model=model, technical_limit=technical_limit)

        SYSTEM_MESSAGE = _SYSTEM_MESSAGE.copy()
        if _DISABLE_TOOL_MARKER in (prompt or ""):
            SYSTEM_MESSAGE["content"] = (
                "Use only the user-supplied structured evidence packet. "
                "Do not call tools or browse for additional evidence. "
                "Return the exact output format requested by the user."
            )
        # SYSTEM_MESSAGE["content"] = _SYSTEM_MESSAGE["content"].replace("{{current_date}}", current_date).replace("{{model}}", model)
        output_kind = _determine_output_kind(prompt)
        pair_lines = _PAIR_LINES_MARKER in (prompt or "")[:180]

        messages: list[dict] = [
            SYSTEM_MESSAGE,
            {"role": "user", "content": prompt},
        ]
        kwargs: dict = {"model": model, "messages": messages}
        tools_enabled = _DISABLE_TOOL_MARKER not in (prompt or "")
        if tools_enabled:
            kwargs["tools"] = web_search_tool.TOOL_DEFINITIONS
            kwargs["tool_choice"] = "auto"
        else:
            kwargs["tool_choice"] = "none"

        total_tokens_in = 0
        total_tokens_out = 0
        total_cost = 0.0
        content = ""
        web_search_used = False
        web_search_queries: list[str] = []
        web_sources: list[str] = []

        logger.info("DeepSeek generation started")
        for round_num in range(_MAX_TOOL_ROUNDS):
            response = metered_call(
                self.client.chat.completions.create, provider=self.provider_name, meter_model=model,
                phase="request" if round_num == 0 else "tool_round", tariff_rates=tariff_rates(model),
                **kwargs,
            )
            logger.info("DeepSeek response round %d received", round_num + 1)
            usage = getattr(response, "usage", None)
            token_usage = self._token_usage_from_response_usage(usage)
            total_cost += self._record_response_usage(response, model, token_usage)
            total_tokens_in += token_usage["tokens_in"]
            total_tokens_out += token_usage["tokens_out"]

            choices = getattr(response, "choices", []) or []
            if not choices:
                break

            message = choices[0].message
            tool_calls = getattr(message, "tool_calls", None)

            if pair_lines or not tool_calls:
                content = getattr(message, "content", "") or ""
                break

            logger.info(
                "DeepSeek tool calls round %d: %d",
                round_num + 1,
                len(tool_calls),
            )

            # Append assistant message with tool_calls as a plain dict.
            # reasoning_content must be echoed back when present (DeepSeek thinking mode).
            assistant_msg: dict = {
                "role": "assistant",
                "content": getattr(message, "content", None),
                "tool_calls": [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {
                            "name": tc.function.name,
                            "arguments": tc.function.arguments,
                        },
                    }
                    for tc in tool_calls
                ],
            }
            reasoning_content = getattr(message, "reasoning_content", None)
            if reasoning_content:
                assistant_msg["reasoning_content"] = reasoning_content
            messages.append(assistant_msg)

            # Execute each tool and append results
            for tc in tool_calls:
                try:
                    args = json.loads(tc.function.arguments)
                except (json.JSONDecodeError, TypeError):
                    args = {}
                if not isinstance(args, dict):
                    args = {}
                if tools_enabled:
                    result = web_search_tool.execute(tc.function.name, args)
                    query = admitted_query(result)
                else:
                    result = json.dumps({"answer": None, "results": [],
                                         "errors": ["Tools disabled for this request"]})
                    query = None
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
                        "tool_call_id": tc.id,
                        "content": result,
                    }
                )

            kwargs["messages"] = messages

        # If tool loop did not produce final content, force a final assistant turn
        # without tools so we don't silently return empty output.
        if not content and not pair_lines:
            # DeepSeek can occasionally return HTTP 200 with an empty choice/content,
            # especially after a tool round. Treat that as a transient provider
            # response and make bounded no-tool recovery attempts before handing the
            # job back to Celery's retry policy.
            for recovery_attempt in range(_MAX_EMPTY_FINAL_RECOVERY_ATTEMPTS):
                final_response = metered_call(
                    self.client.chat.completions.create, provider=self.provider_name, meter_model=model,
                    phase="empty_recovery", tariff_rates=tariff_rates(model),
                    model=model,
                    messages=messages
                    + [
                        {
                            "role": "system",
                            "content": (
                                "The previous generation returned no final content. "
                                "Do not call tools. Produce the complete final answer now "
                                "in the exact format requested by the user."
                            ),
                        }
                    ],
                    tool_choice="none",
                )
                final_usage = getattr(final_response, "usage", None)
                final_token_usage = self._token_usage_from_response_usage(final_usage)
                total_cost += self._record_response_usage(final_response, model, final_token_usage)
                total_tokens_in += final_token_usage["tokens_in"]
                total_tokens_out += final_token_usage["tokens_out"]
                final_choices = getattr(final_response, "choices", []) or []
                if final_choices:
                    content = (
                        getattr(final_choices[0].message, "content", "") or ""
                    ).strip()
                if content:
                    break
                logger.warning(
                    "DeepSeek returned empty final content on recovery attempt %d/%d",
                    recovery_attempt + 1,
                    _MAX_EMPTY_FINAL_RECOVERY_ATTEMPTS,
                )

        cleaned = content.strip()
        if tools_enabled and _looks_like_tool_trace(cleaned):
            (
                recovered,
                recovered_token_usage,
                recovered_queries,
                recovered_sources,
                recovered_cost,
            ) = self._recover_from_dsml_tool_trace(
                prompt=prompt,
                tool_trace=cleaned,
                model=model,
                output_kind=output_kind,
            )
            cleaned = recovered.strip()
            total_cost += recovered_cost
            total_tokens_in += recovered_token_usage["tokens_in"]
            total_tokens_out += recovered_token_usage["tokens_out"]
            web_search_used, web_search_queries, web_sources = merge_web_metadata(
                web_search_used,
                web_search_queries,
                web_sources,
                response_used=bool(recovered_queries or recovered_sources),
                response_queries=recovered_queries,
                response_sources=recovered_sources,
            )

        if output_kind == "json":
            normalized_json = _normalize_json_output_text(cleaned)
            if normalized_json is not None:
                cleaned = normalized_json

            needs_rewrite = _looks_like_tool_trace(cleaned) or normalized_json is None
            if needs_rewrite:
                rewrite_response = metered_call(
                    self.client.chat.completions.create, provider=self.provider_name, meter_model=model,
                    phase="format_repair", tariff_rates=tariff_rates(model),
                    model=model,
                    messages=[
                        {
                            "role": "system",
                            "content": (
                                "Convert the following assistant output into a clean final answer. "
                                "Return ONLY valid JSON that matches the user's requested schema. "
                                "No tool traces, no XML/DSML tags, no markdown, and no extra commentary."
                            ),
                        },
                        {"role": "user", "content": prompt},
                        {"role": "assistant", "content": cleaned},
                    ],
                    tool_choice="none",
                )
                rewrite_usage = getattr(rewrite_response, "usage", None)
                rewrite_token_usage = self._token_usage_from_response_usage(rewrite_usage)
                total_cost += self._record_response_usage(rewrite_response, model, rewrite_token_usage)
                total_tokens_in += rewrite_token_usage["tokens_in"]
                total_tokens_out += rewrite_token_usage["tokens_out"]
                rewrite_choices = getattr(rewrite_response, "choices", []) or []
                if rewrite_choices:
                    rewritten = (
                        getattr(rewrite_choices[0].message, "content", "") or ""
                    ).strip()
                    cleaned = _normalize_json_output_text(rewritten) or rewritten
        elif output_kind == "markdown_table":
            # Only the current declared stock contracts opt into deterministic
            # rendering. Unknown or invalid values still need the existing
            # repair path; no facts are synthesized merely to avoid a call.
            from app.domains.jobs.output_runtime import current_output_context, normalize_runtime_output

            output_context = current_output_context()
            deterministic = normalize_runtime_output(
                cleaned, fragment="[STOCK_TABLE_TOP_UP]" in prompt,
            )
            if deterministic is not None and deterministic.safe_to_replace:
                cleaned = deterministic.content
            needs_rewrite = _looks_like_tool_trace(
                cleaned
            ) or not _looks_like_valid_markdown_table(cleaned)
            if needs_rewrite:
                rewrite_response = metered_call(
                    self.client.chat.completions.create, provider=self.provider_name, meter_model=model,
                    phase="format_repair", tariff_rates=tariff_rates(model),
                    model=model,
                    messages=[
                        {
                            "role": "system",
                            "content": (
                                "Convert the following assistant output into a clean final answer. "
                                + (
                                    "Preserve all supplied rows and facts, and follow the exact columns and row coverage in the user's current request. "
                                    if output_context is not None
                                    else "Return ONLY a valid markdown table with proper header row, separator row, and 5 data rows. "
                                )
                                +
                                "No tool traces, no XML/DSML tags, no extra commentary."
                            ),
                        },
                        {"role": "user", "content": prompt},
                        {"role": "assistant", "content": cleaned},
                    ],
                    tool_choice="none",
                )
                rewrite_usage = getattr(rewrite_response, "usage", None)
                rewrite_token_usage = self._token_usage_from_response_usage(rewrite_usage)
                total_cost += self._record_response_usage(rewrite_response, model, rewrite_token_usage)
                total_tokens_in += rewrite_token_usage["tokens_in"]
                total_tokens_out += rewrite_token_usage["tokens_out"]
                rewrite_choices = getattr(rewrite_response, "choices", []) or []
                if rewrite_choices:
                    cleaned = (
                        getattr(rewrite_choices[0].message, "content", "") or ""
                    ).strip()
        elif not pair_lines and _looks_like_tool_trace(cleaned):
            rewrite_response = metered_call(
                self.client.chat.completions.create, provider=self.provider_name, meter_model=model,
                phase="format_repair", tariff_rates=tariff_rates(model),
                model=model,
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "Convert the following assistant output into a clean final answer. "
                            "Follow the original user request exactly. "
                            "No tool traces, no XML/DSML tags, and no extra commentary."
                        ),
                    },
                    {"role": "user", "content": prompt},
                    {"role": "assistant", "content": cleaned},
                ],
                tool_choice="none",
            )
            rewrite_usage = getattr(rewrite_response, "usage", None)
            rewrite_token_usage = self._token_usage_from_response_usage(rewrite_usage)
            total_cost += self._record_response_usage(rewrite_response, model, rewrite_token_usage)
            total_tokens_in += rewrite_token_usage["tokens_in"]
            total_tokens_out += rewrite_token_usage["tokens_out"]
            rewrite_choices = getattr(rewrite_response, "choices", []) or []
            if rewrite_choices:
                cleaned = (
                    getattr(rewrite_choices[0].message, "content", "") or ""
                ).strip()

        return AIProviderResponse(
            content=cleaned,
            tokens_in=total_tokens_in,
            tokens_out=total_tokens_out,
            cost=round(total_cost, 12),
            provider=self.provider_name,
            model=model,
            web_search_used=web_search_used,
            web_search_queries=web_search_queries,
            web_sources=web_sources,
        )

    def _generate_frozen_threats(self, prompt: str, model: str,
                                 request: FrozenThreatsRequest) -> AIProviderResponse:
        client = self.client.with_options(max_retries=0, timeout=request.timeout_seconds)
        response = metered_call(
            client.chat.completions.create, provider=self.provider_name, meter_model=model,
            phase="request", tariff_rates=tariff_rates(model),
            instrumentation_scope="sdk_call_retries_disabled",
            model=model,
            messages=[{"role": "system", "content": FROZEN_THREATS_INSTRUCTIONS},
                      {"role": "user", "content": prompt}],
            tool_choice="none", response_format={"type": "json_object"},
            max_tokens=request.max_output_tokens, extra_body={"thinking": {"type": "disabled"}},
        )
        token_usage = self._token_usage_from_response_usage(getattr(response, "usage", None))
        cost = self._record_response_usage(response, model, token_usage)
        choices = getattr(response, "choices", None) or []
        choice = choices[0] if choices else None
        message = getattr(choice, "message", None)
        finish_reason = getattr(choice, "finish_reason", None)
        if getattr(message, "tool_calls", None):
            # Unexpected tool calls are output failures for the scoped retry.
            content, finish_reason = "", "unexpected_tool_calls"
        else:
            content = getattr(message, "content", None) or ""
        return AIProviderResponse(
            content=content.strip(), tokens_in=token_usage["tokens_in"],
            tokens_out=token_usage["tokens_out"], cost=round(cost, 12),
            provider=self.provider_name, model=getattr(response, "model", None) or model,
            finish_reason=finish_reason,
            provider_model=getattr(response, "model", None), request_id=getattr(response, "_request_id", None),
        )

    @staticmethod
    def _usage_int(usage: object | None, field: str) -> int:
        value = getattr(usage, field, 0) if usage is not None else 0
        try:
            return max(0, int(value or 0))
        except (TypeError, ValueError):
            return 0

    @classmethod
    def _token_usage_from_response_usage(cls, usage: object | None) -> dict[str, int]:
        tokens_in = cls._usage_int(usage, "prompt_tokens")
        tokens_out = cls._usage_int(usage, "completion_tokens")
        cache_hit_tokens = cls._usage_int(usage, "prompt_cache_hit_tokens")
        cache_miss_tokens = cls._usage_int(usage, "prompt_cache_miss_tokens")

        # DeepSeek bills input tokens differently depending on context-cache hits.
        # Older or proxied responses may omit one/both cache fields; keep totals
        # consistent and conservatively treat unknown input tokens as cache misses.
        if cache_hit_tokens or cache_miss_tokens:
            known_input_tokens = cache_hit_tokens + cache_miss_tokens
            if tokens_in > known_input_tokens:
                cache_miss_tokens += tokens_in - known_input_tokens
            elif tokens_in == 0:
                tokens_in = known_input_tokens
        else:
            cache_miss_tokens = tokens_in

        return {
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,
            "cache_hit_tokens": cache_hit_tokens,
            "cache_miss_tokens": cache_miss_tokens,
        }

    def _record_response_usage(
        self,
        response: object,
        model: str,
        token_usage: dict[str, int],
    ) -> float:
        created = getattr(response, "created", None)
        occurred_at = None
        if isinstance(created, (int, float)):
            occurred_at = datetime.datetime.fromtimestamp(
                created, tz=datetime.timezone.utc
            )
        cost = reported_cost_usd(getattr(response, "usage", None))
        if cost is None:
            cost = self._estimate_cost(model=model, when=occurred_at, **token_usage)
        record_provider_usage_call(
            provider=self.provider_name,
            model=model,
            provider_request_id=str(getattr(response, "id", "") or "") or None,
            occurred_at=occurred_at,
            tokens_in=token_usage["tokens_in"],
            tokens_out=token_usage["tokens_out"],
            cache_hit_tokens=token_usage["cache_hit_tokens"],
            cache_miss_tokens=token_usage["cache_miss_tokens"],
            actual_cost=cost,
        )
        return cost

    @staticmethod
    def _estimate_cost(
        *,
        model: str,
        tokens_in: int,
        tokens_out: int,
        cache_hit_tokens: int = 0,
        cache_miss_tokens: int | None = None,
        when: datetime.datetime | None = None,
    ) -> float:
        pricing = tariff_rates(model, when)
        billable_cache_miss_tokens = (
            max(0, tokens_in - cache_hit_tokens)
            if cache_miss_tokens is None
            else cache_miss_tokens
        )
        return round(
            (cache_hit_tokens / 1_000_000) * pricing["cache_hit_input"]
            + (billable_cache_miss_tokens / 1_000_000) * pricing["cache_miss_input"]
            + (tokens_out / 1_000_000) * pricing["output"],
            12,
        )

    @staticmethod
    def estimate_prompt_cost_usd(model: str, prompt: str) -> float:
        pricing = tariff_rates(model)
        prompt_tokens = max(1, math.ceil(len(prompt) / 4))
        expected_output_tokens = 1800
        return round(
            (prompt_tokens / 1_000_000) * pricing["cache_miss_input"]
            + (expected_output_tokens / 1_000_000) * pricing["output"],
            6,
        )
