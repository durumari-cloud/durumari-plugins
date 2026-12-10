"""The account plugin re-injects a short, live summary after compaction (#306)."""

import io
import json
import re
import subprocess
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from plugin_layout import AGENT
from pydantic import SecretStr

from durumari_mcp import account_hook
from durumari_mcp.instruction_files import agents_block

PROJECT = "0d1d8f6d-88d2-4f3d-ba1d-f69ce2f4470c"
CONNECTION = "6bcdafc5-e067-4eaa-b936-609c583ece2a"
SHA = "c" * 64


def policy(number, revision=3):
    return {
        "id": f"{number:08x}-0000-4000-8000-000000000000",
        "revision": revision,
        "title": "Policy — 브랜치·커밋·PR",
        "when": "PR을 올리거나 병합할 때",
        "status": "active",
    }


class Account:
    """What the hook uses of AccountContextClient, with a scripted server."""

    name = "account-claude-code-test"

    def __init__(self, tmp_path, index=None, *, fail=False, expires=3600, pending=0):
        self.root = tmp_path / "accounts"
        self.profile = SimpleNamespace(
            access_token=SecretStr("token"),
            connection_id=CONNECTION,
            refresh_uncertain=False,
            access_expires_at=datetime.now(UTC) + timedelta(seconds=expires),
        )
        self.index, self.fail, self.count, self.requests = index, fail, pending, []
        self.transport = self

    def request(self, path, *, token, target_project_id=None):
        self.requests.append((path, target_project_id))
        if self.fail:
            raise OSError("no route")
        if path == "/api/v2/agent/account/connection":
            return {"id": CONNECTION, "scope_kind": "account"}
        if self.index is None:
            raise OSError("forbidden")
        return self.index

    def direct_target(self, project_id):
        status = SimpleNamespace(count=self.count, recovery_required=False)
        queue = SimpleNamespace(pending_status=lambda session: status)
        return SimpleNamespace(_queue=lambda project: queue)


@pytest.fixture
def folder(tmp_path):
    root = tmp_path / "work"
    (root / "nested").mkdir(parents=True)
    (root / "AGENTS.md").write_text("# 팀 규칙\n\n" + agents_block(PROJECT), encoding="utf-8")
    return root


def test_the_summary_names_the_space_policies_and_pending_writes(tmp_path, folder):
    index = {
        "items": [policy(1), policy(2, revision=18)],
        "total": 2,
        "truncated": False,
        "sha256": SHA,
        "response_language": "ko",
        "shared_documents_language": "ko",
    }
    account = Account(tmp_path, index, pending=2)
    text = account_hook.summary("claude", str(folder / "nested"), account=account)
    assert f"Space: {PROJECT}" in text
    assert "Response language: ko." in text and "Shared documents language: ko." in text
    assert "00000001-0000-4000-8000-000000000000@3" in text
    assert "00000002-0000-4000-8000-000000000000@18" in text
    assert SHA in text and "known_policy_sha256" in text
    assert "Unconfirmed writes on this device: 2." in text
    # Ids and revisions only: Policy text is read with the tool, never injected here.
    assert "브랜치" not in text and "PR을" not in text
    assert len(text) <= account_hook.MAX_CHARS
    assert sorted(account.requests) == [
        ("/api/v2/agent/account/connection", None),
        (f"/api/v2/projects/{PROJECT}/contexts/policies?recent=0", PROJECT),
    ]


def test_many_policies_stay_under_the_size_limit_and_the_rest_is_counted(tmp_path, folder):
    index = {"items": [policy(n) for n in range(1, 31)], "total": 80, "truncated": True}
    text = account_hook.summary("codex", str(folder), account=Account(tmp_path, index))
    assert len(text) <= account_hook.MAX_CHARS
    shown = len(re.findall(r"-0000-4000-8000-000000000000@3", text))
    assert 0 < shown < 80 and f"(+{80 - shown} more: call durumari_policy_index)" in text
    assert "Response language not re-read here" in text


