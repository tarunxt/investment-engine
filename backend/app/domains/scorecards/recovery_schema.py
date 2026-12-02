"""Promote only the additive Technical schema in the contained host release."""
from alembic import command
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from alembic.script.revision import RevisionError
from alembic.util import CommandError
from sqlalchemy import select, text

from .market_archive_models import MarketActionWindow, MarketDailyBar, MarketInstrumentIdentity
from .technical_outcome_models import TechnicalOutcomeBatch

ARCHIVE = "market_evidence_archive_001"
OUTCOMES = "technical_outcome_labels_001"
APPROVED_UPGRADES = {
    "jobs_admission_dispatch_001": (OUTCOMES, ARCHIVE),
    ARCHIVE: (OUTCOMES,),
}


def verify_tables(connection):
    for model in (MarketDailyBar, MarketActionWindow, MarketInstrumentIdentity, TechnicalOutcomeBatch):
        connection.execute(select(model.__table__).limit(0))


def apply(connection, config):
    """Apply reviewed revisions on the release transaction and check their schema."""
    if connection.dialect.name != "postgresql" or not connection.in_transaction():
        raise RuntimeError("A PostgreSQL release transaction is required")
    context = MigrationContext.configure(connection)
    heads = context.get_current_heads()
    if len(heads) != 1:
        raise RuntimeError("Technical schema promotion requires one existing database revision")
    current = heads[0]
    graph = ScriptDirectory.from_config(config)
    if current in APPROVED_UPGRADES:
        path = tuple(revision.revision for revision in graph.iterate_revisions(OUTCOMES, current))
        if path != APPROVED_UPGRADES[current]:
            raise RuntimeError("Unexpected revision in the Technical schema promotion path")
        connection.execute(text("SET LOCAL lock_timeout = '5s'"))
        connection.execute(text("SET LOCAL statement_timeout = '45s'"))
        config.attributes["connection"] = connection
        try:
            command.upgrade(config, OUTCOMES)
        finally:
            config.attributes.pop("connection", None)
        if context.get_current_heads() != (OUTCOMES,):
            raise RuntimeError("Technical schema revision was not recorded")
    elif current != OUTCOMES:
        # A later compatible release can use these tables without changing its schema.
        try:
            list(graph.iterate_revisions(current, OUTCOMES))
        except (CommandError, RevisionError) as exc:
            raise RuntimeError("Database revision is outside the approved Technical upgrade path") from exc
    verify_tables(connection)
