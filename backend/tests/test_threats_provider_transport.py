import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import anthropic
import httpx
import pytest
from openai import OpenAI, RateLimitError

from app.domains.ai_providers.anthropic import AnthropicProvider
from app.domains.ai_providers.deepseek import DeepSeekProvider
from app.domains.ai_providers.gemini import GeminiProvider
from app.domains.ai_providers.openai import OpenAIProvider
from app.domains.jobs.output_sources import scorecard_batch_for_job
from app.domains.jobs.threats_worker import request_for_batch, validate_response


@pytest.fixture(params=[("india", "india", "NSE:AAA"), ("indmoney_us", "us", "NASDAQ:AAA")])
def batch(request):
    portfolio, market, listing = request.param
    job = SimpleNamespace(auto_rebalance_portfolio=portfolio, request_context_json={
        "kind": "equity_output_sources_v1",
        "market": market,
        "scorecard_batch": {
            "kind": "equity_scorecard_batch_v1",
            "card": "threats", "threat_protocol": 1,
            "listings": [listing], "threat_targets": {listing: ["C1", "C2"]},
        },
    })
    return scorecard_batch_for_job(job)


def test_deepseek_frozen_tools_and_repairs_cannot_run(batch, monkeypatch):
    recorded = []

    def upstream(request):
        recorded.append(json.loads(request.content))
        return httpx.Response(200, json={
            "id": "threat_fixture", "model": "deepseek-flash",
            "choices": [{"message": {"content": " ", "role": "assistant"}, "finish_reason": "length"}],
            "usage": {"prompt_tokens": 42, "completion_tokens": 3, "total_tokens": 45},
        })

    with httpx.Client(transport=httpx.MockTransport(upstream)) as http:
        provider = DeepSeekProvider.__new__(DeepSeekProvider)
        provider.client = OpenAI(api_key="fixture", base_url="https://unit-test.invalid/v1", http_client=http)
        monkeypatch.setattr(provider, "_record_response_usage", lambda *args: 0.001)
        opts = request_for_batch(batch)
        result = provider.generate(prompt="[ENABLE_WEB_SEARCH] Return today's data and a table", model="deepseek-v4-flash", threats=opts)
    assert len(recorded) == 1
    body = recorded[0]
    assert body["tool_choice"] == "none" and "tools" not in body
    assert body["thinking"] == {"type": "disabled"}
    assert body["response_format"] == {"type": "json_object"}
    assert body["max_tokens"] == opts.max_output_tokens
    assert result.finish_reason == "length" and result.content == "" and result.tokens_in == 42
    assert result.model == "deepseek-flash" and not result.web_search_used


def test_openai_frozen_uses_one_strict_request(batch):
    recorded = []

    def upstream(request):
        recorded.append(json.loads(request.content))
        return httpx.Response(200, json={"id": "resp_fixture", "status": "incomplete",
                                         "incomplete_details": {"reason": "max_output_tokens"}, "output": []})

    with httpx.Client(transport=httpx.MockTransport(upstream)) as http:
        provider = OpenAIProvider.__new__(OpenAIProvider)
        provider.client = OpenAI(api_key="fixture", base_url="https://unit-test.invalid/v1", http_client=http)
        opts = request_for_batch(batch)
        response = provider.generate(prompt="Today's data. Return only one Markdown table.",
                                     model="gpt-4o-mini", threats=opts)
    assert len(recorded) == 1
    assert recorded[0]["tools"] == []
    assert recorded[0]["max_output_tokens"] == opts.max_output_tokens
    assert recorded[0]["text"]["format"] == {"type": "json_schema", "name": "threats_decisions",
                                             "schema": opts.schema, "strict": True}
    assert response.finish_reason == "max_output_tokens"


def test_deepseek_frozen_429_does_not_retry_inside_transport(batch):
    calls = []

    def upstream(request):
        calls.append(request)
        return httpx.Response(429, headers={"retry-after": "0"},
                              json={"error": {"message": "fixture quota"}})

    with httpx.Client(transport=httpx.MockTransport(upstream)) as http:
        provider = DeepSeekProvider.__new__(DeepSeekProvider)
        provider.client = OpenAI(api_key="fixture", base_url="https://unit-test.invalid/v1", http_client=http)
        opts = request_for_batch(batch)
        with pytest.raises(RateLimitError):
            provider.generate(prompt="Frozen evidence", model="deepseek-v4-flash", threats=opts)
    assert len(calls) == 1


def test_anthropic_frozen_output_does_not_prepend_extra_opening_brace(batch):
    recorded = []

    def upstream(request):
        recorded.append(json.loads(request.content))
        return httpx.Response(200, json={
            "id": "fixture", "type": "message", "role": "assistant", "model": "claude-sonnet-4-6",
            "stop_reason": "end_turn", "content": [{"type": "text", "text": '{"records":[]}'}],
            "usage": {"input_tokens": 42, "output_tokens": 3},
        })

    with httpx.Client(transport=httpx.MockTransport(upstream)) as http:
        provider = AnthropicProvider.__new__(AnthropicProvider)
        provider.client = anthropic.Anthropic(api_key="fixture", base_url="https://unit-test.invalid", http_client=http)
        opts = request_for_batch(batch)
        response = provider.generate(prompt="JSON decisions", model="claude-sonnet-4-6", threats=opts)
    assert len(recorded) == 1
    assert "tools" not in recorded[0]
    assert recorded[0]["output_config"]["format"] == {"type": "json_schema", "schema": opts.schema}
    assert json.loads(response.content) == {"records": []}


def test_gemini_frozen_uses_one_tool_free_key_with_json_schema(batch, monkeypatch):
    provider = GeminiProvider.__new__(GeminiProvider)
    provider._api_keys = ["fixture-first", "fixture-second"]
    stream = MagicMock(return_value=[SimpleNamespace(text='{"records":[]}',
        candidates=[SimpleNamespace(finish_reason="STOP")], model_version="actual-fixture-model")])
    make_client = MagicMock(return_value=SimpleNamespace(models=SimpleNamespace(generate_content_stream=stream)))
    monkeypatch.setattr("app.domains.ai_providers.gemini._client_for_key", make_client)
    opts = request_for_batch(batch)
    response = provider.generate(prompt="Today's data", model="gemini-2.5-flash", threats=opts)
    make_client.assert_called_once_with("fixture-first", single_request_timeout=opts.timeout_seconds)
    stream.assert_called_once()
    config = stream.call_args.kwargs["config"]
    assert config.tools is None and config.response_mime_type == "application/json"
    assert config.response_json_schema == opts.schema and config.max_output_tokens == opts.max_output_tokens
    assert response.finish_reason == "STOP" and response.model == "actual-fixture-model"


def test_frozen_batch_deadline_and_partial_structural_coverage(batch, monkeypatch):
    monkeypatch.setattr("app.domains.jobs.threats_worker.time", lambda: 100)
    with pytest.raises(ValueError, match="deadline expired"):
        request_for_batch({**batch, "threat_deadline": 99})
    opts = request_for_batch({**batch, "threat_deadline": 120})
    assert opts.timeout_seconds == 20
    listing = batch["listings"][0]
    one = {"id": f"{listing}/C1", "status": "inconclusive", "reason": "No verified issuer exposure"}
    mock_response = SimpleNamespace(finish_reason="length", model="test-fixture")
    done, notice, metadata = validate_response(json.dumps({"records": [one]}), batch, mock_response, opts)
    assert done == 1 and notice == "Threats received 1/2 valid assigned category decisions"
    assert metadata["finish_reason"] == "length" and metadata["tools_enabled"] is False
