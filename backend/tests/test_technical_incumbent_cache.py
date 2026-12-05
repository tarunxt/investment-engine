from copy import deepcopy
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.domains.ai_providers.factory import ProviderFactory
from app.domains.ai_providers.openai import PINNED_GPT_5_4_MINI
from app.domains.api_usage.models import ApiUsageAttemptEvent
from app.domains.jobs.models import Job
from app.domains.runs.models import Run, RunJob
from app.domains.scorecards import router, storage, technical_incumbent_cache as cache, technical_output
from app.shared.types import JobStatus
from test_auto_rebalance_audit_durability import anyio_backend, audit_db


OWNER = SimpleNamespace(id=7, username="owner")
TARGET = {"provider": "openai", "model": PINNED_GPT_5_4_MINI}
LISTINGS = ("NSE:ONE", "NSE:TWO")
CUTOFF = "2026-11-30T23:00:00+00:00"
OBSERVED = datetime(2026, 12, 1, tzinfo=timezone.utc)
DAYS = [f"2026-11-{day}" for day in (24, 25, 26, 27, 30)]


def packet(cutoff=CUTOFF, *, corrected=False, listings=LISTINGS):
    technical, raw = {}, {}
    for i, key in enumerate(listings):
        isin = f"INE100A0101{i}"
        bars = [{"kind": "daily_bar", "as_of": f"{day}T10:00:00+00:00", "isin": isin,
                 "url": f"https://market.example.test/{day}", "basis": "venue-raw",
                 "published_at": f"{day}T13:00:00+00:00", "received_at": CUTOFF,
                 "open": 50, "high": 60, "low": 40, "close": 50} for day in DAYS]
        if corrected and i:
            bars[-1]["close"] = 53
        raw[key] = bars
        stock = {"instrument": isin, "last_bar": bars[-1], "actions": []}
        technical[key] = {"version": 3, "listing": key, "score": 0, "coverage": "Complete", "coverage_pct": 100,
                          "input_hash": f"{key}/{cutoff}", "as_of": cutoff, "session": DAYS[-1],
                          "sources": {"stock": stock}, "factors": {}, "readiness": {}, "reason": ""}
    return {"version": 3, "technical": technical, "listings": raw, "calendars": {"NSE": dict.fromkeys(DAYS)}}


def test_fingerprints_require_the_same_method_identity_and_verified_vintage():
    key = LISTINGS[0]
    initial = packet()
    expected = cache.exact_inputs(initial, LISTINGS, "legacy")
    assert len(expected) == 2
    later = packet("2026-11-30T23:55:00+00:00")
    later["listings"][key][0]["received_at"] = "2026-11-30T23:05:00+00:00"
    assert cache.exact_inputs(later, LISTINGS, "legacy") == expected
    assert cache.exact_inputs(later, LISTINGS, None)[key] != expected[key]
    for field, different in (("close", 53), ("basis", "other-basis"), ("url", "https://other.example.test/"),
                             ("published_at", "2026-11-24T13:00:01+00:00")):
        edited = deepcopy(later)
        edited["listings"][key][0][field] = different
        assert cache.exact_inputs(edited, LISTINGS, "legacy")[key] != expected[key]
    for field, bad in (("isin", "INE200X00000"), ("basis", None), ("published_at", "2026-12-01T13:00:00+00:00")):
        edited = deepcopy(later)
        edited["listings"][key][0][field] = bad
        assert key not in cache.exact_inputs(edited, LISTINGS, "legacy")
    assert cache.pinned_model(TARGET) == TARGET
    assert cache.pinned_model({"provider": "openai", "model": "gpt-5.4-mini"}) is None
    assert cache.pinned_model({"provider": "deepseek", "model": "deepseek-v4-flash"}) is None


