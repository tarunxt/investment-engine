"""Reuse accepted India incumbent grades on exactly matching frozen evidence."""

from datetime import datetime
import logging
import re

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.domains.runs.output_provenance import load_output_provenance
from . import storage, technical_output, technical_records
from .universe import digest

log = logging.getLogger(__name__)
ARCHIVE_KEY = "technical_incumbent_grades"
LOOKBACK = 32
SNAPSHOT_NAMES = {
    "openai": re.compile(r"(?:gpt-[a-z0-9.-]+|o[0-9][a-z0-9.-]*)-20\d{2}-\d{2}-\d{2}"),
    "anthropic": re.compile(r"claude-[a-z0-9.-]+-20\d{6}"),
}


def pinned_model(target):
    """A current request must name the exact snapshot itself."""
    provider, model = target.get("provider", ""), target.get("model", "")
    signature = SNAPSHOT_NAMES.get(provider)
    return {"provider": provider, "model": model} if signature and signature.fullmatch(model) else None


def exact_inputs(research, keys, mode):
    """Hash the actual per-row model input and its five dated source records."""
    compact = mode == "legacy"
    rubric = ([technical_records.MODE_MARKERS[mode], technical_records.LEGACY_INSTRUCTION]
              if compact else technical_output.incumbent_instructions(research))
    fingerprints = {}
    for key in keys:
        ledger = research["technical"][key]
        sources = ledger.get("sources") or {}
        if not isinstance(sources, dict) or any(not isinstance(source, dict) for source in sources.values()):
            continue
        stock = sources.get("stock", {})
        instrument = stock.get("instrument")
        if not instrument:
            continue
        observations = technical_records.legacy_observations(research, key)
        if not observations:
            continue
        cutoff = datetime.fromisoformat(ledger["as_of"])
        vintage = []
        for bar in observations:
            published = bar.get("published_at")
            try:
                observed = datetime.fromisoformat(published or bar.get("received_at"))
            except (TypeError, ValueError):
                break
            if (observed.tzinfo is None or observed > cutoff or not bar.get("basis") or not bar.get("url")
                    or bar.get("isin") not in (None, instrument)):
                break
            # A later re-download can share a verified exchange edition. In
            # the absence of publication evidence the receipt is the vintage.
            vintage.append({k: v for k, v in bar.items() if not (published and k == "received_at")})
        if len(vintage) != len(observations):
            continue
        candles = [[bar[name] for name in ("as_of", "open", "high", "low", "close")] for bar in observations]
        payload = [candle[1:] for candle in candles] if compact else technical_output.incumbent_prompt_row(key, research)
        if not compact and payload["recent_candles"] != candles:
            continue
        benchmark = sources.get("benchmark", {}) if not compact else {}
        try:
            fingerprints[key] = digest([
                "technical-india-incumbent-v1", mode, rubric, key, ledger.get("canonical_listing", key),
                instrument, vintage, stock.get("action_url"), stock.get("actions"),
                benchmark.get("instrument"), benchmark.get("history_hash"), benchmark.get("actions"), payload,
            ])
        except (TypeError, ValueError):
            # Malformed evidence can still follow the normal scorecard path.
            continue
    return fingerprints


async def find(db, owner, before_id, model, fingerprints):
    if not fingerprints:
        return {}
    stage = storage.Stage
    archive = stage.summary_json[ARCHIVE_KEY]
    query = (select(stage.id, archive["grades"]).select_from(stage).join(storage.Workflow)
             .where(storage.Workflow.user_id == owner, storage.Workflow.portfolio == "india",
                    storage.of_kind("attempt"), stage.id < before_id,
                    archive["model"]["provider"].as_string() == model["provider"],
                    archive["model"]["model"].as_string() == model["model"])
             .order_by(stage.id.desc()).limit(LOOKBACK))
    try:
        async with db.begin_nested():
            candidates = (await db.execute(query)).all()
    except SQLAlchemyError:
        log.warning("Unable to read Technical incumbent reuse grades", exc_info=True)
        return {}
    selected = {}
    for source_id, grades in candidates:
        for key in fingerprints.keys() - selected.keys():
            row = (grades or {}).get(key) or {}
            grade, job = row.get("grade"), row.get("job")
            if row.get("input") == fingerprints[key] and type(grade) is int and -3 <= grade <= 3 and job:
                selected[key] = {"grade": grade, "job": job, "attempt": source_id,
                                 "annotation": row.get("annotation"), "model": model}
        if len(selected) == len(fingerprints):
            break
    return selected


def apply(research, reused):
    if not reused:
        return research
    grades = {**research.get("carried_legacy_grades", {}),
              **{key: (row["grade"], row["job"]) for key, row in reused.items()}}
    comments = {**research.get("carried_comments", {}),
                **{key: (row["annotation"], row["job"]) for key, row in reused.items() if row.get("annotation")}}
    return {**research, "carried_legacy_grades": grades, "carried_comments": comments}


def audit(out, reused):
    if reused:
        out["technical_counts"]["legacy_reused"] = len(reused)
        for row in out["rows"]:
            entry = reused.get(row["listing"])
            if entry:
                row["legacy_reuse"] = {"attempt_id": entry["attempt"], "job_id": entry["job"], **entry["model"]}


async def archive_grades(db, owner, out, settings):
    fingerprints = settings.get("technical_incumbent_inputs") or {}
    model = pinned_model(settings["targets"][0]) if fingerprints else None
    if not model:
        return None
    paid_jobs = set(out["job_ids"])
    rows = {row["listing"]: row for row in out["rows"]
            if row["listing"] in fingerprints and row.get("legacy_grade_job") in paid_jobs
            and type(row["signed_terms"]["candles"]) is int and not row.get("model_disagreement")}
    try:
        async with db.begin_nested():
            actual = await load_output_provenance(db, user_id=owner,
                                                  job_ids={row["legacy_grade_job"] for row in rows.values()})
    except SQLAlchemyError:
        log.warning("Unable to verify Technical incumbent response identity", exc_info=True)
        return None
    accepted = {}
    for key, row in rows.items():
        job = row["legacy_grade_job"]
        if actual.get(job, {}).get("identities") != [model]:
            continue
        accepted[key] = {"input": fingerprints[key], "grade": row["signed_terms"]["candles"], "job": job,
                         "annotation": next(iter(row.get("raw_rows") or ()), None)}
    return {"model": model, "grades": accepted} if accepted else None
