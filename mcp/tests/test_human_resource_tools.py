"""File, review and secret tools only open a bound browser task; no content crosses."""

import pytest
from mcp import Client

from durumari_mcp.cloud_protocol import create_context_server

REF = "11111111-1111-1111-1111-111111111111"
ID = "22222222-2222-2222-2222-222222222222"


@pytest.fixture
def anyio_backend():
    return "asyncio"


class Operations:
    def __init__(self):
        self.calls = []

    def resources(self, action, body):
        self.calls.append((action, body))
        return {"task_ref": ID, "state": "pending"}


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("arguments", "kind", "action", "target"),
    [
        ({"surface": "files"}, "files", "browse", None),
        ({"surface": "files", "action": "manage", "resource_id": ID}, "files", "manage", ID),
        ({"surface": "reviews", "action": "manage"}, "reviews", "manage", None),
        ({"surface": "reviews", "resource_id": ID}, "reviews", "browse", ID),
        ({"surface": "secrets"}, "secrets", "manage", None),
        ({"surface": "secrets", "resource_id": ID}, "secrets", "manage", ID),
    ],
)
async def test_intents_bind_exact_kind_action_and_target(arguments, kind, action, target):
    operations = Operations()
    async with Client(create_context_server(operations)) as client:
        result = await client.call_tool(
            "durumari_open_ui", {"project_ref": REF, "request_key": "same-retry", **arguments}
        )
    assert not result.is_error
    body = {"project_ref": REF, "request_key": "same-retry", "kind": kind, "action": action}
    if target:
        body["resource_id"] = target
    assert operations.calls == [("begin", body)]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "arguments",
    [
        {"surface": "files", "data": "unused-sentinel"},
        {"surface": "files", "revision": 1},
        {"surface": "reviews", "action": "resolve"},
        {"surface": "secrets", "value": "unused-sentinel"},
        {"surface": "secrets", "current_password": "unused-sentinel"},
    ],
)
async def test_content_or_unbound_revisions_never_reach_operations(arguments):
    operations = Operations()
    async with Client(create_context_server(operations)) as client:
        result = await client.call_tool(
            "durumari_open_ui", {"project_ref": REF, "request_key": "k", **arguments}
        )
    assert result.is_error and "unused-sentinel" not in result.model_dump_json()
    assert not operations.calls


@pytest.mark.anyio
async def test_tools_declare_their_read_scopes_and_secret_tool_follows_vault_access():
    operations = Operations()
    async with Client(create_context_server(operations)) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        assert tools["durumari_open_ui"].meta["securitySchemes"] == [
            {"type": "oauth2", "scopes": ["context:read"]}
        ]
        assert not {"value", "password", "data", "body"} & set(
            tools["durumari_open_ui"].input_schema["properties"]
        )
    closed = Operations()
    server = create_context_server(closed, secret_tools=lambda: False)
    async with Client(server) as client:
        result = await client.call_tool(
            "durumari_open_ui", {"surface": "secrets", "project_ref": REF, "request_key": "k"}
        )
    assert result.is_error and not closed.calls
