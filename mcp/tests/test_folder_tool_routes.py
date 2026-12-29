"""Every operation a folder connection lists reaches the server (#1054).

The gateway sends only the routes on its own list, so an operation can be listed, have a
client method and a server route, and still be refused on every call. Table rows, the
channel inbox, transcript edits and access requests were: their own tests use a fake client
and never meet that list. The client, the gateway and the transport are real here; only the
HTTP answers are synthetic.
"""

import argparse
import io
import json
import subprocess
from urllib.parse import urlsplit

import pytest
from mcp import Client
from test_account_native import PROJECT_A, REF_A
from test_account_native import client as account_client
from test_account_native import store as account_store_fixture
from test_context_v2_adapter import context_profile
from test_continuity import project_store as project_store_fixture

from durumari_mcp import account_only, project_gateway, secret_accounts
from durumari_mcp.cloud_protocol import create_context_server
from durumari_mcp.context_client import ContextClient
from durumari_mcp.credentials import AdapterError
from durumari_mcp.project_credentials import save_project_profile
from durumari_mcp.project_gateway import ProjectGateway, ProjectTransport

store, project_store = account_store_fixture, project_store_fixture
U, H, KEY = "00000000-0000-4000-8000-000000000001", "a" * 64, {"request_key": "k1"}
SKILL = "---\nname: notes\ndescription: Synthetic Skill.\n---\nRead the notes.\n"
SAID = {"user_instruction": {"source": "explicit_user_instruction", "message_ref": "m1"}}
INBOX = {"item_id": U, "base_revision": 1, "person_requested": True}
TRANSCRIPT = {**KEY, "session_id": "s1", "expected_revision": 1, "person_requested": True}
SEGMENT = {**TRANSCRIPT, "segment_id": "w0-n0"}
REQUEST = {**KEY, "request_id": U, "base_revision": 1}
DECISION = {**REQUEST, **SAID, "item_id": U, "expected_round": 1}
DOCUMENT = {"context_id": U}
REVISED = {**KEY, **DOCUMENT, "base_revision": 1}
SKILL_ROW = {**KEY, "skill_id": U, "base_revision": 1, "version": "1.0.0"}
LINK = {**SKILL_ROW, "secret_id": U, "slot": "s"}
RECORD = {"title": "t", "status": "in_progress", "summary": "s"}
PROPOSAL = {
    **REVISED,
    "sections": [{"id": "s1", "before_sha256": H, "text": "t"}],
    "evidence": [{"context_id": U, "revision": 1}],
    "reason": "r",
    "approver_id": U,
}

