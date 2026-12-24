"""Exercise the API attempt migration only in the disposable CI backend container.

No provider clients, workers, production configuration, or real data are used.
The database must be empty initially; this script never resets an existing DB.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Mapping
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

BACKEND = Path(__file__).resolve().parents[1]
BASELINE = "universal_scan_001"
REVISION = "api_attempt_events_001"
EVENT_TABLE = "api_usage_attempt_events"
TEST_DATABASE_URL = (
    "postgresql+psycopg2://migration_test:migration_test@postgres:5432/"
    "api_attempt_migration_test"
)
TEST_ENVIRONMENT = {
    "CI": "true",
    "GITHUB_ACTIONS": "true",
    "ENVIRONMENT": "test",
    "API_ATTEMPT_MIGRATION_TEST": "disposable-postgres-only",
    "DATABASE_URL": TEST_DATABASE_URL,
    "REDIS_URL": "redis://127.0.0.1:6379/15",
}


def guarded_environment(environment: Mapping[str, str]) -> dict[str, str]:
    """Fail before connecting; even URL query/driver/credential changes are refused."""
    if any(environment.get(key) != value for key, value in TEST_ENVIRONMENT.items()):
        raise RuntimeError("Migration verification requires the exact disposable CI environment")
    if not Path("/.dockerenv").is_file():
        raise RuntimeError("Alembic verification must run inside the Docker backend container")
    if (BACKEND / ".env").exists():
        raise RuntimeError("Refusing to load a backend .env during migration verification")
    # Do not pass inherited provider credentials, libpq overrides, or service URLs
    # into Alembic/model imports. The fixed URL can address only the CI service.
    return {
        **TEST_ENVIRONMENT, "PATH": environment.get("PATH", ""), "PYTHONPATH": str(BACKEND),
        # Model discovery imports auth settings. Only this deterministic test
        # fixture enters the guarded subprocess; never inherit a real key.
        "JWT_SIGNING_KEY": bytes(range(32)).hex(),
    }


def alembic(*arguments: str) -> None:
    subprocess.run(
        [sys.executable, "-m", "alembic", *arguments],
        cwd=BACKEND,
        env=guarded_environment(os.environ),
        check=True,
        timeout=180,
    )


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def revision(engine: sa.Engine) -> str:
    table = sa.Table("alembic_version", sa.MetaData(), autoload_with=engine)
    with engine.connect() as connection:
        return connection.execute(sa.select(table.c.version_num)).scalar_one()


def baseline_snapshot(engine: sa.Engine, *, exclude_tables=frozenset({EVENT_TABLE}), include_tables=None) -> dict:
    """Capture every baseline table's schema and synthetic rows, excluding the revision."""
    inspector = sa.inspect(engine)
    snapshot = {}
    with engine.connect() as connection:
        names=set(inspector.get_table_names()) - {"alembic_version"} - set(exclude_tables)
        if include_tables is not None: names &= set(include_tables)
        for name in sorted(names):
            table = sa.Table(name, sa.MetaData(), autoload_with=connection)
            snapshot[name] = {
                "columns": [
                    (column["name"], column["type"].compile(dialect=engine.dialect), column["nullable"], column["default"])
                    for column in inspector.get_columns(name)
                ],
                "indexes": inspector.get_indexes(name),
                "unique": inspector.get_unique_constraints(name),
                "primary_key": inspector.get_pk_constraint(name),
                "foreign_keys": inspector.get_foreign_keys(name),
                "checks": inspector.get_check_constraints(name),
                "rows": sorted(
                    json.dumps(dict(row), sort_keys=True, default=str)
                    for row in connection.execute(sa.select(table)).mappings()
                ),
            }
    return snapshot


