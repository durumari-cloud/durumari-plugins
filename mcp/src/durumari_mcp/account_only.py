"""Operations a folder connection lists for the shared schema but only an account answers (#1069).

A folder connection is bound to one space. These reach across spaces, start a browser task or
need the hosted service, and each used to be refused with a bare code, so an Agent could not
tell that the same call works through the account connection.
"""

from typing import Any

# tool -> (the argument that picks the operation, the operations).
ACCOUNT_ONLY: dict[str, tuple[str, frozenset[str]]] = {
    "durumari_cloud_manage": (
        "resource",
        frozenset(
            {
                "cloud",
                "space",
                "action_request",
                "notifications",
                "chat_channels",
                "membership",
                "settings",
                "member_manage",
                "access_requests",
                "agent_connections",
                "agent_runs",
            }
        ),
    ),
    "durumari_context_read": ("action", frozenset({"account_search"})),
    "durumari_file_write": ("action", frozenset({"upload_ticket"})),
    "durumari_open_ui": (
        "surface",
        frozenset(
            {
                "projects",
                "contexts",
                "files",
                "reviews",
                "secrets",
                "context_result",
                "invitations",
                "members",
                "cloud_settings",
                "space_settings",
                "document",
                "action_requests",
                "account",
            }
        ),
    ),
    "durumari_skill_manage": ("action", frozenset({"import_npm", "import_zip", "operation"})),
    "durumari_skill_read": ("action", frozenset({"installations", "recommendations"})),
    "durumari_space": (
        "action",
        frozenset(
            {
                "catalog",
                "conversation_start",
                "select",
                "disconnect",
                "interaction_status",
                "resource_status",
                "members",
            }
        ),
    ),
    "durumari_space_manage": (
        "action",
        frozenset(
            {
                "create_cloud",
                "create_space",
                "rename_cloud",
                "rename_space",
                "restore_cloud",
                "restore_space",
                "notification_mark_read",
                "notification_mark_all_read",
            }
        ),
    ),
}


def needs_account(tool: str, arguments: Any) -> bool:
    argument, operations = ACCOUNT_ONLY.get(tool, ("", frozenset()))
    value = arguments.get(argument) if isinstance(arguments, dict) else None
    return isinstance(value, str) and value in operations
