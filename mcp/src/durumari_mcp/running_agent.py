"""Which Agent this process runs in, on a folder connection that every Agent shares.

The server knows that connection only as "Durumari MCP", so the plugin says which Agent it is
(`X-Durumari-Agent`): a name for the version history and the reading record, never a right.
"""

import os

# Named as the web names them; the keys are the server's (cloud_context/scopes.py AGENT_APPS).
NAMES = {
    "claude-code": "Claude Code",
    "codex": "Codex",
    "cursor": "Cursor",
    "gemini": "Gemini",
    "antigravity": "Antigravity",
    "opencode": "OpenCode",
    "grok": "Grok Build",
}
# Apps with a settings file of their own (context_binding): its `--client` names them.
OWN_SETTINGS = frozenset(NAMES) - {"claude-code"}
# What an Agent sets in what it starts. A program it starts passes these on, another Agent too.
MARKS = {
    "CLAUDE_CODE_SESSION_ID": "claude-code",
    "CLAUDECODE": "claude-code",
    "CODEX_THREAD_ID": "codex",
    "CURSOR_AGENT": "cursor",
}


def running_agent(client: str) -> str | None:
    """The Agent's key in NAMES; None when nothing says, or when the marks of two are mixed."""
    if client in OWN_SETTINGS:
        return client
    # Other apps start the server Claude Code's settings file names too, so that name alone is
    # no proof; Claude Code gives its own servers its session.
    if client == "claude" and os.environ.get("CLAUDE_CODE_SESSION_ID"):
        return "claude-code"
    found = {agent for mark, agent in MARKS.items() if os.environ.get(mark)}
    return found.pop() if len(found) == 1 else None
