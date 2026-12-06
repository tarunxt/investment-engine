"""Opt-in disposable PostgreSQL fixture. Never reads an application database URL.

Requires CREDX_AUDIT_TEST_DATABASE_URL pointing to an explicitly acknowledged
local credx_audit_test_* database. Each PostgreSQL test owns a random schema.
No production/provider/broker connection or application bootstrap is performed.
The Celery task body and repository are loaded from source with only external
adapters stubbed; Celery eager dispatch and actual ownership lifecycle execute.
"""
import ast
import builtins
import concurrent.futures
from contextlib import nullcontext
import logging
import os
import importlib.util
import tempfile
from pathlib import Path
import sys
import time
from threading import Barrier, Event
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch
from uuid import uuid4

from celery import Celery
from celery.exceptions import MaxRetriesExceededError
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

# Use the complete production Job shape; old hand-written projections omitted
# worker attributes and allowed fixture drift to stay hidden behind PG skips.
import app.models
from app.domains.jobs.models import Job
from app.domains.auth.models import User
from app.infrastructure.database.base import Base
from execution_health_fixture import guarded_target


ROOT = Path(__file__).parents[2]
def configured_sync_target():
    raw = os.environ.get('CREDX_AUDIT_TEST_DATABASE_URL')
    if not raw:
        return None
    # Reuse the health fixture's allowlist BEFORE selecting the sync driver.
    return guarded_target(raw, os.environ.get('CREDX_AUDIT_TEST_DATABASE_ACK')).set(
        drivername='postgresql+psycopg2')


URL = configured_sync_target()
spec = importlib.util.spec_from_file_location('a11_execution_harness_claim',
    ROOT / 'app/domains/jobs/execution_claim.py')
claim = importlib.util.module_from_spec(spec)
spec.loader.exec_module(claim)


def load_nodes(path, names, namespace):
    nodes = [n for n in ast.parse(path.read_text()).body
             if isinstance(n, (ast.ClassDef, ast.FunctionDef)) and n.name in names]
    module = ast.Module(body=[ast.ImportFrom(module='__future__', names=[ast.alias(name='annotations')], level=0), *nodes], type_ignores=[])
    exec(compile(ast.fix_missing_locations(module), str(path), 'exec'), namespace)


def stub_module(name, **values):
    module = ModuleType(name)
    module.__dict__.update(values)
    return module


