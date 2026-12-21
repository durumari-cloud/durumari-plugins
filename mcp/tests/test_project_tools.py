"""Conversation navigation is explicit and does not depend on host conversation IDs."""

import json

import pytest
from mcp import Client

from durumari_mcp.cloud_protocol import create_context_server

CONVERSATION = "11111111-1111-1111-1111-111111111111"
PROJECT = "22222222-2222-2222-2222-222222222222"
TASK = "33333333-3333-3333-3333-333333333333"
NAVIGATION = {
    "durumari_space",
}


@pytest.fixture
def anyio_backend():
    return "asyncio"


class LegacyOperations:
    def status(self):
        return {"state": "active", "project_id": "legacy"}


class NavigationOperations(LegacyOperations):
    def __init__(self):
        self.calls = []

    def projects(self, action, body):
        self.calls.append((action, body))
        return {"action": action, "state": "pending" if action == "status" else "ready"}


@pytest.mark.anyio
async def test_navigation_capability_is_hidden_for_legacy_including_stale_calls():
    async with Client(create_context_server(LegacyOperations())) as client:
        stale = await client.call_tool(
            "durumari_space", {"action": "conversation_start", "request_key": "start"}
        )
    assert stale.is_error


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("name", "arguments", "action", "body"),
    [
        (
            "durumari_space",
            {"action": "conversation_start", "request_key": "start"},
            "start",
            {"request_key": "start"},
        ),
        (
            "durumari_space",
            {"action": "catalog", "conversation_ref": CONVERSATION},
            "catalog",
            {"conversation_ref": CONVERSATION},
        ),
        (
            "durumari_space",
            {
                "action": "catalog",
                "conversation_ref": CONVERSATION,
                "cloud_id": PROJECT,
                "query": "",
                "after": "opaque-cursor",
            },
            "catalog",
            {
                "conversation_ref": CONVERSATION,
                "cloud_id": PROJECT,
                "query": "",
                "after": "opaque-cursor",
            },
        ),
        (
            "durumari_space",
            {
                "action": "select",
                "conversation_ref": CONVERSATION,
                "expected_revision": 0,
                "request_key": "select",
                "project_id": PROJECT,
            },
            "select",
            {
                "conversation_ref": CONVERSATION,
                "expected_revision": 0,
                "request_key": "select",
                "project_id": PROJECT,
            },
        ),
        (
            "durumari_space",
            {
                "action": "select",
                "conversation_ref": CONVERSATION,
                "expected_revision": 1,
                "request_key": "link",
                "project_url": "https://durumari.kr/projects/" + PROJECT,
            },
            "select",
            {
                "conversation_ref": CONVERSATION,
                "expected_revision": 1,
                "request_key": "link",
                "project_url": "https://durumari.kr/projects/" + PROJECT,
            },
        ),
        (
            "durumari_open_ui",
            {
                "surface": "projects",
                "conversation_ref": CONVERSATION,
                "expected_revision": 1,
                "request_key": "browser",
            },
            "browser",
            {"conversation_ref": CONVERSATION, "expected_revision": 1, "request_key": "browser"},
        ),
        (
            "durumari_space",
            {
                "action": "disconnect",
                "conversation_ref": CONVERSATION,
                "expected_revision": 1,
                "request_key": "detach",
            },
            "disconnect",
            {"conversation_ref": CONVERSATION, "expected_revision": 1, "request_key": "detach"},
        ),
        (
            "durumari_space",
            {"action": "interaction_status", "task_ref": TASK},
            "status",
            {"task_ref": TASK, "wait_seconds": 0},
        ),
        (
            "durumari_space",
            {"action": "interaction_status", "task_ref": TASK, "wait_seconds": 15},
            "status",
            {"task_ref": TASK, "wait_seconds": 15},
        ),
    ],
)
async def test_navigation_dispatches_exact_opaque_references(name, arguments, action, body):
    operations = NavigationOperations()
    async with Client(create_context_server(operations)) as client:
        result = await client.call_tool(name, arguments)
    assert not result.is_error
    assert json.loads(result.content[0].text)["action"] == action
    assert operations.calls == [(action, body)]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("durumari_space", {"action": "conversation_start", "request_key": "invalid request key"}),
        (
            "durumari_space",
            {"action": "conversation_start", "request_key": "start", "host_session_id": "private"},
        ),
        ("durumari_space", {"action": "catalog", "conversation_ref": "private-invalid-reference"}),
        (
            "durumari_space",
            {"action": "catalog", "conversation_ref": CONVERSATION, "query": "x" * 101},
        ),
        (
            "durumari_space",
            {"action": "catalog", "conversation_ref": CONVERSATION, "after": "x" * 257},
        ),
        (
            "durumari_space",
            {"action": "catalog", "conversation_ref": CONVERSATION, "cloud_id": "private"},
        ),
        (
            "durumari_space",
            {
                "action": "select",
                "conversation_ref": CONVERSATION,
                "expected_revision": 0,
                "request_key": "select",
            },
        ),
        (
            "durumari_space",
            {
                "action": "select",
                "conversation_ref": CONVERSATION,
                "expected_revision": 0,
                "request_key": "select",
                "project_id": PROJECT,
                "project_url": "https://durumari.kr/projects/" + PROJECT,
            },
        ),
        (
            "durumari_project_browser",
            {"conversation_ref": CONVERSATION, "expected_revision": True, "request_key": "browser"},
        ),
        (
            "durumari_space",
            {
                "action": "disconnect",
                "conversation_ref": CONVERSATION,
                "expected_revision": -1,
                "request_key": "detach",
            },
        ),
        ("durumari_space", {"action": "interaction_status", "task_ref": TASK, "wait_seconds": 16}),
        ("durumari_space", {"action": "interaction_status", "task_ref": TASK, "wait_seconds": "1"}),
        (
            "durumari_space",
            {"action": "interaction_status", "task_ref": TASK, "wait_seconds": True},
        ),
    ],
)
async def test_invalid_navigation_never_reaches_operations_or_echoes_private_input(name, arguments):
    operations = NavigationOperations()
    async with Client(create_context_server(operations)) as client:
        result = await client.call_tool(name, arguments)
    assert result.is_error
    assert "private" not in result.model_dump_json()
    assert not operations.calls


