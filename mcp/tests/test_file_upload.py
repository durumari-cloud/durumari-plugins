import base64
import json
import os
from types import SimpleNamespace

import pytest
from mcp import Client
from test_cloud_protocol import SyntheticOperations

from durumari_mcp.cloud_protocol import create_context_server
from durumari_mcp.credentials import AdapterError
from durumari_mcp.file_upload import deliver, prepare


def test_local_file_is_read_without_mutation_and_path_is_not_transmitted(tmp_path):
    source = tmp_path / "한글.txt"
    source.write_bytes(b"synthetic notes")
    value = prepare({"request_key": "one", "file_path": str(source)}, "upload", tmp_path)
    assert value["filename"] == source.name and "file_path" not in value
    assert base64.b64decode(value["data_base64"]) == source.read_bytes()
    assert source.read_bytes() == b"synthetic notes"
    link = tmp_path / "link.txt"
    link.symlink_to(source)
    with pytest.raises(AdapterError, match="upload_file_unreadable"):
        prepare({"file_path": str(link)}, "upload", tmp_path)


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({}, "upload_input_missing"),
        ({"file_path": "relative.txt"}, "upload_path_not_absolute"),
        ({"file_path": "/missing-file", "data_base64": ""}, "upload_input_ambiguous"),
        ({"file_path": "{root}/missing-durumari-test-file"}, "upload_file_not_found"),
        ({"file_path": "/missing-durumari-test-file"}, "upload_path_outside_workspace"),
    ],
)
def test_native_input_errors_are_distinct(body, code, tmp_path):
    body = {k: v.replace("{root}", str(tmp_path)) for k, v in body.items()}
    with pytest.raises(AdapterError, match=code):
        prepare(body, "upload", tmp_path)


# #581: file_path comes from the model. Each refusal happens before the file is opened
# and names a fixed code, never the path.
@pytest.fixture
def home(tmp_path, monkeypatch):
    workspace = tmp_path / "work"
    (workspace / "docs").mkdir(parents=True)
    (workspace / "docs" / "note.md").write_text("synthetic", encoding="utf-8")
    outside = tmp_path / "home"
    for name in (
        ".netrc",
        ".ssh/id_ed25519",
        ".docker/config.json",
        ".kube/config",
        "Desktop/netrc",
        "Desktop/config.json",
    ):
        target = outside / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("synthetic", encoding="utf-8")
    opened = []
    original = os.open

    def recording(path, flags, *args):
        opened.append(str(path))
        return original(path, flags, *args)

    monkeypatch.setattr(os, "open", recording)
    return SimpleNamespace(workspace=workspace, outside=outside, opened=opened, tmp=tmp_path)


@pytest.mark.parametrize(
    "name",
    [
        ".netrc",
        ".ssh/id_ed25519",
        ".docker/config.json",
        ".kube/config",
        "Desktop/netrc",
        "Desktop/config.json",
    ],
)
def test_paths_outside_the_workspace_are_refused_before_opening(home, name):
    path = str(home.outside / name)
    with pytest.raises(AdapterError) as error:
        prepare({"request_key": "k", "file_path": path}, "upload", home.workspace)
    assert str(error.value) == "upload_path_outside_workspace"
    assert path not in repr(error.value) and home.opened == []


def test_a_linked_folder_inside_the_workspace_cannot_reach_outside(home):
    (home.workspace / "linked").symlink_to(home.outside / "Desktop")
    with pytest.raises(AdapterError, match="upload_path_outside_workspace"):
        prepare({"file_path": str(home.workspace / "linked" / "netrc")}, "upload", home.workspace)
    assert home.opened == []


@pytest.mark.parametrize(
    "name",
    [
        ".env",
        "app/.env.local",
        ".git/config",
        ".ssh/id_ed25519",
        "keys/id_ed25519",
        "deploy/server.key",
        ".netrc",
        "home/.docker/config.json",
    ],
)
def test_sensitive_and_hidden_paths_inside_the_workspace_are_refused(home, name):
    target = home.workspace / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("synthetic", encoding="utf-8")
    with pytest.raises(AdapterError, match="upload_path_sensitive"):
        prepare({"file_path": str(target)}, "upload", home.workspace)
    assert home.opened == []


@pytest.mark.parametrize("filename", ["note.txt", ".note.md", "note", "netrc.txt"])
def test_filename_cannot_change_the_source_extension(home, filename):
    path = str(home.workspace / "docs" / "note.md")
    with pytest.raises(AdapterError, match="upload_filename_mismatch"):
        prepare({"file_path": path, "filename": filename}, "upload", home.workspace)
    assert home.opened == []
    renamed = prepare({"file_path": path, "filename": "회의.MD"}, "upload", home.workspace)
    assert renamed["filename"] == "회의.MD"


def test_without_an_allowed_folder_no_path_is_read(home, monkeypatch):
    from durumari_mcp.file_upload import account_root

    path = str(home.workspace / "docs" / "note.md")
    with pytest.raises(AdapterError, match="upload_path_outside_workspace"):
        prepare({"file_path": path}, "upload", None)
    monkeypatch.setenv("HOME", str(home.outside))
    monkeypatch.chdir(home.outside)
    assert account_root() is None
    monkeypatch.chdir(home.workspace)
    assert account_root() == home.workspace.resolve()
    value = prepare({"file_path": path}, "upload", account_root())
    assert value["filename"] == "note.md" and home.opened


