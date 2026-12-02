import json
from types import SimpleNamespace
from unittest.mock import MagicMock

from anthropic.types import TextBlock
import httpx
import openai
import pytest

from app.domains.ai_providers import anthropic, deepseek
from app.domains.ai_providers.openai import OpenAIProvider


def scorecard_prompt(market):
    return (
        f"[INDEPENDENT_SCORECARD:{market}:rebalance:1375]\n"
        "[REBALANCE_RECORDS_V2]\n"
        "[STAGE2_SHARED_EVIDENCE_ONLY]\n"
        'Return newline-delimited records. Evidence contains the phrase "table columns:".'
    )


@pytest.mark.parametrize(("market", "use_cheaper_flash"), [("india", False), ("us", True)])
def test_deepseek_keeps_partial_ndjson_and_uses_one_bounded_request(monkeypatch, market, use_cheaper_flash):
    sent = []
    # Preserve good records even when the provider marks the last line truncated.
    content = '{"listing":"AAPL"}\n{"listing":"MSFT"'

    def reply(request):
        sent.append(json.loads(request.content))
        return httpx.Response(200, headers={"x-request-id": "req-scorecard"}, json={
            "id": "completion-scorecard",
            "object": "chat.completion",
            "created": 1796210000,
            "model": "deepseek-flash",
            "choices": [{
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "length",
            }],
            "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
        })

    monkeypatch.setattr(deepseek.settings, "rebalance_deepseek_non_thinking", use_cheaper_flash)
    with openai.OpenAI(
        api_key="test-key",
        base_url="https://provider.example/",
        http_client=httpx.Client(transport=httpx.MockTransport(reply)),
    ) as client:
        provider = deepseek.DeepSeekProvider()
        provider.client = client
        result = provider.generate(prompt=scorecard_prompt(market), model="deepseek-v4-flash")

    assert len(sent) == 1
    request = sent[0]
    assert request["tool_choice"] == "none"
    assert "tools" not in request and "response_format" not in request
    assert request["max_tokens"] == (8192 if use_cheaper_flash else 16384)
    assert request.get("thinking") == ({"type": "disabled"} if use_cheaper_flash else None)
    assert result.content == content
    assert (result.tokens_in, result.tokens_out) == (100, 50)
    assert (result.finish_reason, result.provider_model, result.request_id) == (
        "length", "deepseek-flash", "req-scorecard",
    )


def test_deepseek_scorecard_rate_limit_is_not_hidden_by_sdk_retry():
    sent = []

    def rate_limit(request):
        sent.append(request)
        return httpx.Response(429, json={"error": {"message": "rate limited"}})

    with openai.OpenAI(
        api_key="test-key",
        base_url="https://provider.example/",
        http_client=httpx.Client(transport=httpx.MockTransport(rate_limit)),
    ) as client:
        provider = deepseek.DeepSeekProvider()
        provider.client = client
        with pytest.raises(openai.RateLimitError):
            provider.generate(prompt=scorecard_prompt("india"), model="deepseek-v4-flash")
    assert len(sent) == 1


def test_deepseek_empty_rebalance_output_is_returned_for_worker_repair():
    provider = deepseek.DeepSeekProvider()
    client = MagicMock()
    provider.client = client
    client.with_options.return_value.chat.completions.create.return_value = SimpleNamespace(
        choices=[], usage=None, model="deepseek-flash",
    )
    result = provider.generate(prompt=scorecard_prompt("us"), model="deepseek-v4-flash")
    assert result.content == ""
    client.with_options.assert_called_once_with(max_retries=0)
    client.with_options.return_value.chat.completions.create.assert_called_once()
    client.chat.completions.create.assert_not_called()


def test_openai_preserves_rebalance_records_with_table_language_in_evidence():
    provider = OpenAIProvider()
    client = MagicMock()
    provider.client = client
    content = '{"listing":"AAPL"}\n{"listing":"MSFT"}'
    call = client.with_options.return_value.responses.create
    call.return_value = SimpleNamespace(
        output_text=content, usage=None, status="completed", model="gpt-4.1-nano",
    )
    result = provider.generate(prompt=scorecard_prompt("us"), model="gpt-4.1-nano")
    assert result.content == content
    assert result.finish_reason == "completed"
    assert result.provider_model == "gpt-4.1-nano"
    provider.client.with_options.assert_called_once_with(max_retries=0)
    call.assert_called_once()
    assert call.call_args.kwargs["max_output_tokens"] == 16384
    client.responses.create.assert_not_called()


def test_anthropic_preserves_first_record_and_multiple_text_blocks():
    provider = anthropic.AnthropicProvider()
    client = MagicMock()
    provider.client = client
    call = client.with_options.return_value.messages.create
    call.return_value = SimpleNamespace(
        content=[
            TextBlock(type="text", text='{"listing":"AAPL"}'),
            TextBlock(type="text", text='{"listing":"MSFT"}'),
        ],
        usage=SimpleNamespace(input_tokens=20, output_tokens=15),
        stop_reason="end_turn",
        model="claude-sonnet-4-6",
    )
    result = provider.generate(prompt=scorecard_prompt("us"), model="claude-sonnet-4-6")
    assert [json.loads(line)["listing"] for line in result.content.splitlines()] == ["AAPL", "MSFT"]
    assert result.finish_reason == "end_turn"
    call.assert_called_once()
