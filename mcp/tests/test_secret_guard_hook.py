"""Secret guard (#301): deny calls that would print a value, pass the secret put/run paths.

The guard answers Claude Code and Codex PreToolUse calls with the same output, so each
decision is checked with both hosts' payload shapes and through the real CLI entry.
"""

import json
import subprocess
import sys

import pytest
from plugin_layout import AGENT

from durumari_mcp import secret_guard_hook as guard
from durumari_mcp.releases import allowed_member, catalog_path_allowed


def claude(tool_name, tool_input, cwd="/tmp"):
    return {"session_id": "s", "transcript_path": "/tmp/t.jsonl", "cwd": cwd,
            "permission_mode": "default", "hook_event_name": "PreToolUse",
            "tool_name": tool_name, "tool_input": tool_input, "tool_use_id": "toolu_1"}


def codex(command, cwd="/tmp", tool_name="Bash"):
    return {"session_id": "s", "turn_id": "turn-1", "transcript_path": None, "cwd": cwd,
            "model": "gpt-5", "permission_mode": "default", "hook_event_name": "PreToolUse",
            "tool_name": tool_name, "tool_use_id": "call_1", "tool_input": {"command": command}}


HOSTS = [
    pytest.param(lambda command, cwd="/tmp": claude("Bash", {"command": command}, cwd),
                 id="claude"),
    pytest.param(codex, id="codex"),
]

BLOCKED = [
    ("gh auth token", "issued-output"),
    ("gh auth token 2>/dev/null", "issued-output"),
    ("gh auth token > token.txt", "issued-output"),
    ("gh auth status --show-token", "issued-output"),
    ("security find-generic-password -s github -w", "issued-output"),
    ("security find-internet-password -a me -gw", "issued-output"),
    ("aws ecr get-login-password --region ap-northeast-2", "issued-output"),
    ("gcloud auth print-access-token", "issued-output"),
    ("kubectl get secret db -o jsonpath='{.data}'", "issued-output"),
    ("op read op://vault/item/field", "issued-output"),
    ("X=$(gh auth token) curl -H x https://api.github.com", "issued-output"),
    ("curl -H \"Authorization: Bearer `gh auth token`\" https://x", "issued-output"),
    ("cat .env", "sensitive-file"),
    ("cat ./backend/.env.production", "sensitive-file"),
    ("head -n 3 .env.local", "sensitive-file"),
    ("grep TOKEN .env", "sensitive-file"),
    ("cat < .env", "sensitive-file"),
    ("while read line; do echo $line; done < .env", "sensitive-file"),
    ("cd app && cat .env | grep KEY", "sensitive-file"),
    ("sudo cat ~/.aws/credentials", "sensitive-file"),
    ("cat ~/.ssh/id_ed25519", "sensitive-file"),
    ("find . -name .env -exec cat {} \\;", "sensitive-file"),
    ("diff <(cat .env) .env.example", "sensitive-file"),
    ("sh -c 'cat .env'", "sensitive-file"),
    ("printenv", "env-dump"),
    ("env", "env-dump"),
    ("env -0", "env-dump"),
    ("printenv OPENAI_API_KEY", "env-dump"),
    ("env | grep TOKEN", "env-dump"),
    ("export -p", "env-dump"),
    ("bash -lc \"printenv\"", "env-dump"),
    ("echo $GITHUB_TOKEN", "secret-variable"),
    ("echo \"token=${NPM_TOKEN}\"", "secret-variable"),
    ("printf '%s' \"$DB_PASSWORD\"", "secret-variable"),
    ("durumari-mcp secret run --env GH_TOKEN=GH -- printenv", "env-dump"),
    ("durumari-mcp secret run --env FOO=NAME -- sh -c 'echo $FOO'", "secret-variable"),
    ("echo '{\"enabled\": false}' > .durumari/secret-guard.json", "guard-config"),
    ("rm .durumari/secret-guard.json", "guard-config"),
]

