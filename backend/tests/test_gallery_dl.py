from __future__ import annotations

import io
import os
import subprocess
import sys
import types

import pytest
from pydantic import ValidationError

from app.schemas import GalleryDlCreate
from app.services.dedupe import key_for_payload
from app.services.gallery_dl import (
    GalleryDlCancelled,
    ensure_public_host,
    ensure_supported_url,
    gallery_dl_command,
    run_gallery_dl_process,
)


@pytest.mark.parametrize(
    "url",
    [
        "https://www.pixiv.net/en/artworks/123",
        "https://www.instagram.com/p/example/",
    ],
)
def test_gallery_dl_accepts_public_https_urls(url):
    payload = GalleryDlCreate(url=url)

    assert payload.url == url


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "http://localhost/gallery",
        "http://127.0.0.1/gallery",
        "http://192.168.1.5/gallery",
        "https://user:password@example.com/gallery",
    ],
)
def test_gallery_dl_rejects_non_public_or_unsafe_urls(url):
    with pytest.raises(ValidationError):
        GalleryDlCreate(url=url)


def test_gallery_dl_rejects_missing_hostname():
    with pytest.raises(ValidationError):
        GalleryDlCreate(url="https:///gallery")


def test_gallery_dl_command_ignores_personal_config_and_passes_url_as_argument(tmp_path):
    url = "https://www.example.org/gallery?a=1&b=2"

    command = gallery_dl_command(url, tmp_path)

    assert "--config-ignore" in command
    assert "--destination" in command
    assert command[-2:] == ["--", url]


def test_gallery_dl_matches_public_sites_in_the_official_extractor_catalog():
    ensure_supported_url("https://www.pixiv.net/en/artworks/123")
    ensure_supported_url("https://www.instagram.com/p/example/")


def test_gallery_dl_idempotency_key_includes_url():
    first = GalleryDlCreate(url="https://pixiv.net/en/artworks/123")
    second = GalleryDlCreate(url="https://pixiv.net/en/artworks/456")

    assert key_for_payload(first) != key_for_payload(second)


def test_gallery_dl_rejects_private_dns_results(monkeypatch):
    monkeypatch.setattr(
        "socket.getaddrinfo",
        lambda *_args, **_kwargs: [(None, None, None, None, ("192.168.100.20", 443))],
    )
    package = types.ModuleType("gallery_dl")
    package.extractor = types.SimpleNamespace(find=lambda _url: object())
    monkeypatch.setitem(sys.modules, "gallery_dl", package)

    with pytest.raises(ValueError, match="direcciones públicas"):
        ensure_public_host("https://gallery.example.org/item/1")


def test_gallery_dl_terminates_child_when_job_is_cancelled(monkeypatch, tmp_path):
    class FakeProcess:
        returncode = None
        stderr = io.BytesIO(b"")

        def poll(self):
            return self.returncode

        def terminate(self):
            self.returncode = -15

        def wait(self, timeout=None):
            return self.returncode

        def kill(self):
            self.returncode = -9

    process = FakeProcess()
    monkeypatch.setattr("app.services.gallery_dl.ensure_public_host", lambda _url: None)
    monkeypatch.setattr("app.services.gallery_dl.subprocess.Popen", lambda *_args, **_kwargs: process)

    with pytest.raises(GalleryDlCancelled):
        run_gallery_dl_process(
            "https://gallery.example.org/item/1",
            tmp_path,
            timeout_seconds=60,
            should_cancel=lambda: True,
            on_progress=lambda: None,
        )

    assert process.returncode == -15


def test_gallery_dl_child_blocks_private_addresses_even_after_redirects(tmp_path):
    from pathlib import Path

    guard_path = Path(__file__).parents[1] / "app" / "services" / "gallery_dl_guard"
    env = os.environ.copy()
    env["PYTHONPATH"] = str(guard_path)
    child = subprocess.run(
        [
            sys.executable,
            "-c",
            "import socket; socket.create_connection(('localhost', 80), timeout=0.1)",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert child.returncode != 0
    assert "non-public" in child.stderr.lower()


def test_gallery_dl_process_reports_stderr_on_failure(monkeypatch, tmp_path):
    from pathlib import Path

    class FailedProcess:
        returncode = 7
        stderr = io.BytesIO(b"site rate limit reached\n")

        def poll(self):
            return self.returncode

        def wait(self, timeout=None):
            return self.returncode

    process = FailedProcess()
    monkeypatch.setattr("app.services.gallery_dl.ensure_public_host", lambda _url: None)
    popen_kwargs = {}

    def fake_popen(*_args, **kwargs):
        popen_kwargs.update(kwargs)
        return process

    monkeypatch.setattr("app.services.gallery_dl.subprocess.Popen", fake_popen)

    with pytest.raises(RuntimeError, match="site rate limit reached"):
        run_gallery_dl_process(
            "https://gallery.example.org/item/1",
            tmp_path,
            timeout_seconds=60,
            should_cancel=lambda: False,
            on_progress=lambda: None,
        )

    assert str(Path(__file__).parents[1] / "app" / "services" / "gallery_dl_guard") in popen_kwargs["env"]["PYTHONPATH"]


def test_gallery_dl_progress_scans_are_throttled(monkeypatch, tmp_path):
    now = [0.0]

    class TimedProcess:
        returncode = None
        stderr = io.BytesIO(b"")

        def poll(self):
            if now[0] >= 12:
                self.returncode = 0
            return self.returncode

        def wait(self, timeout=None):
            return self.returncode

    process = TimedProcess()
    monkeypatch.setattr("app.services.gallery_dl.ensure_public_host", lambda _url: None)
    monkeypatch.setattr("app.services.gallery_dl.subprocess.Popen", lambda *_args, **_kwargs: process)
    monkeypatch.setattr("app.services.gallery_dl.time.monotonic", lambda: now[0])
    monkeypatch.setattr("app.services.gallery_dl.time.sleep", lambda seconds: now.__setitem__(0, now[0] + seconds))
    progress_at = []

    run_gallery_dl_process(
        "https://gallery.example.org/item/1",
        tmp_path,
        timeout_seconds=60,
        should_cancel=lambda: False,
        on_progress=lambda: progress_at.append(now[0]),
    )

    assert progress_at == [0.0, 5.0, 10.0, 12.0]