def test_lost_reply_is_unknown_not_stored_and_keeps_recovery_key():
    def lost(body):
        raise AdapterError("project_delivery_unknown")

    result = deliver(lost, {"request_key": "stable"})
    assert result["status"] == "unknown" and result["request_key"] == "stable"
    assert result["error"]["retryable"] is True


@pytest.mark.anyio
async def test_mcp_input_and_rejected_status_are_machine_readable():
    class Files(SyntheticOperations):
        def files(self, action, body):
            return {
                "status": "rejected",
                "request_key": body["request_key"],
                "error": {
                    "code": "upload_file_limit",
                    "retryable": False,
                    "next_action": "choose_smaller_file_no_lossy_fallback",
                },
            }

    async with Client(create_context_server(Files())) as client:
        result = await client.call_tool(
            "durumari_file_write",
            {
                "action": "upload",
                "request_key": "stable",
                "filename": "notes.txt",
                "data_base64": "eA==",
            },
        )
        assert result.is_error
        value = json.loads(result.content[0].text)
        assert value["error"]["code"] == "upload_file_limit"
        recovered = await client.call_tool(
            "durumari_file_read", {"action": "upload_status", "request_key": "stable"}
        )
        assert recovered.is_error


@pytest.mark.parametrize(
    "payload",
    [
        b"<html>limited</html>",
        json.dumps(
            {
                "error": {
                    "code": "upload_compressor_busy",
                    "details": {"retryable": True, "next_action": "wait_then_retry_same_key"},
                }
            }
        ).encode(),
    ],
)
def test_native_upload_preserves_structured_throttle_and_handles_ingress_html(payload):
    import io
    from urllib.error import HTTPError

    from durumari_mcp.project_gateway import ContextFailure, ProjectTransport

    class Limited:
        def open(self, request, timeout):
            raise HTTPError(request.full_url, 429, "limited", {}, io.BytesIO(payload))

    transport = ProjectTransport("https://durumari.example")
    transport.opener = Limited()
    if payload.startswith(b"<"):
        with pytest.raises(AdapterError, match="project_rate_limited"):
            transport.request("/api/v2/agent/file-uploads", body={})
    else:
        with pytest.raises(ContextFailure) as error:
            transport.request("/api/v2/agent/file-uploads", body={})
        assert error.value.error["code"] == "upload_compressor_busy"


def test_platform_file_flags_preserve_binary_bytes_without_unix_constants(tmp_path, monkeypatch):
    import os

    from durumari_mcp import file_upload

    source = tmp_path / "binary.txt"
    source.write_bytes(b"line\r\n\x1aend\r\n")
    monkeypatch.delattr(os, "O_NONBLOCK", raising=False)
    binary = 0x80000000
    monkeypatch.setattr(os, "O_BINARY", binary, raising=False)
    original = os.open
    flags_used = []

    def opened(path, flags):
        flags_used.append(flags)
        return original(path, flags & ~binary)

    monkeypatch.setattr(file_upload.os, "open", opened)
    prepared = prepare({"file_path": str(source)}, "upload", tmp_path)
    assert flags_used[0] & binary
    assert base64.b64decode(prepared["data_base64"]) == source.read_bytes()


@pytest.mark.anyio
async def test_refusals_answers_logs_and_sent_receipts_name_no_path_or_content(home, caplog):
    """#581: what the model, the log and the server receipt see holds neither the local path
    nor the file's bytes; files inside the workspace still upload."""
    import logging

    caplog.set_level(logging.DEBUG)
    secret = b"machine example.invalid login me password synthetic-581"
    (home.outside / ".netrc").write_bytes(secret)
    (home.workspace / ".env").write_bytes(secret)
    (home.workspace / "docs" / "chart.png").write_bytes(b"\x89PNG\r\n\x1a\nsynthetic")
    sent = []

    class Files(SyntheticOperations):
        def files(self, action, body):
            def send(payload):
                sent.append(payload)
                return {"status": "stored", "request_key": payload["request_key"]}

            return deliver(send, prepare(body, action, home.workspace))

    refused_paths = [
        str(home.outside / ".netrc"),
        str(home.workspace / ".env"),
        str(home.workspace / "docs" / "missing.md"),
    ]
    async with Client(create_context_server(Files())) as client:
        for index, path in enumerate(refused_paths):
            result = await client.call_tool(
                "durumari_file_write",
                {"action": "upload", "request_key": f"r{index}", "file_path": path},
            )
            text = result.content[0].text
            assert result.is_error and json.loads(text)["error"]["code"].startswith("upload_")
            assert path not in text and str(home.tmp) not in text
            assert "synthetic-581" not in text
        stored = []
        for name in ("chart.png", "note.md"):
            path = str(home.workspace / "docs" / name)
            result = await client.call_tool(
                "durumari_file_write", {"action": "upload", "request_key": name, "file_path": path}
            )
            assert not result.is_error and json.loads(result.content[0].text)["status"] == "stored"
            stored.append(path)
    assert [item["filename"] for item in sent] == ["chart.png", "note.md"]
    for item in sent:
        assert "file_path" not in item
        assert not any(str(home.tmp) in str(value) for value in item.values())
    assert base64.b64decode(sent[0]["data_base64"]).startswith(b"\x89PNG")
    for path in refused_paths + stored:
        assert path not in caplog.text
    assert "synthetic-581" not in caplog.text