class ExecutionHarness:
    """Generic ownership acceptance, with explicit provider adapter seams.

    Actual generic admission, checkpoints, repository writes and task code
    execute. Resource budget integration belongs to the separate A9 release.
    """
    def setUp(self):
        self.admin = create_engine(URL)
        self.schema = 'a11_synthetic_' + uuid4().hex
        with self.admin.begin() as connection:
            version = connection.scalar(text('SHOW server_version'))
            self.assertGreaterEqual(int(version.split('.')[0]), 16, version)
            connection.execute(CreateSchema(self.schema))
        self.engine = create_engine(URL, connect_args={'options': '-csearch_path=' + self.schema})
        self.configure_harness()

    def configure_harness(self):
        Base.metadata.create_all(self.engine, tables=[User.__table__, Job.__table__])
        self.sessions = sessionmaker(self.engine, expire_on_commit=False)
        with self.sessions() as db:
            db.add(Job(id=1, status='pending', prompt='synthetic prompt', provider='synthetic',
                       model='synthetic-model', runtime_metadata_json={'lineage': 'synthetic'}))
            db.commit()
        self.namespace = {'JobStatus': claim.JobStatus, 'Job': Job, 'select': select}
        load_nodes(ROOT / 'app/domains/jobs/repository.py', {'SyncJobRepository'}, self.namespace)
        self.repo = self.namespace['SyncJobRepository']
        self.settings = stub_module('app.core.config', settings=SimpleNamespace(recommendation_audit_enabled=False))
        self.modules = {'app.domains.jobs.execution_claim': claim, 'app.core.config': self.settings}
        self.module_patch = patch.dict(sys.modules, self.modules)
        self.module_patch.start()

    def tearDown(self):
        self.module_patch.stop()
        self.engine.dispose()
        with self.admin.begin() as connection:
            connection.execute(DropSchema(self.schema, cascade=True))
        self.admin.dispose()

    def row(self):
        with self.sessions() as db:
            return db.get(Job, 1)

    def admit(self, delivery='a', **kwargs):
        with self.sessions() as db:
            return claim.admit(db, 1, delivery, **kwargs)

    def test_concurrent_delivery_one_provider_entry(self):
        barrier = Barrier(2)
        entries = []
        def deliver(delivery):
            barrier.wait(timeout=5)
            token = self.admit(delivery)
            if token:
                owner = claim.ExecutionOwnership(self.sessions, 1, token)
                owner.before_call()
                entries.append(delivery)
                owner.after_call()
            return token
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            tokens = list(pool.map(deliver, ['a', 'b']))
        self.assertEqual(1, len(entries))
        self.assertEqual(1, sum(token is not None for token in tokens))

    def test_expired_owner_stale_completion_cannot_overwrite(self):
        a = self.admit(now=100)
        b = self.admit('b', now=221)
        with self.sessions() as db, patch.object(claim, 'timestamp', return_value=222):
            repo = self.repo(db)
            repo.execution_token = b
            repo.update_status(db.get(Job, 1), claim.JobStatus.COMPLETED, response='owner-b')
        with self.sessions() as db, patch.object(claim, 'timestamp', return_value=222):
            repo = self.repo(db)
            repo.execution_token = a
            with self.assertRaises(claim.LostExecutionOwner):
                repo.update_status(db.get(Job, 1), claim.JobStatus.COMPLETED, response='stale-a')
        self.assertEqual('owner-b', self.row().response)

    def test_live_heartbeat_extends_lease_and_thread_stops(self):
        token = self.admit()
        before = self.row().runtime_metadata_json[claim.KEY]['expires_at']
        renewed = Event()
        original = claim.checkpoint
        def observe(*args, **kwargs):
            original(*args, **kwargs)
            renewed.set()
        owner = claim.ExecutionOwnership(self.sessions, 1, token, interval=0.01)
        with patch.object(claim, 'checkpoint', side_effect=observe):
            owner.start()
            self.assertTrue(renewed.wait(3))
            owner.close()
        self.assertFalse(owner.thread.is_alive())
        self.assertGreater(self.row().runtime_metadata_json[claim.KEY]['expires_at'], before)

    def test_renewal_db_failure_is_sticky_and_blocks_provider(self):
        owner = claim.ExecutionOwnership(self.sessions, 1, self.admit(), interval=0.01)
        with patch.object(claim, 'checkpoint', side_effect=RuntimeError('synthetic database unavailable')):
            owner.start()
            self.assertTrue(owner.lost_event.wait(3))
        with self.assertRaises(claim.LostExecutionOwner):
            owner.before_call()
        owner.close()
        self.assertFalse(self.row().runtime_metadata_json[claim.KEY]['provider_started'])

    def test_provider_accepted_then_db_failure_no_replay(self):
        token = self.admit()
        owner = claim.ExecutionOwnership(self.sessions, 1, token)
        owner.before_call()
        with patch.object(claim, 'require_owner', side_effect=RuntimeError('synthetic commit/read failure')):
            with self.assertRaises(RuntimeError):
                owner.after_call()
        with self.sessions() as db:
            claim.reconcile(db, 1, token, evidence={'response': 'synthetic accepted result', 'tokens_in': 3})
        self.assertIsNone(self.admit('redelivery', now=time.time() + 200))
        row = self.row()
        self.assertEqual('reconciliation_needed', row.runtime_metadata_json[claim.KEY]['state'])
        self.assertEqual('synthetic accepted result', row.response)
        self.assertEqual(3, row.tokens_in)

    def task(self, generate, *, partial=False):
        celery = Celery('a11-synthetic', broker='memory://', backend='cache+memory://')
        celery.conf.task_always_eager = True
        celery.conf.task_eager_propagates = True
        lifecycle = []
        sessions = self.sessions
        # Only the PostgreSQL concurrency suite needs an accelerated heartbeat.
        # SQLite lacks SELECT FOR UPDATE; its wiring smoke uses the worker default.
        heartbeat_options = {"interval": 0.01} if self.engine.dialect.name == "postgresql" else {}
        class ObservedOwnership(claim.ExecutionOwnership):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs, **heartbeat_options)
                lifecycle.append(self)
        provider = SimpleNamespace(generate=generate)
        factory = SimpleNamespace(create=lambda name: provider)
        from app.domains.jobs import technical_prices
        technical = MagicMock()
        modules = {
            **self.modules,
            'app.domains.ai_providers.factory': stub_module('app.domains.ai_providers.factory', ProviderFactory=factory),
            'app.domains.jobs.technical_prices': stub_module(
                'app.domains.jobs.technical_prices', validate_technical_prices=technical,
                normalize_technical_rows=technical_prices.normalize_technical_rows,
                MissingTechnicalListings=technical_prices.MissingTechnicalListings,
                UnavailableTechnicalCoverage=technical_prices.UnavailableTechnicalCoverage,
                merge_technical_rows=technical_prices.merge_technical_rows,
                missing_listing_prompt=technical_prices.missing_listing_prompt,
                technical_identity_instructions=technical_prices.technical_identity_instructions,
            ),
            'app.domains.jobs.partial_output': stub_module('app.domains.jobs.partial_output', has_partial_output=lambda metadata: partial, PARTIAL_NOTICE='synthetic partial'),
        }
        namespace = dict(self.namespace, celery=celery, SyncSessionLocal=sessions,
            recovery_mode=lambda: False, monotonic=time.monotonic, Job=Job,
            _MAX_STOCK_REPAIR_ATTEMPTS=2,
            MaxRetriesExceededError=MaxRetriesExceededError,
            logger=logging.getLogger('a11.synthetic'), WorkerLogHelper=MagicMock(),
            resolve_job_usage_identity=lambda *args: {},
            # These isolated claim fixtures have no workflow ledger or cap.
            bind_job_budget=lambda db, job: None, reset_job_budget=MagicMock(),
            SpendLimitError=type("SpendLimitError", (RuntimeError,), {}),
            get_provider_usage_context=lambda: None,
            configure_output_context=lambda *args: None,
            set_provider_usage_context=lambda **kwargs: None,
            reset_output_context=MagicMock(), reset_provider_usage_context=MagicMock(),
            content_hash=lambda value: 'synthetic-hash', active_contract_hash=lambda: 'synthetic-schema',
            register_job_task_sync=MagicMock(), _publish_job_update=MagicMock(), _refresh_run_status=MagicMock(),
            rebalance_serialization_instructions=lambda: '', provider_usage_phase=lambda phase: nullcontext(),
            scorecard_batch_for_job=lambda job: None,  # These synthetic jobs have no frozen scorecard assignment.
            merge_web_metadata=lambda *args, **kwargs: (False, [], []),
            output_validation_metadata=lambda content: None,
            _requires_generic_table_output=lambda prompt: False, _is_portfolio_events_job=lambda prompt: False,
            merge_failure_diagnostics=lambda meta, diagnostics: {**(meta or {}), **diagnostics},
            build_failure_diagnostics=lambda *args, **kwargs: {'failure': 'synthetic'})
        load_nodes(ROOT / 'app/domains/jobs/tasks.py', {'execute_ai_job', '_mark_failed', '_update_job_status', '_job_was_cancelled'}, namespace)
        self.task_namespace = namespace
        return namespace['execute_ai_job'], modules, lifecycle, technical, ObservedOwnership

    def run_task(self, generate, *, partial=False):
        task, modules, lifecycle, technical, owner = self.task(generate, partial=partial)
        with patch.dict(sys.modules, modules), patch.object(claim, 'ExecutionOwnership', owner):
            task.apply(args=[1], task_id='synthetic-delivery').get()
        self.assertEqual(1, len(lifecycle))
        self.assertFalse(lifecycle[0].thread.is_alive())
        return task, modules, lifecycle, technical

    def test_celery_heartbeat_runs_during_generation_and_closes(self):
        renewed = Event()
        original = claim.checkpoint
        def checkpoint(*args, **kwargs):
            original(*args, **kwargs)
            renewed.set()
        def generate(**kwargs):
            self.assertTrue(renewed.wait(3))
            return self.response()
        with patch.object(claim, 'checkpoint', side_effect=checkpoint):
            self.run_task(generate)
        self.assertEqual('completed', self.row().status)

    def test_celery_renewal_loss_during_generation_discards_terminal_write(self):
        task, modules, lifecycle, technical, owner = self.task(None)
        generate = modules['app.domains.ai_providers.factory'].ProviderFactory.create('synthetic')
        generating = Event()
        original_checkpoint = claim.checkpoint

        def fail_during_generation(*args, **kwargs):
            if generating.is_set():
                raise RuntimeError('synthetic renewal lost')
            return original_checkpoint(*args, **kwargs)

        def finish_after_loss(**kwargs):
            generating.set()
            self.assertTrue(lifecycle[0].lost_event.wait(3))
            return self.response()

        generate.generate = finish_after_loss
        with patch.dict(sys.modules, modules), patch.object(claim, 'ExecutionOwnership', owner), patch.object(claim, 'checkpoint', side_effect=fail_during_generation):
            task.apply(args=[1], task_id='synthetic-delivery').get()
        self.assertFalse(lifecycle[0].thread.is_alive())
        row = self.row()
        self.assertEqual('processing', row.status)
        self.assertEqual('reconciliation_needed', row.runtime_metadata_json[claim.KEY]['state'])
        self.assertEqual('synthetic output', row.response)

    def test_celery_terminal_database_failure_retains_returned_evidence(self):
        original = self.repo.update_status
        def fail_completion(repo, job, status, **kwargs):
            if status == claim.JobStatus.COMPLETED:
                raise RuntimeError('synthetic result commit failure')
            return original(repo, job, status, **kwargs)
        generate = MagicMock(return_value=self.response())
        with patch.object(self.repo, 'update_status', new=fail_completion):
            self.run_task(generate)
        self.assertEqual(1, generate.call_count)
        self.assertEqual('failed', self.row().status)
        self.assertEqual('synthetic output', self.row().response)
        self.assertEqual(3, self.row().tokens_in)

    def test_uncommitted_claim_crash_can_be_admitted(self):
        with self.sessions() as db:
            original_commit = db.commit
            with patch.object(db, 'commit', side_effect=RuntimeError('synthetic crash before commit')):
                with self.assertRaises(RuntimeError):
                    claim.admit(db, 1, 'crashed-delivery')
            db.rollback()
        self.assertIsNotNone(self.admit('replacement-delivery'))

    def test_owner_lifetime_is_bounded_even_with_future_expiry(self):
        token = self.admit(now=100)
        with self.sessions() as db:
            row = db.get(Job, 1)
            record = row.runtime_metadata_json[claim.KEY]
            claim.save_claim(row, {**record, 'expires_at': 999999})
            db.commit()
            with self.assertRaises(claim.LostExecutionOwner):
                claim.require_owner(db, 1, token, now=100 + claim.MAX_OWNER_SECONDS)

    @staticmethod
    def response(content='synthetic output'):
        return SimpleNamespace(content=content, tokens_in=3, tokens_out=5, cost=0.0,
                               web_search_used=False, web_search_queries=[], web_sources=[])

    def test_celery_complete_then_duplicate_no_second_execution(self):
        generate = MagicMock(return_value=self.response())
        task, modules, lifecycle, technical = self.run_task(generate)
        with patch.dict(sys.modules, modules):
            task.apply(args=[1], task_id='synthetic-redelivery').get()
        self.assertEqual(1, generate.call_count)
        self.assertEqual('completed', self.row().status)
        self.assertEqual('synthetic output', self.row().response)
        self.assertEqual(3, self.row().tokens_in)
        self.assertEqual(0, self.row().runtime_metadata_json[claim.KEY]['pending_calls'])

    def test_two_celery_deliveries_while_provider_is_live(self):
        entered, release = Event(), Event()
        def generate(**kwargs):
            entered.set()
            self.assertTrue(release.wait(3))
            return self.response()
        provider = MagicMock(side_effect=generate)
        task, modules, lifecycle, technical, owner = self.task(provider)
        with patch.dict(sys.modules, modules), patch.object(claim, 'ExecutionOwnership', owner):
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                first = pool.submit(lambda: task.apply(args=[1], task_id='synthetic-first').get())
                try:
                    self.assertTrue(entered.wait(3))
                    duplicate = pool.submit(lambda: task.apply(args=[1], task_id='synthetic-duplicate').get())
                    duplicate.result(timeout=3)
                    self.assertEqual(1, provider.call_count)
                finally:
                    release.set()
                first.result(timeout=3)
        self.assertEqual(1, len(lifecycle))
        self.assertFalse(lifecycle[0].thread.is_alive())
        self.assertEqual('completed', self.row().status)

    def test_celery_partial_retains_usage_and_response(self):
        self.run_task(MagicMock(return_value=self.response()), partial=True)
        self.assertEqual('partial', self.row().status)
        self.assertEqual(5, self.row().tokens_out)
        self.assertEqual('synthetic output', self.row().response)

    def test_celery_known_validation_failure_is_failed_without_replay(self):
        generate = MagicMock(return_value=self.response(content=''))
        self.run_task(generate)
        self.assertEqual('failed', self.row().status)
        self.assertEqual('finished', self.row().runtime_metadata_json[claim.KEY]['state'])
        self.assertEqual(1, generate.call_count)

    def test_celery_ambiguous_provider_timeout_stays_reconciliation_needed(self):
        generate = MagicMock(side_effect=TimeoutError('synthetic accepted request lost response'))
        task, modules, lifecycle, _ = self.run_task(generate)
        with patch.dict(sys.modules, modules):
            task.apply(args=[1], task_id='synthetic-redelivery').get()
        self.assertEqual(1, generate.call_count)
        self.assertEqual('processing', self.row().status)
        self.assertEqual('reconciliation_needed', self.row().runtime_metadata_json[claim.KEY]['state'])

    def test_celery_cancel_during_generation_wins(self):
        def generate(**kwargs):
            with self.sessions() as db:
                job = db.get(Job, 1)
                job.status = 'failed'
                job.error_message = 'Cancelled by synthetic test'
                db.commit()
            return self.response()
        self.run_task(generate)
        self.assertEqual('failed', self.row().status)
        self.assertEqual('Cancelled by synthetic test', self.row().error_message)
        self.assertIsNone(self.row().response)