# The argument that picks the operation, for the tools where it is not `action` alone.
PICKED_BY = {
    "durumari_cloud_manage": ["resource"],
    "durumari_context_explore": ["view"],
    "durumari_context_read": ["action", "view"],
    "durumari_open_ui": ["surface"],
    "durumari_secret_request": ["kind"],
}
# One call per listed operation; "" is the only operation of its tool. A new operation needs
# a row here or in ACCOUNT_ONLY, so none is listed without being tried.
CALLS = {
    "durumari_chat_inbox_manage": {
        "organize": {**INBOX, "title": "t", "body": "b"},
        "discard": INBOX,
    },
    "durumari_chat_inbox_read": {"list": {}, "read": {"item_id": U}},
    "durumari_cloud_manage": {"access_request_create": {"action": "create", "level": "edit"}},
    "durumari_context_explore": dict.fromkeys(
        ["explore", "synthesis", "impact", "decision", "resume", "report", "meeting"],
        {"context_ids": [U]},
    ),
    "durumari_context_read": {
        **dict.fromkeys(["read", "related", "history"], DOCUMENT),
        **dict.fromkeys(["document", "outline", "provenance", "lifecycle"], DOCUMENT),
        **dict.fromkeys(["attachments", "activity"], DOCUMENT),
        "list": {},
        "search": {"query": "notes"},
        "operation": KEY,
    },
    # The client keeps an unconfirmed write under its key, so each write has its own.
    "durumari_context_write": {
        "save": {**KEY, "title": "t", "body": "b"},
        "revise": {**REVISED, "request_key": "k2", "changes": {"title": "x"}},
        "delete": {**REVISED, "request_key": "k3"},
        "restore": {**REVISED, "request_key": "k4", "restore_revision": 1},
    },
    "durumari_document_type": {"list": {}, "rows": {"type_id": "contacts"}},
    "durumari_file_read": {
        **dict.fromkeys(["files", "uploads"], {}),
        "upload": {"upload_id": U},
        "attachments": DOCUMENT,
        "attachment": {**DOCUMENT, "attachment_id": H},
        "upload_status": KEY,
    },
    "durumari_file_write": {
        "upload": {**KEY, "filename": "a.txt", "data_base64": "YQ=="},
        "remove_upload": {"upload_id": U},
        "attach_upload": {**REVISED, "upload_id": U},
    },
    "durumari_glossary": {
        **dict.fromkeys(["terms", "candidates", "frequency", "observations"], {"query": "q"}),
        **dict.fromkeys(["term", "history"], {"options": {"id": U}}),
        **dict.fromkeys(["create", "observe", "propose"], {**KEY, "body": {"name": "x"}}),
        "update": {**KEY, "term_id": U, "body": {"name": "x"}},
        "operation": {"options": KEY},
    },
    "durumari_open_ui": {"workspace": {}},
    "durumari_policy_index": {"": {}},
    "durumari_proposal_read": {"list": {}, "read": {"proposal_id": U}, "status": KEY},
    "durumari_proposal_write": {"create": PROPOSAL, "apply": {**KEY, "proposal_id": U}},
    "durumari_request_read": {"list": {}, "read": {"request_id": U}, "participants": {}},
    "durumari_request_write": {
        "create": {**KEY, "title": "t", "approver_id": U, "items": [{"question": "q"}]},
        "note": {**REQUEST, "text": "x"},
        "revise": {**REQUEST, "item_id": U, "text": "x"},
        "respond": {**DECISION, "response": "reviewed"},
        "decide": {**DECISION, "choice": "approve"},
        "cancel": {**REQUEST, **SAID, "reason": "r"},
    },
    "durumari_secret_key_batch_request": {"": {**KEY, "by": "person", "value": U}},
    "durumari_secret_key_request": {
        "generate": KEY,
        **dict.fromkeys(["rotate", "retire", "add_target"], {**KEY, "secret_id": U}),
    },
    "durumari_secret_key_status": {"": {"request_id": U}},
    "durumari_secret_list": {"": {}},
    "durumari_secret_request": dict.fromkeys(
        ["create", "replace", "metadata", "delete", "read", "import"], KEY
    ),
    "durumari_secret_status": {"": {"operation_id": U}},
    "durumari_skill_import_git_checkout": {
        "": {"repository_url": "https://github.com/team/repo", "version": "1.0.0"}
    },
    "durumari_skill_install": {"": {"skill_id": U}},
    "durumari_skill_manage": {
        "publish": {**KEY, "name": "x", "version": "1.0.0", "files": {"SKILL.md": SKILL}},
        "import_git": {**KEY, "repository_url": "https://github.com/a/b", "version": "1.0.0"},
        "update": {**SKILL_ROW, "label": "l"},
        "delete": SKILL_ROW,
        "share": {**SKILL_ROW, "principal_id": U, "permissions": ["read"]},
        "set_required": {**SKILL_ROW, "required": True},
        "select": SKILL_ROW,
        "adopt": {**KEY, "skill_id": U, "decision": "accept"},
        "link": {**LINK, "label": "l", "secret_revision": 1, "secret_policy_revision": 1},
        "unlink": {**LINK, "link_revision": 1},
    },
    "durumari_skill_read": {
        **dict.fromkeys(["list", "principals"], {}),
        **dict.fromkeys(["get", "versions", "secret_links"], {"skill_id": U}),
        "read": {"skill_id": U, "version": "1.0.0"},
    },
    "durumari_skill_sync": {"": {}},
    "durumari_skill_sync_status": {"": {}},
    "durumari_space": {"status": {}},
    "durumari_space_manage": {"access_request": {"level": "edit"}},
    "durumari_transcript_edit": {
        "correct": {**SEGMENT, "text": "x"},
        **dict.fromkeys(["delete_segment", "restore_segment"], SEGMENT),
        "name_speaker": {
            **TRANSCRIPT,
            "speaker_id": "spk-a",
            "name_status": "suggested",
            "display_name": "n",
        },
    },
    "durumari_transcript_read": {"search": {"query": "q"}, "read": {"session_id": "s1"}},
    "durumari_work_log_read": {
        "list": {},
        "read": {"work_log_id": U},
        "revision": {"work_log_id": U, "revision": 1},
        "operation": KEY,
    },
    "durumari_work_log_write": {
        "save": {**KEY, "title": "t", "summary": "s"},
        "create": {**KEY, "body": RECORD},
        "update": {**KEY, "work_log_id": U, "body": {**RECORD, "base_revision": 1}},
        "import": {**KEY, **DOCUMENT, "source_revision": 1},
    },
}
# Listed for one shared schema, answered only by an account connection.
ACCOUNT_ONLY = {
    "durumari_cloud_manage": dict.fromkeys(
        ["cloud", "space", "action_request", "notifications", "chat_channels", "membership"]
        + ["settings", "member_manage", "access_requests", "agent_connections", "agent_runs"],
        {**KEY, "action": "create", "cloud_id": U, "name": "n"},
    ),
    "durumari_context_read": {"account_search": {"query": "notes"}},
    # A folder uploads through its own client; the one-time address is the account's (#1086).
    "durumari_file_write": {"upload_ticket": {**KEY, "filename": "a.txt", "size": 1}},
    "durumari_open_ui": {
        "projects": {**KEY, "conversation_ref": U, "expected_revision": 0},
        **dict.fromkeys(["contexts", "files", "reviews", "secrets"], KEY),
        "context_result": {**KEY, "stored_request_key": "k2"},
        **dict.fromkeys(["invitations", "members", "cloud_settings", "space_settings"], {}),
        **dict.fromkeys(["document", "action_requests", "account"], {}),
    },
    "durumari_skill_manage": {
        "import_npm": {**KEY, "version": "1.0.0", "package": {"name": "x"}},
        "import_zip": {**KEY, "version": "1.0.0"},
        "operation": KEY,
    },
    "durumari_skill_read": {"installations": {"skill_id": U}, "recommendations": {}},
    "durumari_space": {
        **dict.fromkeys(["catalog", "conversation_start"], {}),
        "select": {**KEY, "conversation_ref": U, "expected_revision": 0, "project_id": U},
        "disconnect": {**KEY, "conversation_ref": U, "expected_revision": 0},
        **dict.fromkeys(["interaction_status", "resource_status"], {"task_ref": U}),
        "members": {"project_id": U},
    },
    "durumari_space_manage": {
        "create_cloud": {**KEY, "name": "n"},
        "create_space": {**KEY, "name": "n", "cloud_id": U},
        "rename_cloud": {"cloud_id": U, "name": "n", "expected_name": "o"},
        "rename_space": {"project_id": U, "name": "n", "expected_name": "o"},
        "restore_cloud": {"cloud_id": U},
        "restore_space": {"project_id": U},
        "notification_mark_read": {**KEY, "notification_id": U},
        "notification_mark_all_read": {},
    },
}


