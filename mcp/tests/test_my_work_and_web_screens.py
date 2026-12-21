"""durumari_my_work's new actions and durumari_open_ui's web screens, as the tools send them.

The default call of durumari_my_work keeps the original body; the new actions pass only the
arguments given. durumari_open_ui's web screens ask the client for an address and nothing
else; a client without web screens refuses them.
"""

import json

import pytest
from mcp import Client

from durumari_mcp.cloud_protocol import create_context_server

REF = "11111111-1111-1111-1111-111111111111"
CLOUD = "22222222-2222-2222-2222-222222222222"


@pytest.fixture
def anyio_backend():
    return "asyncio"


class Operations:
    def __init__(self):
        self.calls = []

    def my_work(self, body):
        self.calls.append(("my_work", body))
        return {"ok": True}

    def resources(self, action, body):
        self.calls.append(("resources", action, body))
        return {"task_ref": REF, "state": "pending"}

    def web_screen(self, surface, body):
        self.calls.append(("web_screen", surface, body))
        return {"surface": surface, "web_url": "https://example.invalid/x"}


async def call(operations, name, arguments):
    async with Client(create_context_server(operations)) as client:
        return await client.call_tool(name, arguments)


@pytest.mark.anyio
async def test_my_work_default_body_is_unchanged():
    operations = Operations()
    result = await call(operations, "durumari_my_work", {})
    assert not result.is_error
    assert operations.calls == [("my_work", {"updated_days": 30, "limit_per_space": 5})]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("arguments", "body"),
    [
        (
            {"action": "notifications", "filter": "unread", "limit": 10},
            {"action": "notifications", "filter": "unread", "limit": 10},
        ),
        ({"action": "approvals"}, {"action": "approvals"}),
        (
            {"action": "changes", "target_project_id": REF, "after": "3"},
            {"action": "changes", "target_project_id": REF, "after": "3"},
        ),
        ({"action": "changes", "cloud_id": CLOUD}, {"action": "changes", "cloud_id": CLOUD}),
        ({"action": "overview", "project_ref": REF}, {"action": "overview", "project_ref": REF}),
        (
            {"action": "favorites", "target_project_id": REF, "q": "spec"},
            {"action": "favorites", "target_project_id": REF, "q": "spec"},
        ),
    ],
)
async def test_my_work_actions_send_only_their_arguments(arguments, body):
    operations = Operations()
    result = await call(operations, "durumari_my_work", arguments)
    assert not result.is_error, result.content[0].text
    assert operations.calls == [("my_work", body)]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "arguments",
    [
        {"filter": "unread"},  # open_work takes no inbox argument
        {"action": "notifications", "scope": "team"},
        {"action": "notifications", "after_project": REF},
        {"action": "overview", "project_ref": REF, "target_project_id": REF},
        # Marking read is not a my_work action: the tool stays read-only.
        {"action": "mark_read", "notification_id": REF, "request_key": "k-1"},
        {"action": "mark_all_read", "before": "2026-12-18T00:00:00+00:00"},
    ],
)
async def test_my_work_refuses_arguments_of_another_action(arguments):
    operations = Operations()
    result = await call(operations, "durumari_my_work", arguments)
    assert result.is_error and not operations.calls


@pytest.mark.anyio
async def test_my_work_is_read_only_with_the_read_unit():
    async with Client(create_context_server(Operations())) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
    tool = tools["durumari_my_work"]
    assert tool.annotations.read_only_hint is True
    assert tool.annotations.destructive_hint is False
    assert tool.annotations.open_world_hint is False
    assert tool.meta["securitySchemes"] == [{"type": "oauth2", "scopes": ["context:read"]}]
    assert set(tool.input_schema["properties"]["action"]["enum"]) == {
        "open_work", "notifications", "approvals", "changes", "overview", "favorites",
    }  # fmt: skip
    assert not {"notification_id", "request_key", "before", "read"} & set(
        tool.input_schema["properties"]
    )


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("arguments", "body"),
    [
        ({"surface": "invitations"}, {}),
        ({"surface": "members", "cloud_id": CLOUD}, {"cloud_id": CLOUD}),
        ({"surface": "cloud_settings", "cloud_id": CLOUD}, {"cloud_id": CLOUD}),
        ({"surface": "space_settings", "space_id": REF}, {"space_id": REF}),
        (
            {"surface": "document", "space_id": REF, "resource_id": CLOUD},
            {"space_id": REF, "context_id": CLOUD},
        ),
        ({"surface": "action_requests"}, {}),
        ({"surface": "account"}, {}),
    ],
)
async def test_open_ui_web_screens_only_ask_for_an_address(arguments, body):
    operations = Operations()
    result = await call(operations, "durumari_open_ui", arguments)
    assert not result.is_error, result.content[0].text
    assert operations.calls == [("web_screen", arguments["surface"], body)]
    assert json.loads(result.content[0].text)["web_url"].startswith("https://")


@pytest.mark.anyio
async def test_open_ui_is_read_only_and_web_screens_need_a_client_that_has_them():
    class Without(Operations):
        web_screen = None

    operations = Without()
    async with Client(create_context_server(operations)) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        refused = await client.call_tool("durumari_open_ui", {"surface": "members"})
        mixed = await client.call_tool(
            "durumari_open_ui",
            {"surface": "contexts", "project_ref": REF, "request_key": "k", "cloud_id": CLOUD},
        )
    assert refused.is_error and mixed.is_error and not operations.calls
    hints = tools["durumari_open_ui"].annotations
    assert hints.read_only_hint is True and hints.destructive_hint is False
