"""Local connections send the Files tab's actions to the server (#1046).

A folder connection had no client method for them, so each call ended as
``durumari_operation_failed`` before anything was sent. The clients, the gateway and the
transport are real here; only the HTTP answers are synthetic.
"""

import base64
import io
import json
from email.message import Message
from urllib.error import HTTPError
from urllib.parse import urlsplit

import pytest
from mcp import Client
from test_account_native import PROJECT_A
from test_account_native import client as account_client
from test_account_native import store as account_store_fixture
from test_context_v2_adapter import context_profile
from test_continuity import project_store as project_store_fixture

from durumari_mcp.cloud_protocol import create_context_server
from durumari_mcp.context_client import ContextClient
from durumari_mcp.project_credentials import save_project_profile
from durumari_mcp.project_gateway import ProjectGateway, ProjectTransport

store, project_store = account_store_fixture, project_store_fixture
READ, WRITE = "durumari_file_read", "durumari_file_write"
ACTIONS = [
    (READ, "files", {"query": "notes", "limit": 1}),
    (READ, "uploads", {"sort": "name", "offset": 0}),
    (READ, "upload", {"upload_id": "u1"}),
    (READ, "attachments", {"context_id": "c1"}),
    (READ, "attachment", {"context_id": "c1", "attachment_id": "a" * 64}),
    (WRITE, "remove_upload", {"upload_id": "u1"}),
    (
        WRITE,
        "attach_upload",
        {"upload_id": "u1", "context_id": "c1", "base_revision": 1, "request_key": "k1"},
    ),
]


class Response(io.BytesIO):
    status = 200


class Server:
    """Answers every request the same way and keeps what was sent."""

    def __init__(self, answer, status=200):
        self.answer, self.status, self.sent = json.dumps(answer).encode(), status, []

    def open(self, request, timeout):
        path = urlsplit(request.full_url).path
        key = request.get_header("Idempotency-key")
        self.sent.append((request.get_method(), path, json.loads(request.data), key))
        if self.status == 200:
            return Response(self.answer)
        raise HTTPError(
            request.full_url, self.status, "refused", Message(), io.BytesIO(self.answer)
        )


@pytest.fixture
def folder(project_store, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    save_project_profile("team", context_profile(tmp_path))
    return ContextClient(ProjectGateway("team", "codex", root=tmp_path / "state"), "session")


async def call(client, name, action, **arguments):
    async with Client(create_context_server(client)) as session:
        result = await session.call_tool(name, {"action": action, **arguments})
    return result.is_error, json.loads(result.content[0].text)


@pytest.mark.anyio
async def test_a_folder_connection_sends_every_file_action(folder):
    folder.gateway.transport.opener = server = Server({"items": []})
    for name, action, arguments in ACTIONS:
        assert await call(folder, name, action, **arguments) == (False, {"items": []}), action
    assert server.sent == [
        ("POST", "/api/v2/agent/files/" + action, arguments, arguments.get("request_key"))
        for _, action, arguments in ACTIONS
    ]


@pytest.mark.anyio
async def test_a_local_account_connection_names_the_space(tmp_path, store):
    transport = ProjectTransport("https://durumari.example")
    transport.opener = server = Server({"items": []})
    account = account_client(tmp_path, store, transport)
    for name, action, arguments in ACTIONS:
        failed, value = await call(account, name, action, **arguments)
        assert failed and value["error"]["code"] == "project_selection_required", action
    assert server.sent == []
    target = {"target_project_id": PROJECT_A}
    for name, action, arguments in ACTIONS:
        answer = await call(account, name, action, **arguments, **target)
        assert answer == (False, {"items": []}), action
    assert [body for _, _, body, _ in server.sent] == [
        {**arguments, **target} for _, _, arguments in ACTIONS
    ]


@pytest.mark.anyio
async def test_a_file_at_the_size_limit_comes_back_whole(folder):
    data = base64.b64encode(bytes(1_048_576)).decode()
    folder.gateway.transport.opener = Server({"name": "largest.txt", "data_base64": data})
    for name, action, arguments in ACTIONS:
        failed, value = await call(folder, name, action, **arguments)
        if action in {"upload", "attachment"}:
            assert not failed and value["data_base64"] == data, action
        else:
            assert failed and value["error"]["code"] == "project_response_too_large", action


@pytest.mark.anyio
async def test_a_refusal_keeps_the_reason_and_names_the_next_step(folder):
    transport = folder.gateway.transport
    missing = {"required_scope": "files:read", "group": "read", "cause": "connection"}
    transport.opener = Server(
        {"error": {"code": "insufficient_scope", "message": "synthetic", "details": missing}}, 403
    )
    failed, value = await call(folder, READ, "files")
    assert failed and value["status"] == 403
    assert value["error"]["code"] == "insufficient_scope"
    assert value["error"]["details"] == {
        **missing,
        "next_action": "ask_person_to_grant_permission_with_connect",
        "retryable": False,
    }
    limited = {"retryable": True, "next_action": "wait_then_retry", "retry_after_seconds": 30}
    transport.opener = Server(
        {"error": {"code": "upload_rate_limited", "message": "synthetic", "details": limited}}, 429
    )
    failed, value = await call(folder, WRITE, "remove_upload", upload_id="u1")
    assert failed and value["error"]["code"] == "upload_rate_limited"
    assert value["error"]["details"] == limited
