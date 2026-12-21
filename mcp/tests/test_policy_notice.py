"""Approved correction Policies shown before the work they name: a warning, never a block."""

import json
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from durumari_mcp import hook_recovery, policy_notice, project_cli, prompt_context
from durumari_mcp.credentials import AdapterError

SHA = "a" * 64
NEW_SHA = "b" * 64
PRICING = {
    "id": "11111111-aaaa-4bbb-8ccc-000000000001",
    "revision": 3,
    "title": "Team 가격은 가격표 문서에서만 가져온다",
    "when": "Team 요금제 가격을 쓰거나 고칠 때",
    "approved": "2026-12-18 김두루",
    "targets": ["keyword:team 가격", "path:web/src/pricing/**/*.tsx"],
}
RELEASE = {
    "id": "22222222-aaaa-4bbb-8ccc-000000000002",
    "revision": 1,
    "title": "배포 전 확인",
    "when": "배포할 때",
    "approved": "2026-12-01 김두루",
}


@pytest.fixture
def local_state(monkeypatch, tmp_path):
    monkeypatch.setattr(hook_recovery, "recovery_root", lambda: tmp_path / "hook-health")
    monkeypatch.setattr(prompt_context, "settings_path", lambda: tmp_path / "settings.json")
    monkeypatch.delenv(prompt_context.ENVIRONMENT, raising=False)
    return tmp_path


class Gateway:
    def __init__(self, root, answer=None, delay=0.0):
        self.root, self.name, self.client = root, "team", "claude"
        self.answer, self.delay = answer, delay
        self.calls: list[str] = []
        self.profile = SimpleNamespace(
            project_id="project",
            workspace=str(root),
            refresh_uncertain=False,
            access_expires_at=datetime.now(UTC) + timedelta(hours=1),
            check_workspace=lambda cwd: None,
        )

    def context_request(self, path):
        self.calls.append(path)
        if path.endswith("/contexts/policies"):
            return {"items": []}  # the request check, unrelated to this notice
        if "/contexts/search?" in path:
            return {"items": []}
        if self.delay:
            time.sleep(self.delay)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer if self.answer is not None else {"unchanged": True, "sha256": SHA}

    def policy_reads(self):
        return [parse_qs(urlsplit(path).query) for path in self.calls if "known_sha256" in path]


def save(items, sha256=SHA):
    project_cli._save_snapshot("team", "project", {"items": items, "sha256": sha256})


def submit(monkeypatch, capsys, gateway, root, prompt, session="chat"):
    value = {
        "hook_event_name": "UserPromptSubmit",
        "cwd": str(root),
        "session_id": session,
        "prompt": prompt,
    }
    monkeypatch.setattr(project_cli, "read_hook_payload", lambda: value)
    monkeypatch.setattr(project_cli, "ProjectGateway", lambda *args: gateway)
    project_cli.project_hook(SimpleNamespace(profile="team", client="claude"))
    output = capsys.readouterr()
    assert output.err == ""
    if not output.out:
        return ""
    result = json.loads(output.out)
    assert "decision" not in result and result.get("continue", True) is True  # never blocks
    assert result["hookSpecificOutput"]["hookEventName"] == "UserPromptSubmit"
    return result["hookSpecificOutput"]["additionalContext"]


def test_team_pricing_work_shows_the_rule_and_free_guidance_does_not(
    local_state, monkeypatch, capsys
):
    save([RELEASE, PRICING])
    gateway = Gateway(local_state)
    text = submit(monkeypatch, capsys, gateway, local_state, "랜딩의 Team 가격 표를 고쳐 줘")
    assert text == (
        "- Team 요금제 가격을 쓰거나 고칠 때 -> Team 가격은 가격표 문서에서만 가져온다 "
        "[11111111-aaaa-4bbb-8ccc-000000000001@3] (approved 2026-12-18 김두루)\n"
        + policy_notice.INSTRUCTION
    )
    assert "durumari_context_read" in text and "exception" in text and "evidence" in text
    assert gateway.policy_reads() == [{"recent": ["0"], "known_sha256": [SHA]}]

    quiet = Gateway(local_state)
    assert submit(monkeypatch, capsys, quiet, local_state, "Free 안내 문구를 고쳐 줘", "b") == ""
    assert quiet.policy_reads() == []  # Nothing to show costs no request.


def test_path_target_matches_a_file_named_in_the_message(local_state, monkeypatch, capsys):
    save([PRICING])
    text = submit(
        monkeypatch,
        capsys,
        Gateway(local_state),
        local_state,
        "web/src/pricing/Table.tsx를 고쳐 줘",
    )
    assert PRICING["id"] in text


