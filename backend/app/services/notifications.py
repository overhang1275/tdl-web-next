from __future__ import annotations

import hashlib
import hmac
import json
import logging
from datetime import UTC, datetime
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from app import database
from app.config import settings
from app.models import DownloadJob
from app.services.runtime_settings import load_runtime

logger = logging.getLogger(__name__)


class WebhookError(RuntimeError):
    pass


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def job_payload(job: DownloadJob) -> dict:
    return {
        "id": job.id,
        "chat_id": job.chat_id,
        "chat_title": job.chat_title,
        "status": job.status.value,
        "stage": job.stage.value,
        "total_filtered_messages": job.total_filtered_messages,
        "total_downloaded_files": job.total_downloaded_files,
        "total_failed_files": job.total_failed_files,
        "error_message": job.error_message,
        "created_at": _iso(job.created_at),
        "started_at": _iso(job.started_at),
        "finished_at": _iso(job.finished_at),
        "job_url": f"/downloads/{job.id}",
    }


def _request(url: str, secret: str, payload: dict, event: str) -> Request:
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    timestamp = str(int(datetime.now(UTC).timestamp()))
    headers = {
        "Content-Type": "application/json",
        "User-Agent": f"TDL-Console/{settings.app_version}",
        "X-TDL-Event": event,
        "X-TDL-Timestamp": timestamp,
    }
    if secret:
        signature = hmac.new(
            secret.encode("utf-8"), timestamp.encode("ascii") + b"." + body, hashlib.sha256
        ).hexdigest()
        headers["X-TDL-Signature"] = f"sha256={signature}"
    return Request(url, data=body, headers=headers, method="POST")


def deliver_webhook(url: str, secret: str, payload: dict, event: str) -> None:
    try:
        with urlopen(_request(url, secret, payload, event), timeout=5) as response:
            status = getattr(response, "status", 0)
            response.read(1024)
            if not 200 <= status < 300:
                raise WebhookError(f"El webhook respondió {status}.")
    except HTTPError as exc:
        raise WebhookError(f"El webhook respondió {exc.code}.") from exc
    except (URLError, TimeoutError, OSError, ValueError) as exc:
        raise WebhookError(f"No se pudo entregar el webhook: {getattr(exc, 'reason', exc)}") from exc


def notify_job_event(job_id: int, event: str) -> None:
    # The worker loads runtime settings on every job; skip the DB when disabled.
    if not settings.webhook_url:
        return
    try:
        with database.SessionLocal() as db:
            load_runtime(db)
            url, secret = settings.webhook_url, settings.webhook_secret
            job = db.get(DownloadJob, job_id)
            if not url or job is None:
                return
            deliver_webhook(
                url,
                secret,
                {
                    "event": event,
                    "job": job_payload(job),
                    "sent_at": datetime.now(UTC).isoformat(),
                },
                event,
            )
    except WebhookError as exc:
        logger.warning("Webhook %s for job %s failed: %s", event, job_id, exc)
    except Exception:
        logger.exception("Webhook %s for job %s failed", event, job_id)


def send_test_webhook() -> None:
    if not settings.webhook_url:
        raise WebhookError("Configura una URL de webhook.")
    deliver_webhook(
        settings.webhook_url,
        settings.webhook_secret,
        {
            "event": "webhook.test",
            "job": {"id": 0, "chat_id": "test", "status": "completed"},
            "sent_at": datetime.now(UTC).isoformat(),
        },
        "webhook.test",
    )