@pytest.mark.parametrize(
    "options, reason",
    [({"fail": True}, "did not answer"), ({"expires": 30}, "needs a refresh")],
)
def test_a_failed_check_injects_no_value(tmp_path, folder, options, reason):
    index = {"items": [policy(1)], "total": 1, "response_language": "ko"}
    account = Account(tmp_path, index, **options)
    text = account_hook.summary("claude", str(folder), account=account)
    assert reason in text and "could not be checked" in text
    assert PROJECT not in text and "@3" not in text and "ko." not in text
    assert "durumari_project_status" in text
    # A credential that needs a refresh is not used at all: the hook never rotates it.
    assert bool(account.requests) is ("fail" in options)


def test_an_unreadable_space_and_a_folder_without_a_hint_name_no_policy(tmp_path, folder):
    unreadable = account_hook.summary("claude", str(folder), account=Account(tmp_path, None))
    assert "did not answer" in unreadable and "No language or Policy is re-injected" in unreadable
    bare = tmp_path / "bare"
    bare.mkdir()
    account = Account(tmp_path, {"items": [policy(1)], "total": 1})
    text = account_hook.summary("claude", str(bare), account=account)
    assert "names no space" in text and "@3" not in text
    assert account.requests == [("/api/v2/agent/account/connection", None)]


def test_the_hint_is_the_managed_block_of_this_repository_only(tmp_path, folder):
    assert account_hook.folder_hint(folder / "nested") == PROJECT
    inner = folder / "inner"
    (inner / ".git").mkdir(parents=True)
    assert account_hook.folder_hint(inner) is None  # A nested repository borrows nothing.
    (folder / "AGENTS.md").write_text(f"Project: {PROJECT}\n", encoding="utf-8")
    assert account_hook.folder_hint(folder) is None  # Outside the managed block.


def test_hosts_follow_the_named_client_or_the_environment(monkeypatch):
    for name in account_hook.CLAUDE_ENV:
        monkeypatch.delenv(name, raising=False)
    assert account_hook.hosts("codex") == ["codex"]
    assert account_hook.hosts("other") == []
    assert account_hook.hosts("") == ["codex", "claude-code"]
    monkeypatch.setenv("CLAUDECODE", "1")
    assert account_hook.hosts("") == ["claude-code", "codex"]


def run(monkeypatch, capsys, payload):
    data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    monkeypatch.setattr("sys.stdin", SimpleNamespace(buffer=io.BytesIO(data)))
    assert account_hook.main([]) == 0
    return capsys.readouterr().out


def test_only_compaction_injects_and_the_frame_is_ascii_json(monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(
        account_hook, "summary", lambda client, cwd: calls.append((client, cwd)) or "공간 요약"
    )
    for payload in (
        {"hook_event_name": "SessionStart", "source": "startup", "cwd": "/w"},
        {"hook_event_name": "SessionStart", "source": "resume", "cwd": "/w"},
        {"hook_event_name": "UserPromptSubmit", "source": "compact", "cwd": "/w"},
        b"not json",
    ):
        assert run(monkeypatch, capsys, payload) == ""
    out = run(monkeypatch, capsys, {"hook_event_name": "SessionStart", "source": "compact",
                                    "cwd": "/w"})
    assert out.isascii()
    assert json.loads(out) == {
        "hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "공간 요약"}
    }
    assert calls == [("", "/w")]

    def broken(client, cwd):
        raise RuntimeError("boom")

    monkeypatch.setattr(account_hook, "summary", broken)
    out = run(monkeypatch, capsys, {"hook_event_name": "SessionStart", "source": "compact"})
    assert "could not be checked" in json.loads(out)["hookSpecificOutput"]["additionalContext"]


def test_the_plugin_registers_the_hook_for_compaction_only(tmp_path):
    hooks = json.loads((AGENT / "secret-guard-hooks.json").read_text(encoding="utf-8"))["hooks"]
    (group,) = hooks["SessionStart"]
    # Start and resume already get the server instructions; only compaction loses state.
    assert group["matcher"] == "compact"
    (hook,) = group["hooks"]
    assert hook["type"] == "command" and hook["timeout"] <= 10
    assert hook["timeout"] > account_hook.DEADLINE_SECONDS
    assert "durumari-mcp account-hook" in hook["command"]
    # A missing runtime injects nothing and never fails the session.
    result = subprocess.run(["/bin/sh", "-c", hook["command"]], input="{}", capture_output=True,
                            text=True, env={"PATH": str(tmp_path)}, check=False, timeout=30)
    assert (result.returncode, result.stdout) == (0, "")
