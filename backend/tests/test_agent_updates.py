"""Desktop agent releases: the agent says which version it runs, the console
sees it and when it last polled, an agent behind the published release is told
so, and an update is installed only when its download matches its checksum.
The agent also writes the connection's own columns into its CSV."""
import hashlib
import importlib.util
import pathlib

import pytest

from app.api.agent import update_available, version_tuple
from app.config import settings
from tests.conftest import register_and_login

AGENT_PY = pathlib.Path(__file__).resolve().parents[2] / "desktop-agent" / "agent.py"


def _agent_module():
    spec = importlib.util.spec_from_file_location("mediscan_agent", AGENT_PY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _paired(client):
    headers = register_and_login(client)
    made = client.post("/v1/connectors/", headers=headers, json={"type": "desktop_agent", "name": "Shop PC"}).json()
    token = client.post("/v1/agent/pair", json={"code": made["config"]["pairing_code"]}).json()["agent_token"]
    return headers, made["id"], {"Authorization": f"Bearer {token}"}


def test_versions_compare_as_numbers():
    assert version_tuple("1.10.2") == (1, 10, 2) and version_tuple("v1.9") == (1, 9) and version_tuple(None) == ()
    assert version_tuple("1.10.0") > version_tuple("1.9.9")


def test_the_console_sees_the_agents_version_and_last_poll(client, monkeypatch):
    monkeypatch.setattr(settings, "agent_latest_version", "1.2.0")
    headers, cid, agent = _paired(client)
    assert client.get("/v1/agent/deliveries", headers={**agent, "X-MediScan-Agent-Version": "1.1.0"}).status_code == 200
    conn = next(c for c in client.get("/v1/connectors/", headers=headers).json() if c["id"] == cid)
    assert conn["config"]["agent_version"] == "1.1.0" and conn["config"]["last_seen_at"]
    options = client.get("/v1/connectors/options", headers=headers).json()
    assert options["agent_latest_version"] == "1.2.0"


def test_an_agent_behind_the_release_is_told_where_to_get_it(client, monkeypatch):
    monkeypatch.setattr(settings, "agent_latest_version", "1.2.0")
    monkeypatch.setattr(settings, "agent_download_url", "https://downloads.example.com/agent-1.2.0.exe")
    monkeypatch.setattr(settings, "agent_sha256", "ab" * 32)
    _, _, agent = _paired(client)
    info = client.get("/v1/agent/version", headers={**agent, "X-MediScan-Agent-Version": "1.1.0"}).json()
    assert info == {"latest": "1.2.0", "running": "1.1.0", "update_available": True,
                    "download_url": "https://downloads.example.com/agent-1.2.0.exe", "sha256": "ab" * 32}
    assert update_available("1.2.0") is False and update_available(None) is False
    assert client.get("/v1/agent/version").status_code == 401


def test_the_agent_writes_the_connections_columns(tmp_path):
    agent = _agent_module()
    payload = {"doc_type": "invoice", "document_id": "doc_1", "data": {"line_items": []},
               "rows": [{"Item": "PERACETAMOL 12", "Qty": "15"}], "row_columns": ["Item", "Qty"]}
    agent.write_files(str(tmp_path), {"document_id": "doc_1", "payload": payload})
    assert (tmp_path / "doc_1.csv").read_text().splitlines() == ["Item,Qty", "PERACETAMOL 12,15"]
    # Without a column list, its standard columns as before.
    plain = {"doc_type": "invoice", "document_id": "doc_2", "data": {"supplier": {"name": {"value": "S"}},
             "line_items": [{"description": {"value": "DOLO"}, "quantity": {"value": "2"}}]}}
    agent.write_files(str(tmp_path), {"document_id": "doc_2", "payload": plain})
    assert (tmp_path / "doc_2.csv").read_text().splitlines()[0].startswith("document_id,supplier,description")


class _Resp:
    def __init__(self, json_data=None, content=b""):
        self._json, self.content = json_data, content

    def raise_for_status(self):
        return None

    def json(self):
        return self._json


@pytest.mark.parametrize("good", [True, False])
def test_an_update_is_installed_only_when_its_checksum_matches(tmp_path, monkeypatch, good):
    agent = _agent_module()
    release = b"print('agent 1.2.0')\n"
    digest = hashlib.sha256(release if good else b"something else").hexdigest()

    def get(url, headers=None, timeout=None):
        if url.endswith("/v1/agent/version"):
            assert headers[agent.VERSION_HEADER] == agent.AGENT_VERSION
            return _Resp({"latest": "9.0.0", "update_available": True,
                          "download_url": "https://downloads.example.com/agent.py", "sha256": digest})
        return _Resp(content=release)

    monkeypatch.setattr(agent.requests, "get", get)
    target = tmp_path / "agent.py"
    target.write_text("old")
    cfg = {"base_url": "https://mediscan.example.com", "agent_token": "t"}
    if good:
        assert agent.install_update(cfg, target=str(target)) == str(target)
        assert target.read_bytes() == release
    else:
        with pytest.raises(RuntimeError, match="checksum"):
            agent.install_update(cfg, target=str(target))
        assert target.read_text() == "old"


def test_the_published_release_is_offered_with_its_pinned_checksum(monkeypatch):
    from app.services import agent_release

    monkeypatch.setattr(settings, "agent_download_url", None)
    monkeypatch.setattr(settings, "agent_sha256", None)
    monkeypatch.setattr(settings, "agent_latest_version", "9.9.9")
    monkeypatch.setattr(agent_release, "PUBLISHED", {})
    assert agent_release.download_url() is None and agent_release.sha256() is None   # nothing to install yet
    monkeypatch.setattr(agent_release, "PUBLISHED", {"9.9.9": "cd" * 32})
    assert agent_release.download_url() == \
        "https://github.com/Prime8115/medocr/releases/download/agent-v9.9.9/mediscan-agent-9.9.9.exe"
    assert agent_release.sha256() == "cd" * 32
    # An install's own mirror wins.
    monkeypatch.setattr(settings, "agent_download_url", "https://mirror.example.com/agent.exe")
    monkeypatch.setattr(settings, "agent_sha256", "ef" * 32)
    assert agent_release.download_url() == "https://mirror.example.com/agent.exe" and agent_release.sha256() == "ef" * 32


def test_the_current_release_is_pinned():
    import re

    from app.services import agent_release

    assert settings.agent_latest_version in agent_release.PUBLISHED
    assert all(re.fullmatch(r"[0-9a-f]{64}", digest) for digest in agent_release.PUBLISHED.values())
