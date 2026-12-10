"""Grok Build (xAI ``grok`` CLI) project MCP settings and the discoverable Context skill.

Sources (checked 2026-12-06; docs.x.ai/build moved to docs.grok.com/build):
- MCP: https://docs.grok.com/build/features/mcp-servers. ``[mcp_servers.<name>]`` tables
  in ``~/.grok/config.toml`` and the project ``.grok/config.toml`` (walked up to the git
  root) with ``command``, ``args``, ``env``, ``url``, ``headers``, ``startup_timeout_sec``
  and ``tool_timeout_sec``. ``~/.claude.json``, ``.mcp.json`` and ``.cursor/mcp.json``
  are merged below ``config.toml``; a server with the same name in ``config.toml`` wins,
  so Claude Code's ``.mcp.json`` entry and this one stay a single ``durumari_project``.
- Trust: https://docs.grok.com/build/features/hooks. Project MCP servers and hooks run only
  after the person trusts the folder (``/hooks-trust`` or ``grok --trust``).
- Skills: https://docs.grok.com/build/features/skills-plugins-marketplaces
  (``.grok/skills/<name>/SKILL.md``, searched up to the repository root).
- Hooks: SessionStart is a passive event whose stdout Grok ignores, so no session-start
  Context injection is written for Grok; AGENTS.md and the MCP server instructions carry it.
- Plugins (checked on grok 2.0.15, 2026-12-08, issue 427): a folder copied to
  ``~/.grok/plugins/`` is found but stays off until ``[plugins] enabled`` in
  ``~/.grok/config.toml`` names it, and a ``plugin.json`` at the plugin root is read before
  ``.claude-plugin/plugin.json``. ``releases.install_grok`` handles both.
"""

import json
import sys
import tomllib
from pathlib import Path
from typing import Any

from durumari_mcp import opencode_config
from durumari_mcp.credentials import AdapterError

CONFIG_PATH = ".grok/config.toml"
SKILL_PATH = ".grok/skills/durumari-context/SKILL.md"
SKILL_MARKER = "<!-- durumari-managed: grok-context-skill -->"


def parse(text: str) -> dict[str, Any]:
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        raise AdapterError("invalid_agent_configuration") from None


def table(server: str, args: list[str]) -> str:
    """The one table this connection owns; every other line of the file is the user's."""
    return (
        f"\n[mcp_servers.{server}]\n"
        f"command = {json.dumps(sys.executable)}\n"
        f"args = {json.dumps(args)}\n"
        "startup_timeout_sec = 10\n"
    )


def packaged_skill() -> str:
    text = opencode_config.packaged_skill()
    return text.replace(opencode_config.SKILL_MARKER, SKILL_MARKER, 1)


def skill_removal(root: Path) -> str | None:
    """Return the managed skill path for removal; a user's own skill has no marker."""
    path = root / SKILL_PATH
    if path.exists() and not path.is_symlink():
        if SKILL_MARKER in path.read_text(encoding="utf-8"):
            return SKILL_PATH
    return None