def verify_forward_baseline(before: dict, after: dict) -> None:
    """Permit exact registered schema additions and preserve prior data."""
    observed = deepcopy(after)
    workflow = observed.get("auto_rebalance_workflows")
    prior = before.get("auto_rebalance_workflows")
    if workflow is not None and prior is not None:
        policy = ("side_effect_policy_json", "JSON", True, None)
        additions = [column for column in workflow["columns"] if column[0] == policy[0]]
        require(additions == [policy], "Forward policy column contract changed")
        require(not any(column[0] == policy[0] for column in prior["columns"]), "Baseline unexpectedly contains forward policy")
        workflow["columns"].remove(policy)
        rows = []
        for raw in workflow["rows"]:
            row = json.loads(raw)
            require(policy[0] in row and row.pop(policy[0]) is None, "Forward policy changed legacy row defaults")
            rows.append(json.dumps(row, sort_keys=True, default=str))
        workflow["rows"] = sorted(rows)
    outbox = observed.get("outbox")
    prior_outbox = before.get("outbox")
    if outbox is not None and prior_outbox is not None:
        additions = [
            ("job_id", "INTEGER", True, None),
            ("state", "VARCHAR(32)", True, None),
            ("claim_token", "VARCHAR(36)", True, None),
            ("next_attempt_at", "TIMESTAMP WITH TIME ZONE", True, None),
            ("last_error_type", "VARCHAR(100)", True, None),
        ]
        for column in additions:
            require(not any(c[0] == column[0] for c in prior_outbox["columns"]),
                    "Baseline unexpectedly contains A11 dispatch column")
            require([c for c in outbox["columns"] if c[0] == column[0]] == [column],
                    "Forward dispatch column contract changed")
            outbox["columns"].remove(column)
        rows = []
        for raw in outbox["rows"]:
            row = json.loads(raw)
            for column in additions:
                require(column[0] in row and row.pop(column[0]) is None,
                        "Forward dispatch changed legacy row defaults")
            rows.append(json.dumps(row, sort_keys=True, default=str))
        outbox["rows"] = sorted(rows)

        def remove_exact(category, expected):
            matches = [item for item in outbox[category] if item.get("name") == expected["name"]]
            require(len(matches) == 1, "Missing or duplicated A11 dispatch constraint/index")
            item = deepcopy(matches[0])
            # SQLAlchemy versions differ only in reporting these default metadata
            # fields. Validate their exact benign values, never ignore options.
            if "comment" in item:
                require(item.pop("comment") is None, "Unexpected dispatch comment")
            if "include_columns" in item:
                require(item.pop("include_columns") == [], "Unexpected covering columns")
            options = item.pop("dialect_options", {})
            require(all((key == "postgresql_include" and value == []) or
                        (key == "postgresql_nulls_not_distinct" and value is False)
                        for key, value in options.items()), "Unexpected dispatch index options")
            require(item == expected, "Forward dispatch constraint/index contract changed")
            require(not any(old.get("name") == expected["name"] for old in prior_outbox[category]),
                    "Baseline unexpectedly contains A11 dispatch constraint/index")
            outbox[category].remove(matches[0])

        remove_exact("foreign_keys", {
            "name": "fk_outbox_job_id", "constrained_columns": ["job_id"],
            "referred_schema": None, "referred_table": "jobs", "referred_columns": ["id"], "options": {},
        })
        remove_exact("unique", {"name": "uq_outbox_job_id", "column_names": ["job_id"]})
        remove_exact("indexes", {"name": "ix_outbox_state", "unique": False, "column_names": ["state"]})
        remove_exact("indexes", {"name": "uq_outbox_job_id", "unique": True,
                                 "column_names": ["job_id"], "duplicates_constraint": "uq_outbox_job_id"})
    session_column = ("market_session_date", "DATE", True, None)
    for name in ("zerodha_portfolio_snapshots", "indmoney_us_portfolio_snapshots"):
        if name not in before:
            continue
        require(name in observed, f"Forward upgrade removed {name}")
        prior_columns = before[name]["columns"]
        snapshot = observed[name]
        require(not any(col[0] == session_column[0] for col in prior_columns),
                f"Baseline unexpectedly contains a market session column in {name}")
        require([col for col in snapshot["columns"] if col[0] == session_column[0]] == [session_column],
                f"Forward market session column contract changed in {name}")
        snapshot["columns"].remove(session_column)
        rows = []
        for raw in snapshot["rows"]:
            row = json.loads(raw)
            require(session_column[0] in row and row.pop(session_column[0]) is None,
                    f"Forward upgrade altered a legacy market session in {name}")
            rows.append(json.dumps(row, sort_keys=True, default=str))
        snapshot["rows"] = sorted(rows)
    require(observed == before, "Forward head upgrade changed existing schema/data")


def seed_baseline(engine: sa.Engine) -> None:
    metadata = sa.MetaData()
    metadata.reflect(engine, only=["users", "jobs", "outbox", "universal_scan_settings", "universal_scan_states"])
    now = datetime.now(UTC).replace(tzinfo=None)
    with engine.begin() as connection:
        connection.execute(metadata.tables["users"].insert().values(
            id=1, email="migration-test@example.invalid", username="migration_test",
            password_hash="synthetic-non-login-value", role="USER", is_active=False,
            is_verified=False, created_at=now, updated_at=now,
        ))
        connection.execute(metadata.tables["jobs"].insert().values(
            id=1, user_id=1, prompt="Synthetic migration fixture; never executed",
            provider="synthetic", model="synthetic", status="completed",
            created_at=now, updated_at=now,
        ))
        connection.execute(metadata.tables["outbox"].insert().values(
            id=uuid4(), topic="historical.synthetic", payload={"preserve": "legacy evidence"},
            created_at=now, published_at=None, attempts=0,
        ))
        for name in ("universal_scan_settings", "universal_scan_states"):
            connection.execute(metadata.tables[name].insert().values(
                user_id=1, payload={"synthetic_migration_fixture": True},
                created_at=now, updated_at=now,
            ))


