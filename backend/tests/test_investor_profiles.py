from types import SimpleNamespace

import pytest

from app.domains.runs.workflow_final_history import entries
from app.domains.scorecards import board, router, storage
from app.domains.scorecards.bottom import score_rows
from app.domains.scorecards.final import calculate_final, policy
from app.domains.scorecards.investor_profiles import PRESETS, VERSION
from test_auto_rebalance_audit_durability import audit_db, anyio_backend

PROFILE = "Moderately aggressive / 1–3 months"
WEIGHTS = PRESETS[PROFILE]
LISTING = "NSE:M&M"
STOCK = dict(listing=LISTING, settled=0, units=0)
PAIR = dict(score=100, wins=8, valid=8, expected=8, ties=0, coverage="Complete")


def result(**cards):
    cfg = dict(policy(WEIGHTS, {}, custom_cards={"bottom"}), investor_profile=PROFILE, formula_version=VERSION)
    outputs = {k: {"rows": [{"listing":LISTING, **v}]} for k, v in cards.items()}
    return calculate_final({"stocks": [STOCK]}, outputs, cfg)[0]


def test_all_presets_and_sparse_evidence():
    assert len(PRESETS) == 18
    assert all(len(w) == 5 and min(w.values()) > 0 and sum(w.values()) == 100 for w in PRESETS.values())
    row = result(pairwise=PAIR)
    assert row["final"] == pytest.approx(53 + 1/3)
    assert row["available_weight"] == 10 and row["status"] == "Provisional"
    assert row["action"] is None and not row["trade_eligible"]
    assert result(pairwise={**PAIR,"valid":5,"wins":5})["final"] is None
    assert result(technical={"score":0,"coverage":"Complete"})["final"] == 35
    assert result(rebalance={"score":84,"coverage":"Partial","terms":{"cruxx":84}})["available_weight"] == pytest.approx(35*3/17)


def test_specialists_and_bottom_evidence():
    core = {k: dict(score=n, coverage="Complete") for k,n in zip(("rebalance","technical","threats"),(80,70,60))}
    assert result(**core)["final"] == 68
    assert result(**core,pairwise=PAIR,bottom=dict(score=85,coverage="Complete"))["final"] == pytest.approx(74+5/6)
    flags = dict(exchange="NSE", symbol="M&M", identity_matches=True, low=1,
                 qualified=False, liquidity=False, touches=False, rebound=False)
    for evidence, state in ((flags,"no_setup"),({"symbol":"M&M","exchange":"NSE"},"missing")):
        bottom = score_rows([STOCK], {"rows":[],"original_results":{"minimum":5,"rows":[evidence]}})[0]
        assert bottom["setup_state"] == state
        row = result(**core,bottom=bottom)
        assert row["available_weight"] == pytest.approx(90 if state=="no_setup" else 80)
    assert result()["status"]=="Unassessed"


@pytest.mark.anyio
async def test_preview_is_read_only_apply_captures_formula_and_profile(audit_db):
    owner=SimpleNamespace(id=7)
    async with audit_db.sessions() as db:
        revision=await storage.append(db,7001,"revision","investor-fixture",{"digest":"fixture","manifest":{"stocks":[STOCK]}})
        attempt=await storage.append(db,7001,"attempt","pair",{"card":"pairwise","result":{"rows":[dict(listing=LISTING,**PAIR)]}},revision_id=revision.id)
        original=await router.finalize("india",revision.id,router.Finalize(sequence=42,attempts={"pairwise":attempt.id},
            weights={"rebalance":30,"technical":30,"threats":30,"pairwise":10}),db,owner)
        preview=await router.profile_preview(original["id"],router.ProfilePreview(investor_profile=PROFILE),db,owner)
        assert preview["rows"][0]["final"] == pytest.approx(53+1/3)
        assert (await storage.latest_final(db,7,"india")).id==original["id"]
        change=router.RefreshWeights(version=0,weights=WEIGHTS,investor_profile=PROFILE,expected_final_id=original["id"])
        saved=await router.refresh_weights(change,db,owner)
        assert saved["board"]["investor_profile"] == PROFILE
        final=saved["final"]
        assert final["rows"][0]["final"]==preview["rows"][0]["final"]
        _,_,details=next(entries("independent",final["rows"],final["policy"],None,None,None,None))
        assert details["formula_version"]==VERSION and details["investor_profile"]==PROFILE
        assert (await router.saved_final("india",original["id"],db,owner))["rows"][0]["final"]==100

@pytest.mark.anyio
async def test_named_package_is_account_owned_and_survives_applying_other_profiles(audit_db):
    from fastapi import HTTPException
    async with audit_db.sessions() as db:
        weights = {**WEIGHTS, "rebalance": 35.25, "technical": 29.75}
        package = board.ProfilePackage(version=0, name="My swing", weights=weights)
        saved = await board.save_package(db, 7, package)
        name = "Custom / My swing"
        assert saved["saved_profiles"][name] == weights and not saved.get("investor_profile")
        with pytest.raises(HTTPException) as duplicate:
            await board.save_package(db, 7, package.model_copy(update={"version": saved["version"]}))
        assert duplicate.value.status_code == 409
        assert not (await board.read_board(db, 8)).get("saved_profiles")
        with pytest.raises(HTTPException):
            await board.save_board(db, 8, board.BoardChange(version=0, investor_profile=name, weights=weights))
        rev = await storage.append(db, 7001, "revision", "custom-profile", {"digest":"custom","manifest":{"stocks":[STOCK]}})
        attempt = await storage.append(db, 7001, "attempt", "pair", {"card":"pairwise","result":{"rows":[dict(listing=LISTING,**PAIR)]}}, revision_id=rev.id)
        original = await router.finalize("india",rev.id,router.Finalize(sequence=42,attempts={"pairwise":attempt.id},weights={"rebalance":30,"technical":30,"threats":30,"pairwise":10}),db,SimpleNamespace(id=7))
        preview = await router.profile_preview(original["id"],router.ProfilePreview(investor_profile=name),db,SimpleNamespace(id=7))
        receipt = await router.refresh_weights(router.RefreshWeights(version=saved["version"],investor_profile=name,weights=weights,expected_final_id=original["id"]),db,SimpleNamespace(id=7))
        assert receipt["final"]["policy"]["investor_profile"] == name
        assert receipt["final"]["rows"][0]["final"] == preview["rows"][0]["final"]
        updated = await board.save_board(db,7,board.BoardChange(version=receipt["board"]["version"], investor_profile=PROFILE, weights=WEIGHTS))
        assert updated["saved_profiles"][name] == weights
