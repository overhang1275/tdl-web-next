import hashlib
import hmac
import json

import pytest
from test_api_write import WRITE_HEADERS, create_payload
from test_api_write import api as api

from app import worker
from app.config import settings
from app.models import DownloadJob, JobStatus, RuntimeSettings
from app.services import notifications


@pytest.fixture(autouse=True)
def reset_webhook_settings():
    settings.webhook_url = ""
    settings.webhook_secret = ""
    yield
    settings.webhook_url = ""
    settings.webhook_secret = ""


class FakeResponse:
    status = 204

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, size=-1):
        return b""


def capture_webhooks(monkeypatch):
    calls = []

    def fake_urlopen(request, timeout):
        calls.append((request, timeout))
        return FakeResponse()

    monkeypatch.setattr(notifications, "urlopen", fake_urlopen)
    return calls


def test_webhook_settings_round_trip(api):
    client, _, _ = api
    response = client.put(
        "/api/v1/settings/webhook",
        headers=WRITE_HEADERS,
        json={"url": "https://example.test/hook", "secret": "top-secret"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["webhook"] == {
        "url": "https://example.test/hook",
        "secret_set": True,
    }
    assert "secret" not in response.json()["webhook"]
    assert settings.webhook_url == "https://example.test/hook"
    assert settings.webhook_secret == "top-secret"

    cleared = client.put(
        "/api/v1/settings/webhook",
        headers=WRITE_HEADERS,
        json={"url": "", "clear_secret": True},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["webhook"] == {"url": "", "secret_set": False}
    assert settings.webhook_secret == ""

    invalid = client.put(
        "/api/v1/settings/webhook",
        headers=WRITE_HEADERS,
        json={"url": "ftp://example.test/hook"},
    )
    assert invalid.status_code == 422


def test_webhook_settings_reject_pending_move(api):
    client, sessions, _ = api
    with sessions() as db:
        db.add(RuntimeSettings(id=1, values_json="{}", operation_status="queued"))
        db.commit()
    response = client.put(
        "/api/v1/settings/webhook",
        headers=WRITE_HEADERS,
        json={"url": "https://example.test/hook"},
    )
    assert response.status_code == 409


@pytest.mark.parametrize("status", [JobStatus.completed, JobStatus.failed])
def test_terminal_job_posts_signed_webhook(api, monkeypatch, status):
    client, sessions, _ = api
    client.put(
        "/api/v1/settings/webhook",
        headers=WRITE_HEADERS,
        json={"url": "https://example.test/hook", "secret": "top-secret"},
    )
    created = client.post("/api/v1/jobs", headers=WRITE_HEADERS, json=create_payload())
    job_id = created.json()["id"]
    calls = capture_webhooks(monkeypatch)
    with sessions() as db:
        job = db.get(DownloadJob, job_id)
        job.status = JobStatus.running
        job.rq_job_id = "token"
        db.commit()
        assert worker.mark_terminal(db, job, status, "boom" if status == JobStatus.failed else None)

    assert len(calls) == 1
    request, timeout = calls[0]
    assert timeout == 5
    assert request.full_url == "https://example.test/hook"
    headers = {key.lower(): value for key, value in request.headers.items()}
    assert headers["x-tdl-event"] == f"job.{status.value}"
    body = json.loads(request.data)
    assert body["event"] == f"job.{status.value}"
    assert body["job"]["id"] == job_id
    assert body["job"]["status"] == status.value
    expected = hmac.new(
        b"top-secret",
        headers["x-tdl-timestamp"].encode() + b"." + request.data,
        hashlib.sha256,
    ).hexdigest()
    assert headers["x-tdl-signature"] == f"sha256={expected}"


def test_webhook_test_endpoint(api, monkeypatch):
    client, _, _ = api
    client.put(
        "/api/v1/settings/webhook",
        headers=WRITE_HEADERS,
        json={"url": "https://example.test/hook"},
    )
    calls = capture_webhooks(monkeypatch)
    response = client.post("/api/v1/settings/webhook/test", headers=WRITE_HEADERS)
    assert response.status_code == 200, response.text
    assert response.json() == {"status": "sent"}
    body = json.loads(calls[0][0].data)
    assert body["event"] == "webhook.test"