class Response(io.BytesIO):
    status = 200


class Server:
    """Answers every request the same way and keeps what was sent."""

    def __init__(self):
        self.answer, self.sent = {"items": []}, []

    def open(self, request, timeout):
        self.sent.append((request.get_method(), urlsplit(request.full_url).path))
        return Response(json.dumps(self.answer).encode())


@pytest.fixture
def server(monkeypatch):
    # The Skill tools build their own transport, so replace the opener every one of them uses.
    server = Server()
    monkeypatch.setattr(project_gateway, "build_opener", lambda *handlers: server)
    return server


@pytest.fixture
def folder(server, project_store, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    save_project_profile("team", context_profile(tmp_path))
    return ContextClient(ProjectGateway("team", "codex", root=tmp_path / "state"), "session")


def commit_skill(root):
    """One committed Skill at the root; plumbing only, so no hook runs."""

    def git(*arguments, **options):
        done = subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *arguments],
            cwd=root,
            check=True,
            capture_output=True,
            text=True,
            **options,
        )
        return done.stdout.strip()

    (root / "SKILL.md").write_text(SKILL, encoding="utf-8")
    git("add", "SKILL.md")
    git("update-ref", "HEAD", git("commit-tree", git("write-tree"), input="Synthetic\n"))


def operations(tool):
    """(argument, value) of each operation in the tool's schema."""
    properties = tool.input_schema.get("properties", {})
    return [
        (argument, value)
        for argument in PICKED_BY.get(tool.name, ["action"])
        for value in properties.get(argument, {}).get("enum", [])
    ] or [(None, "")]


@pytest.mark.anyio
async def test_every_listed_operation_reaches_the_server(folder, server, tmp_path):
    commit_skill(tmp_path)
    problems = []
    async with Client(create_context_server(folder)) as session:
        listed = {tool.name: operations(tool) for tool in (await session.list_tools()).tools}
        assert {name: {value for _, value in found} for name, found in listed.items()} == {
            name: {*CALLS.get(name, {}), *ACCOUNT_ONLY.get(name, {})}
            for name in {*CALLS, *ACCOUNT_ONLY}
        }, "give each new operation a call in CALLS, or in ACCOUNT_ONLY if a folder has none"
        for name, found in listed.items():
            for argument, value in found:
                account_only = value in ACCOUNT_ONLY.get(name, {})
                arguments = (ACCOUNT_ONLY if account_only else CALLS)[name][value]
                before = len(server.sent)
                result = await session.call_tool(
                    name, {**arguments, **({argument: value} if argument else {})}
                )
                sent, text = server.sent[before:], result.content[0].text
                call = f"{name} {value}: "
                if account_only:
                    # Every one of them says why, and that the account connection does it.
                    details = json.loads(text).get("error", {}).get("details", {})
                    if sent or details.get("next_action") != "use_account_connection":
                        problems.append(call + "not refused as an account's operation, " + text)
                elif "invalid_project_operation" in text:
                    problems.append(call + "the gateway's route list refuses it")
                elif not account_only and result.is_error and not sent:
                    problems.append(call + "stopped before the server, " + text)
    assert not problems, "\n".join(problems)


