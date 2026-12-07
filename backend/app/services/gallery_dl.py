from __future__ import annotations

import ipaddress
import os
import socket
import subprocess
import sys
import time
from collections import deque
from pathlib import Path
from threading import Thread
from urllib.parse import urlparse


class GalleryDlCancelled(RuntimeError):
    pass


class GalleryDlTimeout(RuntimeError):
    pass


class GalleryDlUnsupportedUrl(RuntimeError):
    pass


def _gallery_dl_environment() -> dict[str, str]:
    environment = os.environ.copy()
    guard_dir = Path(__file__).with_name("gallery_dl_guard")
    environment["PYTHONPATH"] = os.pathsep.join(
        filter(None, (str(guard_dir), environment.get("PYTHONPATH", "")))
    )
    return environment


def ensure_supported_url(url: str) -> None:
    from gallery_dl import extractor

    if extractor.find(url) is None:
        raise GalleryDlUnsupportedUrl("gallery-dl no reconoce esta URL")


def gallery_dl_command(url: str, destination: Path) -> list[str]:
    return [
        sys.executable,
        "-m",
        "gallery_dl",
        "--config-ignore",
        "--destination",
        str(destination),
        "--",
        url,
    ]


def ensure_public_host(url: str) -> None:
    parsed = urlparse(url)
    host = parsed.hostname
    if parsed.scheme not in {"http", "https"} or not host or parsed.username or parsed.password:
        raise ValueError("La URL no contiene un host válido")
    if parsed.port not in {None, 80, 443}:
        raise ValueError("Solo se permiten los puertos web públicos 80 y 443")
    ensure_supported_url(url)
    try:
        addresses = {item[4][0] for item in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)}
    except OSError as exc:
        raise ValueError("No se pudo resolver el host de la URL") from exc
    if not addresses or any(not ipaddress.ip_address(address).is_global for address in addresses):
        raise ValueError("La URL debe resolver únicamente a direcciones públicas")


def run_gallery_dl_process(
    url: str,
    destination: Path,
    *,
    timeout_seconds: int,
    should_cancel,
    on_progress,
) -> int:
    ensure_public_host(url)
    destination.mkdir(parents=True, exist_ok=True)
    try:
        process = subprocess.Popen(
            gallery_dl_command(url, destination),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            env=_gallery_dl_environment(),
            shell=False,
        )
    except OSError as exc:
        raise RuntimeError("No se pudo iniciar gallery-dl. Verifica que esté instalado.") from exc

    stderr_tail: deque[bytes] = deque(maxlen=16)

    def collect_stderr() -> None:
        if process.stderr is None:
            return
        for chunk in iter(lambda: process.stderr.read(4096), b""):
            stderr_tail.append(chunk)

    stderr_reader = Thread(target=collect_stderr, daemon=True)
    stderr_reader.start()
    started = time.monotonic()
    next_progress_at = started
    try:
        while process.poll() is None:
            if should_cancel():
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                raise GalleryDlCancelled("Descarga cancelada")
            if time.monotonic() - started >= timeout_seconds:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                raise GalleryDlTimeout("La descarga superó el tiempo máximo configurado")
            now = time.monotonic()
            if now >= next_progress_at:
                on_progress()
                next_progress_at = now + 5
            time.sleep(1)
        on_progress()
        return_code = int(process.returncode or 0)
        if return_code != 0:
            detail = b"".join(stderr_tail).decode("utf-8", errors="replace")[-3000:].strip()
            message = f"gallery-dl terminó con código {return_code}"
            raise RuntimeError(f"{message}: {detail}" if detail else message)
        return return_code
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        stderr_reader.join(timeout=1)
