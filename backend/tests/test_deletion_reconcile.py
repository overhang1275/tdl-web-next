from __future__ import annotations

from types import SimpleNamespace

import pytest
from rq.job import JobStatus as RQJobStatus

from app.services import deletion


class FakeDB:
    def __init__(self, job):
        self.job = job

    def scalars(self, _statement):
        return SimpleNamespace(all=lambda: [self.job])

    def refresh(self, _job):
        pass

    def commit(self):
        pass

    def close(self):
        pass


@pytest.mark.parametrize(
    "status",
    [RQJobStatus.QUEUED, RQJobStatus.STARTED, RQJobStatus.SCHEDULED, RQJobStatus.DEFERRED],
)
def test_reconcile_leaves_active_deletion_job_alone(monkeypatch, status):
    job = SimpleNamespace(
        id=22,
        chat_id="-100123",
        output_subfolder="downloads",
        deletion_requested=True,
        deletion_rq_job_id="rq-active",
    )
    db = FakeDB(job)
    rq_job = SimpleNamespace(get_status=lambda refresh: status)
    queue = SimpleNamespace(connection=object())

    monkeypatch.setattr(deletion, "SessionLocal", lambda: db)
    monkeypatch.setattr(deletion, "require_storage_available", lambda db: None)
    monkeypatch.setattr(deletion, "get_queue", lambda: queue)
    monkeypatch.setattr(deletion.Job, "fetch", lambda *args, **kwargs: rq_job)
    monkeypatch.setattr(
        deletion, "enqueue_delete", lambda *args, **kwargs: pytest.fail("active deletion was duplicated")
    )

    deletion.reconcile_deletions()

    assert job.deletion_rq_job_id == "rq-active"


@pytest.mark.parametrize("status", [RQJobStatus.FAILED, RQJobStatus.FINISHED, RQJobStatus.CANCELED])
def test_reconcile_requeues_terminal_deletion_job(monkeypatch, status):
    job = SimpleNamespace(
        id=22,
        chat_id="-100123",
        output_subfolder="downloads",
        deletion_requested=True,
        deletion_rq_job_id="rq-terminal",
    )
    db = FakeDB(job)
    rq_job = SimpleNamespace(get_status=lambda refresh: status)
    queue = SimpleNamespace(connection=object())
    enqueued: list[int] = []

    def enqueue_retry(session, candidate):
        assert candidate.deletion_rq_job_id is None
        candidate.deletion_rq_job_id = "rq-retry"
        session.commit()
        enqueued.append(candidate.id)

    monkeypatch.setattr(deletion, "SessionLocal", lambda: db)
    monkeypatch.setattr(deletion, "require_storage_available", lambda db: None)
    monkeypatch.setattr(deletion, "get_queue", lambda: queue)
    monkeypatch.setattr(deletion.Job, "fetch", lambda *args, **kwargs: rq_job)
    monkeypatch.setattr(deletion, "enqueue_delete", enqueue_retry)

    deletion.reconcile_deletions()

    assert enqueued == [job.id]
    assert job.deletion_requested is True
    assert job.deletion_rq_job_id == "rq-retry"
