from __future__ import annotations

from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.api.errors import ApiError
from app.config import settings
from app.database import get_db
from app.schemas import SettingsUpdate, UserRead, WebhookSettingsUpdate
from app.services.audit import audited_operation
from app.services.notifications import WebhookError, send_test_webhook
from app.services.runtime_settings import (
    load_runtime,
    operation,
    retry_move,
    save_settings,
    save_webhook,
)

router = APIRouter(tags=["settings"])


@router.get("/settings")
def read_settings(db: Session = Depends(get_db), _: UserRead = Depends(get_current_user)) -> dict:
    load_runtime(db)
    return {
        "operation": operation(db),
        "downloads_storage_root": str(settings.base_dir),
        "app": {
            "name": settings.app_name,
            "version": settings.app_version,
            "environment": settings.environment,
        },
        "paths": {
            "data_dir": str(settings.base_dir),
            "sessions_dir": str(settings.sessions_dir),
            "exports_dir": str(settings.exports_dir),
            "downloads_dir": str(settings.downloads_dir),
            "logs_dir": str(settings.logs_dir),
        },
        "limits": {
            "command_timeout_seconds": settings.command_timeout_seconds,
            "download_batch_size": settings.download_batch_size,
            "download_idle_timeout_seconds": settings.download_idle_timeout_seconds,
            "export_batch_size": settings.export_batch_size,
        },
        "tdl": {
            "binary": settings.tdl_binary,
            "namespace": settings.tdl_namespace,
        },
        "webhook": {
            "url": settings.webhook_url,
            "secret_set": bool(settings.webhook_secret),
        },
        "authentik": {
            "issuer": settings.authentik_issuer,
            "audience": settings.authentik_audience,
            "admin_group": settings.authentik_admin_group,
        },
        "can_start_services": settings.environment != "production",
    }


@router.put("/settings")
def update_settings(payload: SettingsUpdate, response: Response,
                    db: Session = Depends(get_db), _: UserRead = Depends(get_current_user)) -> dict:
    with audited_operation(db, _.id, "settings.update") as result:
        moving = save_settings(db, payload)
        result["outcome"] = "accepted" if moving else "success"
    response.status_code = 202 if moving else 200
    return read_settings(db, _)


@router.put("/settings/webhook")
def update_webhook(payload: WebhookSettingsUpdate, db: Session = Depends(get_db),
                   _: UserRead = Depends(get_current_user)) -> dict:
    with audited_operation(db, _.id, "settings.webhook"):
        save_webhook(db, payload)
    return read_settings(db, _)


@router.post("/settings/webhook/test")
def test_webhook(db: Session = Depends(get_db),
                 _: UserRead = Depends(get_current_user)) -> dict:
    if not settings.webhook_url:
        raise ApiError("webhook_not_configured", "Configura una URL de webhook.", 400)
    with audited_operation(db, _.id, "settings.webhook.test"):
        try:
            send_test_webhook()
        except WebhookError as exc:
            raise ApiError("webhook_failed", str(exc), 502) from exc
    return {"status": "sent"}


@router.post("/settings/retry", status_code=202)
def retry_settings_move(db: Session = Depends(get_db),
                        _: UserRead = Depends(get_current_user)) -> dict:
    with audited_operation(db, _.id, "settings.retry", outcome="accepted"):
        retry_move(db)
    return read_settings(db, _)
