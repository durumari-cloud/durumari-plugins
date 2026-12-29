"""A shared folder connection says which Agent runs it, and never guesses (#1145)."""

import pytest
from test_context_v2_adapter import context_profile
from test_continuity import project_store as store_fixture

from durumari_mcp import work_record
from durumari_mcp.context_binding import AGENTS
from durumari_mcp.project_credentials import save_project_profile
from durumari_mcp.project_gateway import ProjectGateway, ProjectTransport
from durumari_mcp.running_agent import MARKS, OWN_SETTINGS, running_agent

project_store = store_fixture
SESSION, CLAUDE, CODEX = "CLAUDE_CODE_SESSION_ID", "CLAUDECODE", "CODEX_THREAD_ID"


@pytest.mark.parametrize(
    ("client", "marks", "agent"),
    [
        # An Agent's own settings file names it, whatever started that Agent.
        ("codex", [], "codex"),
        ("codex", [SESSION, CLAUDE], "codex"),
        ("opencode", [SESSION, CLAUDE], "opencode"),
        # Copilot CLI and Grok Build start the server Claude Code's settings file names.
        ("claude", [], None),
        ("claude", [SESSION], "claude-code"),
        ("claude", [SESSION, CLAUDE, CODEX], "claude-code"),
        ("copilot", [], None),
        # A command in a shell: a person's own has no mark.
        ("mcp", [], None),
        ("mcp", [SESSION, CLAUDE], "claude-code"),
        ("mcp", [CODEX], "codex"),
        ("mcp", ["CURSOR_AGENT"], "cursor"),
        # Codex started by Claude Code has the marks of both (checked with codex-cli 0.173.0).
        ("mcp", [SESSION, CLAUDE, CODEX], None),
    ],
)
def test_the_agent_is_named_only_when_something_says(monkeypatch, client, marks, agent):
    for mark in MARKS:
        monkeypatch.delenv(mark, raising=False)
    for mark in marks:
        monkeypatch.setenv(mark, "synthetic")
    assert running_agent(client) == agent
    # A saved work record names the same app.
    assert work_record.agent(client) == {
        None: None, "claude-code": "Claude Code", "codex": "Codex", "opencode": "OpenCode",
        "cursor": "Cursor",
    }[agent]


def test_every_app_with_its_own_settings_file_has_a_name():
    # Claude Code and Copilot CLI share .mcp.json.
    assert OWN_SETTINGS == set(AGENTS) - {"claude", "copilot"}


def test_only_a_folder_connection_sends_the_agent(project_store, tmp_path, monkeypatch):
    class Opened(Exception):
        pass

    sent = []

    def capture(request, timeout):
        sent.append({name.lower(): value for name, value in request.header_items()})
        raise Opened

    save_project_profile("team", context_profile(tmp_path))
    monkeypatch.chdir(tmp_path)
    folder = ProjectGateway("team", "codex", root=tmp_path / "state").transport
    # An account connection was approved with its app's name, so its transport says nothing.
    for transport in (folder, ProjectTransport("https://example.com")):
        monkeypatch.setattr(transport.opener, "open", capture)
        with pytest.raises(Opened):
            transport.request("/api/v2/projects/p/contexts")
    assert [headers.get("x-durumari-agent") for headers in sent] == ["codex", None]
