"""Grok Build: project MCP table, Context skill, AGENTS.md block and the user plugin copy."""

import json
import sys
import tomllib

import pytest
from test_context_v2_adapter import context_profile

from durumari_mcp import grok_config, releases
from durumari_mcp.context_binding import (
    DEFAULT_AGENTS,
    IGNORES,
    install_binding,
    remove_binding,
)
from durumari_mcp.credentials import AdapterError
from durumari_mcp.instruction_files import END, START
from durumari_mcp.releases import ReleaseError

USER_CONFIG = """# my grok settings
[mcp_servers.filesystem]
command = "npx"
args = ["-y", "@modelcontextprotocol/server-filesystem", "/tmp"]

[permissions]
allow = ["Bash(ls:*)"]
"""


def grok_toml(root):
    return tomllib.loads((root / grok_config.CONFIG_PATH).read_text(encoding="utf-8"))


def test_grok_is_explicit_and_writes_mcp_skill_and_agents_block(tmp_path):
    assert "grok" not in DEFAULT_AGENTS  # Grok also reads the default .mcp.json entry.
    scope = context_profile(tmp_path)
    result = install_binding(scope, "shared", ["grok"])
    assert result["configured_agents"] == ["grok"]
    assert result["grok"] == {"skill": "managed", "trust_required": True}
    entry = grok_toml(tmp_path)["mcp_servers"]["durumari_project"]
    assert set(entry) == {"command", "args", "startup_timeout_sec"}
    assert entry["args"][:5] == ["-m", "durumari_mcp", "context-serve", "--profile", "shared"]
    assert entry["args"][-2:] == ["--client", "grok"]
    skill = (tmp_path / grok_config.SKILL_PATH).read_text(encoding="utf-8")
    assert skill.startswith("---\n") and grok_config.SKILL_MARKER in skill
    assert "\nname: durumari-context\n" in skill.split("---")[1] + "\n"
    agents = (tmp_path / "AGENTS.md").read_text(encoding="utf-8")
    assert START in agents and END in agents and scope.project_id in agents
    assert not (tmp_path / "CLAUDE.md").exists() and not (tmp_path / "GEMINI.md").exists()
    assert not (tmp_path / ".grok/hooks").exists()  # Grok ignores SessionStart output.
    ignores = (tmp_path / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "/" + grok_config.CONFIG_PATH in ignores and "/" + grok_config.SKILL_PATH in ignores
    assert {"/" + grok_config.CONFIG_PATH, "/" + grok_config.SKILL_PATH} <= set(IGNORES)

    removed = remove_binding(scope, "shared")
    assert grok_config.CONFIG_PATH in removed["removed"]
    assert grok_config.SKILL_PATH in removed["removed"]
    assert not (tmp_path / ".grok").exists()


def test_other_mcp_servers_and_comments_survive_connect_reconnect_and_remove(tmp_path):
    scope = context_profile(tmp_path)
    path = tmp_path / grok_config.CONFIG_PATH
    path.parent.mkdir()
    path.write_text(USER_CONFIG, encoding="utf-8")
    install_binding(scope, "shared", ["grok"])
    install_binding(scope, "shared", ["grok"])  # Reconnect keeps exactly one table.
    text = path.read_text(encoding="utf-8")
    assert text.count("[mcp_servers.durumari_project]") == 1
    parsed = tomllib.loads(text)
    assert set(parsed["mcp_servers"]) == {"filesystem", "durumari_project"}
    assert parsed["permissions"] == {"allow": ["Bash(ls:*)"]}
    assert text.startswith(USER_CONFIG.rstrip())

    remove_binding(scope, "shared")
    assert path.read_text(encoding="utf-8") == USER_CONFIG


def test_someone_elses_durumari_entry_and_damaged_toml_are_refused(tmp_path):
    scope = context_profile(tmp_path)
    path = tmp_path / grok_config.CONFIG_PATH
    path.parent.mkdir()
    foreign = '[mcp_servers.durumari_project]\nurl = "https://example.invalid/mcp"\n'
    path.write_text(foreign, encoding="utf-8")
    with pytest.raises(AdapterError, match="existing_mcp_binding_conflict"):
        install_binding(scope, "shared", ["grok"])
    assert path.read_text(encoding="utf-8") == foreign
    path.write_text("[mcp_servers\n", encoding="utf-8")
    with pytest.raises(AdapterError, match="invalid_agent_configuration"):
        install_binding(scope, "shared", ["grok"])
    assert not (tmp_path / "AGENTS.md").exists()


def test_users_own_grok_skill_is_kept(tmp_path):
    scope = context_profile(tmp_path)
    skill = tmp_path / grok_config.SKILL_PATH
    skill.parent.mkdir(parents=True)
    skill.write_text("---\nname: durumari-context\ndescription: mine\n---\n", encoding="utf-8")
    assert install_binding(scope, "shared", ["grok"])["grok"]["skill"] == "kept_existing"
    remove_binding(scope, "shared")
    assert skill.read_text(encoding="utf-8").endswith("description: mine\n---\n")


def test_grok_beside_claude_keeps_one_server_name(tmp_path):
    # Grok merges .mcp.json below config.toml by name, so both entries are one server.
    scope = context_profile(tmp_path)
    install_binding(scope, "shared", ["claude", "grok"])
    claude = json.loads((tmp_path / ".mcp.json").read_text(encoding="utf-8"))
    assert set(claude["mcpServers"]) == {"durumari_project"}
    assert set(grok_toml(tmp_path)["mcp_servers"]) == {"durumari_project"}
    remove_binding(scope, "shared")
    assert not (tmp_path / ".mcp.json").exists() and not (tmp_path / ".grok").exists()


def plugin_catalog(tmp_path, version="0.2.0"):
    plugin = tmp_path / f"catalog-{version}/plugins/durumari-agent"
    (plugin / ".claude-plugin").mkdir(parents=True)
    (plugin / ".claude-plugin/plugin.json").write_text(
        json.dumps(
            {
                "name": "durumari",
                "version": version,
                "skills": "./skills/",
                "mcpServers": "./mcp-claude.json",
                "hooks": "./secret-guard-hooks.json",
            }
        ),
        encoding="utf-8",
    )
    # The root manifest Grok reads first; like ours, it names no components.
    (plugin / "plugin.json").write_text(
        json.dumps({"name": "durumari", "version": version}), encoding="utf-8"
    )
    (plugin / "skills/context").mkdir(parents=True)
    (plugin / "skills/context/SKILL.md").write_text(version, encoding="utf-8")
    return plugin.parents[1]


@pytest.fixture
def grok_home(tmp_path, monkeypatch):
    home = tmp_path / "home/.grok"
    monkeypatch.setenv("GROK_HOME", str(home))
    monkeypatch.setattr(releases, "run", lambda *a: pytest.fail("host command executed"))
    return home


def test_user_install_copies_plugin_under_grok_home_and_keeps_other_plugins(tmp_path, grok_home):
    target = grok_home / "plugins/durumari"
    assert releases.grok_plugin_directory() == target
    other = grok_home / "plugins/someone-else"
    other.mkdir(parents=True)
    (other / "marker").write_text("keep", encoding="utf-8")
    config = grok_home / "config.toml"
    config.write_text(USER_CONFIG, encoding="utf-8")
    releases.install_host("grok", plugin_catalog(tmp_path, "0.2.0"), "0.2.0")
    assert releases.grok_plugin_version(target) == "0.2.0"
    releases.install_host("grok", plugin_catalog(tmp_path, "0.3.0"), "0.3.0")
    assert (target / "skills/context/SKILL.md").read_text(encoding="utf-8") == "0.3.0"
    assert (other / "marker").read_text(encoding="utf-8") == "keep"
    # Grok 2.0.15 keeps a copied plugin off until [plugins] enabled names it, and reads the
    # root manifest first (issue 427). Every other byte of the user's settings stays.
    assert config.read_text(encoding="utf-8") == (
        USER_CONFIG.rstrip("\n") + '\n\n[plugins]\nenabled = ["durumari"]\n'
    )
    assert json.loads((target / "plugin.json").read_text(encoding="utf-8")) == {
        "name": "durumari",
        "version": "0.3.0",
        "skills": "./skills/",
        "mcpServers": "./mcp-claude.json",
        "hooks": "./secret-guard-hooks.json",
    }
    source = tmp_path / "catalog-0.3.0/plugins/durumari-agent/plugin.json"
    assert "skills" not in json.loads(source.read_text(encoding="utf-8"))
    assert sorted(path.name for path in target.parent.iterdir()) == ["durumari", "someone-else"]


def test_user_install_refuses_a_plugin_folder_it_does_not_own(tmp_path, grok_home):
    target = grok_home / "plugins/durumari"
    (target / ".claude-plugin").mkdir(parents=True)
    (target / ".claude-plugin/plugin.json").write_text(
        json.dumps({"name": "durumari-fork", "version": "9.9.9"}), encoding="utf-8"
    )
    with pytest.raises(ReleaseError, match="grok_plugin_directory_not_owned"):
        releases.install_host("grok", plugin_catalog(tmp_path), "0.2.0")
    manifest = (target / ".claude-plugin/plugin.json").read_text(encoding="utf-8")
    assert json.loads(manifest)["name"] == "durumari-fork"


def test_grok_found_by_installer_location_before_path_reload(tmp_path, grok_home, monkeypatch):
    monkeypatch.setattr(releases.shutil, "which", lambda name: None)
    monkeypatch.setattr(releases.Path, "home", lambda: tmp_path / "home")
    assert not releases.grok_present()
    binary = grok_home / "bin" / ("grok.exe" if sys.platform == "win32" else "grok")
    binary.parent.mkdir(parents=True)
    binary.write_text("#!/bin/sh\n", encoding="utf-8")
    binary.chmod(0o755)
    assert releases.grok_present()


@pytest.mark.parametrize(
    ("before", "after", "state"),
    [
        ("", '[plugins]\nenabled = ["durumari"]\n', "enabled"),
        (
            '[plugins]\nenabled = ["gdrive"] # mine\npaths = ["~/p"]\n\n[cli]\nchannel = "x"\n',
            '[plugins]\nenabled = ["gdrive", "durumari"] # mine\npaths = ["~/p"]\n\n'
            '[cli]\nchannel = "x"\n',
            "enabled",
        ),
        (
            "[plugins]\ndisabled = []\nenabled = []\n",
            '[plugins]\ndisabled = []\nenabled = ["durumari"]\n',
            "enabled",
        ),
        (
            '[plugins]\npaths = ["~/p"]\n[mcp_servers.x]\ncommand = "y"\n',
            '[plugins]\nenabled = ["durumari"]\npaths = ["~/p"]\n[mcp_servers.x]\ncommand = "y"\n',
            "enabled",
        ),
        ('[plugins]\nenabled = ["durumari"]\n', None, "already_enabled"),
        # A person who turned it off keeps it off.
        ('[plugins]\nenabled = []\ndisabled = ["durumari"]\n', None, "disabled_by_user"),
        # Shapes this does not edit: the file stays and the line is shown instead.
        ('[plugins]\nenabled = [\n  "gdrive",\n]\n', None, "manual"),
        ('plugins.enabled = ["gdrive"]\n', None, "manual"),
        ("[plugins\n", None, "manual"),
    ],
)
def test_enabling_the_plugin_edits_only_its_own_entry(before, after, state):
    assert releases.grok_enable_text(before, "durumari") == (
        before if after is None else after,
        state,
    )


def test_install_leaves_settings_it_cannot_edit_and_shows_the_line(tmp_path, grok_home, capsys):
    config = grok_home / "config.toml"
    config.parent.mkdir(parents=True)
    multi_line = '[plugins]\nenabled = [\n  "gdrive",\n]\n'
    config.write_text(multi_line, encoding="utf-8")
    releases.install_host("grok", plugin_catalog(tmp_path, "0.2.0"), "0.2.0")
    assert config.read_text(encoding="utf-8") == multi_line
    assert 'enabled = ["durumari"]' in capsys.readouterr().err
    assert releases.grok_plugin_version(grok_home / "plugins/durumari") == "0.2.0"
