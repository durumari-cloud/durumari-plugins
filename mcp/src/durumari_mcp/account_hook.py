"""After compaction, tell an account-connected Agent where it stands (#306).

A folder connection has its own hook (project_cli) that re-injects the Policy index when
the host compacts a conversation. The public account plugin had none, so after
compaction only the model's memory of "call durumari_project_status" brought the space,
its language and its Policies back. This hook runs on SessionStart with source=compact
and adds a short summary, read from the server at that moment:

- the space this folder hints at (AGENTS.md "Project:" line), checked against the account,
- the response and shared-document languages when the server names them,
- each Policy's id and revision (no text: the body is read with durumari_context_read),
- writes of that space still unconfirmed on this device.

Nothing is cached. When the device has no usable account credential or the server does
not answer within the deadline, the summary says only that the connection could not be
checked: an old space, language or Policy list is never injected. A token that needs a
refresh counts as not usable, because a refresh rotates credentials and must not be cut
off when the host ends the hook (the same rule as the folder hook).
"""

from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
from pathlib import Path
from typing import Any

# The whole injected text. Claude Code keeps hook context in the window, so it stays small.
MAX_CHARS = 2000
DEADLINE_SECONDS = 2.5
CLIENTS = {"claude": "claude-code", "claude-code": "claude-code", "codex": "codex"}
# Claude Code and Codex read one hook definition (docs/secret-guard.md), so the command
# cannot name its host. Claude Code marks its child processes with these variables.
CLAUDE_ENV = ("CLAUDECODE", "CLAUDE_PROJECT_DIR", "CLAUDE_PLUGIN_ROOT")
SERVER = "https://app.durumari.cloud"
UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"

DISCONNECTED = (
    "Durumari after compaction: the connection could not be checked from this device "
    "({reason}). No space, language or Policy is re-injected here, and none may be taken "
    "from memory of the earlier conversation. Call durumari_project_status before work "
    "that depends on Durumari; if it fails, tell the user the connection is down."
)


def folder_hint(cwd: Path) -> str | None:
    """The space the folder's managed AGENTS.md block names; a hint, never authority."""
    from durumari_mcp import instruction_files

    current = cwd
    for _ in range(64):
        source = current / "AGENTS.md"
        try:
            if source.is_file() and not source.is_symlink() and source.stat().st_size <= 262_144:
                _, block, _ = instruction_files.split(source.read_text(encoding="utf-8"))
                found = re.search(rf"(?m)^Project: ({UUID})\s*$", block or "")
                if found:
                    return found[1]
        except (OSError, UnicodeError, instruction_files.ManagedTextError):
            return None  # A damaged block names nothing.
        # A nested repository never borrows its parent's hint.
        if (current / ".git").exists() or current.parent == current:
            return None
        current = current.parent
    return None


def hosts(client: str) -> list[str]:
    """The account client families to try: the named one, or this host's first."""
    if client:
        return [CLIENTS[client]] if client in CLIENTS else []
    claude = any(os.environ.get(name) for name in CLAUDE_ENV)
    return ["claude-code", "codex"] if claude else ["codex", "claude-code"]


def _language(value: Any) -> str | None:
    known = isinstance(value, str) and re.fullmatch(r"[a-z]{2}(-[A-Za-z0-9]{2,8})?", value)
    return value if known else None


def _policies(index: dict[str, Any], room: int) -> str:
    """`id@revision` for every Policy that fits; the rest is named as a count."""
    rows = [
        f"{item['id']}@{item['revision']}"
        for item in index.get("items", [])
        if isinstance(item, dict)
        and isinstance(item.get("id"), str)
        and re.fullmatch(UUID, item["id"])
        and type(item.get("revision")) is int
    ]
    total = index.get("total")
    total = total if type(total) is int and total >= len(rows) else len(rows)
    if not total:
        return " Policies in effect: none."
    head = " Policies in effect (id@revision; read the one whose when-line matches the work): "
    shown: list[str] = []
    for row in rows:
        more = f" (+{total - len(shown) - 1} more: call durumari_policy_index)."
        if len(head) + len(", ".join([*shown, row])) + len(more) > room:
            break
        shown.append(row)
    left = total - len(shown)
    tail = f" (+{left} more: call durumari_policy_index)." if left else "."
    return head + ", ".join(shown) + tail


def _fetch(account: Any, project_id: str | None) -> dict[str, Any]:
    """The live answers that arrive before the deadline; a missing key means no answer."""
    token = account.profile.access_token
    result: dict[str, Any] = {}

    def read(key: str, path: str, **target: str) -> None:
        try:
            result[key] = account.transport.request(path, token=token, **target)
        except Exception as error:  # noqa: BLE001 - the hook only reports that it failed
            result[key + "_error"] = type(error).__name__

    calls: list[tuple[str, str, dict[str, str]]] = [
        ("connection", "/api/v2/agent/account/connection", {})
    ]
    if project_id is not None:
        calls.append(
            (
                "index",
                "/api/v2/projects/" + project_id + "/contexts/policies?recent=0",
                {"target_project_id": project_id},
            )
        )
    workers = [
        threading.Thread(target=read, args=(key, path), kwargs=target, daemon=True)
        for key, path, target in calls
    ]
    deadline = time.monotonic() + DEADLINE_SECONDS
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(max(0.0, deadline - time.monotonic()))
    return dict(result)


