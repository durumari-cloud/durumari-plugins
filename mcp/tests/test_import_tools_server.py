"""Integration wiring: the shared MCP server registers durumari_context_import, whose
action=notion_prepare replaced durumari_notion_import_prepare."""

import pytest
from mcp import Client

from durumari_mcp.cloud_protocol import create_context_server

REF = "11111111-1111-1111-1111-111111111111"


@pytest.fixture
def anyio_backend():
    return "asyncio"


class Operations:
    def __init__(self):
        self.calls = []

    def resources(self, action, body):
        self.calls.append((action, body))
        return {"task_ref": REF, "state": "pending"}


@pytest.mark.anyio
async def test_server_lists_import_with_write_scopes_and_binds_import_manage():
    operations = Operations()
    async with Client(create_context_server(operations)) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        tool = tools["durumari_context_import"]
        assert tool.meta["securitySchemes"] == [
            {"type": "oauth2", "scopes": ["context:read", "context:write"]}
        ]
        assert set(tool.input_schema["properties"]) == {
            # A bound connection's list leaves out project_ref and target_project_id, as
            # for every tool with an optional space; the calls below still pass it.
            "request_key",
            "action",
            "approved_by_person",
            "pages",
            "databases",
            "filename",
            "size",
            "upload_id",
            "source_id",
            "after",
            "offset",
            "plan",
        }
        assert tool.input_schema["properties"]["action"]["enum"] == [
            "browser",
            "notion_prepare",
            "upload_start",
            "upload_status",
            "upload_outline",
            "upload_page",
            "upload_plan",
            "upload_documents",
            "upload_report",
            "upload_cancel",
        ]
        # Which space and key an action needs is checked per action.
        assert "required" not in tool.input_schema
        assert tool.annotations.read_only_hint is False
        assert tool.annotations.destructive_hint is False
        assert tool.annotations.open_world_hint is False
        assert "durumari_notion_import_prepare" not in tools
        result = await client.call_tool(
            "durumari_context_import",
            {"project_ref": REF, "request_key": "k", "body": "unused-sentinel"},
        )
        assert result.is_error and not operations.calls
        result = await client.call_tool(
            "durumari_context_import", {"project_ref": REF, "request_key": "k"}
        )
    assert not result.is_error
    assert operations.calls == [
        (
            "begin",
            {
                "project_ref": REF,
                "request_key": "k",
                "kind": "import",
                "action": "manage",
            },
        )
    ]


@pytest.mark.anyio
async def test_local_tools_register_only_on_local_servers_and_refuse_without_approval(tmp_path):
    """The device-reading tools exist on a real local server, never on the shared one (#352)."""
    async with Client(create_context_server(Operations())) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
    assert not names & {"durumari_local_import_sources", "durumari_local_import_prepare"}
    operations = Operations()
    async with Client(create_context_server(operations, local_sources=True)) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        prepare = tools["durumari_local_import_prepare"]
        assert {"project_ref", "request_key", "approved_by_person"} <= set(
            prepare.input_schema["required"]
        )
        assert tools["durumari_local_import_sources"].annotations.read_only_hint
        refused = await client.call_tool(
            "durumari_local_import_prepare",
            {"project_ref": REF, "request_key": "k", "approved_by_person": False},
        )
        listed = await client.call_tool(
            "durumari_local_import_sources", {"folder_paths": [str(tmp_path)]}
        )
    assert refused.is_error and not operations.calls
    assert not listed.is_error and '"places"' in listed.content[0].text


PAGE = {"id": "1f2e3d4c5b6a49788796a5b4c3d2e1f0", "title": "합성 페이지", "body": "본문"}


NOTION = {"action": "notion_prepare", "approved_by_person": True}


async def notion_tool(**server):
    operations = Operations()
    async with Client(create_context_server(operations, **server)) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        tool = tools["durumari_context_import"]
        assert "durumari_notion_import_prepare" not in tools
        unapproved = await client.call_tool(
            "durumari_context_import",
            {
                "project_ref": REF,
                "request_key": "k",
                "action": "notion_prepare",
                "approved_by_person": False,
                "pages": [PAGE],
            },
        )
        no_pages = await client.call_tool(
            "durumari_context_import", {"project_ref": REF, "request_key": "k", **NOTION}
        )
        bad_kind = await client.call_tool(
            "durumari_context_import",
            {
                "project_ref": REF,
                "request_key": "k",
                **NOTION,
                "pages": [{**PAGE, "properties": {"x": {"kind": "formula", "value": "1"}}}],
            },
        )
    assert unapproved.is_error and no_pages.is_error and bad_kind.is_error
    assert not operations.calls
    return tool


@pytest.mark.anyio
async def test_notion_handover_is_the_same_tool_on_local_and_remote_servers():
    """One name, input, description and scopes on a device (#392) and a connector (#404)."""
    local = await notion_tool(local_sources=True)
    remote = await notion_tool()
    assert remote.input_schema == local.input_schema
    assert remote.description == local.description and remote.title == local.title
    assert remote.annotations == local.annotations
    assert remote.meta["securitySchemes"] == local.meta["securitySchemes"] == [
        {"type": "oauth2", "scopes": ["context:read", "context:write"]}
    ]


@pytest.mark.anyio
async def test_remote_notion_handover_asks_the_server_to_seal():
    """A connector has no device: the pages go to the server, which seals them (#404)."""
    operations = Operations()
    async with Client(create_context_server(operations)) as client:
        await client.call_tool(
            "durumari_context_import",
            {"project_ref": REF, "request_key": "k", **NOTION, "pages": [PAGE]},
        )
    assert operations.calls == [
        (
            "notion_prepare",
            {
                "project_ref": REF,
                "request_key": "k",
                "approved_by_person": True,
                "pages": [{**PAGE, "parent": None, "database": None, "properties": {}}],
                "databases": [],
            },
        )
    ]