def verify_schema(engine: sa.Engine) -> None:
    from app.domains.api_usage.models import ApiUsageAttemptEvent

    inspector = sa.inspect(engine)
    expected = ApiUsageAttemptEvent.__table__
    actual = {column["name"]: column for column in inspector.get_columns(EVENT_TABLE)}
    require(set(actual) == set(expected.columns.keys()), "Migration/model column mismatch")
    for column in expected.columns:
        observed = actual[column.name]
        require(observed["nullable"] == column.nullable, f"Nullability mismatch: {column.name}")
        for attribute in ("_type_affinity", "length", "timezone"):
            require(
                getattr(observed["type"], attribute, None) == getattr(column.type, attribute, None),
                f"Type mismatch: {column.name} ({attribute})",
            )
    require(inspector.get_pk_constraint(EVENT_TABLE)["constrained_columns"] == ["event_id"], "Event primary key mismatch")
    require(
        {tuple(item["column_names"]) for item in inspector.get_unique_constraints(EVENT_TABLE)}
        == {("attempt_id", "event_kind"), ("response_dedupe_key",), ("request_dedupe_key",)},
        "Attempt uniqueness constraints mismatch",
    )
    expected_indexes = {
        (f"ix_{EVENT_TABLE}_{name}", (name,))
        for name in ("attempt_id", "user_id", "job_id", "execution_id", "run_id", "actual_provider", "started_at")
    }
    require(
        {(item["name"], tuple(item["column_names"])) for item in inspector.get_indexes(EVENT_TABLE) if not item["unique"]}
        == expected_indexes,
        "Attempt lookup indexes mismatch",
    )
    require(
        {(tuple(item["constrained_columns"]), item["referred_table"], tuple(item["referred_columns"]), item["options"].get("ondelete"))
         for item in inspector.get_foreign_keys(EVENT_TABLE)}
        == {(("user_id",), "users", ("id",), "SET NULL"), (("job_id",), "jobs", ("id",), "SET NULL")},
        "Attempt foreign keys mismatch",
    )


def verify_events(engine: sa.Engine) -> None:
    table = sa.Table(EVENT_TABLE, sa.MetaData(), autoload_with=engine)
    now = datetime.now(UTC)
    started = dict(
        attempt_id=str(uuid4()), event_id=str(uuid4()), event_kind="started", user_id=1,
        job_id=1, phase="request", requested_provider="synthetic", actual_provider="synthetic",
        started_at=now, status="started", instrumentation_scope="ci_synthetic",
    )
    finished = dict(
        started, event_id=str(uuid4()), event_kind="finished", status="success",
        finished_at=now + timedelta(milliseconds=10), latency_ms=10.0,
        response_dedupe_key="synthetic-response", request_dedupe_key="synthetic-request",
        reported_usage={"input_tokens": 11, "output_tokens": 7},
    )
    with engine.begin() as connection:
        connection.execute(table.insert().values(**started))
        original = dict(connection.execute(sa.select(table).where(table.c.event_id == started["event_id"])).mappings().one())
        connection.execute(table.insert().values(**finished))
        # Independent lifecycle rows can both have NULL request/response dedupe keys.
        connection.execute(table.insert().values(**dict(started, attempt_id=str(uuid4()), event_id=str(uuid4()))))
        require(connection.scalar(sa.select(sa.func.count()).select_from(table)) == 3, "Lifecycle events did not append")
        require(dict(connection.execute(sa.select(table).where(table.c.event_id == started["event_id"])).mappings().one()) == original, "Appending a finish changed the start row")
        require(connection.execute(sa.select(table.c.reported_usage).where(table.c.event_id == finished["event_id"])).scalar_one() == finished["reported_usage"], "JSON usage did not round-trip")
        cases = {
            "event primary key": dict(started, attempt_id=str(uuid4())),
            "attempt/event kind": dict(started, event_id=str(uuid4())),
            "response dedupe": dict(started, attempt_id=str(uuid4()), event_id=str(uuid4()), response_dedupe_key=finished["response_dedupe_key"]),
            "request dedupe": dict(started, attempt_id=str(uuid4()), event_id=str(uuid4()), request_dedupe_key=finished["request_dedupe_key"]),
        }
        for label, values in cases.items():
            try:
                with connection.begin_nested():
                    connection.execute(table.insert().values(**values))
            except IntegrityError:
                pass
            else:
                raise AssertionError(f"Missing uniqueness enforcement: {label}")
        require(connection.scalar(sa.select(sa.func.count()).select_from(table)) == 3, "Rejected duplicates changed event count")


