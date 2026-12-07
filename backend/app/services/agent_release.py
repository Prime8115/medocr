"""The desktop agent release shop PCs should run, and where to get it.

Each release is built on Windows by .github/workflows/agent-release.yml and
published as a GitHub Release on this (public) repository; its SHA-256 is
pinned here when it is published, so a download that does not match is never
installed (desktop-agent/agent.py install_update). AGENT_DOWNLOAD_URL and
AGENT_SHA256 in the environment override both - for a mirror, or an install
that hosts its own build.
"""
from typing import Optional

from app.config import settings

RELEASE_URL = "https://github.com/Prime8115/medocr/releases/download/agent-v{version}/mediscan-agent-{version}.exe"

# version -> SHA-256 of its published mediscan-agent-<version>.exe
PUBLISHED = {
    # https://github.com/Prime8115/medocr/releases/tag/agent-v1.1.0 (7 Dec 2026)
    "1.1.0": "ae95eea7a887504d143c3bcb59510663b786e38ad3b7dc2268fd0ed9755a82bf",
}


def download_url() -> Optional[str]:
    if settings.agent_download_url:
        return settings.agent_download_url
    version = settings.agent_latest_version
    return RELEASE_URL.format(version=version) if version in PUBLISHED else None


def sha256() -> Optional[str]:
    if settings.agent_sha256:
        return settings.agent_sha256
    return PUBLISHED.get(settings.agent_latest_version)