@pytest.mark.anyio
async def test_navigation_describes_explicit_conversation_and_bounded_browser_completion():
    async with Client(create_context_server(NavigationOperations())) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
    assert NAVIGATION <= tools.keys()
    assert "conversation" in tools["durumari_space"].description
    assert "projects" in tools["durumari_open_ui"].description
    assert tools["durumari_space"].title
    assert tools["durumari_space"].meta["securitySchemes"] == [
        {"type": "oauth2", "scopes": ["context:read"]}
    ]
    assert tools["durumari_space"].annotations.destructive_hint is False


@pytest.mark.anyio
async def test_browser_completion_preserves_the_returned_target_and_revision():
    class CompletedOperations(NavigationOperations):
        def projects(self, action, body):
            super().projects(action, body)
            return {
                "state": "completed",
                "result": {"project_ref": PROJECT, "revision": 2, "project_id": PROJECT},
            }

    operations = CompletedOperations()
    async with Client(create_context_server(operations)) as client:
        result = await client.call_tool(
            "durumari_space", {"action": "interaction_status", "task_ref": TASK}
        )
    assert not result.is_error
    assert json.loads(result.content[0].text) == {
        "state": "completed",
        "result": {"project_ref": PROJECT, "revision": 2, "project_id": PROJECT},
    }
    assert operations.calls == [("status", {"task_ref": TASK, "wait_seconds": 0})]