@unittest.skipUnless(URL is not None, 'disposable local PostgreSQL fixture not acknowledged')
class PostgreSQLExecution(ExecutionHarness, unittest.TestCase):
    pass


class SQLiteExecutionSmoke(unittest.TestCase):
    """Always-run fixture wiring checks; never certify PostgreSQL concurrency."""
    configure_harness = ExecutionHarness.configure_harness
    row = ExecutionHarness.row
    admit = ExecutionHarness.admit
    task = ExecutionHarness.task
    run_task = ExecutionHarness.run_task
    response = staticmethod(ExecutionHarness.response)
    test_complete_duplicate = ExecutionHarness.test_celery_complete_then_duplicate_no_second_execution
    test_partial = ExecutionHarness.test_celery_partial_retains_usage_and_response
    test_stale_completion = ExecutionHarness.test_expired_owner_stale_completion_cannot_overwrite
    test_cancel = ExecutionHarness.test_celery_cancel_during_generation_wins
    test_ambiguous_provider = ExecutionHarness.test_celery_ambiguous_provider_timeout_stays_reconciliation_needed
    test_known_validation = ExecutionHarness.test_celery_known_validation_failure_is_failed_without_replay

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix='a11-claim-smoke-')
        self.engine = create_engine('sqlite:///' + self.directory.name + '/synthetic.db')
        self.configure_harness()

    def tearDown(self):
        self.module_patch.stop()
        self.engine.dispose()
        self.directory.cleanup()

    def test_target_guard_never_uses_application_url(self):
        with patch.dict(os.environ, {'DATABASE_URL': 'postgresql://not-an-allowed-target'}, clear=True):
            self.assertIsNone(configured_sync_target())
        for url, ack in [
            ('postgresql://localhost/credx_audit_test_ci', ''),
            ('postgresql://remote.example/credx_audit_test_ci', 'disposable-local-only'),
            ('postgresql://localhost/production', 'disposable-local-only'),
            ('postgresql://localhost/credx_audit_test_ci?host=remote', 'disposable-local-only'),
        ]:
            with self.subTest(url=url), patch.dict(os.environ, {
                'CREDX_AUDIT_TEST_DATABASE_URL': url, 'CREDX_AUDIT_TEST_DATABASE_ACK': ack}, clear=True):
                with self.assertRaises(ValueError): configured_sync_target()
        with patch.dict(os.environ, {'CREDX_AUDIT_TEST_DATABASE_URL': 'postgresql://localhost/credx_audit_test_ci',
                                   'CREDX_AUDIT_TEST_DATABASE_ACK': 'disposable-local-only'}, clear=True):
            self.assertEqual('postgresql+psycopg2', configured_sync_target().drivername)

if __name__ == '__main__': unittest.main()