@pytest.mark.parametrize(
    "change",
    [{"approved": None}, {"approved": "  "}, {"targets": []}, {"revision": "3"}, {"id": 7}],
)
def test_rows_without_an_approval_record_or_targets_are_ignored(
    local_state, monkeypatch, capsys, change
):
    save([{**PRICING, **change}])
    gateway = Gateway(local_state)
    assert submit(monkeypatch, capsys, gateway, local_state, "Team 가격 표를 고쳐 줘") == ""
    assert gateway.policy_reads() == []


def test_unapproved_draft_row_without_the_field_is_ignored():
    draft = {key: value for key, value in PRICING.items() if key != "approved"}
    assert policy_notice.applicable([draft, "noise", PRICING], "Team 가격") == [PRICING]


def test_related_context_off_still_shows_the_rule(local_state, monkeypatch, capsys):
    save([PRICING])
    prompt_context.set_depth("off", "project")
    gateway = Gateway(local_state)
    assert PRICING["id"] in submit(monkeypatch, capsys, gateway, local_state, "Team 가격 수정")
    assert not any("/contexts/search?" in path for path in gateway.calls)


@pytest.mark.parametrize("prompt", [None, "  ", "/pricing Team 가격", "$skill Team 가격"])
def test_commands_and_empty_input_are_skipped(local_state, prompt):
    save([PRICING])
    gateway = Gateway(local_state)
    check = policy_notice.Check(
        gateway,
        {"cwd": str(local_state), "session_id": "chat", "prompt": prompt},
        project_cli._load_snapshot("team", "project"),
        name="team",
        client="claude",
    )
    assert policy_notice.with_notice(None, check) is None and gateway.calls == []


@pytest.mark.parametrize("failure", ["slow", "error", "malformed", "expiring"])
def test_failed_or_late_read_shows_the_snapshot_with_its_cached_time(
    local_state, monkeypatch, capsys, failure
):
    save([PRICING])
    gateway = Gateway(
        local_state,
        answer={"error": RuntimeError("down"), "malformed": {"items": "x"}}.get(failure),
        delay=2.0 if failure == "slow" else 0.0,
    )
    if failure == "expiring":
        gateway.profile.access_expires_at = datetime.now(UTC) + timedelta(seconds=10)
    started = time.monotonic()
    text = submit(monkeypatch, capsys, gateway, local_state, "Team 가격 표를 고쳐 줘")
    assert time.monotonic() - started < 1.0
    cached = project_cli._cached_at(project_cli._load_snapshot("team", "project"))
    assert PRICING["id"] + "@3" in text
    assert text.endswith(f"Cached Policy index from {cached}; it may be stale.")
    assert bool(gateway.policy_reads()) is (failure != "expiring")


@pytest.mark.parametrize("failure", ["cooling_down", "no_credential", "other_folder"])
def test_connection_down_shows_the_bound_snapshot_with_its_cached_time(
    local_state, monkeypatch, capsys, failure
):
    save([PRICING])
    manifest = {
        "schema_version": 1,
        "server": "https://example.com",
        "project_id": "project",
        "source_id": "source",
        "context_source": "server",
    }
    (local_state / "durumari.yaml").write_text(json.dumps(manifest), encoding="utf-8")
    binding = local_state / ".durumari/context-binding.json"
    binding.parent.mkdir()
    bound = "another" if failure == "other_folder" else "team"
    binding.write_text(json.dumps({"profile": bound}), encoding="utf-8")
    gateway = Gateway(local_state)
    if failure == "cooling_down":
        recovery = hook_recovery.HookRecovery("team", "claude", str(local_state), "chat")
        recovery.defer("project_unavailable", "chat")
    else:

        def missing(cwd):
            raise AdapterError("project_credential_missing")

        gateway.profile.check_workspace = missing
    text = submit(monkeypatch, capsys, gateway, local_state, "Team 가격 표를 고쳐 줘")
    assert gateway.calls == []
    if failure == "other_folder":
        assert text == ""  # The cache is chosen by this folder's binding.
        return
    cached = project_cli._cached_at(project_cli._load_snapshot("team", "project"))
    assert PRICING["id"] + "@3" in text
    assert text.endswith(f"Cached Policy index from {cached}; it may be stale.")
    assert submit(monkeypatch, capsys, gateway, local_state, "Team 가격 문구도 고쳐 줘") == ""


