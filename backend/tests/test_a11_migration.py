"""Bounded A11 migration qualification; execute only inside Docker CI."""
import os
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4
import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Date, DateTime, create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.schema import CreateSchema, DropSchema

BACKEND = Path(__file__).parents[1]
A11_REVISION = 'jobs_admission_dispatch_001'
ARCHIVE_REVISION = 'market_evidence_archive_001'
OUTCOME_REVISION = 'technical_outcome_labels_001'
BOTTOM_FISHING_REVISION = 'bottom_fishing_inputs_001'
TRADES_REVISION = 'portfolio_trades_001'
BUY_HISTORY_REVISION = 'portfolio_trade_order_ref_001'
PORTFOLIO_SESSION_REVISION = 'portfolio_market_session_001'
SWING_PLAYBOOKS_REVISION = 'swing_playbooks_001'
REBALANCE_EVENTS_REVISION = 'rebalance_events_001'
REBALANCE_EVENTS_TABLE = 'auto_rebalance_workflow_events'
PORTFOLIO_PNL_REVISION = 'dashboard_us_pnl_001'
PORTFOLIO_BACKFILL_REVISION = 'dashboard_pnl_backfill_001'
PORTFOLIO_RISK_REVISION = 'portfolio_risk_001'
BROWSER_SESSION_REFRESH_REVISION = 'browser_session_refresh_001'
PROTECTIVE_RUNTIME_REVISION = 'protective_runtime_001'
PROTECTIVE_MAIL_TEST_REVISION = 'protective_mail_test_001'
PROTECTIVE_MAIL_TEST_TABLE = 'protective_mail_test_receipts'
NATIVE_THREAT_REVISION = 'native_threat_relay_001'
PROTECTIVE_TABLES = {'protective_positions', 'protective_level_revisions', 'protective_events', 'protective_event_updates', 'protective_mail_outbox', PROTECTIVE_MAIL_TEST_TABLE}
PORTFOLIO_SNAPSHOT_TABLES = ('zerodha_portfolio_snapshots', 'indmoney_us_portfolio_snapshots')
SWING_PLAYBOOKS_TABLES = ('swing_playbooks_runs', 'swing_playbooks_settings')

def config():
    value = Config(str(BACKEND / 'alembic.ini'))
    value.set_main_option('script_location', str(BACKEND / 'alembic'))
    return value

def test_a11_migration_adds_one_revision_to_main_head():
    graph = ScriptDirectory.from_config(config())
    assert len(graph.get_heads()) == 1
    assert graph.get_revision(A11_REVISION).down_revision == 'a12_cost_session_merge_001'
    delta = list(graph.iterate_revisions(A11_REVISION, 'a12_cost_session_merge_001'))
    assert [revision.revision for revision in delta] == [A11_REVISION]
    roadmap = graph.iterate_revisions(OUTCOME_REVISION, A11_REVISION)
    assert [revision.revision for revision in roadmap] == [OUTCOME_REVISION, ARCHIVE_REVISION]
    assert graph.get_revision(BOTTOM_FISHING_REVISION).down_revision == OUTCOME_REVISION
    assert graph.get_revision(PORTFOLIO_SESSION_REVISION).down_revision == BUY_HISTORY_REVISION
    assert graph.get_revision(SWING_PLAYBOOKS_REVISION).down_revision == PORTFOLIO_SESSION_REVISION
    assert graph.get_revision(REBALANCE_EVENTS_REVISION).down_revision == SWING_PLAYBOOKS_REVISION
    assert graph.get_revision(PORTFOLIO_PNL_REVISION).down_revision == REBALANCE_EVENTS_REVISION
    assert graph.get_revision(PORTFOLIO_BACKFILL_REVISION).down_revision == PORTFOLIO_PNL_REVISION
    assert graph.get_revision(PORTFOLIO_RISK_REVISION).down_revision == PORTFOLIO_BACKFILL_REVISION
    assert graph.get_revision(BROWSER_SESSION_REFRESH_REVISION).down_revision == PORTFOLIO_RISK_REVISION
    assert graph.get_current_head() == NATIVE_THREAT_REVISION
    assert graph.get_revision(NATIVE_THREAT_REVISION).down_revision == PROTECTIVE_MAIL_TEST_REVISION
    assert graph.get_revision(PROTECTIVE_MAIL_TEST_REVISION).down_revision == PROTECTIVE_RUNTIME_REVISION
    assert graph.get_revision(PROTECTIVE_RUNTIME_REVISION).down_revision == BROWSER_SESSION_REFRESH_REVISION
    from app.domains.scorecards.recovery_schema import APPROVED_UPGRADES
    assert APPROVED_UPGRADES[BUY_HISTORY_REVISION] == (REBALANCE_EVENTS_REVISION, SWING_PLAYBOOKS_REVISION, PORTFOLIO_SESSION_REVISION)
    assert APPROVED_UPGRADES[PORTFOLIO_SESSION_REVISION] == (REBALANCE_EVENTS_REVISION, SWING_PLAYBOOKS_REVISION)
    assert APPROVED_UPGRADES[SWING_PLAYBOOKS_REVISION] == (REBALANCE_EVENTS_REVISION,)
    for revision, expected in APPROVED_UPGRADES.items():
        assert tuple(step.revision for step in graph.iterate_revisions(REBALANCE_EVENTS_REVISION, revision)) == expected
    forward = graph.iterate_revisions(graph.get_current_head(), A11_REVISION)
    assert {OUTCOME_REVISION, BOTTOM_FISHING_REVISION} <= {revision.revision for revision in forward}