@pytest.mark.anyio
@pytest.mark.parametrize("compact", [False, True])
async def test_reuses_only_exact_owner_scoped_grades_and_preserves_projects(audit_db, monkeypatch, compact):
    monkeypatch.setenv("CREDX_INDIA_TECHNICAL_STAGE4", "false")
    monkeypatch.setenv("CREDX_TECHNICAL_COMPACT_LEGACY", "true" if compact else "false")
    monkeypatch.setattr(router, "_get_redis", lambda: SimpleNamespace(aclose=AsyncMock()))
    dispatches = []

    async def dispatch(_self, command):
        assigned = [k for context in command.scorecard_batches for k in context["scorecard_batch"]["listings"]]
        dispatches.append(assigned)
        async with audit_db.sessions() as tx:
            child = await storage.lookup(tx, command.user_id, "india", "attempt", command.scorecard_attempt_id)
            run = Run(user_id=command.user_id, prompt=command.prompt, prompt_preview="Technical fixture")
            if compact:
                response = "\n".join(f"[{i},{0 if key == LISTINGS[0] else -3}]" for i, key in enumerate(assigned, 1))
            else:
                response = "\n".join([
                    technical_output.HEADER, "| " + " | ".join(["---"] * len(technical_output.COLUMNS)) + " |",
                    *[f"| {key} | 0 | Complete | Range | Held | Driver | Counter | Trigger | PRICE | {0 if key == LISTINGS[0] else -3} |"
                      for key in assigned],
                ])
            job = Job(user_id=command.user_id, **TARGET, prompt=command.prompt, status=JobStatus.COMPLETED,
                      estimated_cost=0.01, response=response)
            tx.add_all([run, job])
            await tx.flush()
            tx.add(RunJob(run_id=run.id, job_id=job.id))
            tx.add(ApiUsageAttemptEvent(
                attempt_id=str(job.id), event_id=str(job.id), event_kind="finished", user_id=command.user_id,
                job_id=job.id, phase="request", requested_provider=TARGET["provider"], requested_model=TARGET["model"],
                actual_provider=TARGET["provider"], actual_model=TARGET["model"] if len(dispatches) != 4 else None,
                status="success", started_at=OBSERVED, finished_at=OBSERVED, instrumentation_scope="fixture",
            ))
            child.row.run_id = run.id
            await tx.commit()
            return run

    monkeypatch.setattr(router.CreateRunUseCase, "execute", dispatch)

    async def score(db, user, sequence, evidence, *, evidence_only=False):
        workflow = await router.workflow(db, user.id, "india", sequence) if sequence == 42 else storage.Workflow(
            user_id=user.id, portfolio="india", sequence=sequence, label=f"Fixture #{sequence}")
        if sequence != 42:
            db.add(workflow)
            await db.flush()
        manifest = {"stocks": [{"listing": key, "origin": "contender", "units": 0} for key in evidence["technical"]],
                    "market": "india", "as_of": next(iter(evidence["technical"].values()))["as_of"], "owner_id": user.id}
        revision = await storage.append(db, workflow.id, "revision", f"technical/{sequence}", {"manifest": manifest})
        await db.commit()
        monkeypatch.setattr(router, "shared_history", AsyncMock(return_value=evidence))
        queued = await router.start("india", revision.id, "technical", router.Start(
            request_key=f"score/{sequence}", sequence=sequence, targets=[TARGET], technical_mode="auto",
            evidence_only=evidence_only), db, user)
        return await router.attempt_result("india", queued["id"], db, user), queued

    async with audit_db.sessions() as db:
        first, seed = await score(db, OWNER, 42, packet())
        assert first["technical_counts"]["stage4_scored"] == 2
        assert first["rows"][0]["signed_terms"]["candles"] == 0
        assert first["rows"][1]["legacy_score"] == 0
        assert first["technical_model_cost"] == {"work": "legacy" if compact else "incumbent",
                                                 "estimated_usd": 0.01, "jobs_without_estimate": 0}

        later = "2026-11-30T23:55:00+00:00"
        second, mixed = await score(db, OWNER, 43, packet(later, corrected=True))
        assert mixed["run_id"] is not None
        assert second["technical_counts"]["legacy_reused"] == 1
        assert [row["listing"] for row in second["rows"]] == list(LISTINGS)
        assert second["rows"][0]["legacy_reuse"]["attempt_id"] == seed["id"]
        assert second["rows"][0]["legacy_score"] == 50
        assert second["rows"][1]["legacy_score"] == 0
        assert second["rows"][0]["raw_rows"] == first["rows"][0]["raw_rows"]

        final, all_cached = await score(db, OWNER, 44, packet(later, corrected=True))
        assert all_cached["run_id"] is None
        assert final["attempt_cost_inr"] == 0
        assert final["technical_counts"]["legacy_reused"] == 2
        assert final["rows"][1]["legacy_reuse"]["attempt_id"] == mixed["id"]
        assert (await router.attempt_result("india", seed["id"], db, OWNER))["rows"] == first["rows"]

        no_model, _ = await score(db, OWNER, 45, packet(later, corrected=True), evidence_only=True)
        assert no_model["technical_counts"]["stage4_scored"] == 0
        stranger = SimpleNamespace(id=8, username="other")
        foreign, _ = await score(db, stranger, 46, packet(later, corrected=True))
        assert "legacy_reused" not in foreign["technical_counts"]

        missing_model, unverified = await score(db, OWNER, 47, packet(listings=("NSE:THREE",)))
        assert missing_model["technical_counts"]["stage4_scored"] == 1
        source = await storage.lookup(db, OWNER.id, "india", "attempt", unverified["id"])
        assert cache.ARCHIVE_KEY not in source.data
        await score(db, OWNER, 48, packet(listings=("NSE:THREE",)))
        assert dispatches == [list(LISTINGS), [LISTINGS[1]], list(LISTINGS), ["NSE:THREE"], ["NSE:THREE"]]


def test_pinned_provider_dispatch_preserves_catalog_default_and_has_no_format_repair(monkeypatch):
    target = ("openai", PINNED_GPT_5_4_MINI)
    provider = next(item for item in ProviderFactory.list_providers() if item["name"] == target[0])
    assert target[1] in provider["models"]
    assert ProviderFactory.validate_target(*target).available
    assert ProviderFactory.resolve_default_target("openai", "gpt-4o-mini") == ("openai", "gpt-4o-mini")
    response = SimpleNamespace(output_text="unparseable response", model=target[1], status="completed",
                               usage=SimpleNamespace(input_tokens=1000, output_tokens=100))
    submit = Mock(return_value=response)
    client = Mock()
    client.with_options.return_value.responses.create = submit
    monkeypatch.setattr("app.domains.ai_providers.openai.OpenAI", Mock(return_value=client))
    result = ProviderFactory.create(target[0]).generate(model=target[1], prompt=(
        "[INDEPENDENT_SCORECARD:india:technical:42]\n[TECHNICAL_V3]\n[STAGE2_SHARED_EVIDENCE_ONLY]\n"
        "Return exactly one markdown table."
    ))
    assert result.provider_model == target[1]
    assert result.cost == 0.0012
    assert result.content == "unparseable response"
    client.with_options.assert_called_once_with(max_retries=0)
    assert submit.call_count == 1
    assert submit.call_args.kwargs["reasoning"] == {"effort": "none"}
