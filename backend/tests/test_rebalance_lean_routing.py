from copy import deepcopy
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

from app.domains.ai_providers.base import AIProviderResponse
from app.domains.ai_providers.deepseek import DeepSeekProvider
from app.domains.runs.spend_guard import SpendLimitError
from app.domains.scorecards import rebalance_lean, rebalance_output, rebalance_worker


AS_OF = "2026-11-30T22:00:00+00:00"


class Cache:
    def __init__(self):
        self.values = {}

    def read(self, keys):
        return {listing: self.values[key] for listing, key in keys.items() if key in self.values}

    def write(self, rows):
        self.values.update(rows)

    def close(self):
        pass


def evidence(market, count):
    exchange = "NSE" if market == "india" else "NASDAQ"
    listings = {
        f"{exchange}:TEST{n:02}": {
            "units": n, "settled": n, "price": 50 + n, "instrument_id": f"id-{n}",
            "last_session": "2026-11-30", "holding": {"average_cost": 123456},
            "swing": [{"thesis": "private account thesis"}], "allowed": {"cruxx": ["r"]},
            "refs": {"r": {"kind": "exchange_notice", "as_of": AS_OF,
                           "url": "https://example.test/published-notice", "summary": "Published guidance"}},
        }
        for n in range(count)
    }
    return {"as_of": AS_OF, "portfolio": {"currency": "INR" if market == "india" else "USD",
                                          "funds": {"cash": 123456}}, "listings": listings}


def batch_for(packet, **options):
    return {"rebalance_v2": 101, "listings": list(packet["listings"]),
            "rebalance_route": rebalance_lean.LEAN_ROUTE, **options}


def answer(model, prompt):
    listings = json.loads(prompt.splitlines()[-1])["listings"]
    content = "\n".join(json.dumps({"listing": alias, "action": "Buy New", "delta": 9,
                                    "factors": {"cruxx": {"score": 2, "why": "Guidance improved", "ref": "r"}}})
                        for alias in listings)
    return AIProviderResponse(content, 50, 20, 0.02, "deepseek", model, request_id="req")


@pytest.mark.parametrize("market", ["india", "us"])
def test_lean_worker_preserves_exact_rows_and_stops_at_frozen_limit(monkeypatch, market):
    packet = evidence(market, 13)
    cache, responses = Cache(), []
    provider = Mock()
    provider.generate.side_effect = answer
    monkeypatch.setattr(rebalance_lean, "ThesisCache", lambda: cache)
    monkeypatch.setattr(rebalance_lean, "_decision_sensitive", lambda *args: False)
    prompt = rebalance_output.instructions(101, {"as_of": AS_OF, "listings": packet["listings"]}, market=market)
    result, checkpoint = rebalance_worker.execute(
        provider, rebalance_lean.FLASH_MODEL, prompt,
        batch_for(packet, rebalance_request_limit=1, rebalance_horizon_weeks=[52, None]),
        lambda value: responses.append(deepcopy(value)),
    )
    paid_prompt = provider.generate.call_args.kwargs["prompt"]
    assert "[REBALANCE_LEAN_V1]" in paid_prompt and "private account thesis" not in paid_prompt
    assert "average_cost" not in paid_prompt and "https://" not in paid_prompt and "units" not in paid_prompt
    assert json.loads(paid_prompt.splitlines()[-1])["portfolio"] == {"research_horizon_weeks": [52, None]}
    assert set(responses[0]["rows"]) == set(checkpoint["rows"]) == set(packet["listings"])
    assert len(checkpoint["missing"]) == 1 and checkpoint["routing"]["stopped_reason"] == "request_limit"
    assert checkpoint["routing"]["paid_requests"] == 1 and checkpoint["routing"]["unattempted"] == 1
    assert result.cost == 0.02 and checkpoint["calls"][0]["request_id"] == "req"
    assert all(row["action"] is None and row["delta"] is None for row in checkpoint["rows"].values())


def test_lean_cache_ignores_account_values_but_validates_profile_and_cutoff():
    packet = evidence("us", 1)
    provider, cache = Mock(), Cache()
    provider.generate.side_effect = answer
    key = next(iter(packet["listings"]))
    options = batch_for(packet, rebalance_profile="balanced")
    run = lambda opts: rebalance_lean.execute(
        provider, rebalance_lean.FLASH_MODEL, packet, opts, lambda _: None, {}, market="us",
        cache_factory=lambda: cache,
    )[1]
    assert run(options)["routing"]["paid_requests"] == 1
    packet["listings"][key]["holding"] = {"average_cost": 999}
    packet["listings"][key]["swing"] = [{"thesis": "Different private holdings"}]
    packet["portfolio"]["funds"] = {"cash": 112}
    stored = run({**options, "rebalance_request_limit": 0})
    assert stored["routing"]["cache_hits"] == 1 and stored["rows"][key]["cruxx"]["score"] == 2
    assert stored["routing"]["paid_requests"] == 0 and provider.generate.call_count == 1
    assert run({**options, "rebalance_profile": "growth"})["routing"]["cache_hits"] == 0
    assert run({**options, "rebalance_horizon_weeks": [4, 20]})["routing"]["cache_hits"] == 0
    packet["listings"][key]["refs"]["r"]["url"] = "https://example.test/revised-notice"
    assert run(options)["routing"]["cache_hits"] == 0
    packet["as_of"] = "2026-12-01T22:00:00+00:00"
    assert run(options)["routing"]["cache_hits"] == 0


