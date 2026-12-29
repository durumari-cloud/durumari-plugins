"""Unknown delivery keeps the request identity; a receipt cannot invent success."""

import json

import pytest
from test_context_v2_adapter import context_profile
from test_continuity import project_store as store_fixture

from durumari_mcp.credentials import AdapterError
from durumari_mcp.work_log_tools import deliver, migration_batch, migration_preview

project_store = store_fixture


def test_unknown_delivery_retains_original_key():
    def send(_body):
        raise AdapterError("project_delivery_unknown")

    result = deliver(send, "create", {"request_key": "one", "body": {"title": "작업"}})
    assert result == {
        "status": "unknown",
        "request_key": "one",
        "next_action": "read_operation_or_retry_same_key_and_payload",
    }


def test_rejects_receipt_for_another_project():
    with pytest.raises(AdapterError, match="invalid_work_log_receipt"):
        deliver(
            lambda _: {
                "status": "stored",
                "request_key": "one",
                "project_id": "other",
                "work_log_id": "work",
            },
            "create",
            {"request_key": "one", "body": {"title": "작업"}},
            project_id="expected",
        )


def test_migration_unknown_delivery_reuses_per_item_key_and_validates_batch():
    class Client:
        def __init__(self):
            self.keys = []

        def work_logs(self, action, payload):
            self.keys.append(payload["request_key"])
            raise AdapterError("project_delivery_unknown")

    client = Client()
    candidates = [{"context_id": "00000000-0000-0000-0000-000000000001", "source_revision": 1}]
    first = migration_batch(client, "batch", candidates)
    second = migration_batch(client, "batch", candidates)
    assert first["results"][0]["status"] == second["results"][0]["status"] == "unknown"
    assert client.keys[0] == client.keys[1] == first["results"][0]["request_key"]
    with pytest.raises(AdapterError, match="invalid_migration_batch"):
        migration_batch(client, "batch", candidates + candidates)


def test_preview_unavailable_does_not_claim_fields_or_expose_untrusted_data():
    class Client:
        def work_logs(self, action, payload):
            if action == "list":
                return {"items": [{"origin": "legacy_context", "id": "one", "title": "작업",
                                  "inventory_status": "ready", "source_revision": 1,
                                  "identity_basis": "tag"}],
                        "next_after": None, "scope": "active_project_visible",
                        "consistency": "live_rescan_required", "excluded": []}
            return {"preview_status": "ready", "copied_fields": ["raw body"],
                    "unknown_fields": [], "body": "must stay hidden"}

        def read(self, suffix, **query):
            return {"revision": 1, "title": "작업"}

    result = migration_preview(Client())
    candidate = result["candidates"][0]
    assert result["unavailable"] == 1
    assert candidate["preview_status"] == "unavailable"
    assert "copied_fields" not in candidate
    assert "must stay hidden" not in str(candidate)


def test_gateway_allows_only_its_project_session_index(project_store, tmp_path, monkeypatch):
    from durumari_mcp.project_credentials import save_project_profile
    from durumari_mcp.project_gateway import ProjectGateway

    monkeypatch.chdir(tmp_path)
    profile = context_profile(tmp_path)
    save_project_profile("synthetic", profile)
    gateway = ProjectGateway("synthetic", "mcp", root=tmp_path / "state")
    seen = []
    gateway.transport.request = lambda route, **kwargs: seen.append(route) or {"ok": True}
    route = f"/api/v2/projects/{profile.project_id}/contexts/work-logs/session"
    assert gateway.context_request(route) == {"ok": True} and seen == [route]
    with pytest.raises(AdapterError, match="invalid_project_operation"):
        gateway.context_request(route, {}, method="POST")
    with pytest.raises(AdapterError, match="invalid_project_operation"):
        gateway.context_request(route.replace(profile.project_id, "another-project"))