@pytest.mark.parametrize('starting_revision', [
    PORTFOLIO_BACKFILL_REVISION, PORTFOLIO_RISK_REVISION, PROTECTIVE_RUNTIME_REVISION, PROTECTIVE_MAIL_TEST_REVISION,
])
def test_contained_schema_upgrade_is_narrow_and_idempotent(monkeypatch, starting_revision):
    from app.domains.scorecards import recovery_schema

    head = starting_revision
    upgrades, reads = [], []
    connection = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"),
                                 in_transaction=lambda: True, execute=reads.append)
    context = SimpleNamespace(get_current_heads=lambda: (head,))
    monkeypatch.setattr(recovery_schema.MigrationContext, "configure", lambda value: context)

    def upgrade(value, revision):
        nonlocal head
        assert value.attributes["connection"] is connection
        upgrades.append(revision)
        head = revision

    monkeypatch.setattr(recovery_schema.command, "upgrade", upgrade)
    value = config()
    recovery_schema.apply(connection, value)
    recovery_schema.apply(connection, value)
    assert upgrades == [NATIVE_THREAT_REVISION]
    assert "connection" not in value.attributes
    selections = [str(item) for item in reads]
    assert sum("FROM portfolio_risk_snapshots" in item for item in selections) == 2
    assert sum("FROM outbox" in item for item in selections) == 0
    assert sum("FROM dashboard_pnl_backfills" in item for item in selections) == 2
    assert sum("FROM native_threat_requests" in item for item in selections) == 2
    assert sum("auth_refresh_intents.browser_prepared_at" in item for item in selections) == 2
    assert sum("SET LOCAL" in item for item in selections) == 2
    for table in PROTECTIVE_TABLES:
        assert sum(f'FROM {table}' in item for item in selections) == 2