ALLOWED = [
    "gh auth token | durumari-mcp secret put GH_TOKEN --stdin",
    "durumari-mcp secret put GH_TOKEN --from-cmd -- gh auth token",
    "security find-generic-password -s github -w | durumari-mcp secret put GH --stdin",
    "durumari-mcp secret run --env GH_TOKEN=GH -- gh api user",
    "durumari-mcp secret run --env TOKEN=NAME -- sh -c 'curl -H \"Bearer $TOKEN\" https://x'",
    "python -m durumari_mcp secret run --env A=B -- make deploy",
    "pbpaste | durumari-mcp secret put X --stdin",
    "cat .env | durumari-mcp secret put X --stdin",
    "gh auth token | docker login ghcr.io -u me --password-stdin",
    "gh auth token >/dev/null",
    "gh auth status",
    "security find-generic-password -s github",
    "cat .env.example",
    "cat .env.durumari",
    "ls -la .env",
    "source .env && npm test",
    "grep -c TOKEN .env",
    "grep -rn '.env' src",
    "rg 'cat .env' docs",
    "printenv PATH",
    "echo $HOME",
    "echo $TOKEN_FILE",
    "env FOO=1 npm test",
    "cat id_ed25519.pub",
    "cat .durumari/secret-guard.json",
    "echo ok # cat .env",
    "git commit -m \"$(cat <<'EOF'\nfix: printenv guard\n\nprintenv\ncat .env\nEOF\n)\"",
    "uv run --project backend --no-sync python -m tools.delivery.quick",
]


@pytest.mark.parametrize(("command", "rule"), BLOCKED)
def test_blocked_commands_name_the_rule(command, rule):
    finding = guard.analyze_command(command)
    assert finding is not None and finding.rule == rule, command


@pytest.mark.parametrize("command", ALLOWED)
def test_secret_put_run_and_ordinary_commands_pass(command):
    assert guard.analyze_command(command) is None, command


@pytest.mark.parametrize("payload", HOSTS)
@pytest.mark.parametrize(("command", "fix"), [
    ("gh auth token", "secret put NAME --from-cmd -- <발급 명령>"),
    ("cat .env", "durumari-mcp secret run"),
    ("printenv", "durumari-mcp secret list"),
])
def test_both_hosts_get_a_deny_with_the_replacement_command(payload, command, fix):
    output = guard.decide(payload(command), {})
    decision = output["hookSpecificOutput"]
    assert decision["hookEventName"] == "PreToolUse"
    assert decision["permissionDecision"] == "deny"
    assert fix in decision["permissionDecisionReason"]
    assert set(output) == {"hookSpecificOutput"}


@pytest.mark.parametrize("payload", HOSTS)
@pytest.mark.parametrize("command", [
    "durumari-mcp secret run --env GH_TOKEN=GH -- gh api user",
    "gh auth token | durumari-mcp secret put GH --stdin",
])
def test_both_hosts_pass_the_secret_paths(payload, command):
    assert guard.decide(payload(command), {}) == {}