def test_gateway_allows_only_supported_work_log_agent_posts(project_store, tmp_path, monkeypatch):
    from durumari_mcp.project_credentials import save_project_profile
    from durumari_mcp.project_gateway import ProjectGateway

    monkeypatch.chdir(tmp_path)
    profile = context_profile(tmp_path)
    save_project_profile("synthetic", profile)
    gateway = ProjectGateway("synthetic", "mcp", root=tmp_path / "state")
    gateway.transport.request = lambda route, **kwargs: {"route": route}
    prefix = "/api/v2/agent/work-logs/"
    for action in ("list", "read", "revision", "create", "update", "save", "import", "operation"):
        result = gateway.context_request(prefix + action, {}, method="POST")
        assert result["route"] == prefix + action
    with pytest.raises(AdapterError, match="invalid_project_operation"):
        gateway.context_request(prefix + "read", method="GET")
    with pytest.raises(AdapterError, match="invalid_project_operation"):
        gateway.context_request(prefix + "delete", {}, method="POST")


def test_project_client_work_log_calls_pass_gateway_and_validate_receipts(
    project_store, tmp_path, monkeypatch
):
    from durumari_mcp.context_client import ContextClient
    from durumari_mcp.project_credentials import save_project_profile
    from durumari_mcp.project_gateway import ProjectGateway

    monkeypatch.chdir(tmp_path)
    profile = context_profile(tmp_path)
    save_project_profile("synthetic", profile)
    gateway = ProjectGateway("synthetic", "mcp", root=tmp_path / "state")
    calls = []

    def request(route, **kwargs):
        calls.append((route, kwargs))
        if route.endswith("/create"):
            return {"status": "stored", "request_key": kwargs["idempotency_key"],
                    "project_id": profile.project_id, "work_log_id": "one"}
        return {"id": "one", "title": "작업"}

    gateway.transport.request = request
    client = ContextClient(gateway, "synthetic")
    assert client.work_logs("create", {"request_key": "one", "body": {"title": "작업"}})[
        "status"
    ] == "stored"
    assert client.work_logs("read", {"work_log_id": "one"})["id"] == "one"
    assert [call[0] for call in calls] == [
        "/api/v2/agent/work-logs/create", "/api/v2/agent/work-logs/read"
    ]
    assert calls[0][1]["idempotency_key"] == "one"


def test_native_hook_rejects_malformed_untrusted_metadata():
    from durumari_mcp.project_cli import _native_work_log_index

    items = [{"id": "one", "title": "test", "status": {"nested": "bad"}, "revision": 1},
             {"id": "two", "title": "test", "status": "in_progress", "revision": True}]
    assert _native_work_log_index({"native_work_logs": {"items": items}})["items"] == []


