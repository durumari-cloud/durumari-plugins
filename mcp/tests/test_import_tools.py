"""The import tool opens a bound browser task, or hands Notion pages to one (one tool)."""

import json

import pytest
from pydantic import TypeAdapter, ValidationError

from durumari_mcp.credentials import AdapterError
from durumari_mcp.import_tools import Reference, register_import_tools

REF = "11111111-1111-1111-1111-111111111111"
PAGE = {"id": "1f2e3d4c5b6a49788796a5b4c3d2e1f0", "title": "합성 페이지", "body": "본문"}


def registered(result=None, failure=None):
    calls, tools = [], {}

    def resources(action, body):
        calls.append((action, body))
        if failure:
            raise failure
        return result or {"task_ref": REF, "state": "pending", "browser_url": "https://x"}

    def register(fn, **options):
        tools[fn.__name__] = (fn, options)

    register_import_tools(resources, register)
    return calls, tools


def test_tool_binds_import_manage_to_the_conversation_project():
    calls, tools = registered()
    fn, options = tools["durumari_context_import"]
    assert options == {
        "title": "Import selected source material for a person's review",
        "read": False,
        "idempotent": False,
        "required_scopes": ["context:read", "context:write"],
    }
    result = fn(REF, "same-retry")
    assert not result.is_error
    assert calls == [("begin", {
        "project_ref": REF, "request_key": "same-retry", "kind": "import", "action": "manage",
    })]


def test_upload_actions_go_to_the_named_space_with_only_their_own_fields():
    calls = []

    class Target:
        def __init__(self, *where):
            self.where = where

        def import_uploads(self, action, body):
            calls.append((self.where, action, body))
            return {"upload_id": REF, "status": "uploading"}

    tools = {}
    register_import_tools(
        lambda *_: pytest.fail("a browser task was opened"),
        lambda fn, **_: tools.setdefault(fn.__name__, fn),
        targeted=Target,
    )
    fn = tools["durumari_context_import"]
    fn(None, "k", "upload_start", filename="a.zip", size=3, target_project_id=REF)
    fn(REF, None, "upload_plan", upload_id=REF, plan={"groups": []})
    assert calls == [
        ((None, REF), "start", {"request_key": "k", "filename": "a.zip", "size": 3}),
        ((REF, None), "plan", {"upload_id": REF, "plan": {"groups": []}}),
    ]
    from mcp.server.mcpserver.exceptions import ToolError

    with pytest.raises(ToolError):
        fn(REF, "k", "browser", upload_id=REF)
    with pytest.raises(ToolError):
        fn(None, "k")


def test_browser_action_takes_no_source_body_and_notion_takes_only_pages():
    _, tools = registered()
    fn, _ = tools["durumari_context_import"]
    assert set(fn.__annotations__) - {"return"} == {
        "project_ref", "request_key", "action", "approved_by_person", "pages", "databases",
        "filename", "size", "upload_id", "source_id", "after", "offset", "plan",
        "target_project_id",
    }
    from mcp.server.mcpserver.exceptions import ToolError

    with pytest.raises(ToolError):
        fn(REF, "k", "browser", True)
    with pytest.raises(ToolError):
        fn(REF, "k", "notion_prepare")


@pytest.mark.parametrize(
    "value", ["", "not-a-uuid", "AAAAAAAA-1111-1111-1111-111111111111", REF + "0"]
)
def test_project_reference_is_an_exact_lowercase_uuid(value):
    with pytest.raises(ValidationError):
        TypeAdapter(Reference).validate_python(value)


def test_server_refusal_is_a_value_free_tool_error():
    calls, tools = registered(failure=AdapterError("resource_scope_denied"))
    result = tools["durumari_context_import"][0](REF, "k")
    assert result.is_error
    assert json.loads(result.content[0].text) == {"error": {"code": "resource_scope_denied"}}
    assert len(calls) == 1