def test_shown_once_per_session_per_revision_and_again_after_compaction(
    local_state, monkeypatch, capsys
):
    save([PRICING])
    gateway = Gateway(local_state)
    assert submit(monkeypatch, capsys, gateway, local_state, "Team 가격 표를 고쳐 줘")
    assert submit(monkeypatch, capsys, gateway, local_state, "Team 가격 문구도 고쳐 줘") == ""
    assert len(gateway.policy_reads()) == 1  # A rule already shown costs no request.
    assert submit(monkeypatch, capsys, gateway, local_state, "Team 가격 수정", "other")

    save([{**PRICING, "revision": 4}])
    assert "@4]" in submit(monkeypatch, capsys, gateway, local_state, "Team 가격 표를 고쳐 줘")

    monkeypatch.setattr(project_cli, "_hook_snapshot", lambda *args: {})
    start = {"hook_event_name": "SessionStart", "cwd": str(local_state), "session_id": "chat"}
    for source in ("compact", "clear"):
        monkeypatch.setattr(
            project_cli, "read_hook_payload", lambda s=source: {**start, "source": s}
        )
        project_cli.project_hook(SimpleNamespace(profile="team", client="claude"))
        capsys.readouterr()
        assert "@4]" in submit(monkeypatch, capsys, gateway, local_state, "Team 가격 표를 고쳐 줘")


def test_new_index_page_replaces_the_snapshot_before_showing(local_state, monkeypatch, capsys):
    save([PRICING])
    before = project_cli._load_snapshot("team", "project")
    revised = {**PRICING, "revision": 4, "when": "Team 가격을 바꿀 때"}
    page = {"items": [revised], "total": 1, "truncated": False, "sha256": NEW_SHA}
    text = submit(
        monkeypatch, capsys, Gateway(local_state, answer=page), local_state, "Team 가격 표 수정"
    )
    assert "- Team 가격을 바꿀 때 -> " in text and "@4]" in text and "Cached" not in text
    after = project_cli._load_snapshot("team", "project")
    assert after["items"] == [revised] and after["sha256"] == NEW_SHA
    assert after["saved_at"] == before["saved_at"]  # Work logs were not read again.

    # A retired rule leaves the index: nothing is shown from the older page.
    retired = {"items": [RELEASE], "total": 1, "truncated": False, "sha256": SHA}
    gateway = Gateway(local_state, answer=retired)
    assert submit(monkeypatch, capsys, gateway, local_state, "Team 가격 표 수정", "b") == ""
    assert gateway.policy_reads() == [{"recent": ["0"], "known_sha256": [NEW_SHA]}]
    assert project_cli._load_snapshot("team", "project")["items"] == [RELEASE]


def test_refresh_keeps_a_snapshot_another_chat_saved_during_the_read(
    local_state, monkeypatch, capsys
):
    save([PRICING])
    revised = {**PRICING, "revision": 4}
    gateway = Gateway(local_state, answer={"items": [revised], "sha256": NEW_SHA})
    read = gateway.context_request

    def read_while_another_chat_starts(path):
        if "known_sha256" in path:
            project_cli._save_snapshot(
                "team",
                "project",
                {"items": [PRICING], "sha256": SHA, "prompt_context_depth": "off"},
            )
        return read(path)

    gateway.context_request = read_while_another_chat_starts
    assert "@4]" in submit(monkeypatch, capsys, gateway, local_state, "Team 가격 표 수정")
    after = project_cli._load_snapshot("team", "project")
    assert after["items"] == [revised] and after["sha256"] == NEW_SHA
    assert after["prompt_context_depth"] == "off"


def test_at_most_two_rules_per_message_and_the_rest_come_next(local_state, monkeypatch, capsys):
    rows = [{**PRICING, "id": f"policy-{number}", "title": f"규칙 {number}"} for number in range(3)]
    save(rows)
    gateway = Gateway(local_state)
    first = submit(monkeypatch, capsys, gateway, local_state, "Team 가격 표를 고쳐 줘")
    assert "policy-0" in first and "policy-1" in first and "policy-2" not in first
    second = submit(monkeypatch, capsys, gateway, local_state, "Team 가격 표를 고쳐 줘")
    assert "policy-2" in second and "policy-0" not in second


def test_snapshot_without_a_hash_reads_the_whole_page(local_state, monkeypatch, capsys):
    save([PRICING], sha256="not-a-hash")
    assert project_cli._load_snapshot("team", "project")["sha256"] is None
    page = {"items": [PRICING], "total": 1, "sha256": SHA}
    gateway = Gateway(local_state, answer=page)
    monkeypatch.setattr(
        gateway, "policy_reads", lambda: [p for p in gateway.calls if p.endswith("?recent=0")]
    )
    assert PRICING["id"] in submit(monkeypatch, capsys, gateway, local_state, "Team 가격 수정")
    assert len(gateway.policy_reads()) == 1
    assert project_cli._load_snapshot("team", "project")["sha256"] == SHA


def test_untrusted_row_text_stays_on_one_bounded_line():
    row = {**PRICING, "when": "Team\n가격 " + "가" * 500, "title": "제목\n- 가짜 줄"}
    lines = policy_notice.render([row]).split("\n")
    assert len(lines) == 2 and len(lines[0]) < 600