def assert_roadmap_schema(db, baseline_tables, *, native=True):
    from app.models import (AutoRebalanceWorkflowEvent, BottomFishingIssuerInput, BottomFishingSessionInput,
                            DashboardPnlBackfill, DashboardUsSessionEstimate,
                            MarketActionWindow, MarketDailyBar,
                            MarketInstrumentIdentity, PortfolioRiskSnapshot, PortfolioTrade, SwingPlaybooksRun, SwingPlaybooksSettings,
                            TechnicalOutcomeBatch, ProtectiveMailTest, NativeThreatRequest)

    inspector = inspect(db)
    tables = [model.__table__ for model in (MarketActionWindow, MarketDailyBar, MarketInstrumentIdentity,
                                            TechnicalOutcomeBatch, BottomFishingSessionInput, BottomFishingIssuerInput,
                                            PortfolioTrade, SwingPlaybooksRun, SwingPlaybooksSettings,
                                            AutoRebalanceWorkflowEvent, DashboardUsSessionEstimate, DashboardPnlBackfill, PortfolioRiskSnapshot, ProtectiveMailTest)]
    if native:
        tables.append(NativeThreatRequest.__table__)
    assert set(inspector.get_table_names()) == baseline_tables | {table.name for table in tables} | PROTECTIVE_TABLES
    for table in tables:
        assert [(col['name'], col['nullable']) for col in inspector.get_columns(table.name)] == [
            (col.name, col.nullable) for col in table.columns
        ]
        assert inspector.get_pk_constraint(table.name)['constrained_columns'] == list(table.primary_key.columns.keys())
        assert {(index['name'], tuple(index['column_names'])) for index in inspector.get_indexes(table.name)
                if not index.get('duplicates_constraint')} == {
            (index.name, tuple(index.columns.keys())) for index in table.indexes
        }
    foreign_key, = inspector.get_foreign_keys(TechnicalOutcomeBatch.__tablename__)
    assert foreign_key['constrained_columns'] == ['attempt_id']
    assert foreign_key['referred_table'] == 'auto_rebalance_workflow_stages'
    assert foreign_key['referred_columns'] == ['id']
    assert foreign_key['options'].get('ondelete') == 'CASCADE'
    test_fk, = inspector.get_foreign_keys(PROTECTIVE_MAIL_TEST_TABLE)
    assert test_fk['constrained_columns'] == ['user_id']
    assert test_fk['referred_table'] == 'users'
    assert test_fk['options'].get('ondelete') == 'CASCADE'
    assert {tuple(u['column_names']) for u in inspector.get_unique_constraints(PROTECTIVE_MAIL_TEST_TABLE)} == {('id',), ('message_id',)}
    risk_table = PortfolioRiskSnapshot.__tablename__
    risk_fk, = inspector.get_foreign_keys(risk_table)
    assert risk_fk['constrained_columns'] == ['user_id']
    assert risk_fk['referred_table'] == 'users'
    assert risk_fk['options'].get('ondelete') == 'CASCADE'
    risk_unique, = inspector.get_unique_constraints(risk_table)
    assert risk_unique['column_names'] == ['user_id', 'market', 'session_date', 'slot']
    event_fk, = inspector.get_foreign_keys(REBALANCE_EVENTS_TABLE)
    assert event_fk['constrained_columns'] == ['workflow_id']
    assert event_fk['referred_table'] == 'auto_rebalance_workflows'
    assert event_fk['referred_columns'] == ['id']
    assert event_fk['options'].get('ondelete') == 'CASCADE'
    event_unique, = inspector.get_unique_constraints(REBALANCE_EVENTS_TABLE)
    assert event_unique['column_names'] == ['workflow_id', 'observation_id']
    for table in SWING_PLAYBOOKS_TABLES:
        foreign_key, = inspector.get_foreign_keys(table)
        assert foreign_key['constrained_columns'] == ['owner_id']
        assert foreign_key['referred_table'] == 'users'
        assert foreign_key['referred_columns'] == ['id']
        assert foreign_key['options'].get('ondelete') == 'CASCADE'
    check, = inspector.get_check_constraints(SwingPlaybooksRun.__tablename__)
    assert check['name'] == 'swing_playbooks_valid_status'
    for name in PORTFOLIO_SNAPSHOT_TABLES:
        session_column, = [col for col in inspector.get_columns(name) if col['name'] == 'market_session_date']
        assert isinstance(session_column['type'], Date) and session_column['nullable']
    browser_column, = [col for col in inspector.get_columns('auth_refresh_intents') if col['name'] == 'browser_prepared_at']
    assert isinstance(browser_column['type'], DateTime) and browser_column['nullable']

@pytest.mark.skipif(not os.getenv('CREDX_AUDIT_TEST_POSTGRES_URL')
                   or os.getenv('CREDX_AUDIT_DISPOSABLE_DB') != '1'
                   or not Path('/.dockerenv').exists(), reason='Explicit disposable Docker PostgreSQL not configured')
