"""Curated core tools carry complete parameter descriptions and expected hints."""

from durumari_mcp.cloud_protocol import create_context_server

CORE_TOOLS = {
    "durumari_project_status": (True, False),
    "durumari_project_catalog": (True, False),
    "durumari_my_work": (True, False),
    "durumari_policy_index": (True, False),
    "durumari_context_search": (True, False),
    "durumari_context_list": (True, False),
    "durumari_context_read": (True, False),
    "durumari_context_save": (False, False),
    "durumari_context_revise": (False, True),
    "durumari_work_log_list": (True, False),
    "durumari_work_log_read": (True, False),
    "durumari_work_log_create": (False, False),
    "durumari_work_log_update": (False, True),
}


class _CoreOperations:
    gateway = None

    def __getattr__(self, _name: str):
        return lambda *_args, **_kwargs: {}


def test_core_tools_have_param_descriptions_and_expected_hints():
    server = create_context_server(_CoreOperations(), secret_tools=lambda: False)
    tools = server._tool_manager._tools

    for name, (read_only, destructive) in CORE_TOOLS.items():
        tool = tools.get(name)
        assert tool is not None, f"missing core tool: {name}"
        assert tool.title and tool.description, name
        assert tool.annotations is not None, name
        assert tool.annotations.read_only_hint is read_only, name
        assert tool.annotations.destructive_hint is destructive, name

        properties = tool.parameters.get("properties", {})
        assert "action" not in properties, name
        for param_name, schema in properties.items():
            desc = schema.get("description")
            assert isinstance(desc, str) and desc.strip(), (
                f"{name}.{param_name} missing description"
            )
