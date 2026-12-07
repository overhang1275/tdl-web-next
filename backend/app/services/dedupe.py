from __future__ import annotations

import hashlib
import json


def _key(values: dict) -> str:
    encoded = json.dumps(values, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def key_for_payload(payload, idempotency_key: str | None = None) -> str:
    values = {
        "chat_id": getattr(payload, "chat_id", None),
        "hashtag": getattr(payload, "hashtag", None),
        "media_type": getattr(payload, "media_type", "all"),
        "search_text": getattr(payload, "search_text", None),
        "date_from": getattr(payload, "date_from", None),
        "date_to": getattr(payload, "date_to", None),
        "output_subfolder": payload.output_subfolder,
        "export_only": getattr(payload, "export_only", False),
        "skip_same": getattr(payload, "skip_same", True),
        "refresh_export": getattr(payload, "refresh_export", False),
        "idempotency_key": idempotency_key or "",
    }
    if hasattr(payload, "url"):
        values.update(source_type="gallery_dl", source_url=payload.url)
    return _key(values)


def key_for_job(job) -> str:
    values = {
        "chat_id": job.chat_id,
        "hashtag": job.hashtag,
        "media_type": job.media_type.value,
        "search_text": job.search_text,
        "date_from": job.date_from,
        "date_to": job.date_to,
        "output_subfolder": job.output_subfolder,
        "export_only": job.export_only,
        "skip_same": job.skip_same,
        "refresh_export": job.refresh_export,
        "idempotency_key": "",
    }
    if getattr(job, "source_type", "telegram") == "gallery_dl":
        values.update(source_type="gallery_dl", source_url=job.source_url)
    return _key(values)