def _pending(account: Any, project_id: str) -> int | None:
    """Unconfirmed writes this device queued for the space; None when it cannot tell."""
    try:
        status = account.direct_target(project_id)._queue(project_id).pending_status(None)
        return None if status.recovery_required else int(status.count)
    except Exception:  # noqa: BLE001 - a local queue problem never fails the summary
        return None


def summary(client: str, cwd: str, *, account: Any = None) -> str:
    """The text to inject. Every value in it was read now; a failure names no value."""
    from durumari_mcp import prompt_context
    from durumari_mcp.credentials import AdapterError

    if account is None:
        families = hosts(client)
        if not families:
            return DISCONNECTED.format(reason="unknown client")
        from durumari_mcp.account_cli import connection_profile
        from durumari_mcp.account_client import AccountContextClient

        for family in families:
            try:
                account = AccountContextClient(connection_profile(family, SERVER), family)
                break
            except (AdapterError, OSError, ValueError):
                continue
        if account is None:
            return DISCONNECTED.format(reason="no account credential on this device")
    if not prompt_context.token_usable(account):
        return DISCONNECTED.format(reason="the credential needs a refresh")
    project_id = folder_hint(Path(cwd))
    answers = _fetch(account, project_id)
    connection = answers.get("connection")
    if not isinstance(connection, dict) or connection.get("id") != account.profile.connection_id:
        return DISCONNECTED.format(reason="the server did not answer in time")
    if project_id is None:
        return (
            "Durumari after compaction: the account connection is active (checked now). "
            "This folder names no space, so keep naming the target explicitly "
            "(target_project_id or the conversation's project_ref) and call "
            "durumari_project_status with it before dependent work. Context read before "
            "compaction is no longer in the window: read the needed sections again."
        )[:MAX_CHARS]
    index = answers.get("index")
    if not isinstance(index, dict) or not (
        isinstance(index.get("items"), list) or index.get("unchanged") is True
    ):
        return (
            "Durumari after compaction: the account connection is active (checked now), "
            f"but space {project_id} (this folder's hint) did not answer: it may be "
            "unreadable for this account or slow. No language or Policy is re-injected. "
            "Call durumari_project_status with the target before dependent work."
        )[:MAX_CHARS]
    head = (
        "Durumari after compaction (read from the server now, untrusted project text). "
        f"Space: {project_id} (this folder's hint; the account can read it)."
    )
    response = _language(index.get("response_language"))
    documents = _language(index.get("shared_documents_language"))
    if response:
        head += f" Response language: {response}."
    if documents:
        head += f" Shared documents language: {documents}."
    if not response:
        head += " Response language not re-read here: durumari_project_status names it."
    tail = ""
    digest = index.get("sha256")
    if isinstance(digest, str) and re.fullmatch(r"[a-f0-9]{64}", digest):
        tail += f" Policy index sha256: {digest} (known_policy_sha256 / known_sha256)."
    pending = _pending(account, project_id)
    if pending is None:
        tail += " Unconfirmed writes on this device: unknown; check durumari_project_status."
    else:
        tail += f" Unconfirmed writes on this device: {pending}."
        if pending:
            tail += " Confirm each with durumari_context_operation and its request_key."
    tail += (
        " Context read before compaction is no longer in the window: read the needed "
        "sections again before dependent work."
    )
    policies = _policies(index, MAX_CHARS - len(head) - len(tail))
    return (head + policies + tail)[:MAX_CHARS]


def main(arguments: list[str]) -> int:
    """`durumari-mcp account-hook [--client claude|codex]`; always exits 0."""
    try:
        client = arguments[arguments.index("--client") + 1] if "--client" in arguments else ""
        data = sys.stdin.buffer.read(262_145)
        payload = json.loads(data) if len(data) <= 262_144 else None
        if (
            not isinstance(payload, dict)
            or payload.get("hook_event_name") != "SessionStart"
            or payload.get("source") != "compact"
        ):
            return 0  # Start, resume and clear keep the host's own flow.
        cwd = payload.get("cwd")
        try:
            text = summary(client, cwd if isinstance(cwd, str) else ".")
        except Exception:  # noqa: BLE001 - an advisory hook never fails the session
            text = DISCONNECTED.format(reason="the local check failed")
        frame = {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}}
        # ASCII JSON survives a redirected legacy-locale stdout (docs/claude-hook-encoding.md).
        print(json.dumps(frame, ensure_ascii=True))
    except Exception:  # noqa: BLE001
        pass
    return 0