@pytest.mark.anyio
async def test_new_conversations_generate_unique_keys_and_explicit_retry_key_is_preserved():
    operations = NavigationOperations()
    async with Client(create_context_server(operations)) as client:
        first = await client.call_tool("durumari_space", {"action": "conversation_start"})
        second = await client.call_tool("durumari_space", {"action": "conversation_start"})
        retry = await client.call_tool(
            "durumari_space", {"action": "conversation_start", "request_key": "chat:retry-A"}
        )
    assert not first.is_error and not second.is_error and not retry.is_error
    keys = [json.loads(result.content[0].text)["request_key"] for result in [first, second, retry]]
    assert keys[0] != keys[1] and all(keys[:2])
    assert keys[2] == "chat:retry-A"
    assert operations.calls == [("start", {"request_key": key}) for key in keys]


class PlaceOperations(NavigationOperations):
    """An account client: places, the cloud plan read and access requests."""

    def __init__(self, plan_failure=False):
        super().__init__()
        self.plan_failure = plan_failure

    def status(self, known_policy_sha256=None):
        return {"state": "active", "project_id": PROJECT, "cloud_id": CONVERSATION}

    def places(self, action, body):
        self.calls.append((action, body))
        return {"action": action, **body}

    def cloud_admin(self, operation, body):
        self.calls.append((operation, body))
        if self.plan_failure:
            raise RuntimeError("billing offline")
        return {
            "workspace_id": body.get("cloud_id"),
            "plan": "team",
            "plan_source": "subscription",
            "personal": False,
            "limits": {"projects": 10},
            "usage": {"projects": 2},
            "member_over_limit_since": None,
            "subscription": {"status": "active", "next_billed_at": "2027-01-01"},
            "can_manage_billing": True,
            "billing_configured": True,
        }

    def access_requests(self, body):
        self.calls.append(("access_request", body))
        return {"status": "pending_human_decision", **body}


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("arguments", "call"),
    [
        (
            {"action": "rename_space", "project_id": PROJECT, "name": "B", "expected_name": "A"},
            ("rename_space", {"space_id": PROJECT, "name": "B", "expected_name": "A"}),
        ),
        (
            {"action": "rename_cloud", "cloud_id": PROJECT, "name": "B", "expected_name": "A"},
            ("rename_cloud", {"cloud_id": PROJECT, "name": "B", "expected_name": "A"}),
        ),
        (
            {"action": "restore_cloud", "cloud_id": PROJECT},
            ("restore_cloud", {"cloud_id": PROJECT}),
        ),
        (
            {"action": "restore_space", "project_id": PROJECT},
            ("restore_space", {"space_id": PROJECT}),
        ),
        (
            {"action": "access_request", "level": "edit", "project_id": PROJECT, "note": "n"},
            ("access_request", {"level": "edit", "project_id": PROJECT, "note": "n"}),
        ),
    ],
)
async def test_place_actions_forward_only_their_fields(arguments, call):
    operations = PlaceOperations()
    async with Client(create_context_server(operations)) as client:
        result = await client.call_tool("durumari_space_manage", arguments)
    assert not result.is_error
    assert operations.calls == [call]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "arguments",
    [
        {"action": "rename_space", "project_id": PROJECT, "name": "B"},
        {"action": "rename_cloud", "project_id": PROJECT, "name": "B", "expected_name": "A"},
        {"action": "restore_space", "cloud_id": PROJECT},
        {"action": "access_request", "project_id": PROJECT},
    ],
)
async def test_place_actions_missing_fields_never_reach_the_server(arguments):
    operations = PlaceOperations()
    async with Client(create_context_server(operations)) as client:
        result = await client.call_tool("durumari_space_manage", arguments)
    assert result.is_error and not operations.calls


