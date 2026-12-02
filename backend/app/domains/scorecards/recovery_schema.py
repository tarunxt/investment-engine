"""Promote the reviewed additive equity-analysis schema in the contained release."""
from alembic import command
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from alembic.script.revision import RevisionError
from alembic.util import CommandError
from sqlalchemy import select, text

from app.domains.bottom_fishing.evidence_models import BottomFishingIssuerInput, BottomFishingSessionInput

from .market_archive_models import MarketActionWindow, MarketDailyBar, MarketInstrumentIdentity
from .technical_outcome_models import TechnicalOutcomeBatch

ARCHIVE = "market_evidence_archive_001"
OUTCOMES = "technical_outcome_labels_001"
BOTTOM_FISHING = "bottom_fishing_inputs_001"
APPROVED_UPGRADES = {
    "jobs_admission_dispatch_001": (BOTTOM_FISHING, OUTCOMES, ARCHIVE),
    ARCHIVE: (BOTTOM_FISHING, OUTCOMES),
    OUTCOMES: (BOTTOM_FISHING,),
}


def verify_tables(connection):
    for model in (MarketDailyBar, MarketActionWindow, MarketInstrumentIdentity, TechnicalOutcomeBatch,
                  BottomFishingSessionInput, BottomFishingIssuerInput):
        connection.execute(select(model.__table__).limit(0))


def apply(connection, config):
    """Apply reviewed revisions on the release transaction and check their schema."""
    if connection.dialect.name != "postgresql" or not connection.in_transaction():
        raise RuntimeError("A PostgreSQL release transaction is required")
    context = MigrationContext.configure(connection)
    heads = context.get_current_heads()
    if len(heads) != 1:
        raise RuntimeError("Contained schema promotion requires one existing database revision")
    current = heads[0]
    graph = ScriptDirectory.from_config(config)
    if current in APPROVED_UPGRADES:
        path = tuple(revision.revision for revision in graph.iterate_revisions(BOTTOM_FISHING, current))
        if path != APPROVED_UPGRADES[current]:
            raise RuntimeError("Unexpected revision in the contained schema promotion path")
        connection.execute(text("SET LOCAL lock_timeout = '5s'"))
        connection.execute(text("SET LOCAL statement_timeout = '45s'"))
        config.attributes["connection"] = connection
        try:
            command.upgrade(config, BOTTOM_FISHING)
        finally:
            config.attributes.pop("connection", None)
        if context.get_current_heads() != (BOTTOM_FISHING,):
            raise RuntimeError("Contained schema revision was not recorded")
    elif current != BOTTOM_FISHING:
        # A later compatible release can use these tables without changing its schema.
        try:
            list(graph.iterate_revisions(current, BOTTOM_FISHING))
        except (CommandError, RevisionError) as exc:
            raise RuntimeError("Database revision is outside the approved contained schema upgrade path") from exc
    verify_tables(connection)