def test_history_only_listing_is_retained_without_a_paid_thesis_request():
    packet, cache, provider = evidence("india", 1), Cache(), Mock()
    key = next(iter(packet["listings"]))
    packet["listings"][key]["refs"]["r"]["kind"] = "history"
    result, checkpoint = rebalance_lean.execute(
        provider, rebalance_lean.FLASH_MODEL, packet, batch_for(packet), lambda _: None, {}, market="india",
        cache_factory=lambda: cache,
    )
    assert result.cost == 0 and set(checkpoint["rows"]) == {key}
    assert checkpoint["routing"]["eligible_listings"] == 0
    provider.generate.assert_not_called()


def test_lean_challenger_receives_only_the_decision_sensitive_missing_thesis(monkeypatch):
    packet, cache = evidence("india", 3), Cache()
    provider = Mock()
    sought = "NSE:TEST02"
    monkeypatch.setattr(rebalance_lean, "_decision_sensitive", lambda key, *args: key == sought)
    provider.generate.side_effect = [
        AIProviderResponse('{"listing":"L1","factors":{}}', 10, 10, 0.01, "deepseek", rebalance_lean.FLASH_MODEL),
        AIProviderResponse('{"listing":"L3","factors":{"cruxx":{"score":1,"why":"Guidance improved","ref":"r"}}}',
                           10, 10, 0.05, "deepseek", rebalance_lean.CHALLENGER_MODEL),
    ]
    result, checkpoint = rebalance_lean.execute(
        provider, rebalance_lean.FLASH_MODEL, packet,
        batch_for(packet, rebalance_challenger_model=rebalance_lean.CHALLENGER_MODEL), lambda _: None, {},
        market="india", cache_factory=lambda: cache,
    )
    assert provider.generate.call_args.kwargs["model"] == rebalance_lean.CHALLENGER_MODEL
    followup = json.loads(provider.generate.call_args.kwargs["prompt"].splitlines()[-1])
    assert list(followup["listings"]) == ["L3"] and followup["repair_fields"] == {"L3": ["cruxx"]}
    assert checkpoint["calls"][-1]["listings"] == [sought] and checkpoint["routing"]["repair_rows"] == 1
    assert checkpoint["rows"][sought]["cruxx"]["score"] == 1 and result.cost == 0.06
    assert cache.values == {}, "A Pro response is not reusable as a Flash valuation"


def test_lean_checkpoint_survives_a_provider_reconciliation_and_budget_stop():
    packet, cache, provider, snapshots = evidence("us", 1), Cache(), Mock(), []
    provider.generate.side_effect = RuntimeError("transport outcome not known")
    def run(previous=None):
        return rebalance_lean.execute(provider, rebalance_lean.FLASH_MODEL, packet, batch_for(packet),
                                     lambda value: snapshots.append(deepcopy(value)), previous or {}, market="us",
                                     cache_factory=lambda: cache)
    with pytest.raises(RuntimeError, match="transport outcome not known"):
        run()
    assert set(snapshots[0]["rows"]) == set(packet["listings"])
    assert snapshots[-1]["routing"]["stopped_reason"] == "provider_outcome_unconfirmed"
    _, resumed = run(snapshots[-1])
    assert resumed["routing"]["unconfirmed_request"]["listings"] == list(packet["listings"])
    assert provider.generate.call_count == 1
    provider.generate.side_effect = SpendLimitError("denied before a provider call")
    result, checkpoint = run()
    assert result.cost == 0 and not checkpoint["calls"]
    assert checkpoint["routing"]["stopped_reason"] == "workflow_budget"


def test_lean_deepseek_transport_is_bounded_tool_free_and_records_usage(monkeypatch):
    from app.domains.ai_providers import deepseek

    monkeypatch.setattr(deepseek.settings, "rebalance_deepseek_non_thinking", False)
    provider, client = DeepSeekProvider(), MagicMock()
    provider.client = client
    create = client.with_options.return_value.chat.completions.create
    create.return_value = SimpleNamespace(
        id="provider-completion", model="deepseek-flash", choices=[],
        usage=SimpleNamespace(prompt_tokens=20, completion_tokens=11, prompt_cache_hit_tokens=7,
                              completion_tokens_details=SimpleNamespace(reasoning_tokens=3)),
    )
    result = provider.generate(prompt=rebalance_output.instructions(
        101, {"as_of": AS_OF, "listings": {}}, thesis_only=True,
    ), model=rebalance_lean.FLASH_MODEL)
    client.with_options.assert_called_once_with(max_retries=0, timeout=40)
    assert create.call_args.kwargs["max_tokens"] == 2048
    assert create.call_args.kwargs["tool_choice"] == "none"
    assert create.call_args.kwargs["extra_body"] == {"thinking": {"type": "disabled"}}
    assert (result.cache_hit_tokens, result.cache_miss_tokens, result.reasoning_tokens) == (7, 13, 3)
    assert result.request_id == "provider-completion" and result.billing_source == "catalog_estimate"
