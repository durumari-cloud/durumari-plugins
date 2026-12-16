"""Curated core tools carry complete parameter descriptions and expected hints."""

from durumari_mcp.cloud_protocol import create_context_server

CORE_TOOLS = {
    "durumari_space": (False, False),
    "durumari_my_work": (True, False),
    "durumari_policy_index": (True, False),
    "durumari_context_read": (True, False),
    "durumari_context_write": (False, True),
    "durumari_work_log_read": (True, False),
    "durumari_work_log_write": (False, True),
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
        if name in {"durumari_my_work", "durumari_policy_index"}:
            assert "action" not in properties, name
        if name in {
            "durumari_my_work",
            "durumari_policy_index",
            "durumari_work_log_read",
            "durumari_work_log_write",
        }:
            for param_name, schema in properties.items():
                desc = schema.get("description")
                assert isinstance(desc, str) and desc.strip(), (
                    f"{name}.{param_name} missing description"
                )
