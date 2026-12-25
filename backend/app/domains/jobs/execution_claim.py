"""Durable ordinary-job ownership. No broker state authorizes provider replay.

The reserved metadata key must survive diagnostic writes. All transitions lock the
job row; provider-started claims are never automatically replaced after expiry.
"""
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import select

from app.domains.jobs.execution_progress import capture
from app.domains.jobs.persistence_recovery import RECEIPTS, retry_db, returned_receipt

from app.domains.jobs.models import Job
from app.shared.types import JobStatus

KEY = "execution_claim"
LEASE_SECONDS = 120
MAX_OWNER_SECONDS = 7200
TERMINAL = {JobStatus.COMPLETED, JobStatus.PARTIAL, JobStatus.FAILED}


class LostExecutionOwner(RuntimeError):
    pass


def timestamp():
    return datetime.now(timezone.utc).timestamp()


def locked_job(session, job_id):
    return session.execute(
        select(Job).where(Job.id == job_id).with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()


def save_claim(job, claim):
    job.runtime_metadata_json = {**(job.runtime_metadata_json or {}), KEY: claim}


def admit(session, job_id, delivery_id, *, now=None, receipt_scope="unknown"):
    job = locked_job(session, job_id)
    now = timestamp() if now is None else now
    if job is None or job.status in TERMINAL:
        session.rollback()
        return None
    old = (job.runtime_metadata_json or {}).get(KEY) or {}
    if old:
        if old.get("expires_at", 0) > now:
            session.rollback()
            return None
        if old.get("provider_started") or old.get("state") == "reconciliation_needed":
            save_claim(job, {**old, "state": "reconciliation_needed"})
            session.commit()
            return None
    token = str(uuid4())
    claim = {"owner_token": token, "attempt_id": str(uuid4()),
             "delivery_id": delivery_id, "started_at": now,
             "expires_at": now + LEASE_SECONDS, "provider_started": False,
             "state": "owned", "previous_attempts": [
                 *(old.get("previous_attempts", [])),
                 *([{k: v for k, v in old.items() if k != "previous_attempts"}] if old else []),
             ]}
    save_claim(job, capture(claim, "admitted", now, scope=receipt_scope))
    session.commit()
    return token


def require_owner(session, job_id, token, *, now=None):
    job = locked_job(session, job_id)
    now = timestamp() if now is None else now
    claim = (job.runtime_metadata_json or {}).get(KEY, {}) if job else {}
    if (not job or job.status in TERMINAL or claim.get("owner_token") != token
            or claim.get("state") != "owned" or claim.get("expires_at", 0) <= now
            or now >= claim.get("started_at", 0) + MAX_OWNER_SECONDS):
        session.rollback()
        raise LostExecutionOwner("Job ownership lost or canceled; reconciliation required")
    return job, claim


def checkpoint(session, job_id, token, *, provider_started=False, now=None):
    job, claim = require_owner(session, job_id, token, now=now)
    now = timestamp() if now is None else now
    save_claim(job, capture({**claim, "expires_at": min(now + LEASE_SECONDS,
                claim["started_at"] + MAX_OWNER_SECONDS),
                "provider_started": claim["provider_started"] or provider_started},
                "checkpoint", now))
    session.commit()


def reconcile(session, job_id, token, *, evidence=None):
    """Best effort diagnostic only: never replaces an owner or terminal result."""
    session.rollback()
    job = locked_job(session, job_id)
    claim = (job.runtime_metadata_json or {}).get(KEY, {}) if job else {}
    if job and job.status not in TERMINAL and claim.get("owner_token") == token:
        # Retain returned normalized output/usage for reconciliation without
        # publishing a terminal result or replacing any historical output.
        for field in ("response", "tokens_in", "tokens_out", "estimated_cost"):
            value = (evidence or {}).get(field)
            if value is not None and getattr(job, field, None) is None:
                setattr(job, field, value)
        metadata = (evidence or {}).get("runtime_metadata_json")
        if metadata:
            job.runtime_metadata_json = {**(job.runtime_metadata_json or {}), **metadata}
        save_claim(job, {**claim, "state": "reconciliation_needed"})
        session.commit()
    else:
        session.rollback()


class ExecutionOwnership:
    """Bounded lifecycle shared by the Celery task and specialized call threads.

    Every checkpoint opens its own session, including provider pool callbacks.
    Renewal loss is sticky: a later successful DB read cannot revive this owner.
    """
    def __init__(self, session_factory, job_id, token, *, interval=30):
        from threading import Event, Thread
        self.session_factory = session_factory
        self.job_id = job_id
        self.token = token
        self.interval = interval
        self.stop_event = Event()
        self.lost_event = Event()
        self.thread = Thread(target=self._renew, daemon=True)

    def start(self):
        self.thread.start()

    def block(self):
        self.lost_event.set()

    def _renew(self):
        while not self.stop_event.wait(self.interval):
            try:
                def renew():
                    with self.session_factory() as session:
                        checkpoint(session, self.job_id, self.token)
                retry_db(renew)
            except Exception:
                self.block()
                return

    def _call_checkpoint(self, *, begin, receipt_id=None):
        if self.lost_event.is_set():
            raise LostExecutionOwner("Ownership renewal or provider call failed")
        try:
            with self.session_factory() as session:
                # Lease/lifetime time must be read AFTER row-lock acquisition.
                # A wait can cross expiry without changing the owner token.
                job, record = require_owner(session, self.job_id, self.token)
                if self.lost_event.is_set():
                    raise LostExecutionOwner("Ownership renewal failed during checkpoint lock")
                now = timestamp()
                pending = record.get("pending_calls", 0)
                pending_ids = list(record.get("pending_receipt_ids", []))
                if begin and receipt_id:
                    if receipt_id in pending_ids:
                        raise LostExecutionOwner("Duplicate provider call admission")
                    pending_ids.append(receipt_id)
                elif not begin and receipt_id:
                    if receipt_id not in pending_ids:
                        raise LostExecutionOwner("Missing provider call admission")
                    pending_ids.remove(receipt_id)
                save_claim(job, capture({**record, "provider_started": True,
                                "pending_receipt_ids": pending_ids,
                                "pending_calls": pending + 1 if begin else max(0, pending - 1)},
                                "call_started" if begin else "call_returned", now))
                session.commit()
                if self.lost_event.is_set():
                    raise LostExecutionOwner("Ownership renewal failed during checkpoint commit")
        except Exception:
            self.block()
            raise

    def before_call(self, *, receipt_id=None):
        self._call_checkpoint(begin=True, receipt_id=receipt_id)

    def after_call(self, *, response=None, receipt_id=None):
        if response is None:
            self._call_checkpoint(begin=False, receipt_id=receipt_id)
            return
        # The identity is fixed before entering the adapter. A lost COMMIT ack
        # must read the exact receipt before attempting the write again.
        receipt = returned_receipt(receipt_id, response)
        def persist():
            with self.session_factory() as session:
                job = locked_job(session, self.job_id)
                record = (job.runtime_metadata_json or {}).get(KEY, {}) if job else {}
                existing = next((item for item in record.get(RECEIPTS, [])
                                 if item.get("id") == receipt_id), None)
                if existing is not None:
                    if (record.get("owner_token") != self.token
                            or existing.get("sha256") != receipt["sha256"]):
                        raise LostExecutionOwner("Conflicting paid response receipt")
                    session.rollback()
                    return
                if self.lost_event.is_set():
                    raise LostExecutionOwner("Ownership lost before paid receipt persistence")
                job, record = require_owner(session, self.job_id, self.token)
                pending_ids = record.get("pending_receipt_ids", [])
                if (not receipt_id or receipt_id not in pending_ids
                        or record.get("pending_calls", 0) <= 0):
                    raise LostExecutionOwner("No admitted provider call for receipt")
                save_claim(job, capture({
                    **record, RECEIPTS: [*record.get(RECEIPTS, []), receipt],
                    "pending_receipt_ids": [item for item in pending_ids if item != receipt_id],
                    "pending_calls": record["pending_calls"] - 1,
                }, "call_returned", timestamp()))
                session.commit()
        try:
            retry_db(persist)
            if self.lost_event.is_set():
                raise LostExecutionOwner("Ownership lost after paid receipt persistence")
        except Exception:
            self.block()
            raise

    def close(self):
        self.stop_event.set()
        if self.thread.ident is not None:
            self.thread.join(timeout=1)
