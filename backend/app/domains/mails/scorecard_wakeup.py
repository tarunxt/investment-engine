"""Gmail wake-up for the account that owns the Cred-X GPT relay."""

from sqlalchemy import select

from app.core.config import settings
from app.domains.scorecards import storage


KIND = "scorecard_parameters_waiting"
ACTION = "mail.scorecard_parameters_waiting"
PREFERENCE = "gpt_scorecard_parameters"
SUBJECT = "Cred-X: Stage 3 inputs ready"
FRESH_SCAN_KIND = "screener_fresh_scan_waiting"
FRESH_SCAN_ACTION = "mail.screener_fresh_scan_waiting"
FRESH_SCAN_SUBJECT = "Cred-X: India Stage 2 Screener.in Rule-Based Scan Requested"
SUBJECTS = {KIND: SUBJECT, FRESH_SCAN_KIND: FRESH_SCAN_SUBJECT}


def recipient(user):
    # The deployment's SMTP sender establishes the relay owner, including an
    # older profile whose general email-verification field was never populated.
    inbox = settings.bullpen_stage1_completion_recipient.strip()
    sender = settings.smtp_from_email.strip()
    owner = (getattr(user, "email", "") or "").strip().casefold()
    if not (getattr(user, "is_active", False) and settings.smtp_host and inbox and sender):
        return None
    if owner == sender.casefold() or (owner == inbox.casefold() and getattr(user, "is_verified", False)):
        return inbox
    return None


def still_waiting(session, owner_id, workflow_id, revision_id):
    from app.domains.runs.router import AUTO_REBALANCE_ACTIVE_STATUSES
    from app.domains.scorecards.screener_parameters_routes import baselines

    parent = session.get(storage.Workflow, workflow_id)
    if parent is None or parent.user_id != owner_id or parent.portfolio not in {"india", "indmoney_us"}:
        return False
    stage = storage.Stage
    newest = session.scalar(select(stage.id).where(stage.workflow_id == parent.id, *baselines())
        .order_by(stage.id.desc()).limit(1))
    if newest != revision_id:
        return False
    latest_workflow = session.scalar(select(storage.Workflow.id).where(
        storage.Workflow.user_id == owner_id, storage.Workflow.portfolio == parent.portfolio
    ).order_by(storage.Workflow.sequence.desc()).limit(1))
    if latest_workflow != parent.id:
        return False
    if parent.status not in AUTO_REBALANCE_ACTIVE_STATUSES:
        from app.domains.scorecards.partial_parameter_handoff import TERMINAL, qualified
        from app.domains.scorecards.universe import digest
        revision = session.get(stage, revision_id)
        if (parent.status not in TERMINAL or parent.completed_at is None or latest_workflow != parent.id
                or not revision or not qualified(revision.summary_json.get("manifest") or {})
                or digest(revision.summary_json["manifest"]) != revision.summary_json.get("digest")):
            return False
        request = session.scalar(select(stage).where(stage.workflow_id == parent.id,
            storage.of_kind("parameters_request", revision_id)).limit(1))
        if (not request or request.summary_json.get("qualified_partial") is not True
                or request.summary_json.get("manifest_sha256") != revision.summary_json.get("digest")):
            return False
    enriched = session.scalar(select(stage.id).where(stage.workflow_id == parent.id,
        storage.of_kind("revision"), stage.summary_json["parameters_base_revision_id"].as_integer() == revision_id)
        .limit(1))
    return enriched is None