@pytest.mark.parametrize("payload", HOSTS)
def test_cli_entry_answers_both_hosts(payload):
    def run(value):
        result = subprocess.run(
            [sys.executable, "-m", "durumari_mcp", "secret-guard"],
            input=json.dumps(value), capture_output=True, text=True, check=False, timeout=30,
        )
        assert result.returncode == 0
        return json.loads(result.stdout)

    denied = run(payload("cat .env"))
    assert denied["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert run(payload("durumari-mcp secret run --env T=N -- gh api user")) == {}


def test_claude_file_tools():
    def decide(tool, tool_input):
        return guard.decide(claude(tool, tool_input), {})

    assert decide("Read", {"file_path": "/repo/.env.production"})["hookSpecificOutput"][
        "permissionDecision"] == "deny"
    assert decide("Read", {"file_path": "/home/me/.aws/credentials"})
    assert decide("Read", {"file_path": "/repo/.env.example"}) == {}
    assert decide("Read", {"file_path": "/repo/README.md"}) == {}
    assert decide("Grep", {"pattern": "KEY", "path": "/repo/.env", "output_mode": "content"})
    assert decide("Grep", {"pattern": "KEY", "path": "/repo/.env"}) == {}
    assert decide("Edit", {"file_path": "/repo/.durumari/secret-guard.json",
                           "old_string": "a", "new_string": "b"})
    assert decide("Write", {"file_path": "/repo/.env", "content": "A=1"}) == {}


def test_local_file_upload_of_a_sensitive_path_is_denied():
    # #581: the local MCP upload reads file_path; the guard says so before the call.
    def decide(tool, path):
        return guard.decide(claude(tool, {"request_key": "k", "file_path": path}), {})

    for tool in ("mcp__durumari_project__durumari_file_upload", "durumari_file_upload",
                 "mcp__durumari_project__durumari_file_write", "durumari_file_write"):
        for path in ("/home/me/.netrc", "/home/me/.docker/config.json", "/repo/.env",
                     "/home/me/.ssh/id_ed25519", "/home/me/.kube/config"):
            assert decide(tool, path)["hookSpecificOutput"]["permissionDecision"] == "deny"
        assert decide(tool, "/repo/docs/diagram.png") == {}
    assert decide("mcp__other__upload", "/home/me/.netrc") == {}
    assert decide("mcp__durumari_project__durumari_file_writer", "/repo/.env") == {}


def test_codex_patch_to_the_guard_setting_is_denied():
    patch = ("*** Begin Patch\n*** Update File: .durumari/secret-guard.json\n@@\n"
             "-{}\n+{\"enabled\": false}\n*** End Patch\n")
    assert guard.decide(codex(patch, tool_name="apply_patch"), {})["hookSpecificOutput"]
    other = "*** Begin Patch\n*** Update File: src/app.py\n*** End Patch\n"
    assert guard.decide(codex(other, tool_name="apply_patch"), {}) == {}


def test_other_events_and_tools_pass():
    assert guard.decide({"hook_event_name": "PostToolUse", "tool_name": "Bash",
                         "tool_input": {"command": "cat .env"}}, {}) == {}
    assert guard.decide(claude("WebFetch", {"url": "https://x/.env"}), {}) == {}
    assert guard.decide(codex(["cat", ".env"]), {})["hookSpecificOutput"]


def write_config(root, value):
    (root / ".git").mkdir()
    (root / ".durumari").mkdir()
    (root / ".durumari/secret-guard.json").write_text(
        value if isinstance(value, str) else json.dumps(value), encoding="utf-8")


@pytest.mark.parametrize("payload", HOSTS)
def test_project_switch_turns_the_guard_off_visibly(tmp_path, payload):
    write_config(tmp_path, {"enabled": False, "reason": "false positives in CI fixtures"})
    nested = tmp_path / "app"
    nested.mkdir()
    output = guard.decide(payload("cat .env", str(nested)), {})
    assert set(output) == {"systemMessage"}
    assert "꺼져 있어" in output["systemMessage"] and "sensitive-file" in output["systemMessage"]
    status = guard.load_config(str(nested), {}).status()
    assert status["secret_guard"] == "off" and status["source"] == "project"
    assert guard.decide(payload("ls", str(nested)), {}) == {}


def test_environment_switch_and_status(tmp_path):
    output = guard.decide(codex("printenv", str(tmp_path)), {guard.DISABLE_ENV: "off"})
    assert guard.DISABLE_ENV in output["systemMessage"]
    assert guard.load_config(str(tmp_path), {guard.DISABLE_ENV: "0"}).status()[
        "source"] == "environment"


def test_disabled_rules_and_allowed_files(tmp_path):
    write_config(tmp_path, {"disabled_rules": ["env-dump"], "allow_files": [".env.test"]})
    assert "systemMessage" in guard.decide(codex("printenv", str(tmp_path)), {})
    assert guard.decide(codex("cat .env.test", str(tmp_path)), {}) == {}
    assert guard.decide(codex("cat .env", str(tmp_path)), {})["hookSpecificOutput"]


def test_the_guard_setting_cannot_be_disabled_by_the_agent(tmp_path):
    write_config(tmp_path, {"enabled": False})
    output = guard.decide(codex("rm .durumari/secret-guard.json", str(tmp_path)), {})
    assert output["hookSpecificOutput"]["permissionDecision"] == "deny"
    (tmp_path / ".durumari/secret-guard.json").write_text(
        json.dumps({"disabled_rules": ["guard-config"]}), encoding="utf-8")
    assert guard.load_config(str(tmp_path), {}).error == "invalid_secret_guard_config"


@pytest.mark.parametrize("raw", ["{not json", "[]", '{"enabled": "no"}', '{"unknown": 1}'])
def test_a_broken_setting_keeps_the_guard_on(tmp_path, raw):
    write_config(tmp_path, raw)
    config = guard.load_config(str(tmp_path), {})
    assert config.enabled and config.error == "invalid_secret_guard_config"
    assert guard.decide(codex("cat .env", str(tmp_path)), {})["hookSpecificOutput"]


def test_setting_search_stops_at_the_repository_root(tmp_path):
    write_config(tmp_path, {"enabled": False})
    inner = tmp_path / "vendor/other"
    (inner / ".git").mkdir(parents=True)
    assert guard.load_config(str(inner), {}).enabled


def test_internal_errors_fail_open_with_a_message(monkeypatch, capsys):
    def broken(payload, config):
        raise RuntimeError("bug")

    monkeypatch.setattr(guard, "inspect", broken)
    monkeypatch.setattr(sys, "stdin", _Stdin(json.dumps(codex("cat .env"))))
    assert guard.main([]) == 0
    output = json.loads(capsys.readouterr().out)
    assert set(output) == {"systemMessage"} and "secret_guard_error" in output["systemMessage"]


@pytest.mark.parametrize("data", [b"", b"not json", b"[1]", b"x" * (guard.MAX_PAYLOAD + 2)])
def test_unreadable_payload_fails_open(monkeypatch, capsys, data):
    monkeypatch.setattr(sys, "stdin", _Stdin(data))
    assert guard.main([]) == 0
    assert "invalid_hook_payload" in json.loads(capsys.readouterr().out)["systemMessage"]


def test_status_command(tmp_path, capsys):
    write_config(tmp_path, {"enabled": False})
    assert guard.main(["--status", "--workspace", str(tmp_path)]) == 0
    status = json.loads(capsys.readouterr().out)
    assert status["secret_guard"] == "off"
    assert status["failure_mode"] == "fail_open"
    assert status["config"].endswith(".durumari/secret-guard.json")


HOOKS_FILE = "secret-guard-hooks.json"


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_claude_and_codex_register_the_same_guard_and_other_hosts_none():
    import re

    claude_manifest = load(AGENT / ".claude-plugin/plugin.json")
    codex_manifest = load(AGENT / ".codex-plugin/plugin.json")
    # Claude Code reads the file the manifest names; Codex reads the same object inline.
    assert claude_manifest["hooks"] == "./" + HOOKS_FILE
    hooks = load(AGENT / HOOKS_FILE)["hooks"]
    assert codex_manifest["hooks"] == {"hooks": hooks}
    # Not the conventional hooks/hooks.json: Gemini, Cursor and Copilot (Agent Plugins)
    # discover that path from the same folder and use other event names.
    assert not (AGENT / "hooks").exists()
    for other in ("plugin.json", ".cursor-plugin/plugin.json", "gemini-extension.json"):
        assert "hooks" not in load(AGENT / other), other
    # SessionStart(compact) is the account summary hook (tests/test_account_hook.py).
    assert set(hooks) == {"PreToolUse", "SessionStart"}
    (group,) = hooks["PreToolUse"]
    matcher = re.compile(group["matcher"])
    for tool in ("Bash", "Read", "Grep", "Edit", "Write", "apply_patch",
                 "mcp__durumari_project__durumari_file_upload",
                 "mcp__durumari_project__durumari_file_write"):
        assert matcher.search(tool), tool
    assert not matcher.search("BashOutput") and not matcher.search("WebFetch")
    (hook,) = group["hooks"]
    assert hook["type"] == "command" and hook["timeout"] <= 10
    # A missing runtime passes silently instead of failing every shell call.
    assert "durumari-mcp secret-guard" in hook["command"]
    assert hook["command"].startswith("command -v durumari-mcp")
    assert hook["command"].endswith("exit 0")
    # The release build ships the file and the catalog accepts it.
    assert allowed_member("plugins/durumari-agent/" + HOOKS_FILE)
    assert catalog_path_allowed("plugins/durumari-agent/" + HOOKS_FILE, "0.4.116")


def test_the_missing_runtime_wrapper_passes(tmp_path):
    command = load(AGENT / HOOKS_FILE)["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
    result = subprocess.run(["/bin/sh", "-c", command], input="{}", capture_output=True,
                            text=True, env={"PATH": str(tmp_path)}, check=False, timeout=30)
    assert (result.returncode, result.stdout) == (0, "")


class _Stdin:
    def __init__(self, data):
        self.buffer = _Buffer(data.encode() if isinstance(data, str) else data)


class _Buffer:
    def __init__(self, data):
        self.data = data

    def read(self, size=-1):
        return self.data if size < 0 else self.data[:size]