def test_the_refused_operations_are_the_ones_listed_here():
    assert ACCOUNT_ONLY.keys() == account_only.ACCOUNT_ONLY.keys()
    for tool, (_, found) in account_only.ACCOUNT_ONLY.items():
        assert found == ACCOUNT_ONLY[tool].keys(), tool


# Only the hosted service answers these; the local account server lists them all the same.
HOSTED_ONLY = {
    "durumari_cloud_manage": {"notifications", "chat_channels", "membership", "settings"}
    | {"member_manage", "access_requests", "agent_connections", "agent_runs"},
    "durumari_open_ui": {"invitations", "members", "cloud_settings", "space_settings"}
    | {"document", "action_requests", "account"},
    "durumari_skill_manage": {"import_npm", "import_zip"},
    "durumari_skill_read": {"installations", "recommendations"},
    "durumari_space_manage": {"notification_mark_read", "notification_mark_all_read"},
}
# Account tools a folder does not list have their own tests.
ACCOUNT_TOOLS = {"durumari_account_search", "durumari_my_work", "durumari_cloud_read"} | {
    "durumari_context_import"
}


@pytest.mark.anyio
async def test_a_local_account_sends_every_operation_a_folder_lists(
    server, store, tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    remote = CALLS["durumari_skill_import_git_checkout"][""]["repository_url"]
    subprocess.run(["git", "remote", "add", "origin", remote], cwd=tmp_path, check=True)
    commit_skill(tmp_path)
    server.answer = {"items": [], "project_id": PROJECT_A}
    account = account_client(tmp_path, store, ProjectTransport("https://durumari.example"))
    problems = []
    async with Client(create_context_server(account)) as session:
        for tool in (await session.list_tools()).tools:
            if tool.name in ACCOUNT_TOOLS:
                continue
            taken = tool.input_schema.get("properties", {})
            # Skill tools take the conversation's space alone, and so do tools without the other.
            skill = tool.name.startswith("durumari_skill_")
            if "target_project_id" in taken and not skill:
                space = {"target_project_id": PROJECT_A}
            else:
                space = {"project_ref": REF_A} if "project_ref" in taken else {}
            for argument, value in operations(tool):
                known = {**CALLS.get(tool.name, {}), **ACCOUNT_ONLY.get(tool.name, {})}
                key = KEY if "request_key" in taken and skill else {}
                before = len(server.sent)
                result = await session.call_tool(
                    tool.name,
                    {**key, **known[value], **({argument: value} if argument else {}), **space},
                )
                sent = len(server.sent) > before or not result.is_error
                if sent == (value in HOSTED_ONLY.get(tool.name, set())):
                    problems.append(f"{tool.name} {value}: {result.content[0].text[:120]}")
    assert not problems, "\n".join(problems)


def test_an_account_registration_is_sent(folder, server):
    server.answer = {"status": "approval_required", "total": 1}
    arguments = argparse.Namespace(request_key="k1", replace=False)
    assert secret_accounts.send(arguments, folder.gateway, [{"login_id": "x"}])["total"] == 1
    assert server.sent == [("POST", "/api/v2/agent/secrets/accounts")]


@pytest.mark.parametrize(
    "method, path",
    [
        ("POST", "/api/v2/projects/project-1/document-types/contacts/rows"),
        ("GET", "/api/v2/projects/project-1/document-types/contacts/rows/r1"),
        ("GET", "/api/v2/projects/project-2/document-types/contacts/rows"),
        ("GET", "/api/v2/projects/project-2/contexts/c1/activity"),
        ("POST", "/api/v2/projects/project-1/contexts/c1/activity"),
        ("GET", "/api/v2/agent/chat-inbox/list"),
        ("POST", "/api/v2/agent/chat-inbox/purge"),
        ("POST", "/api/v2/agent/meeting-transcripts/confirm_speaker"),
        ("GET", "/api/v2/agent/access-requests"),
        ("POST", f"/api/v2/agent/access-requests/{U}/approve"),
        ("PATCH", "/api/v2/agent/skills/adoption"),
        ("POST", f"/api/v2/agent/skills/{U}/adoption"),
        ("GET", "/api/v2/agent/secrets/accounts"),
        ("POST", f"/api/v2/agent/secrets/accounts/{U}"),
    ],
)
def test_the_route_list_stays_narrow(folder, server, method, path):
    with pytest.raises(AdapterError, match="invalid_project_operation"):
        folder.gateway.context_request(path, {}, method=method)
    assert server.sent == []
