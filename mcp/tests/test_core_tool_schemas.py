"""Curated core tools carry complete parameter descriptions and expected hints."""

from durumari_mcp.cloud_protocol import create_context_server

CORE_TOOLS = {
    "durumari_space": (False, False),
    "durumari_space_manage": (False, True),
    "durumari_my_work": (True, False),
    # Returns a page or browser task where a person acts; changes nothing itself.
    "durumari_open_ui": (True, False),
    # Opens or stages an import review; nothing is saved before the person confirms.
    "durumari_context_import": (False, False),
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
        if name == "durumari_policy_index":
            assert "action" not in properties, name
        if name == "durumari_my_work":
            # Without an action the call is the original open-work list.
            assert properties["action"]["default"] == "open_work"
            assert "action" not in tool.parameters.get("required", [])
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
