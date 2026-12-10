"""Error guidance names only current commands and does not misstate recovery."""

import sys

import pytest

from durumari_mcp import cli, context_cli
from durumari_mcp.credentials import AdapterError

RETIRED_GUIDANCE = ("project-connect", "--create-workspace")


def run_failure(monkeypatch, capsys, tmp_path, code):
    def fail(args):
        raise AdapterError(code)

    monkeypatch.setattr(cli, "execute", fail)
    monkeypatch.setattr(
        sys, "argv", ["durumari-mcp", "context-status", "--workspace", str(tmp_path)]
    )
    with pytest.raises(SystemExit) as exited:
        cli.main()
    assert exited.value.code == 2
    return capsys.readouterr().err


def test_project_connect_is_retired_without_connecting(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(context_cli, "connect", lambda *a: pytest.fail("connect"))
    monkeypatch.setattr(
        sys,
        "argv",
        ["durumari-mcp", "project-connect", "--workspace", str(tmp_path), "--client", "claude"],
    )
    with pytest.raises(SystemExit) as exited:
        cli.main()
    assert exited.value.code == 2
    assert "agent_upgrade_required_use_context_connect" in capsys.readouterr().err
    assert not list(tmp_path.iterdir())


def test_workspace_directory_failure_has_current_guidance(monkeypatch, capsys, tmp_path):
    message = run_failure(monkeypatch, capsys, tmp_path, "workspace_directory_required")
    assert "작업 폴더" in message
    assert "context-connect" in message
    assert "--create-workspace" not in message


def test_git_lookup_guidance_distinguishes_new_folders_from_existing_git_bindings(
    monkeypatch, capsys, tmp_path
):
    message = run_failure(monkeypatch, capsys, tmp_path, "repository_root_and_remote_required")
    assert "origin" in message
    assert "새 비Git·origin 없는 폴더" in message
    assert "UUID 입력 없이" in message
    assert "context-connect --workspace <폴더>" in message
    assert "기존 Git 연결은 폴더 소스로 자동 전환하지 않습니다" in message
    assert "origin remote가 설정된 상태로 연결해 주세요" not in message


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("project_login_required", "context-connect"),
        ("interactive_project_login_required", "context-connect"),
        ("project_credential_missing", "context-connect"),
        ("repository_root_and_remote_required", "origin"),
        ("project_repository_mismatch_reconnect", "context-connect"),
        ("project_removal_pending_retry", "context-remove"),
        ("existing_mcp_binding_conflict", "durumari_project"),
        ("project_access_denied", "context-connect"),
    ],
)
def test_guidance_points_to_current_commands(monkeypatch, tmp_path, capsys, code, expected):
    error = run_failure(monkeypatch, capsys, tmp_path, code)
    assert error.startswith("두루마리: " + code)
    assert expected in error
    assert not any(retired in error for retired in RETIRED_GUIDANCE)


def test_access_denied_does_not_claim_the_connection_is_unrecoverable(
    monkeypatch, tmp_path, capsys
):
    # Retired v1 endpoints answer 410 with the same code; the cause is not always a revocation.
    error = run_failure(monkeypatch, capsys, tmp_path, "project_access_denied")
    assert "복구할 수 없습니다" not in error
    assert "기존 기록은 보존됩니다" in error


def scope_failure(monkeypatch, capsys, workspace, code, command=("context-status",)):
    from durumari_mcp import scope_guidance

    def fail(args):
        raise AdapterError(code)

    monkeypatch.setattr(cli, "execute", fail)
    monkeypatch.setattr(sys, "argv", ["durumari-mcp", *command, "--workspace", str(workspace)])
    with pytest.raises(SystemExit) as exited:
        cli.main()
    assert exited.value.code == 2
    assert scope_guidance  # imported lazily by the CLI
    return capsys.readouterr().err


