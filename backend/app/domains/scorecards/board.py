"""Account-owned Stage 3 membership, using the same preference ledger as workflow models."""
import json
from datetime import timezone
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import case, select

from app.domains.auth.models import ActivityLog, User
from app.domains.runs.models import AutoRebalanceWorkflow as Workflow
from app.domains.runs.schemas import RunModelTarget
from . import csv_scorecard, storage
from .csv_scorecard_themes import CsvCardId, THEMES, US_OG_CARDS
from .investor_profiles import (
    CARDS as PROFILE_CARDS, CUSTOM_PREFIX, PRESETS, check_profile, presets_for, profile_weights, remaining_weights,
)
from .prompts import CARDS

ACTION = "scorecards.board_saved"
DEFAULT_PROFILE = "Moderately aggressive / 3–6 months"
CustomKey = Annotated[str, Field(pattern=r"^custom-[a-f0-9]{32}$")]
CardId = Literal["rebalance", "technical", "threats", "pairwise", "bottom"] | CsvCardId | CustomKey
Source = Literal["listings", "positions", "swing", "csv"]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
BASE_COLUMNS = ["Listing", "Score /100"]
BOTTOM_COLUMNS = ("Listing", "Company", "Outcome", "Score /100", "Reason", "Evidence cutoff", "Source")
INTRO = {
    "bottom": ("Bottom Fishing Scorecard", "Scores verified NSE support setups with the Bottom Fishing strategy’s eight technical and fundamental factors."),
    "rebalance": ("Rebalance", "Assesses each holding and contender for a 2–12 week trade, including action and position sizing."),
    "technical": ("Technical", "Measures trend, momentum, relative strength, volume and setup over a 20-session horizon."),
    "threats": ("Threats", "Checks eight risk categories against dated evidence and scores supported exposures."),
    "pairwise": ("Pairwise", "Compares contenders head to head and ranks listings using evidence-backed judgments."),
    csv_scorecard.CARD: (csv_scorecard.NAME, csv_scorecard.SUMMARY),
    **{card: (theme.name, theme.summary) for card, theme in THEMES.items()},
}
US_BOTTOM_SUMMARY = "Scores US support and reversal setups from completed daily candles and SPY-relative returns."
US_SHARED_BOTTOM_SUMMARY = "Scores US support and reversal setups using eight factors from completed US candles, SPY and SEC filings."


def us_bottom_weights(weights):
    allocation = PRESETS[DEFAULT_PROFILE]["bottom"]
    other = {card: float(weight) * (100 - allocation) / 100 for card, weight in weights.items()}
    return remaining_weights({**other, "bottom": allocation}, ())