def test_bounded_a11_upgrade_preserves_historical_rows(monkeypatch):
    from alembic import command
    from app.domains.scorecards.recovery_schema import apply as apply_recovery_schema
    url = make_url(os.environ['CREDX_AUDIT_TEST_POSTGRES_URL'])
    if url.get_backend_name() != 'postgresql' or not (url.database or '').startswith('credx_audit_test'):
        pytest.fail('Refusing non-disposable PostgreSQL migration target')
    schema = 'a11_migration_' + uuid4().hex
    admin = create_engine(url)
    with admin.begin() as db:
        db.execute(CreateSchema(schema))
    isolated_url = url.set(query={'options': '-csearch_path=' + schema})
    isolated = create_engine(isolated_url)
    try:
        monkeypatch.setenv('DATABASE_URL', isolated_url.render_as_string(hide_password=False))
        # Real existing parent branch and exact A11 revision, not metadata reconstruction.
        # Never upgrade unrelated heads, including excluded Bullpen data repairs.
        command.upgrade(config(), 'a12_cost_session_merge_001')
        with isolated.begin() as db:
            with pytest.raises(RuntimeError, match="outside the approved contained schema upgrade path"):
                apply_recovery_schema(db, config())
            assert db.scalar(text('SELECT version_num FROM alembic_version')) == 'a12_cost_session_merge_001'
        historical_id = uuid4()
        with isolated.begin() as db:
            db.execute(text('INSERT INTO outbox (id,topic,payload,created_at,attempts) VALUES (:id,:topic,CAST(:payload AS jsonb),CURRENT_TIMESTAMP,0)'),
                       {'id': historical_id, 'topic': 'historical.synthetic', 'payload': '{"fixture":true}'})
        command.upgrade(config(), A11_REVISION)
        with isolated.connect() as db:
            assert db.scalar(text('SELECT version_num FROM alembic_version')) == A11_REVISION
            assert db.scalar(text('SELECT topic FROM outbox WHERE id=:id'), {'id': historical_id}) == 'historical.synthetic'
            assert db.execute(text('SELECT state,job_id,claim_token FROM outbox WHERE id=:id'), {'id': historical_id}).one() == (None,None,None)
            inspector = inspect(db)
            baseline_tables = set(inspector.get_table_names())
            assert 'job_admissions' in baseline_tables
            uniques = inspector.get_unique_constraints('job_admissions')
            assert any(set(item['column_names']) == {'user_id','operation','request_key_hash'} for item in uniques)
            assert any(set(item['column_names']) == {'job_id'} for item in inspector.get_unique_constraints('outbox'))
        # Idempotent targeted upgrade must preserve the ledger.
        command.upgrade(config(), A11_REVISION)

        # Test only the reviewed additive schema revisions in the downgrade path.
        with isolated.begin() as db:
            apply_recovery_schema(db, config())
        with isolated.connect() as db:
            assert db.scalar(text('SELECT version_num FROM alembic_version')) == NATIVE_THREAT_REVISION
            assert_roadmap_schema(db, baseline_tables)
        from app.models import NativeThreatRequest

        ledger = NativeThreatRequest.__table__
        # Normal and contained releases converge on the same private ledger.
        command.upgrade(config(), NATIVE_THREAT_REVISION)
        with isolated.begin() as db:
            native = inspect(db)
            assert [(column['name'], column['nullable']) for column in native.get_columns(ledger.name)] == [
                (column.name, column.nullable) for column in ledger.columns
            ]
            unique, = native.get_unique_constraints(ledger.name)
            assert unique['column_names'] == ['user_id', 'market', 'request_key']
            owner, = native.get_foreign_keys(ledger.name)
            assert owner['constrained_columns'] == ['user_id'] and owner['referred_table'] == 'users'
            assert owner['options'].get('ondelete') == 'CASCADE'
            apply_recovery_schema(db, config())
            assert db.scalar(text('SELECT version_num FROM alembic_version')) == NATIVE_THREAT_REVISION
            assert db.scalar(text('SELECT topic FROM outbox WHERE id=:id'), {'id': historical_id}) == 'historical.synthetic'
        command.downgrade(config(), PROTECTIVE_MAIL_TEST_REVISION)
        with isolated.connect() as db:
            assert ledger.name not in inspect(db).get_table_names()
            assert_roadmap_schema(db, baseline_tables, native=False)
        # Explicit approved additive path from the prior production head and
        # rollback only the isolated test table; original incident/outbox unchanged.
        command.downgrade(config(), PROTECTIVE_RUNTIME_REVISION)
        with isolated.begin() as db:
            assert PROTECTIVE_MAIL_TEST_TABLE not in inspect(db).get_table_names()
            assert PROTECTIVE_TABLES - {PROTECTIVE_MAIL_TEST_TABLE} <= set(inspect(db).get_table_names())
            assert db.scalar(text('SELECT topic FROM outbox WHERE id=:id'), {'id': historical_id}) == 'historical.synthetic'
            apply_recovery_schema(db, config())
            apply_recovery_schema(db, config())
            assert db.scalar(text('SELECT version_num FROM alembic_version')) == NATIVE_THREAT_REVISION
            assert_roadmap_schema(db, baseline_tables)
        # Exercise the current production starting revision and repeat the
        # contained promotion after the next deploy has nothing to migrate.
        command.downgrade(config(), PORTFOLIO_RISK_REVISION)
        with isolated.begin() as db:
            assert 'browser_prepared_at' not in {col['name'] for col in inspect(db).get_columns('auth_refresh_intents')}
            apply_recovery_schema(db, config())
            apply_recovery_schema(db, config())
            assert db.scalar(text('SELECT version_num FROM alembic_version')) == NATIVE_THREAT_REVISION
            assert_roadmap_schema(db, baseline_tables)
        # The previous production recovery release stopped before the risk table.
        command.downgrade(config(), PORTFOLIO_BACKFILL_REVISION)
        with isolated.begin() as db:
            assert 'portfolio_risk_snapshots' not in inspect(db).get_table_names()
            apply_recovery_schema(db, config())
            apply_recovery_schema(db, config())
            assert db.scalar(text('SELECT version_num FROM alembic_version')) == NATIVE_THREAT_REVISION
            assert_roadmap_schema(db, baseline_tables)
            assert db.scalar(text('SELECT topic FROM outbox WHERE id=:id'), {'id': historical_id}) == 'historical.synthetic'
        # Other contained release checkpoints can still upgrade.
        command.downgrade(config(), SWING_PLAYBOOKS_REVISION)
        with isolated.begin() as db:
            assert REBALANCE_EVENTS_TABLE not in inspect(db).get_table_names()
            apply_recovery_schema(db, config())
            apply_recovery_schema(db, config())
            assert db.scalar(text('SELECT version_num FROM alembic_version')) == NATIVE_THREAT_REVISION
            assert_roadmap_schema(db, baseline_tables)
        command.downgrade(config(), PORTFOLIO_SESSION_REVISION)
        with isolated.begin() as db:
            assert set(SWING_PLAYBOOKS_TABLES).isdisjoint(inspect(db).get_table_names())
            apply_recovery_schema(db, config())
            apply_recovery_schema(db, config())
            assert db.scalar(text('SELECT version_num FROM alembic_version')) == NATIVE_THREAT_REVISION
            assert_roadmap_schema(db, baseline_tables)
        command.downgrade(config(), BUY_HISTORY_REVISION)
        with isolated.begin() as db:
            for table in PORTFOLIO_SNAPSHOT_TABLES:
                assert 'market_session_date' not in {col['name'] for col in inspect(db).get_columns(table)}
            apply_recovery_schema(db, config())
            assert db.scalar(text('SELECT version_num FROM alembic_version')) == NATIVE_THREAT_REVISION
            assert_roadmap_schema(db, baseline_tables)
        command.downgrade(config(), A11_REVISION)
        with isolated.connect() as db:
            assert db.scalar(text('SELECT version_num FROM alembic_version')) == A11_REVISION
            assert set(inspect(db).get_table_names()) == baseline_tables
            assert db.scalar(text('SELECT topic FROM outbox WHERE id=:id'), {'id': historical_id}) == 'historical.synthetic'
        # The recovery release also resumes after an archive-only install.
        command.upgrade(config(), ARCHIVE_REVISION)
        with isolated.begin() as db:
            apply_recovery_schema(db, config())
        # Production already had the outcomes tables when the screener was released.
        command.downgrade(config(), OUTCOME_REVISION)
        with isolated.connect() as db:
            assert 'bottom_fishing_session_inputs' not in inspect(db).get_table_names()
            assert 'bottom_fishing_issuer_inputs' not in inspect(db).get_table_names()
        with isolated.begin() as db:
            apply_recovery_schema(db, config())
        command.downgrade(config(), TRADES_REVISION)
        with isolated.connect() as db:
            assert 'broker_order_id' not in {col['name'] for col in inspect(db).get_columns('portfolio_trades')}
        with isolated.begin() as db:
            apply_recovery_schema(db, config())
        with isolated.connect() as db:
            assert db.scalar(text('SELECT version_num FROM alembic_version')) == NATIVE_THREAT_REVISION
            assert_roadmap_schema(db, baseline_tables)
            assert db.scalar(text('SELECT topic FROM outbox WHERE id=:id'), {'id': historical_id}) == 'historical.synthetic'
    finally:
        isolated.dispose()
        with admin.begin() as db:
            db.execute(DropSchema(schema, cascade=True))
        admin.dispose()