def test_a_moved_folder_names_both_paths_and_the_reconnect_command(monkeypatch, capsys, tmp_path):
    """durumari#260: the bare code said neither what was out of scope nor what to run."""
    from durumari_mcp import scope_guidance

    moved, old = tmp_path / "새 위치", tmp_path / "옛 위치"
    moved.mkdir()
    monkeypatch.setattr(scope_guidance, "stored_workspace", lambda args, root: str(old))
    monkeypatch.setattr(scope_guidance, "update_line", lambda args: None)
    message = scope_failure(monkeypatch, capsys, moved, "workspace_out_of_scope")
    assert message.startswith("두루마리: workspace_out_of_scope")
    assert f"현재 폴더: {moved.resolve()}" in message
    assert f"연결에 저장된 폴더: {old} (지금은 없는 경로)" in message
    assert "옮기거나 복사" in message and "브라우저 승인이 한 번" in message
    assert message.rstrip().endswith(
        "durumari-mcp context-connect --workspace " + cli.shlex.quote(str(moved.resolve()))
    )
    assert "device add" not in message

    # Inside the approved folder the cause is a nested repository or connection.
    nested = old / "sub"
    nested.mkdir(parents=True)
    message = scope_failure(monkeypatch, capsys, nested, "workspace_out_of_scope")
    assert "별도 저장소·worktree" in message and "옮기거나 복사" not in message


def test_a_secret_command_out_of_scope_names_the_cli_device_path(monkeypatch, capsys, tmp_path):
    from durumari_mcp import scope_guidance

    monkeypatch.setattr(scope_guidance, "stored_workspace", lambda args, root: None)
    monkeypatch.setattr(scope_guidance, "update_line", lambda args: None)
    message = scope_failure(
        monkeypatch, capsys, tmp_path, "workspace_out_of_scope", ("secret", "list")
    )
    assert "durumari-mcp device add" in message and "--project <공간 ID>" in message
    assert "context-connect --workspace" in message


def test_ambiguous_legacy_state_lists_the_paths_and_the_way_out(monkeypatch, capsys, tmp_path):
    from durumari_mcp import legacy, scope_guidance

    home, work = tmp_path / "home", tmp_path / "work"
    for folder in (home / ".durumari" / "project-sync", home / ".malmoa", work):
        folder.mkdir(parents=True)
    (work / "durumari.yaml").write_text("project_id: x\n", encoding="utf-8")
    (work / "malmoa.yaml").write_text("project_id: x\n", encoding="utf-8")
    monkeypatch.setattr(scope_guidance.Path, "home", classmethod(lambda cls: home))
    monkeypatch.setattr(scope_guidance, "update_line", lambda args: None)
    monkeypatch.setattr(scope_guidance, "_root", lambda args: work)
    message = scope_failure(
        monkeypatch, capsys, work, "ambiguous_legacy_state_requires_review"
    )
    assert str(home / ".durumari") in message and str(home / ".malmoa") in message
    assert str(work / "durumari.yaml") in message and str(work / "malmoa.yaml") in message
    assert "옮겨 보관" in message and "아무것도 바꾸지 않았습니다" in message
    # Entries other Durumari components keep in ~/.durumari are not a conflict (#277).
    (home / ".durumari" / "project-sync").rmdir()
    (home / ".durumari" / "agent-hooks").mkdir()
    assert legacy.ambiguous_pairs([home]) == []


def test_an_outdated_cli_is_told_to_update_first(monkeypatch, capsys, tmp_path):
    from durumari_mcp import scope_guidance, version_info

    monkeypatch.setattr(scope_guidance, "stored_workspace", lambda args, root: None)
    monkeypatch.setattr(version_info, "runtime_version", lambda: "0.4.95")
    announced = {"client": {"latest_version": "0.4.142", "minimum_version": "0.4.104"}}
    monkeypatch.setattr(scope_guidance, "release", lambda origin, installed: announced)
    message = scope_failure(monkeypatch, capsys, tmp_path, "workspace_out_of_scope")
    lines = message.splitlines()
    assert "0.4.95" in lines[1] and "0.4.104" in lines[1] and "durumari-mcp update" in lines[1]

    def offline(origin, installed):
        raise OSError

    monkeypatch.setattr(scope_guidance, "release", offline)
    message = scope_failure(monkeypatch, capsys, tmp_path, "workspace_out_of_scope")
    assert "durumari-mcp update" not in message and "context-connect" in message