def main() -> None:
    environment = guarded_environment(os.environ)
    os.environ.clear()
    os.environ.update(environment)
    engine = sa.create_engine(TEST_DATABASE_URL, connect_args={"connect_timeout": 5})
    try:
        require(not sa.inspect(engine).get_table_names(), "Refusing to modify a non-empty database")
        alembic("upgrade", BASELINE)
        require(revision(engine) == BASELINE, "Baseline upgrade did not reach the expected revision")
        seed_baseline(engine)
        original = baseline_snapshot(engine)
        baseline_tables = set(sa.inspect(engine).get_table_names())
        alembic("upgrade", REVISION)
        require(revision(engine) == REVISION, "Attempt migration revision mismatch")
        require(set(sa.inspect(engine).get_table_names()) == baseline_tables | {EVENT_TABLE}, "Upgrade changed unrelated tables")
        verify_schema(engine)
        verify_events(engine)
        require(baseline_snapshot(engine) == original, "Upgrade changed baseline schema/data")
        alembic("downgrade", BASELINE)
        require(revision(engine) == BASELINE, "Downgrade revision mismatch")
        require(set(sa.inspect(engine).get_table_names()) == baseline_tables, "Downgrade removed unrelated tables")
        require(baseline_snapshot(engine) == original, "Downgrade changed baseline schema/data")
        # Round-trip only this reversible named revision. Later audit history
        # migrations are forward-only and must never enter this downgrade path.
        alembic("upgrade", REVISION)
        require(revision(engine) == REVISION, "Re-upgrade did not reach the named attempt migration")
        verify_schema(engine)
        require(baseline_snapshot(engine) == original, "Re-upgrade changed baseline schema/data")
        table = sa.Table(EVENT_TABLE, sa.MetaData(), autoload_with=engine)
        with engine.connect() as connection:
            require(connection.scalar(sa.select(sa.func.count()).select_from(table)) == 0, "Recreated event table is not empty")
        verify_events(engine)
        before=baseline_snapshot(engine,exclude_tables=frozenset())
        # Exercise env.py and the complete revision chain, including version
        # stamping. Calling a migration's upgrade() directly cannot prove this.
        from alembic.config import Config
        from alembic.script import ScriptDirectory
        scripts=ScriptDirectory.from_config(Config(str(BACKEND/"alembic.ini")))
        head=scripts.get_current_head()
        require(bool(head), "Migration chain has no single head")
        require(REVISION in {item.revision for item in scripts.walk_revisions()}, "Named revision absent from chain")
        alembic("upgrade", "head")
        require(revision(engine)==head, "Full-chain upgrade did not stamp its exact head")
        alembic("current", "--check-heads")
        verify_schema(engine)
        verify_forward_baseline(before, baseline_snapshot(engine,exclude_tables=frozenset(),include_tables=before))
        after=baseline_snapshot(engine,exclude_tables=frozenset())
        alembic("upgrade", "head")
        require(revision(engine)==head, "Idempotent upgrade changed head stamp")
        require(baseline_snapshot(engine,exclude_tables=frozenset())==after, "Repeated head upgrade changed schema/data")
        if head == "protective_runtime_001":
            # Only the new empty protective ledger is explicitly reversible.
            from app.domains.portfolio_events.protective_models import (
                ProtectivePosition, ProtectiveLevelRevision, ProtectiveEvent, ProtectiveEventUpdate, ProtectiveMail,
            )
            inspector = sa.inspect(engine)
            names = set()
            for model in (ProtectivePosition, ProtectiveLevelRevision, ProtectiveEvent, ProtectiveEventUpdate, ProtectiveMail):
                table = model.__table__
                names.add(table.name)
                require(set(table.columns.keys()) == {c["name"] for c in inspector.get_columns(table.name)},
                        f"Protective migration/model mismatch: {table.name}")
            alembic("downgrade", "browser_session_refresh_001")
            require(not names.intersection(sa.inspect(engine).get_table_names()), "Empty protective rollback left tables")
            # Exercise the production containment path, not just ordinary Alembic.
            from app.domains.scorecards.recovery_schema import apply as apply_recovery_schema
            with engine.begin() as connection:
                apply_recovery_schema(connection, Config(str(BACKEND/"alembic.ini")))
            require(revision(engine) == head, "Protective contained re-upgrade stamp mismatch")
            require(baseline_snapshot(engine,exclude_tables=frozenset())==after, "Protective roundtrip altered prior schema/data")
            print("PASS: empty protective ledger migration/downgrade/re-upgrade; no prior data changed.")
        print(f"PASS: named attempt migration roundtrip; complete forward chain stamped {head}; prior synthetic data and schema preserved; repeated upgrade unchanged.")
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
