"""Hooks start the CLI on every shell command, so heavy packages must stay off that path."""

import subprocess
import sys

import pytest


@pytest.mark.parametrize(
    ("statement", "banned"),
    [
        ("import durumari_mcp.cli", {"mcp", "pydantic", "cryptography", "keyring"}),
        ("from durumari_mcp.cli import build_parser; build_parser()", {"mcp"}),
    ],
)
def test_startup_path_does_not_load_heavy_packages(statement, banned):
    result = subprocess.run(
        [sys.executable, "-c", f"{statement}\nimport sys\nprint(*sys.modules)"],
        capture_output=True, text=True, check=True, timeout=60,
    )
    assert not banned & set(result.stdout.split())
