"""Gmail wake-up for the account that owns the Cred-X GPT relay."""

from sqlalchemy import select

from app.core.config import settings
from app.domains.scorecards import storage


KIND = "scorecard_parameters_waiting"
ACTION = "mail.scorecard_parameters_waiting"
PREFERENCE = "gpt_scorecard_parameters"
SUBJECT = "Cred-X: Stage 3 inputs ready"


def recipient(user):
    # The existing private GPT inbox may only receive wakes from its verified
    # owner. Other Cred-X accounts must not activate this shared relay.
    inbox = settings.bullpen_stage1_completion_recipient.strip()
    sender = settings.smtp_from_email.strip()
    owner = (getattr(user, "email", "") or "").strip().casefold()
    verified = getattr(user, "is_verified", False)
    if verified and settings.smtp_host and inbox and sender and owner in {inbox.casefold(), sender.casefold()}:
        return inbox
    return None


def still_waiting(session, owner_id, workflow_id, revision_id):
    from app.domains.runs.router import AUTO_REBALANCE_ACTIVE_STATUSES
    from app.domains.scorecards.screener_parameters_routes import baselines

    parent = session.get(storage.Workflow, workflow_id)
    if (parent is None or parent.user_id != owner_id or parent.portfolio not in {"india", "indmoney_us"}
            or parent.status not in AUTO_REBALANCE_ACTIVE_STATUSES):
        return False
    stage = storage.Stage
    newest = session.scalar(select(stage.id).where(stage.workflow_id == parent.id, *baselines())
        .order_by(stage.id.desc()).limit(1))
    if newest != revision_id:
        return False
    enriched = session.scalar(select(stage.id).where(stage.workflow_id == parent.id,
        storage.of_kind("revision"), stage.summary_json["parameters_base_revision_id"].as_integer() == revision_id)
        .limit(1))
    return enriched is None