@pytest.mark.anyio
async def test_status_adds_the_cloud_plan_without_payment_fields():
    operations = PlaceOperations()
    async with Client(create_context_server(operations)) as client:
        result = await client.call_tool("durumari_space", {"action": "status"})
    value = json.loads(result.content[0].text)
    assert value["plan"] == {
        "plan": "team",
        "plan_source": "subscription",
        "personal": False,
        "limits": {"projects": 10},
        "usage": {"projects": 2},
        "member_over_limit_since": None,
    }
    assert ("durumari_billing", {"action": "cloud_plan", "cloud_id": CONVERSATION}) in (
        operations.calls
    )


@pytest.mark.anyio
async def test_status_survives_an_unreadable_plan():
    operations = PlaceOperations(plan_failure=True)
    async with Client(create_context_server(operations)) as client:
        result = await client.call_tool("durumari_space", {"action": "status"})
    assert not result.is_error
    value = json.loads(result.content[0].text)
    assert value["plan"] == "unavailable" and value["project_id"] == PROJECT


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("arguments", "call"),
    [
        ({"action": "members", "cloud_id": PROJECT}, ("members", {"cloud_id": PROJECT})),
        ({"action": "members", "project_id": PROJECT}, ("members", {"space_id": PROJECT})),
        ({"action": "members"}, None),
        ({"action": "members", "cloud_id": PROJECT, "project_id": PROJECT}, None),
    ],
)
async def test_members_reads_one_cloud_or_space(arguments, call):
    operations = PlaceOperations()
    async with Client(create_context_server(operations)) as client:
        result = await client.call_tool("durumari_space", arguments)
    assert result.is_error is (call is None)
    assert operations.calls == ([call] if call else [])


@pytest.mark.anyio
async def test_writes_live_on_a_separate_destructive_tool():
    async with Client(create_context_server(PlaceOperations())) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        moved = await client.call_tool(
            "durumari_space", {"action": "create_cloud", "request_key": "k", "name": "N"}
        )
    assert moved.is_error
    space, manage = tools["durumari_space"], tools["durumari_space_manage"]
    assert space.annotations.destructive_hint is False
    assert set(space.input_schema["properties"]["action"]["enum"]) == {
        "status",
        "catalog",
        "select",
        "disconnect",
        "conversation_start",
        "interaction_status",
        "resource_status",
        "members",
    }
    assert manage.annotations.read_only_hint is False
    assert manage.annotations.destructive_hint is True
    assert manage.meta["securitySchemes"] == [
        {"type": "oauth2", "scopes": ["context:read", "context:write"]}
    ]
    assert set(manage.input_schema["properties"]) == {
        "action",
        "request_key",
        "cloud_id",
        "project_id",
        "conversation_ref",
        "expected_revision",
        "name",
        "expected_name",
        "level",
        "note",
        "default_language",
        "default_space_name",
        "notification_id",
        "before",
    }
    assert set(manage.input_schema["required"]) == {"action"}


@pytest.mark.anyio
async def test_clients_without_places_or_access_requests_list_no_manage_tool():
    async with Client(create_context_server(NavigationOperations())) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
    assert "durumari_space_manage" not in names


@pytest.mark.anyio
async def test_notification_marks_use_the_inbox_operations():
    operations = PlaceOperations()
    async with Client(create_context_server(operations)) as client:
        one = await client.call_tool(
            "durumari_space_manage",
            {"action": "notification_mark_read", "notification_id": PROJECT, "request_key": "r"},
        )
        every = await client.call_tool(
            "durumari_space_manage",
            {"action": "notification_mark_all_read", "before": "2026-12-18T00:00:00+00:00"},
        )
        missing = await client.call_tool(
            "durumari_space_manage", {"action": "notification_mark_read", "request_key": "r"}
        )
    assert not one.is_error and not every.is_error and missing.is_error
    assert operations.calls[:2] == [
        (
            "durumari_notifications",
            {"action": "read", "notification_id": PROJECT, "request_key": "r", "read": True},
        ),
        ("durumari_notifications", {"action": "read_all", "before": "2026-12-18T00:00:00+00:00"}),
    ]