class Definition(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    id: CustomKey
    name: Label
    summary: Annotated[str, StringConstraints(min_length=1, max_length=320)]
    sources: list[Source] = Field(min_length=1, max_length=4)
    inputs: Text
    prompt: Text
    columns: list[Label] = Field(min_length=2, max_length=16)
    target: RunModelTarget

    @model_validator(mode="after")
    def validate_fields(self):
        if len(set(self.sources)) != len(self.sources):
            raise ValueError("Choose each input source once")
        if self.columns[:2] != BASE_COLUMNS or len({c.casefold() for c in self.columns}) != len(self.columns):
            raise ValueError("Start with Listing and Score /100 and use unique column names")
        if any("|" in c or not c.isprintable() for c in self.columns):
            raise ValueError("Use single-line column names without pipe characters")
        if not self.target.provider.strip() or not self.target.model.strip():
            raise ValueError("Choose a provider and model")
        return self


class BoardChange(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    version: int = Field(ge=0)
    investor_profile: str | None = None
    remove: CardId | None = None
    add: CardId | None = None
    definition: Definition | None = None
    weights: dict[CardId, Annotated[Decimal, Field(ge=0, le=100, decimal_places=2)]] = Field(max_length=64)

    @model_validator(mode="after")
    def check_allocation(self):
        if self.remove and (self.add or self.investor_profile or self.definition):
            raise ValueError("Remove one existing scorecard at a time.")
        if sum(self.weights.values()) != 100 and not ((self.remove or self.add) and not self.weights):
            raise ValueError("Weights must total exactly 100%")
        if self.definition and self.definition.id != self.add:
            raise ValueError("The definition must match the new scorecard")
        return self


async def read_board(db, owner, portfolio="india", *, legacy_us=False):
    query = select(ActivityLog.id, ActivityLog.details).where(
        ActivityLog.user_id == owner, ActivityLog.action == ACTION,
        ActivityLog.resource_type == portfolio)
    if legacy_us:
        query = query.where(~ActivityLog.details.contains('"og_parity": true'))
    order = (ActivityLog.id.desc(),)
    if portfolio == "indmoney_us" and not legacy_us:
        order = (case((ActivityLog.details.contains('"og_parity": true'), 1), else_=0).desc(), *order)
    entry = (await db.execute(query.order_by(*order).limit(1))).first()
    if entry:
        saved = {"version": entry.id, **json.loads(entry.details)}
        if portfolio == "indmoney_us" and not legacy_us and not saved.get("og_parity"):
            return us_og_board(saved)
        if portfolio == "indmoney_us" and "bottom" not in saved["enabled"]:
            saved["removed"] = sorted(set(saved.get("removed", ())) | {"bottom"})
        profile = saved.get("investor_profile")
        if csv_scorecard.CARD in saved["enabled"] and profile in PRESETS:
            weights = profile_weights(profile, saved["enabled"], removed=saved.get("removed", ()))
            saved["weights"] = {**dict.fromkeys(saved["enabled"], 0), **weights}
        return saved
    defaults = {
        "version": 0, "enabled": [*CARDS, "bottom"], "custom": [],
        "investor_profile": DEFAULT_PROFILE, "weights": dict(PRESETS[DEFAULT_PROFILE]),
    }
    if portfolio == "indmoney_us":
        return defaults if legacy_us else us_og_board(defaults)
    # Retain weights from older completed boards without a separate settings row.
    # A first-run scorecard attempt must leave its initial board settings intact.
    stage = storage.Stage
    last = (await db.execute(select(stage.summary_json["result"]["policy"]["weights"]).join(Workflow).where(
        Workflow.user_id == owner, Workflow.portfolio == portfolio, storage.of_kind("final")
    ).order_by(Workflow.sequence.desc(), stage.id.desc()).limit(1))).first()
    if last and last[0] and "bottom" not in last[0]:
        return {"version": 0, "enabled": list(CARDS), "weights": last[0], "custom": []}
    return defaults


def us_og_board(saved):
    enabled = list(US_OG_CARDS)
    # Older editions remain accessible by their saved attempts and revisions.
    return {**saved, "og_parity": True, "enabled": enabled, "removed": list(CARDS),
            "weights": dict.fromkeys(enabled, 25.0), "manual_weights": True, "investor_profile": None}


class ProfilePackage(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    name: Label
    version: int = Field(ge=0)
    weights: dict[CardId, Annotated[Decimal, Field(ge=0, le=100, decimal_places=2)]] = Field(max_length=64)

    @model_validator(mode="after")
    def check_package(self):
        if not self.name.isprintable() or sum(self.weights.values()) != 100:
            raise ValueError("Enter a single-line name and scorecard weights totalling 100%.")
        return self


async def save_package(db, owner, package):
    await db.scalar(select(User.id).where(User.id == owner).with_for_update())
    current = await read_board(db, owner)
    if package.version != current["version"]:
        raise HTTPException(409, "Your board changed. Reopen the basket and try again.")
    packages = dict(current.get("saved_profiles", {}))
    key = CUSTOM_PREFIX + package.name
    if key.casefold() in {name.casefold() for name in packages}:
        raise HTTPException(409, "A package with that name already exists.")
    enabled = current["enabled"]
    if set(package.weights) - (set(enabled) | (set(PROFILE_CARDS) - set(current.get("removed", ())))):
        raise HTTPException(422, "Use the scorecards available on your board.")
    packages[key] = {k: float(w) for k, w in package.weights.items()}
    data = {k: v for k, v in current.items() if k != "version"}
    data["saved_profiles"] = packages
    entry = ActivityLog(user_id=owner, action=ACTION, resource_type="india", details=json.dumps(data))
    db.add(entry)
    await db.flush()
    version = entry.id
    await db.commit()
    return {"version": version, **data}


class PackageEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation: Literal["create", "update", "delete"]
    original: Label | None = None


def edit_packages(packages, edit, profile, weights, profile_cards):
    packages = dict(packages)
    if edit.operation != "create":
        original = CUSTOM_PREFIX + (edit.original or "")
        if original not in packages:
            raise HTTPException(409, "This saved profile no longer exists.")
        del packages[original]
    if edit.operation != "delete":
        if not profile or not profile.startswith(CUSTOM_PREFIX):
            raise HTTPException(422, "Choose a custom profile name.")
        label = profile[len(CUSTOM_PREFIX):]
        if not label.strip() or label != label.strip() or len(label) > 80 or not label.isprintable():
            raise HTTPException(422, "Enter a single-line profile name of up to 80 characters.")
        if any(key.casefold() == profile.casefold() for key in packages):
            raise HTTPException(409, "A profile with that name already exists.")
        if sum(weights.get(k, 0) for k in profile_cards) != 100:
            raise HTTPException(422, "The profile weights must total 100%.")
        packages[profile] = {k: float(weights.get(k, 0)) for k in profile_cards}
    return packages


async def save_board(db, owner, change, *, commit=True, package_edit=None, portfolio="india", legacy_us=False):
    await db.scalar(select(User.id).where(User.id == owner).with_for_update())
    board = await read_board(db, owner, portfolio, legacy_us=legacy_us)
    if change.version != board["version"]:
        raise HTTPException(409, "Your board changed. Reload its weights and try again.")
    enabled = list(board["enabled"])
    custom = list(board["custom"])
    removed = set(board.get("removed", []))
    if package_edit:
        board["saved_profiles"] = edit_packages(
            board.get("saved_profiles", {}), package_edit, change.investor_profile, change.weights,
            tuple(dict.fromkeys((*enabled, *(k for k in PROFILE_CARDS if k not in removed)))),
        )
    if change.remove:
        if change.remove not in enabled:
            raise HTTPException(409, "This scorecard is already removed.")
        enabled.remove(change.remove)
        removed.add(change.remove)
        profile = board.get("investor_profile")
        base = profile_weights(profile, enabled, board.get("saved_profiles"), removed) or {}
        if profile and any(k in enabled for k in base):
            change.investor_profile = profile
            change.weights = {**dict.fromkeys(enabled, 0), **base}
        else:
            change.weights = remaining_weights({k: board["weights"].get(k, 0) for k in enabled}, ())

    if change.add:
        if portfolio == "indmoney_us" and change.add not in (*PROFILE_CARDS, *US_OG_CARDS):
            raise HTTPException(422, "This scorecard does not have a US evidence source.")
        removed.discard(change.add)
        if change.add in enabled:
            raise HTTPException(409, "This scorecard is already on your board.")
        if change.add not in INTRO and not change.definition and not any(c["id"] == change.add for c in custom):
            raise HTTPException(422, "Provide the new scorecard definition.")
        enabled.append(change.add)
        adding_us_bottom = portfolio == "indmoney_us" and change.add == "bottom"
        if adding_us_bottom and "saved_profiles" in board:
            board["saved_profiles"] = {
                key: weights if "bottom" in weights else us_bottom_weights(weights)
                for key, weights in board["saved_profiles"].items()
            }
        if not change.weights:
            profile = board.get("investor_profile")
            base = profile_weights(profile, enabled, board.get("saved_profiles"), removed)
            if base:
                change.investor_profile = profile
                change.weights = {**dict.fromkeys(enabled, 0), **base}
            elif adding_us_bottom:
                change.weights = us_bottom_weights(board["weights"])
            else:
                change.weights = remaining_weights({k: board["weights"].get(k, 0) for k in enabled}, ())
        if change.definition:
            custom.append(change.definition.model_dump())
    if change.investor_profile:
        try:
            check_profile(change.investor_profile, change.weights, board.get("saved_profiles"), removed, enabled=enabled)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        enabled.extend(k for k in PROFILE_CARDS if k not in enabled and k not in removed)
    if set(change.weights) != set(enabled):
        raise HTTPException(422, "Include every enabled scorecard and the new scorecard.")
    data = {"enabled": enabled, "weights": {k: float(change.weights[k]) for k in enabled}, "custom": custom}
    if portfolio == "indmoney_us" and not legacy_us:
        data["og_parity"] = True
    if removed:
        data["removed"] = sorted(removed)
    if not change.investor_profile:
        data["manual_weights"] = True
    if "saved_profiles" in board:
        data["saved_profiles"] = board["saved_profiles"]
    if change.investor_profile:
        data["investor_profile"] = change.investor_profile
    entry = ActivityLog(user_id=owner, action=ACTION, resource_type=portfolio, details=json.dumps(data))
    db.add(entry)
    await db.flush()
    version = entry.id
    if commit:
        await db.commit()
    return {"version": version, **data}


def methodology(card, portfolio="india"):
    if theme := THEMES.get(card):
        factors = csv_scorecard.factors_for(card)
        inputs = "All verified Stage 1 holdings and merged Stage 2 screener listings, with frozen 33-input equity parameters."
        method = (f"{theme.summary} The score is the weighted sum of 13 factors on a 0–100 scale. "
                  "Missing components receive 50 points. An entirely empty row is unassessed.")
        if theme.screener == "tight-base":
            inputs += " Verified qualifying Tight Base listings also use frozen chart measurements."
            method += (" Current captures qualify only in the bottom quarter of the prior 126 completed sessions. "
                       "Price compression uses the seven-session range and its contraction. Base support scores higher "
                       "closer to the six-month floor. Other listings use a separately labelled CSV-only formula; a score does not establish a qualifying channel setup. Earlier CSV-only attempts use absolute returns for price compression.")
        return {"id": card, "name": theme.name, "summary": theme.summary, "inputs": inputs, "prompt": method,
                "columns": [*csv_scorecard.COLUMNS[:-len(factors)], *(label for _, label, _ in factors)],
                "calculated_columns": {"Score /100": "total", **{label: key for key, label, _ in factors}}}
    if card == csv_scorecard.CARD:
        return {"id": card, "name": csv_scorecard.NAME, "summary": csv_scorecard.SUMMARY,
                "inputs": "The frozen 33-input parameters for all verified Stage 1 holdings and merged Stage 2 screener listings.",
                "prompt": csv_scorecard.METHOD, "columns": list(csv_scorecard.COLUMNS),
                "calculated_columns": {"Score /100": "total", **{label: key for key, label, _ in csv_scorecard.FACTORS}}}
    from .rebalance_output import instructions
    from .technical_output import COLUMNS, prompt as technical_prompt
    from .prompts import HEADERS, build_prompt
    from types import SimpleNamespace

    pairwise_columns = ("Listing", "Assigned pairs", "Judged pairs", "Wins", "Ties", "Losses", "Pairwise score /100", "Coverage")
    rev = SimpleNamespace(id="{revision}", digest="{revision_hash}", manifest={
        "market":portfolio, "as_of":"{cutoff_time}", "stocks":[], "evidence":[]})
    if portfolio == "indmoney_us":
        if card == "bottom":
            from .bottom_us import METHODOLOGY, SHARED_METHODOLOGY
            from .market_policy import shared_us
            if shared_us(card):
                return {"id": card, "name": INTRO[card][0], "summary": US_SHARED_BOTTOM_SUMMARY,
                        "inputs": "Verified US candles, SPY and comparable SEC filings.", "prompt": SHARED_METHODOLOGY,
                        "columns": list(BOTTOM_COLUMNS)}
            return {"id": card, "name": INTRO[card][0], "summary": US_BOTTOM_SUMMARY,
                    "inputs": "Frozen Stage 2 US listings, completed USD daily OHLCV and the matching SPY sessions.",
                    "prompt": METHODOLOGY, "columns": list(BOTTOM_COLUMNS)}
        inputs = {
            "rebalance": "Saved IndMoney holdings and USD cash, Swing evidence and company fundamentals.",
            "technical": "Verified US listings, completed US sessions and dated chart evidence.",
            "threats": "Dated US filings, earnings and other company risk evidence.",
            "pairwise": "Assigned US listing pairs and dated comparison evidence.",
        }
        from .market_policy import shared_us
        rev.manifest["market"] = "us"
        columns = HEADERS[card]
        if card == "technical" and shared_us(card):
            from .us_market import BENCHMARK
            prompt = technical_prompt(rev, [], {"benchmark_listing": BENCHMARK})
            from .technical_output import COLUMNS as TECHNICAL_COLUMNS
            columns = TECHNICAL_COLUMNS
        elif card == "rebalance" and shared_us(card):
            prompt = instructions(rev.id, {"as_of": "{cutoff_time}", "listings": {}}, market="us")
        else:
            research = {"threat_version": 2, "exposure_required": True} if card == "threats" and shared_us(card) else {}
            if card == "pairwise" and shared_us(card):
                from .us_market import BENCHMARK
                research = {"version": 2, "packets": {}, "benchmark_listing": BENCHMARK}
                columns = pairwise_columns
            prompt = build_prompt(rev, card, [], [("A","B")] if research.get("version")==2 else [], research)
        prompt = prompt.rsplit("\n", 1)[0]
        prompt = "\n".join(line for line in prompt.splitlines() if not line.startswith("["))
        return {"id": card, "name": INTRO[card][0], "summary": INTRO[card][1], "inputs": inputs[card],
                "prompt": prompt, "columns": list(columns)}
    if card == "bottom":
        return {"id":card, "name":INTRO[card][0], "summary":INTRO[card][1],
                "inputs":"Stage 2 listings, closed NSE candles, benchmark returns, issuer financials and saved Bottom Fishing weights.",
                "prompt":"Deterministic. Sum the weighted support bounce, floor proximity, relative strength, recovery, ROCE, sales growth, profit growth and leverage factors. Missing required evidence leaves the listing unassessed.",
                "columns":list(BOTTOM_COLUMNS)}
    if card == "rebalance":
        prompt = instructions(rev.id, {"as_of":"{cutoff_time}", "listings":{}})
        inputs = "Frozen holdings and contenders, Swing theses, portfolio capital, dated price evidence and issuer filings."
        columns = HEADERS[card]
    elif card == "technical":
        prompt = technical_prompt(rev, [], {})
        inputs = "Verified listing identities, completed OHLCV sessions, benchmark history and setup evidence IDs."
        columns = COLUMNS
    elif card == "threats":
        prompt = build_prompt(rev, card, [], [], {"threat_version":2,"exposure_required":True})
        inputs = "Frozen listings, issuer disclosures, dated category sources and evidence linking each event to the company."
        columns = HEADERS[card]
    else:
        prompt = build_prompt(rev, card, [], [("A","B")], {"version":2,"packets":{}})
        inputs = "Assigned listing pairs, frozen evidence for each side, benchmark-relative features and dated catalysts."
        columns = pairwise_columns
    # The final line is the per-run JSON evidence packet. Retain the shared instructions.
    prompt = "\n".join(line for line in prompt.rsplit("\n", 1)[0].splitlines() if not line.startswith("["))
    return {"id": card, "name": INTRO[card][0], "summary": INTRO[card][1], "inputs": inputs,
            "prompt": prompt.strip(), "columns": list(columns)}


async def present(db, owner, board, *, sequence=None, portfolio="india"):
    latest = {}
    extra = [key for key in board["enabled"] if key not in CARDS]
    if extra:
        stage = storage.Stage
        card = stage.summary_json["card"].as_string()
        from sqlalchemy import func
        ranked = select(stage.id, func.row_number().over(partition_by=card,
            order_by=(Workflow.sequence.desc(), stage.id.desc())).label("rank")).join(Workflow).where(
                Workflow.user_id == owner, Workflow.portfolio == portfolio, storage.of_kind("attempt"), card.in_(extra))
        if sequence is not None:
            ranked = ranked.where(Workflow.sequence == sequence)
        ranked = ranked.subquery()
        ids = select(ranked.c.id).where(ranked.c.rank == 1)
        result = stage.summary_json["result"]
        expected = stage.summary_json["input_count"].as_integer()
        legacy_rows = case((expected.is_(None), result["rows"]))
        rows = await db.execute(select(card, stage.id, Workflow.sequence, stage.status, stage.created_at,
            stage.updated_at, result["error"].as_string(), legacy_rows, expected, result["assessment"],
            stage.summary_json["recovered_from"].as_integer(), stage.summary_json["revision_id"].as_integer(),
            result["no_matches"].as_boolean())
            .join(Workflow).where(stage.id.in_(ids)))
        for key, i, seq, status, started, updated_at, error, saved, expected_count, counts, recovery_parent, revision_id, no_matches in rows:
            entry = {"id": i, "sequence": seq, "status": status,
                     "started_at": started.replace(tzinfo=timezone.utc).isoformat()}
            if status in ("completed", "partial", "failed", "cancelled", "unassessed") and updated_at:
                entry.update(finished_at=updated_at.replace(tzinfo=timezone.utc).isoformat(),
                             duration_seconds=max(0, round((updated_at - started).total_seconds())))
            if key == "bottom":
                if expected_count is not None:
                    entry["expected"] = expected_count
                    if isinstance(counts, dict):
                        entry.update(assessed=counts["assessed"], returned=counts["returned"], scored=counts["scored"],
                            quality=f"{counts['scored']} scored · {counts['no_setup']} no setup · {counts['missing']} unassessed",
                            duration_seconds=max(0, round((updated_at-started).total_seconds())))
                    elif recovery_parent:
                        entry["recovered_from"] = recovery_parent
                        entry["quality"] = "Evidence recovery scheduled"
                    if error:
                        entry["error"] = error
                    latest[key] = entry
                    continue
                if isinstance(saved, list) or revision_id:
                    from . import bottom_rows
                    from .bottom import assessment
                    revision = await storage.lookup(db, owner, portfolio, "revision", revision_id, sequence=seq,
                                                    card="bottom") if revision_id else None
                    if revision:
                        inputs = bottom_rows.inputs(revision.manifest)
                        state = {"failed":"failed", "cancelled":"cancelled", "processing":"pending"}.get(status, "missing")
                        saved = bottom_rows.reconcile(inputs, saved or (), state=state,
                                                      reason=error or "No assessment recorded in this historical attempt")
                if isinstance(saved, list):
                    counts = assessment(saved)
                    entry.update(expected=len(saved), returned=len(saved), assessed=counts["assessed"], scored=counts["scored"],
                                 quality=f"{counts['scored']} scored · {counts['no_setup']} no setup · {counts['missing']} unassessed")
                    entry["duration_seconds"] = max(0, round((updated_at-started).total_seconds()))
                    if status in ("completed", "partial", "unassessed"):
                        entry["status"] = counts["status"] if saved else status
                        error = counts["error"]
                if error:
                    entry["error"] = error
                latest[key] = entry
                continue
            if isinstance(saved, list):
                complete = sum(row.get("score") is not None and row.get("coverage") == "Complete" for row in saved)
                assessed = sum(row.get("score") is not None for row in saved)
                entry["assessed"] = assessed
                entry["scored"] = assessed
                entry["expected"] = len(saved)
                entry["quality"] = f"{complete} complete · {assessed-complete} provisional · {len(saved)-assessed} unassessed"
                if not error and status in ("partial", "unassessed") and (key == csv_scorecard.CARD or key in THEMES):
                    from .csv_scorecard_runs import coverage_diagnostic

                    error = coverage_diagnostic(saved)
            if no_matches:
                entry["quality"] = "Complete · zero qualifying listings"
            if error:
                entry["error"] = error
            latest[key] = entry

    removed = set(board.get("removed", []))
    presets = presets_for(board["enabled"])
    if removed:
        presets = {key: remaining_weights(w, removed) for key, w in presets.items()}
    packages = {key: remaining_weights(w, removed) for key,w in board.get("saved_profiles", {}).items()} if removed else board.get("saved_profiles", {})
    from .market_policy import shared_us
    capabilities = {"shared_cards": [card for card in INTRO if shared_us(card)]} if portfolio == "indmoney_us" else {}
    us_bottom_summary = US_SHARED_BOTTOM_SUMMARY if "bottom" in capabilities.get("shared_cards", []) else US_BOTTOM_SUMMARY
    return {**board, **capabilities, "saved_profiles": packages, "investor_presets": presets, "latest": latest,
            "catalog": [{"id": key, "name": name,
                         "summary": us_bottom_summary if portfolio == "indmoney_us" and key == "bottom" else intro}
                        for key, (name, intro) in INTRO.items()]}