@pytest.mark.anyio
async def test_a_save_is_one_call_that_names_its_conversation(project_store, tmp_path, monkeypatch):
    from mcp import Client as McpClient

    from durumari_mcp.cloud_protocol import create_context_server
    from durumari_mcp.context_client import ContextClient
    from durumari_mcp.project_credentials import save_project_profile
    from durumari_mcp.project_gateway import ContextFailure, ProjectGateway

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "chat-1")
    monkeypatch.delenv("DURUMARI_MCP_SESSION_ID", raising=False)
    profile = context_profile(tmp_path)
    save_project_profile("synthetic", profile)
    gateway = ProjectGateway("synthetic", "mcp", root=tmp_path / "state")
    calls, answers = [], []

    def request(route, **kwargs):
        calls.append((route, kwargs["body"], kwargs.get("idempotency_key")))
        answer = answers.pop(0) if answers else None
        if isinstance(answer, Exception):
            raise answer
        return answer or {"status": "stored", "request_key": kwargs["idempotency_key"],
                          "project_id": profile.project_id, "work_log_id": "one", "revision": 1}

    gateway.transport.request = request

    async with McpClient(create_context_server(ContextClient(gateway, "synthetic"))) as client:
        async def tool(name, **arguments):
            answer = await client.call_tool(name, arguments)
            return answer.is_error, json.loads(answer.content[0].text)

        state = {"title": "작업", "decisions": "정수로 둔다", "next_action": "환불 경로"}
        failed, receipt = await tool("durumari_work_log_write", action="save", **state)
        assert not failed and receipt["status"] == "stored"
        route, sent, key = calls.pop()
        assert calls == [] and route == "/api/v2/agent/work-logs/save"
        # No key, conversation or app was asked for; all are there.
        assert key == sent["request_key"] == receipt["request_key"] and key.startswith("save-")
        assert sent["body"] == {
            **state, "session_ref": "claude-code:chat-1", "agent": "Claude Code"
        }

        answers.append(AdapterError("project_delivery_unknown"))
        _, lost = await tool("durumari_work_log_write", action="save", request_key="k", **state)
        assert lost["status"] == "unknown" and lost["request_key"] == "k"

        details = {"work_log_id": "one", "latest_revision": 3,
                   "next_action": "read_then_save_with_work_log_id_and_base_revision"}
        answers.append(ContextFailure(409, {"code": "work_log_conflict", "details": details}))
        calls.clear()
        failed, answer = await tool(
            "durumari_work_log_write", action="save", work_log_id="one", base_revision=2,
            session_ref="mine", body={"completed": "끝낸 일"}, status="complete", agent="Mine",
        )
        assert failed and answer["error"]["details"]["latest_revision"] == 3
        assert "base_revision=latest_revision" in answer["error"]["details"]["next_step"]
        assert calls[0][1]["work_log_id"] == "one"
        assert calls[0][1]["body"] == {
            "base_revision": 2, "session_ref": "mine", "completed": "끝낸 일", "status": "complete",
            "agent": "Mine",
        }

        # A takeover is asked for no conversation either.
        calls.clear()
        body = {"base_revision": 3, "accept_handoff": True, "agent": "Claude Code"}
        failed, _ = await tool(
            "durumari_work_log_write", action="update", work_log_id="one", request_key="take",
            body=body,
        )
        assert not failed
        assert calls[0][1]["body"] == {**body, "session_ref": "claude-code:chat-1"}

        # The record to continue needs no id; the plain record does.
        calls.clear()
        answers.append({"origin": "work_log_handoff", "work_log_id": None})
        failed, _ = await tool("durumari_work_log_read", view="handoff")
        assert not failed
        assert calls == [(
            "/api/v2/agent/work-logs/read",
            {"body": {"session_ref": "claude-code:chat-1", "view": "handoff"}}, None,
        )]
        failed, _ = await tool("durumari_work_log_read")
        assert failed and len(calls) == 1


@pytest.mark.anyio
async def test_fields_beside_the_body_are_sent_by_the_name_each_action_takes():
    from mcp import Client as McpClient

    from durumari_mcp.cloud_protocol import create_context_server

    class Operations:
        gateway = None

        def __init__(self):
            self.sent = []

        def work_logs(self, action, body):
            self.sent.append((action, body))
            return {"status": "stored"}

        def __getattr__(self, _name):
            return lambda *_args, **_kwargs: {}

    operations = Operations()
    link = {"context_id": "c", "section_id": "s", "revision": 1, "sha256": "h"}
    flat = {"decisions": "정수로 둔다", "basis": [link]}
    async with McpClient(create_context_server(operations, secret_tools=lambda: False)) as client:
        async def write(action, **arguments):
            answer = await client.call_tool(
                "durumari_work_log_write", {"action": action, **arguments}
            )
            assert not answer.is_error, answer.content[0].text
            return operations.sent.pop()

        assert (await write("save", **flat))[1]["body"] == flat
        # A dropped one would read as stored: the receipt does not list what it holds.
        summary = {"summary": "요약"}
        sent = await write("create", request_key="k", title="작업", body=summary, **flat)
        assert sent == ("create", {"request_key": "k", "body": {
            **summary, "title": "작업", "constraints": "정수로 둔다", "basis": [link],
        }})
        sent = await write("update", request_key="k", work_log_id="w", base_revision=2, **flat)
        assert sent == ("update", {"work_log_id": "w", "request_key": "k", "body": {
            "base_revision": 2, "constraints": "정수로 둔다", "add_basis": [link],
        }})
        alone = {"base_revision": 2, "status": "complete"}
        sent = await write("update", request_key="k", work_log_id="w", body=alone)
        assert sent[1]["body"] == alone
